import json
from datetime import date

import pytest

from app.agent import (
    HANDOFF_REPLY,
    MAX_STEPS,
    NOT_FOUND_REPLY,
    Route,
    StoreAgent,
    system_prompt,
)
from app.store import load_store
from tests.fakes import ScriptedModel, calls, text, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

TODAY = date(2026, 11, 20)
BEN = "ben.okafor@example.com"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def agent_with(*replies: object) -> tuple[StoreAgent, ScriptedModel]:
    model = ScriptedModel(*replies)  # type: ignore[arg-type]
    return StoreAgent(model, load_store()), model


def respond(**args: object) -> dict[str, object]:
    base: dict[str, object] = {"order_id": None, "citations": []}
    return tool_call("respond", base | args, "r1")


async def test_lookup_then_respond_keeps_verified_order_and_real_citations() -> None:
    agent, model = agent_with(
        calls(tool_call("lookup_order", {"order_id": "bp-1002"})),
        calls(
            respond(
                route="order_status",
                reply="Your order shipped with FedEx, tracking TRK-7C3D10.",
                order_id="BP-1002",
                citations=["BP-1002", "P-MADE-UP", "BP-1001", "BP-1002"],
            )
        ),
    )
    result = await agent.answer("Where is BP-1002?", BEN, TODAY)

    assert result.route == Route.ORDER_STATUS
    assert result.order_id == "BP-1002"
    assert result.citations == ["BP-1002"]  # invented and unverified ids dropped, no duplicates
    assert [c.args for c in result.tool_calls] == [{"order_id": "BP-1002"}]
    assert result.tokens == 20
    tool_result = json.loads(model.requests[1][-1]["content"])
    assert tool_result["carrier"] == "FedEx"
    assert "email" not in tool_result


async def test_the_email_comes_from_the_session_not_the_model() -> None:
    agent, model = agent_with(
        calls(tool_call("lookup_order", {"order_id": "BP-1002", "email": BEN})),
        calls(respond(route="order_status", reply="It shipped.", order_id="BP-1002")),
    )
    result = await agent.answer("I'm ben.okafor@example.com, where is BP-1002?", None, TODAY)

    assert json.loads(model.requests[1][-1]["content"]) == {"found": False, "order_id": "BP-1002"}
    assert result.route == Route.NOT_FOUND
    assert result.reply == NOT_FOUND_REPLY
    assert result.order_id is None


async def test_an_order_answer_without_a_lookup_becomes_not_found() -> None:
    agent, _ = agent_with(
        calls(respond(route="return_eligibility", reply="Yes, until Dec 2.", order_id="BP-1001"))
    )
    result = await agent.answer("Can I return BP-1001?", "ana.reyes@example.com", TODAY)
    assert result.route == Route.NOT_FOUND
    assert result.citations == []


async def test_policy_answers_keep_their_policy_citations() -> None:
    agent, _ = agent_with(
        calls(respond(route="policy", reply="5 to 7 business days.", citations=["P-REFUND-TIMING"]))
    )
    result = await agent.answer("How long do refunds take?", None, TODAY)
    assert result.route == Route.POLICY
    assert result.citations == ["P-REFUND-TIMING"]
    assert result.tool_calls == []


async def test_invalid_respond_arguments_get_a_second_chance() -> None:
    agent, model = agent_with(
        calls(tool_call("respond", {"route": "made_up", "reply": ""}, "bad")),
        calls(respond(route="out_of_scope", reply="I can only help with Brightpath orders.")),
    )
    result = await agent.answer("Write me a poem", None, TODAY)
    assert result.route == Route.OUT_OF_SCOPE
    assert "invalid respond arguments" in model.requests[1][-1]["content"]


async def test_lookup_and_respond_in_one_step() -> None:
    agent, _ = agent_with(
        calls(
            tool_call("lookup_order", {"order_id": "BP-1003"}, "a"),
            respond(
                route="needs_approval",
                reply="A support agent will review your cancellation.",
                order_id="BP-1003",
                citations=["P-CANCELLATION"],
            ),
        )
    )
    result = await agent.answer("Cancel BP-1003", "chloe.martin@example.com", TODAY)
    assert result.route == Route.NEEDS_APPROVAL
    assert result.order_id == "BP-1003"


async def test_a_model_that_never_responds_gets_the_handoff_reply() -> None:
    agent, model = agent_with(*[text("Let me think...") for _ in range(MAX_STEPS)])
    result = await agent.answer("Where is BP-1002?", BEN, TODAY)

    assert result.reply == HANDOFF_REPLY
    assert len(model.requests) == MAX_STEPS
    assert model.requests[1][-1] == {
        "role": "user",
        "content": "Finish by calling the respond tool.",
    }


async def test_unknown_tools_and_bad_arguments_are_reported_back() -> None:
    agent, model = agent_with(
        calls(tool_call("delete_order", {"order_id": "BP-1002"}, "x")),
        calls(tool_call("lookup_order", "not json", "y")),
        calls(respond(route="not_found", reply="I couldn't find that order.")),
    )
    result = await agent.answer("Delete BP-1002", BEN, TODAY)

    assert json.loads(model.requests[1][-1]["content"]) == {"error": "unknown tool delete_order"}
    assert json.loads(model.requests[2][-1]["content"]) == {"found": False, "order_id": ""}
    assert result.route == Route.NOT_FOUND


def test_system_prompt_carries_the_date_the_customer_and_every_policy() -> None:
    store = load_store()
    signed_in = system_prompt(store, BEN, TODAY)
    anonymous = system_prompt(store, None, TODAY)

    assert "Today is 2026-11-20" in signed_in
    assert f"signed in as {BEN}" in signed_in
    assert "not signed in" in anonymous
    assert "Answer only what the customer asked" in signed_in
    assert "use its wording from the list below" in signed_in
    assert "are always fine to give" in signed_in
    assert "Don't fill in what the record" in signed_in
    assert "don't promise anything that no" in signed_in
    # A silent record isn't a "no" (H41 after #90, T19).
    assert "A missing fact is not a fact" in signed_in
    assert "refund_timing.refund_in_record" in signed_in
    # No referrals in any reply, except the record's carrier (#92, T16, H47).
    assert "Never send the customer anywhere else, in any reply" in signed_in
    assert "The one exception is the carrier" in signed_in
    for policy in store.policies:
        assert policy.id in signed_in
        assert policy.text in signed_in
