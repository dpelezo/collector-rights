"""The demo recipe: the page and its sample customers."""

from datetime import date

import httpx
import pytest

from app import main
from app.store import load_store

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


async def test_the_demo_page_and_its_sample_customers() -> None:
    async with client() as http:
        page = await http.get("/")
        samples = (await http.get("/demo/customers")).json()

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert 'fetch("/chat"' in page.text
    store = load_store()
    for sample in samples:  # every sample is a real customer of a real order in the store
        assert store.lookup_order(sample["order_id"], sample["email"], date(2026, 12, 1))
