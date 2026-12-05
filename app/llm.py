"""The one model client: OpenAI-compatible chat completions over httpx.

Provider, model and key come from the environment, so switching provider is a
configuration change. The key is sent only in the Authorization header and is never
logged, printed or included in an error message.

    LLM_BASE_URL      default https://openrouter.ai/api/v1 (any OpenAI-compatible endpoint)
    LLM_MODEL         required, e.g. z-ai/glm-5.2
    LLM_API_KEY       or OPENROUTER_API_KEY; LLM_API_KEY wins when both are set
    LLM_EXTRA_BODY    optional JSON merged into each request, e.g. to pin one OpenRouter
                      provider for eval runs: {"provider": {"order": ["<name>"],
                      "allow_fallbacks": false}}
    LLM_TOKEN_BUDGET  optional hard limit on prompt + completion tokens for this client
    LLM_RECORDING     off (default), record or replay
    LLM_RECORDING_PATH where recordings are read and written, one JSON object per line

Every client counts the tokens it uses. With a budget, a call is refused once the
budget is spent (the call in flight can overshoot by at most its own size), so a run
stops paying instead of running up a bill.

Recording makes paid runs repeatable for free: `record` saves each reply under a hash
of its request, and `replay` answers from those saved replies without any network
call, failing loudly if a request was never recorded.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
HTTP_OK = 200
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class LLMError(Exception):
    """A model call failed. The message never contains the API key."""


class BudgetExceededError(LLMError):
    """The client's token budget is spent; no further calls are made."""


class NotRecordedError(LLMError):
    """Replay mode met a request that was never recorded."""


class Recording(StrEnum):
    OFF = "off"
    RECORD = "record"
    REPLAY = "replay"


@dataclass(frozen=True)
class Reply:
    message: dict[str, Any]
    usage: dict[str, Any] = field(default_factory=dict[str, Any])
    seconds: float = 0.0
    finish_reason: str | None = None

    @property
    def content(self) -> str:
        return str(self.message.get("content") or "")

    @property
    def truncated(self) -> bool:
        """True when the reply stopped at the token limit, so its answer may be missing."""
        return self.finish_reason == "length"

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = self.message.get("tool_calls") or []
        return calls


