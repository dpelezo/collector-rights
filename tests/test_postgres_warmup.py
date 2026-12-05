"""The postgres recipe's warm-up, without a database (#3)."""

import httpx
import pytest

from app import db, main

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


async def test_a_failed_warm_up_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(url: str) -> object:
        raise OSError(f"connection refused for {url.rsplit('@', maxsplit=1)[-1]}")

    monkeypatch.setenv("DATABASE_URL", "postgresql://user:test-not-a-real-password@db:5432/app")
    monkeypatch.setattr(db, "make_pool", refuse)
    async with main.lifespan(main.app), client() as http:
        assert main.RUNTIME.warmup is not None
        await main.RUNTIME.warmup
        ready = (await http.get("/ready")).json()
        chat = await http.post("/chat", json={"message": "hi"})

    assert ready["ready"] is False
    assert ready["error"] == "OSError: connection refused for db:5432/app"
    assert "test-not-a-real-password" not in str(ready)
    assert chat.status_code == 503
    assert chat.json()["detail"].startswith("startup failed: OSError")
