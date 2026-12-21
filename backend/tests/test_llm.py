import base64
from unittest.mock import MagicMock

import pytest

from app.services import llm, nvidia


def make_chunk(**overrides):
    defaults = dict(file_path="auth.py", start_line=1, end_line=10, symbol_name="login", chunk_type="function", content="def login(): ...")
    defaults.update(overrides)
    return MagicMock(**defaults)


@pytest.fixture
def fake_chat(monkeypatch):
    """Captures nvidia.chat calls; returns 'answer' unless reconfigured."""
    mock = MagicMock(return_value="answer")
    monkeypatch.setattr(llm.nvidia, "chat", mock)
    return mock


def test_embed_text_embeds_as_query(monkeypatch):
    embed = MagicMock(return_value=[[0.1, 0.2, 0.3]])
    monkeypatch.setattr(llm.nvidia, "embed", embed)

    assert llm.embed_text("some code") == [0.1, 0.2, 0.3]
    embed.assert_called_once_with(["some code"], input_type="query")


def test_embed_text_substitutes_blank_input(monkeypatch):
    embed = MagicMock(return_value=[[0.0]])
    monkeypatch.setattr(llm.nvidia, "embed", embed)

    llm.embed_text("")

    assert embed.call_args.args[0] == [" "]


def test_search_chunks_orders_by_cosine_distance_and_limits(fake_db):
    llm.search_chunks(fake_db, "repo-1", [0.1, 0.2], top_k=5)

    fake_db.query.assert_called_once()
    fake_db.query.return_value.filter.return_value.order_by.return_value.limit.assert_called_once_with(5)


def test_ask_codebase_returns_placeholder_when_no_chunks():
    result = llm.ask_codebase("where is auth?", [])

    assert result["sources"] == []
    assert "couldn't find" in result["answer"].lower()


def test_ask_codebase_builds_grounded_answer_with_sources(fake_chat):
    fake_chat.return_value = "Auth is handled in auth.py:login."

    result = llm.ask_codebase("where is auth handled?", [make_chunk()])

    assert result["answer"] == "Auth is handled in auth.py:login."
    assert result["sources"] == [{"file_path": "auth.py", "start_line": 1, "end_line": 10, "symbol_name": "login"}]
    messages = fake_chat.call_args.args[0]
    assert messages[0]["role"] == "system"
    assert "auth.py (lines 1-10)" in messages[-1]["content"]


def test_ask_codebase_effort_controls_thinking_and_token_budget(fake_chat):
    llm.ask_codebase("q", [make_chunk()], thinking_level="high")
    assert fake_chat.call_args.kwargs["max_tokens"] == llm.EFFORT_SETTINGS["high"]["max_tokens"]
    assert fake_chat.call_args.kwargs["thinking"] is True

    llm.ask_codebase("q", [make_chunk()], thinking_level="low")
    assert fake_chat.call_args.kwargs["max_tokens"] == llm.EFFORT_SETTINGS["low"]["max_tokens"]
    assert fake_chat.call_args.kwargs["thinking"] is False


def test_json_completion_requests_json_mode_without_thinking(fake_chat):
    llm.json_completion("return JSON", max_tokens=4000)
    assert fake_chat.call_args.kwargs["thinking"] is False
    assert fake_chat.call_args.kwargs["json_mode"] is True
    assert fake_chat.call_args.kwargs["timeout"] is None  # client default unless asked


def test_json_completion_forwards_timeout(fake_chat):
    llm.json_completion("return JSON", max_tokens=4000, timeout=90)
    assert fake_chat.call_args.kwargs["timeout"] == 90


def test_ask_codebase_uses_reasoning_model_for_high_effort_when_configured(fake_chat, monkeypatch):
    monkeypatch.setattr(llm.settings, "nvidia_reasoning_model", "nvidia/some-reasoner")

    llm.ask_codebase("q", [make_chunk()], thinking_level="high")

    assert fake_chat.call_args.kwargs["model"] == "nvidia/some-reasoner"
    assert fake_chat.call_args.kwargs["max_tokens"] == llm.REASONING_MODEL_MAX_TOKENS


def test_ask_codebase_rejects_invalid_effort_level(fake_chat):
    result = llm.ask_codebase("q", [make_chunk()], thinking_level="extreme")

    assert "temporarily unavailable" in result["answer"].lower()
    fake_chat.assert_not_called()


def test_ask_codebase_sends_images_to_vision_model(fake_chat, monkeypatch):
    monkeypatch.setattr(llm.settings, "nvidia_vision_model", "vision/model")
    data = base64.b64encode(b"fake-png-bytes").decode()
    attachments = [{"filename": "error.png", "mime_type": "image/png", "data": data}]

    llm.ask_codebase("what does this error mean?", [make_chunk()], attachments=attachments)

    assert fake_chat.call_args.kwargs["model"] == "vision/model"
    messages = fake_chat.call_args.args[0]
    assert all(m["role"] != "system" for m in messages)
    content = messages[-1]["content"]
    assert content[0]["type"] == "text"
    assert "mentoring a new hire" in content[0]["text"]
    assert content[1] == {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}


def test_ask_codebase_inlines_text_attachments(fake_chat):
    attachments = [{"filename": "log.txt", "mime_type": "text/plain", "data": base64.b64encode(b"NPE at line 1").decode()}]

    result = llm.ask_codebase("what does this log say?", [], attachments=attachments)

    assert result["answer"] == "answer"
    content = fake_chat.call_args.args[0][-1]["content"]
    assert isinstance(content, str)
    assert "log.txt" in content and "NPE at line 1" in content
    assert fake_chat.call_args.kwargs["model"] is None  # default chat model


