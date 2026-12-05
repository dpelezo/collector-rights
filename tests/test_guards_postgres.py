"""The guards recipe with Postgres: the daily cap survives a restart (#4).

Skipped unless DATABASE_URL is set; see tests/test_postgres.py.
"""

import os
from datetime import date
from typing import Any

import httpx
import pytest
from psycopg import AsyncConnection

from app import guards, main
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


async def test_the_daily_cap_survives_a_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    test_day = date(2099, 1, 1)  # a day no real run uses, so the test owns its row
    monkeypatch.setattr(guards, "utc_today", lambda: test_day)
    script(monkeypatch)

    async with main.lifespan(main.app):
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup  # creates daily_spend on a fresh database
        url = os.environ["DATABASE_URL"]
        async with await AsyncConnection.connect(url, autocommit=True) as conn:
            await conn.execute("DELETE FROM daily_spend WHERE day = %s", (test_day,))
        await guards.RECIPE.ledger.add(test_day, 1.00)  # today's cap, spent

    main.RUNTIME.agents.clear()
    async with main.lifespan(main.app), client() as http:
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup
        response = await http.post("/chat", json={"message": "Where is BP-1002?", "email": BEN})

    assert response.status_code == 503
    assert response.json()["detail"] == guards.CAP_REACHED_MESSAGE
