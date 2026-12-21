"""
Query-time LLM helpers (NVIDIA API Catalog, see app/services/nvidia.py):
  - embed_text:     turn the user's question into a vector
  - search_chunks:  pgvector cosine-similarity search scoped to one repo
  - ask_codebase:   build a grounded prompt from retrieved chunks and answer
  - raw_completion:  free-form single-turn completion
  - json_completion: JSON-constrained completion for the architecture map,
                     drift detection and onboarding curriculum features
  - parse_json_response: tolerant JSON extraction from model output
"""
from __future__ import annotations

import base64
import json
import logging
import re
from typing import Optional

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.code_chunk import CodeChunk
from app.services import nvidia

logger = logging.getLogger(__name__)

EFFORT_LEVELS = ("low", "medium", "high")

# Effort maps onto the Nemotron models' thinking switch plus a token budget.
# Reasoning tokens are drawn from the same max_tokens as the visible answer
# (a 1200-token budget with thinking on routinely returned an empty answer),
# so levels that think get much more room. "high" can also route to a
# dedicated reasoning model (NVIDIA_REASONING_MODEL).
EFFORT_SETTINGS = {
    "low": {
        "thinking": False,
        "max_tokens": 1500,
        "guidance": "Answer directly and concisely.",
    },
    "medium": {
        "thinking": True,
        "max_tokens": 6000,
        "guidance": "Give a complete answer: explain how the relevant pieces fit together.",
    },
    "high": {
        "thinking": True,
        "max_tokens": 10000,
        "guidance": (
            "Work through this carefully: trace the flow across files step by step, "
            "consider edge cases, and call out anything surprising or risky."
        ),
    },
}
REASONING_MODEL_MAX_TOKENS = 12000

# Attachments the NVIDIA chat endpoint can actually use. Images go to the
# vision model as data URLs; text-like files are decoded and inlined.
TEXT_MIME_PREFIXES = ("text/",)
TEXT_MIME_TYPES = {
    "application/json", "application/xml", "application/x-yaml", "application/yaml",
    "application/javascript", "application/x-sh", "application/sql", "application/toml",
}
IMAGE_MIME_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif"}
MAX_INLINE_TEXT_CHARS = 40_000
MAX_HISTORY_TURNS = 6
MAX_HISTORY_ANSWER_CHARS = 2_000

SYSTEM_PROMPT = (
    "You are a senior engineer on this team, mentoring a new hire who is learning "
    "the codebase. Answer using the code excerpts provided (plus any attached files "
    "or images). Cite specific files and line numbers, e.g. `app/auth.py:12-40`. "
    "Explain project-specific terms the first time you use them, and when it helps, "
    "point the new hire to the next file worth reading. If the excerpts don't contain "
    "enough information to answer confidently, say so plainly instead of guessing. "
    "Format answers in Markdown."
)


def embed_text(text: str) -> list[float]:
    return nvidia.embed([text or " "], input_type="query")[0]


def search_chunks(db: Session, repo_id, query_embedding: list[float], top_k: int = 8) -> list[CodeChunk]:
    """Nearest neighbors by cosine distance (pgvector's `<=>` operator), scoped to one repo."""
    return (
        db.query(CodeChunk)
        .filter(CodeChunk.repo_id == repo_id, CodeChunk.embedding.isnot(None))
        .order_by(CodeChunk.embedding.cosine_distance(query_embedding))
        .limit(top_k)
        .all()
    )


def resolve_effort(override: Optional[str]) -> str:
    level = (override or settings.default_effort or "low").lower()
    if level not in EFFORT_LEVELS:
        raise ValueError(f"Invalid effort level: {level!r}")
    return level


def is_image_attachment(mime_type: str) -> bool:
    return (mime_type or "").lower() in IMAGE_MIME_TYPES


def is_text_attachment(mime_type: str, data: bytes) -> bool:
    mime = (mime_type or "").lower()
    if mime.startswith(TEXT_MIME_PREFIXES) or mime in TEXT_MIME_TYPES:
        return True
    # Browsers report many source/log files as application/octet-stream:
    # accept anything that decodes cleanly as UTF-8 text.
    if mime in ("", "application/octet-stream"):
        try:
            data.decode("utf-8")
            return b"\x00" not in data[:8192]
        except UnicodeDecodeError:
            return False
    return False


def is_supported_attachment(mime_type: str, data: bytes) -> bool:
    return is_image_attachment(mime_type) or is_text_attachment(mime_type, data)


