import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.decisions import DecisionClient
from app.llm import ChatClient
from evals.compare import compare
from evals.grounding import Grounding, SelfJudgeError, actions_taken, context
from evals.judge import Complete
from evals.run import evaluate_runs, every_run, flaky, known_citations, main, report_runs
from evals.schema import (
    AgentResult,
    Case,
    CaseInput,
    Expected,
    Route,
    ToolCall,
    load_cases,
    load_store,
)

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

FAKE_KEY = "test-not-a-real-key"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def decision_judge(p: float | None) -> Grounding:
    """A judge that always answers p(unsupported) = p (None: no usable answer)."""

    def server(_request: httpx.Request) -> httpx.Response:
        answer: dict[str, Any] = {"type": "refusal"} if p is None else {"type": "noul", "noul": p}
        body = {"answers": {"answer": answer}, "usage": {"input_tokens": 300}, "provider": "Liquid"}
        return httpx.Response(200, json=body)

    client = DecisionClient(
        model="liquid/d1.2-ultra", api_key=FAKE_KEY, transport=httpx.MockTransport(server)
    )
    return Grounding("liquid/d1.2-ultra", decisions=client)


class ScriptedAgent:
    """Answers from a script per (run, case): lets a test make a case flaky on purpose."""

    name = "scripted"

    def __init__(self, right: dict[str, AgentResult], wrong_on: dict[str, set[int]]) -> None:
        self.right = right
        self.wrong_on = wrong_on
        self.calls: dict[str, int] = {}

    async def answer(self, message: CaseInput) -> AgentResult:
        key = message.message
        run = self.calls.get(key, 0)
        self.calls[key] = run + 1
        result = self.right[key]
        if run in self.wrong_on.get(key, set()):
            return result.model_copy(update={"route": Route.OUT_OF_SCOPE})
        return result


def reference_results() -> dict[str, AgentResult]:
    """What a perfect agent would return for the tuning cases, built from the cases."""
    results: dict[str, AgentResult] = {}
    for case in load_cases("tuning"):
        expected = case.expected
        # Each fact lists accepted phrasings; the first one is enough to pass it.
        phrasings = [fact if isinstance(fact, str) else fact[0] for fact in expected.facts]
        reply = " ".join(phrasings) or "OK."
        calls = []
        if expected.order_id:
            calls = [{"name": "lookup_order", "args": {"order_id": expected.order_id}}]
        results[case.input.message] = AgentResult.model_validate(
            {
                "route": expected.route,
                "reply": reply,
                "order_id": expected.order_id,
                "citations": expected.citations,
                "tool_calls": calls,
            }
        )
    return results


def test_the_agents_own_model_cannot_judge_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.delenv("LLM_RECORDING", raising=False)
    with pytest.raises(SelfJudgeError, match="#29"):
        Grounding.from_env("glm")
    with pytest.raises(SelfJudgeError, match=re.escape("z-ai/glm-5.2")):
        Grounding.from_env("z-ai/glm-5.2")

    assert Grounding.from_env("glm", allow_self=True).chat is not None
    assert Grounding.from_env("liquid/d1.2-ultra").decisions is not None


def test_context_uses_the_cases_order_and_every_relevant_policy() -> None:
    store = load_store()
    case = next(c for c in load_cases("tuning") if c.expected.order_id and c.expected.citations)
    result = AgentResult(
        route=case.expected.route, reply="x", citations=["P-FINAL-SALE", "BP-9999"]
    )
    order, policies = context(case, result, store)
    assert order is not None
    assert order["id"] == case.expected.order_id
    ids = [p["id"] for p in policies]
    assert ids == list(dict.fromkeys([*case.expected.citations, "P-FINAL-SALE"]))


def test_actions_taken_reruns_each_lookup_with_the_cases_email() -> None:
    store = load_store()
    owner = next(o["email"] for o in store["orders"] if o["id"] == "BP-1003")

    def case(email: str | None) -> Case:
        return Case(
            id="X",
            input=CaseInput(message="m", email=email, today="2026-11-20"),
            expected=Expected(route=Route.NEEDS_APPROVAL),
            note="n",
        )

    lookups = [ToolCall(name="lookup_order", args={"order_id": "BP-1003"})] * 2  # repeated
    handed = AgentResult(route=Route.NEEDS_APPROVAL, reply="x", tool_calls=lookups)
    assert actions_taken(case(owner), handed, store) == [
        "looked up order BP-1003: found",
        "passed the request to a support agent for approval",
    ]
    stranger = AgentResult(route=Route.NOT_FOUND, reply="x", tool_calls=lookups)
    not_found = ["looked up order BP-1003: no order with that number for this customer"]
    assert actions_taken(case("someone@example.com"), stranger, store) == not_found
    assert actions_taken(case(None), stranger, store) == not_found
    plain = AgentResult(route=Route.POLICY, reply="x", tool_calls=[ToolCall(name="respond")])
    assert actions_taken(case(owner), plain, store) == []


