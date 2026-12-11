"""The `tools()` hook: a recipe gives the agent a read-only tool (ADR 0006)."""

from datetime import date
from typing import Any

import pytest

from app import runtime
from app.agent import AgentTool, Route, StoreAgent, ToolResult, system_prompt
from app.hooks import Recipe
from app.store import load_store
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

TODAY = date(2026, 11, 20)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def schema(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Search the notes.",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}},
        },
    }


class Notes:
    """A tool that records what it was asked and returns one citable note."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    async def run(self, args: dict[str, Any]) -> ToolResult:
        self.asked.append(args)
        return ToolResult(
            {"notes": [{"id": "note-7", "text": "Gift wrap is free."}]}, frozenset({"note-7"})
        )

    def tool(self, guidance: str = "") -> AgentTool:
        return AgentTool(schema("search_notes"), self.run, guidance)


def respond(**args: object) -> dict[str, Any]:
    base: dict[str, object] = {"order_id": None, "citations": []}
    return tool_call("respond", base | args, "r1")


async def test_the_model_is_offered_the_tool_before_respond() -> None:
    model = ScriptedModel(calls(respond(route="policy", reply="Hi.")))
    agent = StoreAgent(model, load_store(), tools=[Notes().tool()])  # type: ignore[arg-type]
    await agent.answer("hello", None, TODAY)
    names = [t["function"]["name"] for t in model.tools[0] or []]
    assert names == ["lookup_order", "search_notes", "respond"]


async def test_a_tool_result_reaches_the_model_and_its_ids_may_be_cited() -> None:
    notes = Notes()
    model = ScriptedModel(
        calls(tool_call("search_notes", {"query": "gift wrap"})),
        calls(respond(route="policy", reply="Gift wrap is free.", citations=["note-7", "made-up"])),
    )
    agent = StoreAgent(model, load_store(), tools=[notes.tool()])  # type: ignore[arg-type]
    reply = await agent.answer("Is gift wrap free?", None, TODAY)
    assert notes.asked == [{"query": "gift wrap"}]
    assert "note-7" in model.requests[1][-1]["content"]
    assert reply.route == Route.POLICY
    assert reply.citations == ["note-7"]  # an id no tool returned is still dropped
    assert [c.name for c in reply.tool_calls] == ["search_notes"]


async def test_an_id_is_citable_only_after_the_tool_returned_it() -> None:
    model = ScriptedModel(calls(respond(route="policy", reply="Free.", citations=["note-7"])))
    agent = StoreAgent(model, load_store(), tools=[Notes().tool()])  # type: ignore[arg-type]
    reply = await agent.answer("Is gift wrap free?", None, TODAY)
    assert reply.citations == []


async def test_guidance_is_added_to_the_system_prompt() -> None:
    model = ScriptedModel(calls(respond(route="policy", reply="Hi.")))
    tool = Notes().tool("Search the notes before answering about gift wrap.")
    agent = StoreAgent(model, load_store(), tools=[tool])  # type: ignore[arg-type]
    await agent.answer("hello", None, TODAY)
    assert "- Search the notes before answering about gift wrap." in model.requests[0][0]["content"]


def test_without_recipe_tools_the_prompt_is_unchanged() -> None:
    store = load_store()
    assert system_prompt(store, None, TODAY) == system_prompt(store, None, TODAY, [])


@pytest.mark.parametrize("name", ["lookup_order", "respond", "search_notes"])
def test_two_tools_with_one_name_are_refused(name: str) -> None:
    clash = AgentTool(schema(name), Notes().run)
    with pytest.raises(ValueError, match="two tools"):
        StoreAgent(ScriptedModel(), load_store(), tools=[Notes().tool(), clash])  # type: ignore[arg-type]


def test_a_recipe_offers_no_tools_by_default() -> None:
    assert Recipe().tools() == []


def test_the_runtime_builds_the_agent_with_every_recipes_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class WithNotes(Recipe):
        def tools(self) -> list[AgentTool]:
            return [Notes().tool()]

    monkeypatch.setenv("LLM_API_KEY", "fake-key-for-tests")
    monkeypatch.setenv("LLM_MODEL", "test/model")
    monkeypatch.setattr(runtime, "RUNTIME", runtime.Runtime(recipes=[WithNotes()]))
    agent = runtime.get_agent()
    assert "search_notes" in [t["function"]["name"] for t in agent._tools]  # pyright: ignore[reportPrivateUsage]