def raw_completion(prompt: str, max_tokens: int = 2000) -> str:
    """
    Generic single-turn completion used by non-Q&A features (architecture
    map, drift detection, onboarding curriculum) that need a free-form or
    JSON response rather than the grounded Q&A flow in ask_codebase.
    Thinking stays off: these prompts are well specified, and reasoning
    tokens would eat the JSON's budget and truncate it.
    """
    return nvidia.chat(
        [{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=0.2,
        thinking=False,
    )


def json_completion(prompt: str, max_tokens: int = 2000, timeout: Optional[float] = None) -> str:
    """Like raw_completion, but the server constrains the output to valid JSON."""
    return nvidia.chat(
        [{"role": "user", "content": prompt}],
        max_tokens=max_tokens,
        temperature=0.2,
        thinking=False,
        json_mode=True,
        timeout=timeout,
    )


def parse_json_response(text: str):
    """
    Models frequently wrap JSON in ```json fences or add a sentence before
    or after it despite instructions. Strip fences, then fall back to the
    outermost {...} span. Raises ValueError if nothing parses.
    """
    cleaned = nvidia.strip_reasoning(text)
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()

    candidates = [cleaned]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for candidate in candidates:
        # strict=False accepts raw newlines/tabs inside strings, which models
        # emit constantly in Markdown-valued fields (lesson explanations).
        for attempt in (candidate, _INVALID_ESCAPE.sub(r"\\\\", candidate)):
            try:
                return json.loads(attempt, strict=False)
            except json.JSONDecodeError:
                continue
    raise ValueError("Model response did not contain valid JSON")


# A backslash that doesn't start a valid JSON escape (models write `\_` or
# `\'` in Markdown); doubling it makes it a literal backslash.
_INVALID_ESCAPE = re.compile(r'\\(?!["\\/bfnrtu])')


def _format_chunks(chunks: list[CodeChunk]) -> str:
    blocks = []
    for c in chunks:
        label = f"{c.file_path} (lines {c.start_line}-{c.end_line})"
        if c.symbol_name:
            label += f" — {c.chunk_type} `{c.symbol_name}`"
        blocks.append(f"### {label}\n```\n{c.content}\n```")
    return "\n\n".join(blocks)


def _build_user_content(prompt: str, attachments: list[dict]) -> tuple[list[dict] | str, bool]:
    """Returns (message content, has_images)."""
    text_parts = [prompt]
    image_parts = []
    for a in attachments:
        raw = base64.b64decode(a["data"])
        if is_image_attachment(a["mime_type"]):
            image_parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{a['mime_type']};base64,{a['data']}"},
            })
        elif is_text_attachment(a["mime_type"], raw):
            text = raw.decode("utf-8", errors="replace")
            if len(text) > MAX_INLINE_TEXT_CHARS:
                text = text[:MAX_INLINE_TEXT_CHARS] + "\n…[truncated]"
            text_parts.append(f"### Attached file: {a['filename']}\n```\n{text}\n```")
        else:
            text_parts.append(f"(Attached file {a['filename']} has an unsupported type and was not read.)")

    text = "\n\n".join(text_parts)
    if not image_parts:
        return text, False
    return [{"type": "text", "text": text}, *image_parts], True


def _history_messages(history: list[dict]) -> list[dict]:
    messages = []
    for turn in history[-MAX_HISTORY_TURNS:]:
        q, a = (turn.get("question") or "").strip(), (turn.get("answer") or "").strip()
        if not q or not a:
            continue
        messages.append({"role": "user", "content": q})
        messages.append({"role": "assistant", "content": a[:MAX_HISTORY_ANSWER_CHARS]})
    return messages


def ask_codebase(
    question: str,
    chunks: list[CodeChunk],
    thinking_level: Optional[str] = None,
    attachments: Optional[list[dict]] = None,
    history: Optional[list[dict]] = None,
    team_notes: Optional[str] = None,
) -> dict:
    """
    Builds a prompt grounded in the retrieved chunks (each labeled with
    file path + line range), any user-supplied attachments, the recent
    conversation, and the team's own onboarding notes, then asks the model.
    Returns {"answer": str, "sources": [...]}.
    """
    attachments = attachments or []

    if not chunks and not attachments:
        return {
            "answer": (
                "I couldn't find any indexed code relevant to this question. "
                "Try rephrasing, or confirm the repo has finished indexing. (Repos indexed "
                "before the switch to NVIDIA embeddings need a re-index from the Team tab.)"
            ),
            "sources": [],
        }

    try:
        level = resolve_effort(thinking_level)
        effort = EFFORT_SETTINGS[level]

        system = SYSTEM_PROMPT + " " + effort["guidance"]
        if team_notes and team_notes.strip():
            system += (
                "\n\nThe team has written these onboarding notes. Treat them as "
                "authoritative for conventions, setup, and process:\n" + team_notes.strip()[:6000]
            )

        prompt = f"Question: {question}\n\nCode excerpts:\n\n{_format_chunks(chunks) or '(none retrieved)'}"
        content, has_images = _build_user_content(prompt, attachments)

        model, max_tokens = None, effort["max_tokens"]
        if has_images:
            model = settings.nvidia_vision_model
        elif level == "high" and settings.nvidia_reasoning_model:
            model, max_tokens = settings.nvidia_reasoning_model, REASONING_MODEL_MAX_TOKENS

        if has_images:
            # Several vision models on the catalog reject a separate system
            # message alongside image parts: fold the instructions into the
            # text part instead.
            content[0]["text"] = f"{system}\n\n{content[0]['text']}"
            messages = [*_history_messages(history or []), {"role": "user", "content": content}]
        else:
            messages = [
                {"role": "system", "content": system},
                *_history_messages(history or []),
                {"role": "user", "content": content},
            ]
        answer = nvidia.chat(messages, max_tokens=max_tokens, model=model, thinking=effort["thinking"])
        if not answer:
            answer = "The model returned an empty response. Please try again."
    except Exception:
        logger.exception("NVIDIA chat call failed for question=%r", question)
        answer = "The AI service is temporarily unavailable. Please try again shortly."

    sources = [
        {
            "file_path": c.file_path,
            "start_line": c.start_line,
            "end_line": c.end_line,
            "symbol_name": c.symbol_name,
        }
        for c in chunks
    ]
    return {"answer": answer, "sources": sources}
