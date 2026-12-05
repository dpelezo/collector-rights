"""The agent end to end against a real Postgres (#3). Skipped unless DATABASE_URL is set.

Locally: `docker compose up postgres`, set DATABASE_URL (for example
postgresql://launchpad:<password>@localhost:5432/launchpad), then `uv run pytest -m integration`.
"""

import os
from typing import Any, cast

import httpx
import pytest
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from app import main
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs DATABASE_URL"),
]

BEN = "ben.okafor@example.com"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def fresh_agents() -> Any:
    main.RUNTIME.agents.clear()
    yield
    main.RUNTIME.agents.clear()


def script(monkeypatch: pytest.MonkeyPatch, replies: int = 1) -> None:
    lookup = calls(tool_call("lookup_order", {"order_id": "BP-1002"}))
    respond = calls(
        tool_call(
            "respond",
            {
                "route": "order_status",
                "reply": "It shipped with FedEx, tracking TRK-7C3D10.",
                "order_id": "BP-1002",
                "citations": ["BP-1002"],
            },
            "r1",
        )
    )
    model = ScriptedModel(*[lookup, respond] * replies)
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: model)


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


async def test_a_question_runs_end_to_end_and_its_steps_are_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script(monkeypatch)
    async with main.lifespan(main.app), client() as http:
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup
        # The regression test for the closed checkpointer: startup has returned, and the
        # pool and checkpointer it opened are still open.
        pool = main.RUNTIME.pool
        assert isinstance(pool, AsyncConnectionPool)
        assert not cast("AsyncConnectionPool[Any]", pool).closed
        assert (await http.get("/ready")).json()["checkpointer"] == "postgres"

        response = await http.post("/chat", json={"message": "Where is BP-1002?", "email": BEN})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["order_id"] == "BP-1002"
        assert body["thread_id"]

        assert main.RUNTIME.checkpointer is not None
        saved = await main.RUNTIME.checkpointer.aget_tuple(
            {"configurable": {"thread_id": body["thread_id"]}}
        )
        assert saved is not None
        assert saved.checkpoint["channel_values"]["result"].order_id == "BP-1002"

    assert main.RUNTIME.pool is None  # shutdown closed it


async def test_a_connection_the_server_dropped_is_replaced_before_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script(monkeypatch, replies=2)
    url = os.environ["DATABASE_URL"]
    async with main.lifespan(main.app), client() as http:
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup
        first = await http.post("/chat", json={"message": "Where is BP-1002?", "email": BEN})
        assert first.status_code == 200, first.text

        # What a host does to an idle connection: the server ends it.
        async with await AsyncConnection.connect(url, autocommit=True) as admin:
            await admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )

        second = await http.post("/chat", json={"message": "Where is BP-1002?", "email": BEN})
        assert second.status_code == 200, second.text
