"""Spans, through the OpenTelemetry API only (core).

Core code and recipes create spans here. Without an exporter (the tracing recipe, or a test)
the API's spans are no-ops that cost almost nothing, so instrumentation never depends on
whether tracing is on.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from opentelemetry import trace

from app.llm import Reply

if TYPE_CHECKING:
    from app.agent import ChatModel

SERVICE = "collector-rights"

tracer = trace.get_tracer(SERVICE)


def content_enabled() -> bool:
    """Whether messages and replies may go into spans (off by default)."""
    return os.environ.get("TRACE_CONTENT") == "1"


class TracedModel:
    """A chat model whose every call is a `model.complete` span."""

    def __init__(self, inner: ChatModel) -> None:
        self._inner = inner

    @property
    def used(self) -> int:
        return self._inner.used

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply:
        with tracer.start_as_current_span("model.complete") as span:
            span.set_attribute("model", str(getattr(self._inner, "model", "unknown")))
            reply = await self._inner.complete(
                messages, tools, temperature=temperature, max_tokens=max_tokens
            )
            span.set_attribute("input_tokens", int(reply.usage.get("prompt_tokens") or 0))
            span.set_attribute("output_tokens", int(reply.usage.get("completion_tokens") or 0))
            span.set_attribute("finish_reason", reply.finish_reason or "")
            return reply
