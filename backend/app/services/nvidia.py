"""
Thin wrapper around the NVIDIA API Catalog (build.nvidia.com).

NVIDIA serves its hosted models behind an OpenAI-compatible API at
https://integrate.api.nvidia.com/v1, so we use the official `openai`
SDK pointed at that base URL. Everything provider-specific lives here --
llm.py and embedder.py only call `chat()` and `embed()`.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Literal, Optional

import openai
from openai import OpenAI

from app.core.config import settings
from app.services import ai_log

logger = logging.getLogger(__name__)

EMBEDDING_DIM = 768  # must match CodeChunk.embedding's pgvector column

# The free API Catalog tier is rate-limited per minute; a repo with many
# embedding batches reliably hits 429s. The SDK retries a couple of times
# on its own, and embed() adds a slower outer retry loop for ingestion.
MAX_RATE_LIMIT_RETRIES = 5
DEFAULT_RETRY_DELAY_SECONDS = 20

_client: Optional[OpenAI] = None

# Reasoning models (Nemotron, DeepSeek-R1, ...) may emit their chain of
# thought inline as <think>...</think> before the real answer.
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class NvidiaConfigError(RuntimeError):
    pass


def get_client() -> OpenAI:
    global _client
    if _client is None:
        if not settings.nvidia_api_key:
            raise NvidiaConfigError("NVIDIA_API_KEY is not set")
        _client = OpenAI(
            api_key=settings.nvidia_api_key,
            base_url=settings.nvidia_base_url,
            timeout=180,
            max_retries=2,
        )
    return _client


def strip_reasoning(text: str) -> str:
    text = _THINK_BLOCK.sub("", text or "")
    # A truncated response can leave an unterminated <think> block: drop it.
    if "<think>" in text.lower():
        text = text[: text.lower().index("<think>")]
    return text.strip()


def chat(
    messages: list[dict],
    *,
    max_tokens: int = 2000,
    temperature: float = 0.2,
    model: Optional[str] = None,
    thinking: bool = False,
    json_mode: bool = False,
    timeout: Optional[float] = None,
) -> str:
    """
    Single chat completion; returns the visible answer text (reasoning stripped).

    Current Nemotron models reason by default, and their reasoning tokens
    count against max_tokens: with a modest budget they can spend all of
    it thinking and return an empty answer. So thinking is OFF unless the
    caller asks for it (and budgets accordingly), via the chat template's
    `enable_thinking` switch. Models whose template doesn't take that
    kwarg get one retry without it.

    json_mode asks the server to constrain output to valid JSON
    (response_format=json_object). Without it, Markdown-heavy JSON (lesson
    explanations with code blocks) regularly came back with unescaped
    quotes or invalid escapes.

    timeout overrides the client's 180s per-attempt limit (the SDK still
    retries twice). The hosted API occasionally never answers a request
    while an identical fresh one succeeds in seconds, so callers that
    know their usual duration should pass a tighter limit.
    """
    kwargs = dict(
        model=model or settings.nvidia_chat_model,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=0.9,
    )
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if timeout is not None:
        kwargs["timeout"] = timeout
    client = get_client()
    log_details = dict(max_tokens=max_tokens, thinking=thinking, json_mode=json_mode, timeout_s=timeout)
    try:
        response = _create_chat(
            client, kwargs, log_details,
            extra_body={"chat_template_kwargs": {"enable_thinking": thinking}},
        )
    except openai.BadRequestError as e:
        message = str(e)
        if not any(k in message for k in ("chat_template_kwargs", "enable_thinking", "response_format")):
            raise
        logger.info("Model %s rejected an optional parameter (%s); retrying without extras", kwargs["model"], message[:200])
        kwargs.pop("response_format", None)
        response = _create_chat(client, kwargs, {**log_details, "json_mode": False, "fallback": True})
    if not response.choices:
        return ""
    choice = response.choices[0]
    if choice.finish_reason == "length":
        # A truncated JSON reply is unparseable; a truncated answer ends mid-sentence.
        logger.warning("Model %s hit its %d-token limit; the reply is truncated", kwargs["model"], max_tokens)
    return strip_reasoning(choice.message.content or "")


def _create_chat(client: OpenAI, kwargs: dict, log_details: dict, **extra):
    """One chat request, recorded in the AI call log (app/services/ai_log.py)."""
    with ai_log.track("chat", kwargs["model"], **log_details) as call:
        response = client.chat.completions.create(**kwargs, **extra)
        call.set_usage(getattr(response, "usage", None))
        if response.choices and isinstance(response.choices[0].finish_reason, str):
            call.set(finish_reason=response.choices[0].finish_reason)
        return response


def embed(texts: list[str], input_type: Literal["passage", "query"]) -> list[list[float]]:
    """
    Embeds a batch of texts. NVIDIA's retrieval embedders are asymmetric:
    indexed code must be embedded as "passage" and search questions as
    "query", or similarity scores degrade badly.
    """
    # The API rejects empty strings; blank chunks (rare) get a single space.
    safe_texts = [t if t and t.strip() else " " for t in texts]
    client = get_client()

    for attempt in range(1, MAX_RATE_LIMIT_RETRIES + 1):
        try:
            with ai_log.track(
                "embedding", settings.nvidia_embedding_model,
                input_type=input_type, batch_size=len(safe_texts), attempt=attempt,
            ) as call:
                response = client.embeddings.create(
                    model=settings.nvidia_embedding_model,
                    input=safe_texts,
                    dimensions=EMBEDDING_DIM,
                    encoding_format="float",
                    extra_body={"input_type": input_type, "truncate": "END"},
                )
                call.set_usage(getattr(response, "usage", None))
            vectors = [item.embedding for item in sorted(response.data, key=lambda d: d.index)]
            if vectors and len(vectors[0]) != EMBEDDING_DIM:
                raise NvidiaConfigError(
                    f"Embedding model {settings.nvidia_embedding_model!r} returned "
                    f"{len(vectors[0])}-dim vectors; expected {EMBEDDING_DIM}. Use a model "
                    "that supports the `dimensions` parameter."
                )
            return vectors
        except openai.RateLimitError:
            if attempt == MAX_RATE_LIMIT_RETRIES:
                raise
            delay = DEFAULT_RETRY_DELAY_SECONDS * attempt
            logger.warning(
                "NVIDIA embedding rate-limited, retrying in %ss (attempt %d/%d)",
                delay, attempt, MAX_RATE_LIMIT_RETRIES,
            )
            time.sleep(delay)
    return []  # unreachable; keeps type checkers happy
