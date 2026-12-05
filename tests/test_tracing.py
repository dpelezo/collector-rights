"""Tracing (#102): the app sets it up at startup and flushes at shutdown."""

from collections.abc import Iterator

import httpx
import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import main, tracing
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

BEN = "ben.okafor@example.com"
KEY = "test-not-a-real-openrouter-key"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def spans(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemorySpanExporter]:
    """The app's real setup() path, with an in-memory exporter in place of Langfuse's."""
    exporter = InMemorySpanExporter()
    monkeypatch.setattr(tracing, "langfuse_exporter", lambda: exporter)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    main.RUNTIME.agents.clear()
    yield exporter
    main.RUNTIME.agents.clear()


def script(monkeypatch: pytest.MonkeyPatch, reply_text: str) -> None:
    respond = {"route": "order_status", "reply": reply_text, "order_id": "BP-1002",
               "citations": ["BP-1002"]}  # fmt: skip
    model = ScriptedModel(
        calls(tool_call("lookup_order", {"order_id": "BP-1002"})),
        calls(tool_call("respond", respond, "r1")),
    )
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: model)


async def chat(message: str) -> httpx.Response:
    async with (
        main.lifespan(main.app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as http,
    ):
        return await http.post("/chat", json={"message": message, "email": BEN})


async def test_the_app_traces_each_chat_and_flushes_at_shutdown(
    monkeypatch: pytest.MonkeyPatch, spans: InMemorySpanExporter
) -> None:
    script(monkeypatch, "It shipped with FedEx.")
    response = await chat("Where is BP-1002?")
    assert response.status_code == 200

    # Exported by the time the lifespan ended: setup() at startup, flush at shutdown.
    finished = {span.name: span for span in spans.get_finished_spans()}
    assert {"chat", "model.complete", "tool.lookup_order"} <= set(finished)
    root = finished["chat"]
    assert root.attributes is not None
    assert root.attributes["route"] == "order_status"
    assert root.attributes["order_id"] == "BP-1002"
    assert root.attributes["signed_in"] is True
    lookup = finished["tool.lookup_order"]
    assert lookup.attributes is not None
    assert lookup.attributes["found"] is True
    assert lookup.parent is not None
    assert root.context is not None
    assert lookup.parent.trace_id == root.context.trace_id  # one trace per chat


async def test_no_email_and_no_content_by_default(
    monkeypatch: pytest.MonkeyPatch, spans: InMemorySpanExporter
) -> None:
    monkeypatch.delenv("TRACE_CONTENT", raising=False)
    script(monkeypatch, "It shipped with FedEx.")
    await chat("Where is BP-1002?")

    everything = str([dict(span.attributes or {}) for span in spans.get_finished_spans()])
    assert BEN not in everything
    assert "Where is BP-1002?" not in everything
    assert "It shipped with FedEx." not in everything


async def test_content_only_when_asked_and_secrets_never(
    monkeypatch: pytest.MonkeyPatch, spans: InMemorySpanExporter
) -> None:
    monkeypatch.setenv("TRACE_CONTENT", "1")
    script(monkeypatch, f"Your key is {KEY}.")  # a reply that leaks a configured secret
    await chat("Where is BP-1002?")

    chat_span = next(s for s in spans.get_finished_spans() if s.name == "chat")
    assert chat_span.attributes is not None
    assert chat_span.attributes["message"] == "Where is BP-1002?"
    assert chat_span.attributes["reply"] == "Your key is [redacted]."


def test_tracing_is_off_without_langfuse_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    assert tracing.langfuse_exporter() is None
    assert tracing.setup() is False


def test_the_langfuse_exporter_points_at_its_otlp_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test-not-real")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test-not-real")
    monkeypatch.setenv("LANGFUSE_HOST", "https://us.cloud.langfuse.com/")
    exporter = tracing.langfuse_exporter()
    assert exporter is not None
    endpoint: object = getattr(exporter, "_endpoint", None)
    assert endpoint == "https://us.cloud.langfuse.com/api/public/otel/v1/traces"


def test_secrets_are_found_by_name_and_length() -> None:
    env = {"APPROVAL_TOKEN": "abcdefgh12", "SHORT_KEY": "abc", "LLM_MODEL": "z-ai/glm-5.2"}
    assert tracing.secrets(env) == ["abcdefgh12"]
    assert tracing.redact(["x abcdefgh12 y"], ["abcdefgh12"]) == ["x [redacted] y"]


async def test_a_second_startup_doesnt_export_spans_twice(
    monkeypatch: pytest.MonkeyPatch, spans: InMemorySpanExporter
) -> None:
    script(monkeypatch, "It shipped with FedEx.")
    await chat("Where is BP-1002?")
    main.RUNTIME.agents.clear()
    script(monkeypatch, "It shipped with FedEx.")
    await chat("Where is BP-1002?")  # a second lifespan calls setup() again

    names = [span.name for span in spans.get_finished_spans()]
    assert names.count("chat") == 2