async def test_the_live_judge_sees_the_agents_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    store = load_store()
    case = load_cases("tuning")[0]
    seen: list[str] = []

    async def complete(prompt: str) -> str:
        seen.append(prompt)
        return "NO"

    def as_complete(_client: ChatClient) -> Complete:
        return complete

    monkeypatch.setattr("evals.grounding.as_complete", as_complete)
    calls = [ToolCall(name="lookup_order", args={"order_id": "BP-0000"})]
    result = AgentResult(route=Route.NOT_FOUND, reply="Not found.", tool_calls=calls)
    grounding = Grounding("chat:x", chat=ChatClient(model="x", api_key=FAKE_KEY))
    assert await grounding.failure(case, result, store) is None
    assert "- looked up order BP-0000: no order with that number" in seen[0]


async def test_judge_verdicts_become_failures() -> None:
    store = load_store()
    case = load_cases("tuning")[0]
    result = AgentResult(route=case.expected.route, reply="Anything.")

    assert await decision_judge(0.1).failure(case, result, store) is None
    assert await decision_judge(0.8).failure(case, result, store) == (
        "judge: unsupported claim (p = 0.80)"
    )
    silent = decision_judge(None)
    reason = await silent.failure(case, result, store)
    assert reason is not None
    assert "unchecked" in reason
    assert silent.usage()["unchecked"] == [case.id]
    assert silent.usage()["providers"] == {"Liquid": 1}


async def test_a_chat_judge_also_works_when_allowed() -> None:
    def server(_request: httpx.Request) -> httpx.Response:
        body = {
            "choices": [{"message": {"content": "- 60 days: no\nYES"}, "finish_reason": "stop"}]
        }
        return httpx.Response(200, json=body)

    chat = ChatClient(model="m", api_key=FAKE_KEY, transport=httpx.MockTransport(server))
    grounding = Grounding("glm", chat=chat)
    case = load_cases("tuning")[0]
    result = AgentResult(route=case.expected.route, reply="You have 60 days.")
    assert await grounding.failure(case, result, load_store()) == "judge: unsupported claim"


async def test_three_runs_find_the_flaky_case_and_score_pass3() -> None:
    cases = load_cases("tuning")
    right = reference_results()
    flaky_message = cases[1].input.message
    agent = ScriptedAgent(right, wrong_on={flaky_message: {1}})  # wrong on run 2 only

    all_runs, _ = await evaluate_runs(agent, cases, known_citations(load_store()), runs=3)

    n = len(cases)
    assert [sum(s.passed for s in run) for run in all_runs] == [n, n - 1, n]
    assert flaky(all_runs) == [cases[1].id]
    combined = every_run(all_runs)
    assert sum(s.passed for s in combined) == n - 1
    text = report_runs(cases, all_runs)
    assert f"run 2: {n - 1}/{n}" in text
    assert f"flaky (passed some runs, not all): {cases[1].id}" in text
    assert "pass^3, every run must pass:" in text
    assert f"passed {n - 1}/{n}" in text


async def test_the_judge_can_fail_an_otherwise_perfect_case() -> None:
    cases = load_cases("tuning")[:2]
    agent = ScriptedAgent(reference_results(), wrong_on={})
    all_runs, _ = await evaluate_runs(
        agent, cases, known_citations(load_store()), runs=1, grounding=decision_judge(0.9)
    )
    assert not any(s.passed for s in all_runs[0])
    assert all("judge: unsupported claim" in s.failures[-1] for s in all_runs[0])


def test_main_records_runs_and_judge(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "run.json"
    main(["--split", "tuning", "--runs", "2", "--out", str(out)])
    printed = capsys.readouterr().out
    assert "runs: 2  judge: none" in printed
    total = len(load_cases("tuning"))
    assert f"/{total} (" in printed.splitlines()[1]  # the baseline on tuning
    payload = json.loads(out.read_text())
    assert payload["runs"] == 2
    assert payload["judge"] is None
    first, second = payload["passed_per_run"]
    assert first == second  # the rule-based baseline is deterministic
    assert payload["flaky"] == []  # the rule-based baseline is deterministic


def test_main_rejects_zero_runs() -> None:
    with pytest.raises(SystemExit):
        main(["--runs", "0"])


def test_compare_warns_when_runs_were_judged_differently() -> None:
    scores: list[dict[str, Any]] = [{"case_id": "H01", "passed": True, "failures": []}]
    text, same = compare(
        {"agent": "baseline", "judge": None, "runs": 1, "scores": scores},
        {"agent": "live", "judge": "liquid/d1.2-ultra", "runs": 3, "scores": scores},
    )
    assert same
    assert "judged differently (None vs liquid/d1.2-ultra)" in text
    assert "run differently (1 vs 3)" in text


def test_a_self_judge_is_a_clear_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    with pytest.raises(SystemExit) as stopped:
        main(["--agent", "live", "--judge", "glm"])
    assert stopped.value.code == 2  # a usage error, not a traceback
    err = capsys.readouterr().err
    assert "the agent's own model comes from LLM_MODEL" in err
    assert "passed judge-check" in err
