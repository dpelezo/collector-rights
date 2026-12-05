"""The app's startup and shutdown, without a database (#3)."""

import asyncio
from collections.abc import Iterator

import httpx
import pytest

from app import main, runtime
from app.store import load_store
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    yield
    main.RUNTIME.agents.clear()


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


def script_model(monkeypatch: pytest.MonkeyPatch) -> None:
    respond = {
        "route": "policy",
        "reply": "Refunds take 5 to 7 business days.",
        "order_id": None,
        "citations": ["P-REFUND-TIMING"],
    }
    model = ScriptedModel(calls(tool_call("respond", respond)))
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: model)


async def test_health_answers_while_warm_up_is_still_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = asyncio.Event()

    async def slow_warm_up(runtime: main.Runtime) -> None:
        await release.wait()
        runtime.store = load_store()

    monkeypatch.setattr(main, "warm_up", slow_warm_up)
    async with main.lifespan(main.app), client() as http:
        assert (await http.get("/health")).json() == {"status": "ok"}
        assert (await http.get("/ready")).json()["ready"] is False

        release.set()
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup
        assert (await http.get("/ready")).json() == {
            "ready": True,
            "checkpointer": "none",
            "error": None,
        }
    assert main.RUNTIME.warmup is None  # shutdown cleared what startup opened


async def test_without_a_database_chat_works_and_saves_no_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script_model(monkeypatch)
    async with main.lifespan(main.app), client() as http:
        response = await http.post("/chat", json={"message": "How long do refunds take?"})

    assert response.status_code == 200
    assert response.json()["citations"] == ["P-REFUND-TIMING"]
    assert response.json()["thread_id"] is None


async def test_chat_waits_for_warm_up_then_gives_up(monkeypatch: pytest.MonkeyPatch) -> None:
    async def never(runtime: main.Runtime) -> None:
        del runtime
        await asyncio.Event().wait()

    monkeypatch.setattr(main, "warm_up", never)
    monkeypatch.setattr(runtime, "WARMUP_WAIT_SECONDS", 0.01)
    async with main.lifespan(main.app), client() as http:
        response = await http.post("/chat", json={"message": "hi"})

    assert response.status_code == 503
    assert response.json()["detail"] == "still starting up"
