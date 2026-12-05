import httpx
import pytest

from app.main import app


async def get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


@pytest.mark.unit
@pytest.mark.anyio
async def test_health_reports_ok() -> None:
    response = await get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.unit
@pytest.mark.anyio
async def test_unknown_route_is_not_found() -> None:
    response = await get("/nope")

    assert response.status_code == 404


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