def test_ask_codebase_includes_history_and_team_notes(fake_chat):
    history = [{"question": "where is login?", "answer": "auth.py"}]

    llm.ask_codebase("and logout?", [make_chunk()], history=history, team_notes="We use pnpm, never npm.")

    messages = fake_chat.call_args.args[0]
    assert "We use pnpm, never npm." in messages[0]["content"]
    assert messages[1] == {"role": "user", "content": "where is login?"}
    assert messages[2] == {"role": "assistant", "content": "auth.py"}
    assert "and logout?" in messages[3]["content"]


def test_ask_codebase_falls_back_gracefully_on_provider_error(fake_chat):
    fake_chat.side_effect = RuntimeError("nvidia is down")

    result = llm.ask_codebase("where is auth handled?", [make_chunk()])

    assert "temporarily unavailable" in result["answer"].lower()


def test_raw_completion_returns_response_text(fake_chat):
    fake_chat.return_value = "hello world"
    assert llm.raw_completion("prompt") == "hello world"


@pytest.mark.parametrize(
    "text",
    [
        '{"a": 1}',
        '```json\n{"a": 1}\n```',
        'Sure! Here is the JSON:\n{"a": 1}\nHope that helps.',
        '<think>reasoning {not json}</think>{"a": 1}',
    ],
)
def test_parse_json_response_tolerates_common_wrappers(text):
    assert llm.parse_json_response(text) == {"a": 1}


def test_parse_json_response_tolerates_raw_newlines_and_bad_escapes():
    # A real newline character inside the JSON string, plus an invalid "\_" escape.
    raw = '{"explanation": "## Title' + "\n" + 'second line with a \\_ markdown escape"}'
    parsed = llm.parse_json_response(raw)
    assert parsed["explanation"] == "## Title\nsecond line with a \\_ markdown escape"


def test_parse_json_response_raises_on_garbage():
    with pytest.raises(ValueError):
        llm.parse_json_response("no json here")


def test_attachment_support_detection():
    assert llm.is_supported_attachment("image/png", b"x")
    assert llm.is_supported_attachment("text/plain", b"x")
    assert llm.is_supported_attachment("application/octet-stream", b"plain utf8 log")
    assert not llm.is_supported_attachment("application/pdf", b"%PDF-1.7\x00\xff")


# --- nvidia wrapper --------------------------------------------------------

def test_strip_reasoning_removes_think_blocks():
    assert nvidia.strip_reasoning("<think>hmm</think>\nFinal answer") == "Final answer"
    assert nvidia.strip_reasoning("Partial <think>never closed") == "Partial"


def test_nvidia_chat_strips_reasoning_and_uses_configured_model(monkeypatch):
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content="<think>x</think>hi"))]
    )
    monkeypatch.setattr(nvidia, "get_client", lambda: client)
    monkeypatch.setattr(nvidia.settings, "nvidia_chat_model", "meta/llama")

    assert nvidia.chat([{"role": "user", "content": "q"}]) == "hi"
    assert client.chat.completions.create.call_args.kwargs["model"] == "meta/llama"


def test_nvidia_chat_sends_thinking_switch(monkeypatch):
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content="hi"), finish_reason="stop")]
    )
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    nvidia.chat([{"role": "user", "content": "q"}], thinking=False)

    extra = client.chat.completions.create.call_args.kwargs["extra_body"]
    assert extra == {"chat_template_kwargs": {"enable_thinking": False}}


def test_nvidia_chat_retries_without_thinking_switch_if_model_rejects_it(monkeypatch):
    import httpx
    import openai

    rejected = openai.BadRequestError(
        "unexpected chat_template_kwargs",
        response=httpx.Response(400, request=httpx.Request("POST", "http://x")),
        body=None,
    )
    ok = MagicMock(choices=[MagicMock(message=MagicMock(content="fine"), finish_reason="stop")])
    client = MagicMock()
    client.chat.completions.create.side_effect = [rejected, ok]
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    assert nvidia.chat([{"role": "user", "content": "q"}]) == "fine"
    assert "extra_body" not in client.chat.completions.create.call_args.kwargs


def test_nvidia_chat_json_mode_sets_response_format(monkeypatch):
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content="{}"), finish_reason="stop")]
    )
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    nvidia.chat([{"role": "user", "content": "q"}], json_mode=True)

    assert client.chat.completions.create.call_args.kwargs["response_format"] == {"type": "json_object"}


def test_nvidia_embed_passes_input_type_and_dimensions(monkeypatch):
    client = MagicMock()
    client.embeddings.create.return_value = MagicMock(
        data=[MagicMock(index=1, embedding=[1.0] * 768), MagicMock(index=0, embedding=[0.0] * 768)]
    )
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    vectors = nvidia.embed(["a", ""], input_type="passage")

    kwargs = client.embeddings.create.call_args.kwargs
    assert kwargs["input"] == ["a", " "]
    assert kwargs["dimensions"] == 768
    assert kwargs["extra_body"]["input_type"] == "passage"
    assert vectors[0][0] == 0.0 and vectors[1][0] == 1.0  # re-ordered by index


def test_nvidia_embed_rejects_wrong_dimension(monkeypatch):
    client = MagicMock()
    client.embeddings.create.return_value = MagicMock(data=[MagicMock(index=0, embedding=[0.0] * 1024)])
    monkeypatch.setattr(nvidia, "get_client", lambda: client)

    with pytest.raises(nvidia.NvidiaConfigError):
        nvidia.embed(["a"], input_type="query")


def test_get_client_requires_api_key(monkeypatch):
    monkeypatch.setattr(nvidia, "_client", None)
    monkeypatch.setattr(nvidia.settings, "nvidia_api_key", "")

    with pytest.raises(nvidia.NvidiaConfigError):
        nvidia.get_client()
