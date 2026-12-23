import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import openai
import pytest
from pymongo.errors import OperationFailure, ServerSelectionTimeoutError

from app.services import ai_log, nvidia


class FakeCollection:
    def __init__(self):
        self.docs = []

    def insert_one(self, doc):
        self.docs.append(doc)


@pytest.fixture
def log(monkeypatch):
    """Turns logging on with an in-memory collection instead of MongoDB."""
    collection = FakeCollection()
    monkeypatch.setattr(ai_log.settings, "mongodb_url", "mongodb://test")
    monkeypatch.setattr(ai_log, "get_collection", lambda: collection)
    return collection


def _status_error(cls, status, message="boom", body=None):
    response = httpx.Response(status, request=httpx.Request("POST", "http://x"))
    return cls(message, response=response, body=body)


NVIDIA_DEGRADED = _status_error(
    openai.BadRequestError, 400, "Error code: 400",
    body={"status": 400, "title": "Bad Request", "detail": "Function id 'x': DEGRADED function cannot be invoked"},
)


def test_track_records_a_successful_call_with_tags(log):
    repo_id, user_id = uuid.uuid4(), uuid.uuid4()
    with ai_log.tagged("chat", repo_id=repo_id, user_id=user_id):
        with ai_log.track("chat", "nvidia/model", max_tokens=100, timeout_s=None) as call:
            call.set_usage(SimpleNamespace(prompt_tokens=12, completion_tokens=34))
            call.set(finish_reason="stop")

    [doc] = log.docs
    assert doc["kind"] == "chat" and doc["model"] == "nvidia/model"
    assert doc["feature"] == "chat"
    assert doc["repo_id"] == str(repo_id) and doc["user_id"] == str(user_id)
    assert doc["status"] == "ok" and "error" not in doc
    assert doc["tokens_in"] == 12 and doc["tokens_out"] == 34
    assert doc["finish_reason"] == "stop" and doc["max_tokens"] == 100
    assert "timeout_s" not in doc  # None values are left out
    assert doc["latency_ms"] >= 0 and doc["at"].tzinfo is not None


def test_track_records_failures_and_reraises(log):
    with pytest.raises(openai.RateLimitError):
        with ai_log.track("embedding", "nvidia/embed"):
            raise _status_error(openai.RateLimitError, 429)

    [doc] = log.docs
    assert doc["status"] == "error"
    assert doc["error_type"] == "rate_limited"
    assert doc["error"].startswith("RateLimitError")
    assert doc["feature"] == "other"  # no tagged() around it


def test_track_does_nothing_when_logging_is_off(monkeypatch):
    get_collection = MagicMock()
    monkeypatch.setattr(ai_log, "get_collection", get_collection)

    with ai_log.track("chat", "m"):
        pass

    get_collection.assert_not_called()


def test_failed_write_pauses_logging_and_never_breaks_the_call(monkeypatch):
    monkeypatch.setattr(ai_log.settings, "mongodb_url", "mongodb://down")
    get_collection = MagicMock(side_effect=ServerSelectionTimeoutError("no server"))
    monkeypatch.setattr(ai_log, "get_collection", get_collection)

    with ai_log.track("chat", "m"):
        result = "answer"
    with ai_log.track("chat", "m"):
        pass

    assert result == "answer"
    assert get_collection.call_count == 1  # second call skipped while paused


def test_tagged_nests_and_restores():
    with ai_log.tagged("indexing", repo_id="r1"):
        with ai_log.tagged("lesson"):
            assert ai_log._feature.get() == "lesson"
            assert ai_log._repo_id.get() == "r1"  # inherited from the outer block
        assert ai_log._feature.get() == "indexing"
    assert ai_log._feature.get() == "other"
    assert ai_log._repo_id.get() is None


@pytest.mark.parametrize(
    "exc, expected",
    [
        (openai.APITimeoutError(request=httpx.Request("POST", "http://x")), "timeout"),
        (openai.APIConnectionError(request=httpx.Request("POST", "http://x")), "connection"),
        (_status_error(openai.RateLimitError, 429), "rate_limited"),
        (_status_error(openai.AuthenticationError, 401), "auth"),
        (_status_error(openai.BadRequestError, 400, "DEGRADED function cannot be invoked"), "model_unavailable"),
        (NVIDIA_DEGRADED, "model_unavailable"),
        (_status_error(openai.BadRequestError, 400, "bad param"), "bad_request"),
        (_status_error(openai.APIStatusError, 410, "model retired"), "model_unavailable"),
        (_status_error(openai.InternalServerError, 503), "server_error"),
        (ValueError("x"), "other"),
    ],
)
def test_classify_error(exc, expected):
    assert ai_log.classify_error(exc) == expected


def test_error_text_includes_the_providers_explanation(log):
    with pytest.raises(openai.BadRequestError):
        with ai_log.track("embedding", "nvidia/embed"):
            raise NVIDIA_DEGRADED

    [doc] = log.docs
    assert doc["error"] == (
        "BadRequestError: Error code: 400 - Function id 'x': DEGRADED function cannot be invoked"
    )
    assert doc["error_type"] == "model_unavailable"


