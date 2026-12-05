import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import llm
from app.llm import (
    BudgetExceededError,
    ChatClient,
    LLMError,
    NotRecordedError,
    Recording,
    Reply,
    request_key,
    safe,
)

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

FAKE_KEY = "test-key-not-real-0000"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_: float) -> None:
        return None

    monkeypatch.setattr(llm.asyncio, "sleep", instant)


def ok_body(content: str = "hello", prompt: int = 10, completion: int = 5) -> dict[str, Any]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
    }


class Server:
    """A fake provider: answers from a script and remembers what it was sent."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    def client(self, **kwargs: Any) -> ChatClient:
        return ChatClient(
            model="test-model", api_key=FAKE_KEY, transport=httpx.MockTransport(self), **kwargs
        )


MESSAGES = [{"role": "user", "content": "hi"}]


async def test_complete_returns_the_reply_and_counts_tokens() -> None:
    server = Server(httpx.Response(200, json=ok_body("hello", 10, 5)))
    client = server.client()

    reply = await client.complete(MESSAGES)

    assert reply.content == "hello"
    assert not reply.truncated
    assert client.usage_report() == {
        "calls": 1,
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "budget": None,
        "cost_usd": 0.0,
        "providers": {},
    }


async def test_request_carries_the_key_only_in_the_header() -> None:
    server = Server(httpx.Response(200, json=ok_body()))
    tools = [{"type": "function", "function": {"name": "f"}}]
    await server.client(extra_body={"reasoning": False}).complete(MESSAGES, tools)

    request = server.requests[0]
    body = json.loads(request.content)
    assert request.headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in request.content.decode()
    assert body["reasoning"] is False
    assert body["tools"] == tools
    assert body["tool_choice"] == "auto"
    assert str(request.url).endswith("/chat/completions")


async def test_retries_rate_limits_then_succeeds() -> None:
    server = Server(httpx.Response(429), httpx.Response(503), httpx.Response(200, json=ok_body()))
    reply = await server.client().complete(MESSAGES)
    assert reply.content == "hello"
    assert len(server.requests) == 3


async def test_http_errors_never_include_the_key() -> None:
    server = Server(httpx.Response(401, text=f"bad key {FAKE_KEY}"))
    with pytest.raises(LLMError) as raised:
        await server.client().complete(MESSAGES)
    assert FAKE_KEY not in str(raised.value)
    assert "[redacted]" in str(raised.value)


async def test_network_errors_give_up_after_the_retries() -> None:
    errors = [httpx.ConnectError("down") for _ in range(4)]
    server = Server(*errors)
    with pytest.raises(LLMError, match="request failed"):
        await server.client().complete(MESSAGES)
    assert len(server.requests) == 4


async def test_a_response_without_a_message_is_an_error() -> None:
    server = Server(httpx.Response(200, json={"choices": []}))
    with pytest.raises(LLMError, match="no message"):
        await server.client().complete(MESSAGES)


async def test_budget_stops_calls_once_spent() -> None:
    server = Server(httpx.Response(200, json=ok_body(prompt=80, completion=30)))
    client = server.client(budget=100)
    await client.complete(MESSAGES)
    assert client.exhausted
    with pytest.raises(BudgetExceededError):
        await client.complete(MESSAGES)
    assert len(server.requests) == 1


async def test_record_then_replay_without_the_network(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    server = Server(httpx.Response(200, json=ok_body("recorded answer")))
    await server.client(recording=Recording.RECORD, recording_path=path).complete(MESSAGES)

    replay = ChatClient(
        model="test-model", api_key="", recording=Recording.REPLAY, recording_path=path
    )
    reply = await replay.complete(MESSAGES)

    assert reply.content == "recorded answer"
    assert replay.prompt_tokens == 10
    with pytest.raises(NotRecordedError):
        await replay.complete([{"role": "user", "content": "never asked"}])


def test_recording_needs_a_path() -> None:
    with pytest.raises(LLMError, match="LLM_RECORDING_PATH"):
        ChatClient(model="m", api_key=FAKE_KEY, recording=Recording.RECORD)


def test_replay_needs_an_existing_file(tmp_path: Path) -> None:
    with pytest.raises(LLMError, match="no recordings"):
        ChatClient(
            model="m", api_key="", recording=Recording.REPLAY, recording_path=tmp_path / "x.jsonl"
        )


def test_request_key_ignores_key_order() -> None:
    assert request_key({"a": 1, "b": [1, 2]}) == request_key({"b": [1, 2], "a": 1})
    assert request_key({"a": 1}) != request_key({"a": 2})


def test_reply_properties() -> None:
    reply = Reply(message={"content": None, "tool_calls": [{"id": "1"}]}, finish_reason="length")
    assert reply.content == ""
    assert reply.truncated
    assert reply.tool_calls == [{"id": "1"}]


def test_safe_shortens_and_redacts() -> None:
    assert safe(f"x  {FAKE_KEY}\n y", FAKE_KEY) == "x [redacted] y"
    assert len(safe("a" * 1000)) == 300


class TestFromEnv:
    @pytest.fixture(autouse=True)
    def clean_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        for name in (
            "LLM_API_KEY",
            "OPENROUTER_API_KEY",
            "LLM_MODEL",
            "LLM_BASE_URL",
            "LLM_EXTRA_BODY",
            "LLM_TOKEN_BUDGET",
            "LLM_RECORDING",
            "LLM_RECORDING_PATH",
        ):
            monkeypatch.delenv(name, raising=False)

    def test_reads_every_setting(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
        monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
        monkeypatch.setenv("LLM_EXTRA_BODY", '{"reasoning": false}')
        monkeypatch.setenv("LLM_TOKEN_BUDGET", "5000")
        client = ChatClient.from_env()
        assert client.model == "z-ai/glm-5.2"
        assert client.base_url == "https://openrouter.ai/api/v1"
        assert client.budget == 5000
        assert client.extra_body == {"reasoning": False}
        assert FAKE_KEY not in repr(client)

    def test_needs_a_key_and_a_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        with pytest.raises(LLMError, match="LLM_API_KEY"):
            ChatClient.from_env()
        monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
        with pytest.raises(LLMError, match="LLM_MODEL"):
            ChatClient.from_env()

    @pytest.mark.parametrize(
        ("name", "value", "message"),
        [
            ("LLM_EXTRA_BODY", "not json", "not valid JSON"),
            ("LLM_EXTRA_BODY", "[1]", "JSON object"),
            ("LLM_TOKEN_BUDGET", "lots", "whole number"),
        ],
    )
    def test_rejects_bad_settings(
        self, monkeypatch: pytest.MonkeyPatch, name: str, value: str, message: str
    ) -> None:
        monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
        monkeypatch.setenv("LLM_MODEL", "m")
        monkeypatch.setenv(name, value)
        with pytest.raises(LLMError, match=message):
            ChatClient.from_env()

    def test_replay_needs_no_key(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        path = tmp_path / "rec.jsonl"
        path.write_text("")
        monkeypatch.setenv("LLM_MODEL", "m")
        monkeypatch.setenv("LLM_RECORDING", "replay")
        monkeypatch.setenv("LLM_RECORDING_PATH", str(path))
        assert ChatClient.from_env().recording is Recording.REPLAY


async def test_the_upstream_provider_is_counted() -> None:
    body = ok_body("hi") | {"provider": "SomeHost"}
    server = Server(httpx.Response(200, json=body), httpx.Response(200, json=body))
    client = server.client()
    await client.complete(MESSAGES)
    await client.complete(MESSAGES)
    assert client.usage_report()["providers"] == {"SomeHost": 2}


def test_llm_api_key_wins_over_openrouter_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "test-first")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-second")
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    monkeypatch.delenv("LLM_RECORDING", raising=False)
    assert ChatClient.from_env().api_key == "test-first"
