"""A client for System One decision models: Jev, Clef, Kev and the like.

A decision model reads some state, answers typed questions with probabilities in one
forward pass, and writes no text. TypeSafe's API (`POST /v1/systemone`) and
OpenRouter's Decisions API (`POST /api/alpha/decisions`) share the request shape, so one
client covers both. The model id picks the provider:

    typesafe:jev-latest       TypeSafe directly, with TYPESAFE_API_KEY
    typesafe/jev-1.14         OpenRouter, with OPENROUTER_API_KEY
    cloudflare/clef-flash     OpenRouter

Like the chat client, it counts tokens against an optional budget, never logs or
prints the key, and can record and replay replies (LLM_RECORDING, LLM_RECORDING_PATH).
It counts which host answered, and DECISIONS_EXTRA_BODY (JSON, merged into every
request) can pin one, e.g. {"provider": {"order": ["<slug>"], "allow_fallbacks": false}}.

    uv run python -m app.decisions --list    # decision models on OpenRouter (free)
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.llm import (
    HTTP_OK,
    RETRY_STATUS,
    BudgetExceededError,
    LLMError,
    NotRecordedError,
    Recording,
    Recordings,
    _append_recording,  # pyright: ignore[reportPrivateUsage]
    _budget,  # pyright: ignore[reportPrivateUsage]
    _extra_body,  # pyright: ignore[reportPrivateUsage]
    _read_recordings,  # pyright: ignore[reportPrivateUsage]
    request_key,
    safe,
)

OPENROUTER_URL = "https://openrouter.ai/api/alpha/decisions"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models?output_modalities=decisions"
TYPESAFE_URL = "https://api.typesafe.ai/v1/systemone"
TYPESAFE_PREFIX = "typesafe:"


@dataclass(frozen=True)
class Decision:
    """The probability that the answer is yes, or None if the model gave no usable answer."""

    yes: float | None
    seconds: float = 0.0
    cost: float = 0.0


@dataclass
class DecisionClient:
    model: str
    api_key: str = field(repr=False)
    url: str = OPENROUTER_URL
    timeout: float = 30.0
    retries: int = 3
    budget: int | None = None
    recording: Recording = Recording.OFF
    recording_path: Path | None = None
    transport: httpx.AsyncBaseTransport | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost: float = 0.0
    calls: int = 0
    # Merged into every request, e.g. to pin one OpenRouter host. Never holds secrets.
    extra_body: dict[str, Any] = field(default_factory=dict[str, Any])
    providers: dict[str, int] = field(default_factory=dict[str, int])
    _replies: Recordings = field(default_factory=lambda: Recordings({}))

    def __post_init__(self) -> None:
        if self.recording is not Recording.OFF and self.recording_path is None:
            raise LLMError("set LLM_RECORDING_PATH to record or replay")
        if self.recording is Recording.REPLAY:
            self._replies = _read_recordings(self.recording_path)

    @classmethod
    def from_env(cls, model: str) -> DecisionClient:
        direct = model.startswith(TYPESAFE_PREFIX)
        name = model.removeprefix(TYPESAFE_PREFIX)
        key_name = "TYPESAFE_API_KEY" if direct else "OPENROUTER_API_KEY"
        recording = Recording(os.environ.get("LLM_RECORDING") or "off")
        key = os.environ.get(key_name) or ""
        if not key and recording is not Recording.REPLAY:
            raise LLMError(f"set {key_name} to use {model}")
        raw_path = os.environ.get("LLM_RECORDING_PATH") or ""
        return cls(
            model=name,
            api_key=key,
            url=TYPESAFE_URL if direct else OPENROUTER_URL,
            budget=_budget(os.environ.get("LLM_TOKEN_BUDGET") or ""),
            recording=recording,
            recording_path=Path(raw_path) if raw_path else None,
            extra_body=_extra_body(os.environ.get("DECISIONS_EXTRA_BODY") or "{}"),
        )

    @property
    def used(self) -> int:
        return self.input_tokens + self.output_tokens

    def usage_report(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost, 6),
            "budget": self.budget,
            "providers": dict(self.providers),
        }

    async def yes_no(
        self, state: str, instructions: str, yes_means: str, no_means: str
    ) -> Decision:
        """Ask one yes/no question about `state`."""
        body: dict[str, Any] = {
            **self.extra_body,
            "model": self.model,
            "state": state,
            "questions": {
                "answer": {
                    "type": "noul",
                    "instructions": instructions,
                    "criteria": {"true": yes_means, "false": no_means},
                }
            },
        }
        key = request_key(body)
        if self.recording is Recording.REPLAY:
            recorded = self._replies.take(key)
            if recorded is None:
                raise NotRecordedError(f"{self.model}: request {key[:12]} was never recorded")
            data, seconds = recorded, 0.0
        else:
            if self.budget is not None and self.used >= self.budget:
                raise BudgetExceededError(
                    f"{self.model}: token budget of {self.budget:,} spent ({self.used:,} used)"
                )
            data, seconds = await self._post(body)
            if self.recording is Recording.RECORD and self.recording_path is not None:
                _append_recording(self.recording_path, key, data)
        return self._decision(data, seconds)

    def _decision(self, data: dict[str, Any], seconds: float) -> Decision:
        self.calls += 1
        usage: dict[str, Any] = data.get("usage") or {}
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)
        cost = float(usage.get("cost") or 0.0)
        self.cost += cost
        provider = data.get("provider")
        if isinstance(provider, str) and provider:
            self.providers[provider] = self.providers.get(provider, 0) + 1
        answers: dict[str, Any] = data.get("answers") or {}
        answer: dict[str, Any] = answers.get("answer") or {}
        # A refusal, a missing answer or an unexpected type is "no answer", never a NO.
        value = answer.get("noul")
        if answer.get("type") != "noul" or not isinstance(value, int | float):
            return Decision(None, seconds, cost)
        return Decision(float(value), seconds, cost)

    async def _post(self, body: dict[str, Any]) -> tuple[dict[str, Any], float]:
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as http:
            for attempt in range(self.retries + 1):
                started = time.perf_counter()
                try:
                    response = await http.post(self.url, json=body, headers=headers)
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


async def list_models(transport: httpx.AsyncBaseTransport | None = None) -> list[str]:
    """The decision models OpenRouter lists right now, with their input price per
    million tokens when it is listed. Needs no key and costs nothing."""
    async with httpx.AsyncClient(timeout=30.0, transport=transport) as http:
        response = await http.get(OPENROUTER_MODELS_URL)
    if response.status_code != HTTP_OK:
        raise LLMError(f"listing decision models: HTTP {response.status_code}")
    rows: list[dict[str, Any]] = response.json().get("data") or []
    lines: list[str] = []
    for row in sorted((r for r in rows if "id" in r), key=lambda r: str(r["id"])):
        pricing: dict[str, Any] = row.get("pricing") or {}
        try:
            price = f"${float(pricing['prompt']) * 1_000_000:.3f}/M input"
        except KeyError, TypeError, ValueError:
            price = "price not listed"
        lines.append(f"{row['id']}  {price}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list OpenRouter decision models")
    args = parser.parse_args(argv)
    if not args.list:
        parser.print_help()
        return 2
    for model in asyncio.run(list_models()):
        print(model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