def test_get_collection_makes_a_new_client_in_a_forked_process(monkeypatch):
    monkeypatch.setattr(ai_log.settings, "mongodb_url", "mongodb://test")
    clients = []

    def fake_client(*args, **kwargs):
        client = MagicMock()
        clients.append(client)
        return client

    monkeypatch.setattr(ai_log.pymongo, "MongoClient", fake_client)
    monkeypatch.setattr(ai_log, "_client", None)
    monkeypatch.setattr(ai_log, "ensure_indexes", lambda collection: None)
    pid = [100]
    monkeypatch.setattr(ai_log.os, "getpid", lambda: pid[0])

    ai_log.get_collection()
    ai_log.get_collection()
    assert len(clients) == 1
    pid[0] = 101  # the RQ worker forked a job process
    ai_log.get_collection()
    assert len(clients) == 2


def test_ensure_indexes_sets_ttl_from_settings(monkeypatch):
    monkeypatch.setattr(ai_log.settings, "ai_log_retention_days", 7)
    collection = MagicMock()

    ai_log.ensure_indexes(collection)

    first = collection.create_index.call_args_list[0]
    assert first.args == ("at",)
    assert first.kwargs["expireAfterSeconds"] == 7 * 86400


def test_ensure_indexes_updates_ttl_when_retention_changed(monkeypatch):
    monkeypatch.setattr(ai_log.settings, "ai_log_retention_days", 14)
    collection = MagicMock()
    collection.name = "ai_calls"
    collection.create_index.side_effect = [OperationFailure("conflict", code=85), None]

    ai_log.ensure_indexes(collection)

    collection.database.command.assert_called_once_with(
        "collMod", "ai_calls", index={"name": "at_ttl", "expireAfterSeconds": 14 * 86400}
    )


def test_ensure_indexes_reraises_other_failures():
    collection = MagicMock()
    collection.create_index.side_effect = OperationFailure("unauthorized", code=13)
    with pytest.raises(OperationFailure):
        ai_log.ensure_indexes(collection)


# --- nvidia.py writes the log -------------------------------------------------


def _chat_response(content="hi", finish_reason="stop", usage=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)],
        usage=usage,
    )


def test_nvidia_chat_is_logged(log, monkeypatch):
    client = MagicMock()
    client.chat.completions.create.return_value = _chat_response(
        finish_reason="length", usage=SimpleNamespace(prompt_tokens=50, completion_tokens=200)
    )
    monkeypatch.setattr(nvidia, "get_client", lambda: client)
    monkeypatch.setattr(nvidia.settings, "nvidia_chat_model", "nvidia/chat")

    with ai_log.tagged("lesson", repo_id="r1"):
        nvidia.chat([{"role": "user", "content": "q"}], max_tokens=200, json_mode=True, timeout=90)

    [doc] = log.docs
    assert doc["kind"] == "chat" and doc["model"] == "nvidia/chat" and doc["feature"] == "lesson"
    assert doc["tokens_in"] == 50 and doc["tokens_out"] == 200
    assert doc["finish_reason"] == "length"
    assert doc["json_mode"] is True and doc["timeout_s"] == 90 and doc["max_tokens"] == 200


def test_nvidia_chat_logs_both_requests_when_retrying_without_extras(log, monkeypatch):
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _status_error(openai.BadRequestError, 400, "unexpected chat_template_kwargs"),
        _chat_response(),
    ]
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    nvidia.chat([{"role": "user", "content": "q"}], json_mode=True)

    first, second = log.docs
    assert first["status"] == "error" and first["error_type"] == "bad_request"
    assert second["status"] == "ok" and second["fallback"] is True and second["json_mode"] is False


def test_nvidia_chat_timeout_is_logged_as_error(log, monkeypatch):
    client = MagicMock()
    client.chat.completions.create.side_effect = openai.APITimeoutError(request=httpx.Request("POST", "http://x"))
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    with pytest.raises(openai.APITimeoutError):
        nvidia.chat([{"role": "user", "content": "q"}])

    [doc] = log.docs
    assert doc["status"] == "error" and doc["error_type"] == "timeout"


def test_nvidia_embed_is_logged_per_attempt(log, monkeypatch):
    ok = SimpleNamespace(
        data=[SimpleNamespace(index=0, embedding=[0.0] * nvidia.EMBEDDING_DIM)],
        usage=SimpleNamespace(prompt_tokens=7, total_tokens=7),
    )
    client = MagicMock()
    client.embeddings.create.side_effect = [_status_error(openai.RateLimitError, 429), ok]
    monkeypatch.setattr(nvidia, "get_client", lambda: client)
    monkeypatch.setattr(nvidia.time, "sleep", lambda s: None)
    monkeypatch.setattr(nvidia.settings, "nvidia_embedding_model", "nvidia/embed")

    with ai_log.tagged("indexing", repo_id="r1"):
        nvidia.embed(["code"], input_type="passage")

    failed, succeeded = log.docs
    assert failed["error_type"] == "rate_limited" and failed["attempt"] == 1
    assert succeeded["status"] == "ok" and succeeded["attempt"] == 2
    assert succeeded["kind"] == "embedding" and succeeded["model"] == "nvidia/embed"
    assert succeeded["batch_size"] == 1 and succeeded["input_type"] == "passage"
    assert succeeded["tokens_in"] == 7 and "tokens_out" not in succeeded
    assert succeeded["feature"] == "indexing" and succeeded["repo_id"] == "r1"