def request_key(body: dict[str, Any]) -> str:
    """A stable hash of a request, used to find its recorded reply."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass
class ChatClient:
    model: str
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    timeout: float = 60.0
    retries: int = 3
    transport: httpx.AsyncBaseTransport | None = field(default=None, repr=False)
    # Provider-specific fields merged into every request, such as a switch that turns
    # reasoning off. Set with LLM_EXTRA_BODY (JSON). Never holds secrets.
    extra_body: dict[str, Any] = field(default_factory=dict[str, Any])
    budget: int | None = None
    recording: Recording = Recording.OFF
    recording_path: Path | None = None
    prompt_tokens: int = field(default=0, init=False)
    completion_tokens: int = field(default=0, init=False)
    calls: int = field(default=0, init=False)
    # Dollars, when the endpoint reports them in usage.cost (OpenRouter does).
    cost: float = field(default=0.0, init=False)
    # Which upstream host answered, when the endpoint says (OpenRouter does). A change of
    # host can change results, so eval reports print it.
    providers: dict[str, int] = field(default_factory=dict[str, int], init=False)
    _replies: Recordings = field(default_factory=lambda: Recordings({}), init=False, repr=False)

    def __post_init__(self) -> None:
        if self.recording is not Recording.OFF and self.recording_path is None:
            raise LLMError("set LLM_RECORDING_PATH to record or replay")
        if self.recording is Recording.REPLAY:
            self._replies = _read_recordings(self.recording_path)

    @property
    def used(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def exhausted(self) -> bool:
        return self.budget is not None and self.used >= self.budget

    def usage_report(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "budget": self.budget,
            "cost_usd": round(self.cost, 6),
            "providers": dict(self.providers),
        }

    @classmethod
    def from_env(cls, model: str | None = None) -> ChatClient:
        recording = Recording(os.environ.get("LLM_RECORDING") or "off")
        raw_path = os.environ.get("LLM_RECORDING_PATH") or ""
        key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or ""
        chosen = model or os.environ.get("LLM_MODEL")
        if not key and recording is not Recording.REPLAY:
            raise LLMError("set LLM_API_KEY or OPENROUTER_API_KEY")
        if not chosen:
            raise LLMError("set LLM_MODEL")
        return cls(
            model=chosen,
            api_key=key,
            base_url=os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL,
            extra_body=_extra_body(os.environ.get("LLM_EXTRA_BODY") or "{}"),
            budget=_budget(os.environ.get("LLM_TOKEN_BUDGET") or ""),
            recording=recording,
            recording_path=Path(raw_path) if raw_path else None,
        )

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply:
        body: dict[str, Any] = {
            **self.extra_body,
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        key = request_key(body)

        if self.recording is Recording.REPLAY:
            data = self._replies.take(key)
            if data is None:
                raise NotRecordedError(f"{self.model}: no recorded reply for request {key[:12]}")
            return self._reply(data, 0.0)

        if self.exhausted:
            raise BudgetExceededError(
                f"{self.model}: token budget of {self.budget:,} spent ({self.used:,} used)"
            )
        data, seconds = await self._post("chat/completions", body)
        reply = self._reply(data, seconds)
        if self.recording is Recording.RECORD and self.recording_path is not None:
            _append_recording(self.recording_path, key, data)
        return reply

    def _reply(self, data: dict[str, Any], seconds: float) -> Reply:
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except KeyError, IndexError, TypeError:
            raise LLMError(f"{self.model}: no message in the response") from None
        usage: dict[str, Any] = data.get("usage") or {}
        self.calls += 1
        self.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        self.completion_tokens += int(usage.get("completion_tokens") or 0)
        self.cost += float(usage.get("cost") or 0.0)
        provider = data.get("provider")
        if isinstance(provider, str) and provider:
            self.providers[provider] = self.providers.get(provider, 0) + 1
        return Reply(
            message=message, usage=usage, seconds=seconds, finish_reason=choice.get("finish_reason")
        )

    async def _post(self, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], float]:
        """POST with retries on rate limits and server errors. Errors never include the key."""
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        url = f"{self.base_url.rstrip('/')}/{path}"
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as http:
            for attempt in range(self.retries + 1):
                started = time.perf_counter()
                try:
                    response = await http.post(url, json=body, headers=headers)
                except httpx.HTTPError as error:
                    if attempt == self.retries:
                        name = type(error).__name__
                        raise LLMError(f"{self.model}: request failed ({name})") from None
                    await asyncio.sleep(2**attempt)
                    continue
                seconds = time.perf_counter() - started
                if response.status_code in RETRY_STATUS and attempt < self.retries:
                    await asyncio.sleep(2**attempt)
                    continue
                if response.status_code != HTTP_OK:
                    detail = safe(response.text, self.api_key)
                    raise LLMError(f"{self.model}: HTTP {response.status_code}: {detail}")
                data: dict[str, Any] = response.json()
                return data, seconds
        raise LLMError(f"{self.model}: no response")  # pragma: no cover


def safe(text: str, secret: str = "", limit: int = 300) -> str:
    """An error body, shortened, with the key removed in case a provider echoes it back."""
    if secret:
        text = text.replace(secret, "[redacted]")
    return " ".join(text.split())[:limit]


def _extra_body(raw: str) -> dict[str, Any]:
    try:
        extra: object = json.loads(raw)
    except ValueError:
        raise LLMError("LLM_EXTRA_BODY is not valid JSON") from None
    if not isinstance(extra, dict):
        raise LLMError("LLM_EXTRA_BODY must be a JSON object")
    return dict(extra)  # pyright: ignore[reportUnknownArgumentType]


def _budget(raw: str) -> int | None:
    if raw and not raw.isdigit():
        raise LLMError("LLM_TOKEN_BUDGET must be a whole number of tokens")
    return int(raw) if raw else None


class Recordings:
    """Recorded replies, handed back in the order they were recorded.

    A run with `runs` > 1 sends the same request several times, and the recorder appends
    every reply under the same key. Replay returns them in order, so each run gets back
    its own reply and a recorded multi-run eval can be scored again exactly. When a key's
    replies run out, the last one repeats: a request recorded once replays any number
    of times.
    """

    def __init__(self, replies: dict[str, list[dict[str, Any]]]) -> None:
        self._queues = {key: deque(items) for key, items in replies.items()}

    def take(self, key: str) -> dict[str, Any] | None:
        queue = self._queues.get(key)
        if not queue:
            return None
        return queue.popleft() if len(queue) > 1 else queue[0]


def _read_recordings(path: Path | None) -> Recordings:
    if path is None or not path.exists():
        raise LLMError(f"no recordings at {path}")
    replies: dict[str, list[dict[str, Any]]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            replies.setdefault(row["key"], []).append(row["response"])
    return Recordings(replies)


def _append_recording(path: Path, key: str, response: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"key": key, "response": response}, ensure_ascii=False) + "\n")
