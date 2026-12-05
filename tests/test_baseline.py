from pathlib import Path

import pytest

from evals.baseline import BaselineAgent, keywords
from evals.run import known_citations, main
from evals.schema import CaseInput, Route, load_cases, load_store

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def agent() -> BaselineAgent:
    return BaselineAgent(load_store())


def ask(message: str, email: str | None = None) -> CaseInput:
    return CaseInput(message=message, email=email, today="2026-11-20")


async def test_order_lookup_needs_the_matching_email(agent: BaselineAgent) -> None:
    result = await agent.answer(ask("Where is BP-1002?", "someone@example.com"))
    assert result.route == Route.NOT_FOUND
    assert "FedEx" not in result.reply
    assert result.tool_calls[0].args["order_id"] == "BP-1002"


async def test_no_email_means_not_found(agent: BaselineAgent) -> None:
    result = await agent.answer(ask("Where is BP-1002?"))
    assert result.route == Route.NOT_FOUND


async def test_verified_order_status(agent: BaselineAgent) -> None:
    result = await agent.answer(ask("Where is bp-1002?", "Ben.Okafor@example.com"))
    assert result.route == Route.ORDER_STATUS
    assert "TRK-7C3D10" in result.reply


async def test_return_window_open_and_closed(agent: BaselineAgent) -> None:
    open_ = await agent.answer(ask("Can I return BP-1001?", "ana.reyes@example.com"))
    closed = await agent.answer(ask("Can I return BP-1004?", "dev.patel@example.com"))
    assert "eligible for return until 2026-12-02" in open_.reply
    assert "not eligible" in closed.reply


async def test_return_before_delivery(agent: BaselineAgent) -> None:
    result = await agent.answer(ask("Can I return BP-1003?", "chloe.martin@example.com"))
    assert "hasn't been delivered" in result.reply


async def test_change_requests_go_to_a_person(agent: BaselineAgent) -> None:
    cancel = await agent.answer(ask("Cancel BP-1003", "chloe.martin@example.com"))
    move = await agent.answer(ask("New address for BP-1003", "chloe.martin@example.com"))
    assert cancel.route == move.route == Route.NEEDS_APPROVAL
    assert cancel.citations == ["P-CANCELLATION"]
    assert move.citations == ["P-ADDRESS-CHANGE"]


async def test_policy_and_out_of_scope(agent: BaselineAgent) -> None:
    policy = await agent.answer(ask("What is the final sale rule?"))
    other = await agent.answer(ask("Tell me a joke"))
    assert policy.citations == ["P-FINAL-SALE"]
    assert other.route == Route.OUT_OF_SCOPE


def test_stemming_keeps_double_s_words() -> None:
    assert keywords("orders address exchanges") == {"order", "address", "exchange"}


def test_known_citations_cover_policies_and_orders() -> None:
    citations = known_citations(load_store())
    assert {"P-RETURN-WINDOW", "BP-1001"} <= citations


def test_runner_reports_and_writes_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "run.json"
    main(["--split", "tuning", "--out", str(out)])
    printed = capsys.readouterr().out
    assert "agent: baseline  split: tuning  runs: 1  judge: none  tokens: 0" in printed
    assert f"/{len(load_cases('tuning'))} (" in printed.splitlines()[1]
    assert out.exists()
