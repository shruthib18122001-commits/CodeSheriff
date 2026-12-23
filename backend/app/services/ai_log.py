"""
AI call log, stored in MongoDB.

Every request CodeSheriff sends to the NVIDIA API (chat completions and
embeddings) becomes one document in the `ai_calls` collection: which
feature made it, which model, how long it took, how many tokens it used,
and whether it failed and why. app/services/ai_stats.py turns these into
the numbers on the AI health page.

Prompts and answers are NOT stored: only metadata about each call.

Why MongoDB for this when everything else is in Postgres: see
docs/DECISIONS.md ("AI call log in MongoDB").

Logging must never break or noticeably slow an AI call:
  - it is off entirely when MONGODB_URL is empty;
  - each write is capped at WRITE_TIMEOUT_SECONDS;
  - after a failed write, logging pauses for PAUSE_AFTER_FAILURE_SECONDS
    instead of paying the timeout again on every call while Mongo is down;
  - every logging error is caught here and only logged.

Which feature a call belongs to (and the repo and user, when known) is
set by the caller with `tagged(...)` around the code that makes AI calls;
nvidia.py reads it from context variables, so the AI helpers in between
don't have to pass it along.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

import openai
import pymongo
from pymongo.collection import Collection
from pymongo.errors import OperationFailure

from app.core.config import settings

logger = logging.getLogger(__name__)

COLLECTION = "ai_calls"
WRITE_TIMEOUT_SECONDS = 1.0
PAUSE_AFTER_FAILURE_SECONDS = 60
MAX_ERROR_CHARS = 300

# Mongo error codes create_index raises when an index with this name exists
# with different options (here: a changed retention period).
_INDEX_OPTIONS_CONFLICT = {85, 86}
TTL_INDEX_NAME = "at_ttl"

_feature: ContextVar[str] = ContextVar("ai_log_feature", default="other")
_repo_id: ContextVar[Optional[str]] = ContextVar("ai_log_repo_id", default=None)
_user_id: ContextVar[Optional[str]] = ContextVar("ai_log_user_id", default=None)

_lock = threading.Lock()
_client: Optional[pymongo.MongoClient] = None
_client_pid: Optional[int] = None
_indexes_ready = False
_paused_until = 0.0


def enabled() -> bool:
    return bool(settings.mongodb_url)


@contextmanager
def tagged(feature: str, *, repo_id=None, user_id=None) -> Iterator[None]:
    """Attributes every AI call made inside the block to this feature (and repo/user)."""
    tokens = [
        _feature.set(feature),
        _repo_id.set(str(repo_id) if repo_id is not None else _repo_id.get()),
        _user_id.set(str(user_id) if user_id is not None else _user_id.get()),
    ]
    try:
        yield
    finally:
        for var, token in zip((_feature, _repo_id, _user_id), tokens):
            var.reset(token)


def get_collection() -> Collection:
    """
    The ai_calls collection, creating the client (and indexes) on first use.

    One client per process: the RQ worker forks a child per job, and a
    MongoClient must not be shared across a fork, so a new pid gets a new client.
    """
    global _client, _client_pid, _indexes_ready
    with _lock:
        pid = os.getpid()
        if _client is None or _client_pid != pid:
            _client = pymongo.MongoClient(
                settings.mongodb_url,
                serverSelectionTimeoutMS=2000,
                tz_aware=True,
                appname="codesheriff",
            )
            _client_pid = pid
            _indexes_ready = False
        collection = _client[settings.mongodb_db][COLLECTION]
        if not _indexes_ready:
            ensure_indexes(collection)
            _indexes_ready = True
        return collection


def ensure_indexes(collection: Collection) -> None:
    retention_seconds = max(settings.ai_log_retention_days, 1) * 86400
    try:
        # TTL index: Mongo deletes each entry once `at` is older than this.
        # It also serves every stats query, which all filter on `at`.
        collection.create_index("at", name=TTL_INDEX_NAME, expireAfterSeconds=retention_seconds)
    except OperationFailure as e:
        if e.code not in _INDEX_OPTIONS_CONFLICT:
            raise
        # The retention setting changed since the index was made: update it in place.
        collection.database.command(
            "collMod", collection.name,
            index={"name": TTL_INDEX_NAME, "expireAfterSeconds": retention_seconds},
        )
    collection.create_index([("status", 1), ("at", -1)], name="status_at")


def classify_error(exc: BaseException) -> str:
    """A short, groupable name for why a call failed."""
    if isinstance(exc, openai.APITimeoutError):
        return "timeout"
    if isinstance(exc, openai.APIConnectionError):
        return "connection"
    if isinstance(exc, openai.RateLimitError):
        return "rate_limited"
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return "auth"
    if isinstance(exc, openai.BadRequestError):
        # NVIDIA answers 400 "DEGRADED function cannot be invoked" while a
        # hosted model is down: that's an outage, not a bad request of ours.
        return "model_unavailable" if "DEGRADED" in describe_error(exc) else "bad_request"
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code in (404, 410):
            return "model_unavailable"  # unknown or retired model
        if exc.status_code >= 500:
            return "server_error"
        return "bad_request"
    return "other"


def describe_error(exc: BaseException) -> str:
    """
    The exception plus the provider's own explanation. NVIDIA returns errors
    as {"title": ..., "detail": ...}, which the OpenAI SDK leaves out of the
    message (it only prints "Error code: 400"), so read the body too.
    """
    text = f"{type(exc).__name__}: {exc}"
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        detail = body.get("detail") or body.get("message") or (error.get("message") if isinstance(error, dict) else error)
        if detail and str(detail) not in text:
            text += f" - {detail}"
    return text[:MAX_ERROR_CHARS]


class CallRecord:
    """What nvidia.py fills in about one call while it's in progress."""

    def __init__(self, details: dict[str, Any]):
        self.fields: dict[str, Any] = {}
        self.set(**details)

    def set(self, **fields: Any) -> None:
        self.fields.update({k: v for k, v in fields.items() if v is not None})

    def set_usage(self, usage: Any) -> None:
        if usage is None:
            return
        tokens_in = getattr(usage, "prompt_tokens", None)
        tokens_out = getattr(usage, "completion_tokens", None)
        self.set(
            tokens_in=tokens_in if isinstance(tokens_in, int) else None,
            tokens_out=tokens_out if isinstance(tokens_out, int) else None,
        )


