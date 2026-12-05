from collections.abc import Callable, Iterator
from datetime import date

import httpx
import pytest

from app import main
from app.agent import AgentReply, Route
from app.llm import LLMError
from app.mcp_server import list_policies, lookup_order, server

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeAgent:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def answer(
        self, message: str, email: str | None, today: date, thread_id: str | None = None
    ) -> AgentReply:
        del today, thread_id
        if self.fail:
            raise LLMError("m: HTTP 500: upstream")
        return AgentReply(route=Route.POLICY, reply=f"echo {message} for {email}")


async def post(payload: dict[str, object]) -> httpx.Response:
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/chat", json=payload)


Override = Callable[["FakeAgent"], None]


@pytest.fixture
def override() -> Iterator[Override]:
    def use(agent: FakeAgent) -> None:
        main.app.dependency_overrides[main.agent_dependency] = lambda: agent

    yield use
    main.app.dependency_overrides.clear()


async def test_chat_returns_the_agent_reply(override: Override) -> None:
    override(FakeAgent())
    response = await post({"message": "hi", "email": "a@example.com"})
    assert response.status_code == 200
    assert response.json()["reply"] == "echo hi for a@example.com"


async def test_chat_reports_a_failed_model_call(override: Override) -> None:
    override(FakeAgent(fail=True))
    response = await post({"message": "hi"})
    assert response.status_code == 502
    assert "model call failed" in response.json()["detail"]


async def test_chat_without_a_model_configured_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_API_KEY", "OPENROUTER_API_KEY", "LLM_MODEL", "LLM_RECORDING"):
        monkeypatch.delenv(name, raising=False)
    main.RUNTIME.agents.clear()
    response = await post({"message": "hi"})
    assert response.status_code == 503
    assert "model not configured" in response.json()["detail"]


async def test_chat_rejects_an_empty_message(override: Override) -> None:
    override(FakeAgent())
    assert (await post({"message": ""})).status_code == 422


async def test_mcp_tools_are_read_only() -> None:
    tools = {tool.name: tool for tool in await server.list_tools()}
    assert set(tools) == {"lookup_order", "list_policies"}
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False


def test_mcp_lookup_checks_ownership() -> None:
    assert lookup_order("BP-1002", "someone@example.com") == {
        "found": False,
        "order_id": "BP-1002",
    }
    assert lookup_order("BP-1002", "ben.okafor@example.com")["carrier"] == "FedEx"


def test_mcp_lists_every_policy() -> None:
    assert len(list_policies()) == 9
