"""Tracing (#102): one trace per `/chat` and per approval, sent to Langfuse over OpenTelemetry.

`setup()` sends spans to Langfuse's OTLP endpoint when `LANGFUSE_PUBLIC_KEY` and
`LANGFUSE_SECRET_KEY` are set (`LANGFUSE_HOST` defaults to Langfuse Cloud). Otherwise
tracing is off and costs nothing. The app calls `setup()` in its lifespan and `shutdown()`
when it stops, which flushes queued spans (docs/traps.md, trap 5: tracing that only the eval
scripts ever set up).

What a trace holds, and what it never holds:

- **Always:** span names, the thread id, the route, the order looked up, citations, each
  model call's model, token counts and finish reason, and approval decisions.
- **Only with `TRACE_CONTENT=1`:** the customer's message and the agent's reply.
- **Never:** the customer's email, or any key or secret. `RedactingExporter` replaces every
  configured secret value (each `*_KEY`, `*_SECRET`, `*_PASSWORD` and `*_TOKEN` variable, and
  `DATABASE_URL`) found in an attribute before a span leaves the process.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from collections.abc import Sequence
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)

from app.hooks import Recipe
from app.runtime import Runtime
from app.telemetry import SERVICE

DEFAULT_HOST = "https://cloud.langfuse.com"
MIN_SECRET_LENGTH = 8
_SECRET_NAME = re.compile(r"(_KEY|_SECRET|_PASSWORD|_TOKEN|DATABASE_URL)$")

logger = logging.getLogger(__name__)


def secrets(env: dict[str, str] | None = None) -> list[str]:
    """Every configured secret value, longest first, so a longer one is replaced whole."""
    source = dict(os.environ) if env is None else env
    found = {
        value
        for name, value in source.items()
        if _SECRET_NAME.search(name) and len(value) >= MIN_SECRET_LENGTH
    }
    return sorted(found, key=len, reverse=True)


def redact(value: Any, hidden: list[str]) -> Any:
    if isinstance(value, str):
        for secret in hidden:
            value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list | tuple):
        return type(value)(redact(item, hidden) for item in value)  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]
    return value


class RedactingExporter(SpanExporter):
    """Removes secret values from every attribute and event before spans are exported."""

    def __init__(self, inner: SpanExporter) -> None:
        self.inner = inner

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        hidden = secrets()
        if not hidden:
            return self.inner.export(spans)
        clean = [
            ReadableSpan(
                name=span.name,
                context=span.context,
                parent=span.parent,
                resource=span.resource,
                attributes={k: redact(v, hidden) for k, v in (span.attributes or {}).items()},
                events=[
                    type(event)(
                        event.name,
                        {k: redact(v, hidden) for k, v in (event.attributes or {}).items()},
                        event.timestamp,
                    )
                    for event in span.events
                ],
                links=span.links,
                kind=span.kind,
                status=span.status,
                start_time=span.start_time,
                end_time=span.end_time,
                instrumentation_scope=span.instrumentation_scope,
            )
            for span in spans
        ]
        return self.inner.export(clean)

    def shutdown(self) -> None:
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.inner.force_flush(timeout_millis)


class _Switch(SpanExporter):
    """The one exporter the provider holds; `setup()` points it at the current target.

    OpenTelemetry can't remove a span processor, so a second `setup()` (a restarted
    lifespan, or a test) replaces the target here instead of adding a second processor that
    would export every span twice.
    """

    def __init__(self) -> None:
        self.target: SpanExporter | None = None

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        if self.target is None:
            return SpanExportResult.SUCCESS
        return self.target.export(spans)

    def shutdown(self) -> None:
        if self.target is not None:
            self.target.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self.target.force_flush(timeout_millis) if self.target is not None else True


_provider: TracerProvider | None = None
_switch = _Switch()


def langfuse_exporter() -> SpanExporter | None:
    """An OTLP exporter for Langfuse, or None when its keys aren't set."""
    public = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (public and secret):
        return None
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # noqa: PLC0415 - only when on
        OTLPSpanExporter,
    )

    host = os.environ.get("LANGFUSE_HOST", DEFAULT_HOST).rstrip("/")
    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    return OTLPSpanExporter(
        endpoint=f"{host}/api/public/otel/v1/traces",
        headers={"Authorization": f"Basic {auth}"},
    )


def setup(exporter: SpanExporter | None = None, *, batch: bool = True) -> bool:
    """Start sending spans (to Langfuse, or to `exporter` in tests). False when tracing is off."""
    global _provider  # noqa: PLW0603 - one provider for the process, as OpenTelemetry expects
    exporter = exporter or langfuse_exporter()
    if exporter is None:
        logger.info("tracing off: set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY to turn it on")
        return False
    _switch.target = RedactingExporter(exporter)
    if _provider is None:
        _provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
        processor = BatchSpanProcessor if batch else SimpleSpanProcessor
        _provider.add_span_processor(processor(_switch))
        trace.set_tracer_provider(_provider)
    logger.info("tracing to %s", os.environ.get("LANGFUSE_HOST", DEFAULT_HOST))
    return True


def shutdown() -> None:
    """Flush queued spans, so the last requests before a restart still reach Langfuse."""
    if _provider is not None:
        _provider.force_flush()


class TracingRecipe(Recipe):
    """Exports the app's spans to Langfuse; set up at startup, flushed at shutdown (#102)."""

    name = "tracing"

    def startup(self) -> None:
        setup()

    async def shut_down(self, runtime: Runtime) -> None:
        del runtime
        shutdown()


RECIPE = TracingRecipe()