@contextmanager
def track(kind: str, model: str, **details: Any) -> Iterator[CallRecord]:
    """
    Times the block (one request to the AI API) and logs it when it ends,
    as an error if it raised. The exception itself always propagates.

        with ai_log.track("chat", model, max_tokens=2000) as call:
            response = client.chat.completions.create(...)
            call.set_usage(response.usage)
    """
    call = CallRecord(details)
    started = time.perf_counter()
    failure: Optional[BaseException] = None
    try:
        yield call
    except BaseException as exc:
        failure = exc
        raise
    finally:
        if enabled():
            try:
                _write(_build_document(kind, model, call, started, failure))
            except Exception:
                logger.exception("Could not build the AI call log entry")


def _build_document(
    kind: str, model: str, call: CallRecord, started: float, failure: Optional[BaseException]
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "at": datetime.now(timezone.utc),
        "kind": kind,
        "feature": _feature.get(),
        "model": model,
        "status": "ok" if failure is None else "error",
        "latency_ms": round((time.perf_counter() - started) * 1000),
    }
    if (repo_id := _repo_id.get()) is not None:
        doc["repo_id"] = repo_id
    if (user_id := _user_id.get()) is not None:
        doc["user_id"] = user_id
    doc.update(call.fields)
    if failure is not None:
        doc["error_type"] = classify_error(failure)
        doc["error"] = describe_error(failure)
    return doc


def _write(doc: dict[str, Any]) -> None:
    global _paused_until
    if time.monotonic() < _paused_until:
        return
    try:
        with pymongo.timeout(WRITE_TIMEOUT_SECONDS):
            get_collection().insert_one(doc)
    except Exception:
        _paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_SECONDS
        logger.warning(
            "Could not write to the AI call log in MongoDB; pausing it for %ss",
            PAUSE_AFTER_FAILURE_SECONDS, exc_info=True,
        )
