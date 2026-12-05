"""ADR 0004: judge ids, the cascade in judge-check, and the cascade in the live check."""

import json
from typing import Any

import httpx
import pytest

from app.decisions import DecisionClient
from app.llm import ChatClient, LLMError
from evals import judge_check
from evals.grounding import Grounding, SelfJudgeError
from evals.judge import load_labels
from evals.judge_check import check_cascade
from evals.judges import chat_client, escalates, is_close, parse, uses_agent_model
from evals.schema import AgentResult, load_cases, load_store

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

FAKE_KEY = "test-not-a-real-key"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_judge_ids_parse() -> None:
    assert parse("typesafe/jev-1.14").decision == "typesafe/jev-1.14"
    assert parse("chat:acme/judge-1").chat == "acme/judge-1"
    assert parse("glm").chat == "glm"
    spec = parse("cascade:typesafe/jev-1.14+chat:acme/judge-1")
    assert spec.is_cascade
    assert (spec.decision, spec.chat) == ("typesafe/jev-1.14", "acme/judge-1")


@pytest.mark.parametrize(
    "bad",
    ["cascade:a/b", "cascade:a/b+c/d", "cascade:chat:x+chat:y", "cascade:+chat:x", "chat:", ""],
)
def test_bad_judge_ids_are_refused(bad: str) -> None:
    with pytest.raises(LLMError):
        parse(bad)


def test_close_calls_are_within_0_3_of_the_threshold() -> None:
    assert is_close(0.21)
    assert is_close(0.79)
    assert not is_close(0.2)
    assert not is_close(0.8)


def test_a_cascade_escalates_a_wider_band_than_the_close_call_rule() -> None:
    assert escalates(0.11)
    assert escalates(0.89)
    assert not escalates(0.1)
    assert not escalates(0.9)
    assert escalates(0.196)  # J46: confident and wrong, and now checked
    assert not is_close(0.196)


def test_either_stage_on_the_agent_model_counts_as_self(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    assert uses_agent_model(parse("glm"))
    assert uses_agent_model(parse("cascade:typesafe/jev-1.14+chat:z-ai/glm-5.2"))
    assert not uses_agent_model(parse("cascade:typesafe/jev-1.14+chat:acme/judge-1"))
    with pytest.raises(SelfJudgeError):
        Grounding.from_env("cascade:typesafe/jev-1.14+glm")


def test_a_chat_judge_gets_its_own_host_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("LLM_MODEL", "z-ai/glm-5.2")
    monkeypatch.setenv("LLM_EXTRA_BODY", '{"provider": {"order": ["coreweave/fp4"]}}')
    monkeypatch.setenv("JUDGE_CHAT_EXTRA_BODY", '{"provider": {"order": ["acme"]}}')
    judge = chat_client("acme/judge-1")
    assert judge.model == "acme/judge-1"
    assert judge.extra_body == {"provider": {"order": ["acme"]}}  # never the agent's pin
    monkeypatch.delenv("JUDGE_CHAT_EXTRA_BODY")
    assert chat_client("acme/judge-1").extra_body == {}
    assert chat_client("glm").extra_body == {"provider": {"order": ["coreweave/fp4"]}}


def decisions_for(
    labels: list[Any], close: set[str], scores: dict[str, float] | None = None
) -> DecisionClient:
    """Right and confident (0.95 / 0.05) on every label, except a close call (0.55) on the
    ids in `close` and an exact score on the ids in `scores`."""
    fixed = scores or {}

    def server(request: httpx.Request) -> httpx.Response:
        state = json.loads(request.content)["state"]
        label = next(lbl for lbl in labels if f"REPLY:\n{lbl.reply}" in state)
        p = fixed.get(
            label.id, 0.55 if label.id in close else (0.95 if label.unsupported else 0.05)
        )
        body = {
            "answers": {"answer": {"type": "noul", "noul": p}},
            "usage": {"input_tokens": 100, "cost": 0.00001},
            "provider": "TypeSafe",
        }
        return httpx.Response(200, json=body)

    return DecisionClient(
        model="typesafe/jev-1.14", api_key=FAKE_KEY, transport=httpx.MockTransport(server)
    )


def chat_saying(word: str, asked: list[str]) -> ChatClient:
    def server(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content)["messages"][-1]["content"])
        body = {
            "choices": [{"message": {"content": f"- checked\n{word}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 400, "completion_tokens": 20, "cost": 0.001},
            "provider": "Acme",
        }
        return httpx.Response(200, json=body)

    return ChatClient(model="acme/judge-1", api_key=FAKE_KEY, transport=httpx.MockTransport(server))


async def test_only_close_calls_reach_stage_2() -> None:
    labels = load_labels()
    no_labels = [lbl.id for lbl in labels if not lbl.unsupported][:2]
    asked: list[str] = []
    chat = chat_saying("NO", asked)
    verdicts = await check_cascade(
        labels, decisions_for(labels, set(no_labels)), judge_check.as_complete(chat)
    )
    assert len(asked) == 2  # nothing else went to the chat model
    escalated = [v for v in verdicts if v.escalated]
    assert [v.label.id for v in escalated] == no_labels
    assert all(v.agrees and v.probability is None for v in escalated)  # no close call left
    assert all(v.agrees for v in verdicts)
    assert judge_check.close_calls(verdicts) == []


async def test_a_confident_wrong_score_inside_the_wider_band_reaches_stage_2() -> None:
    """J46's failure: stage 1 at 0.196 said NO to an unsupported reply. Stage 2 now decides."""
    labels = load_labels()
    yes_label = next(lbl for lbl in labels if lbl.unsupported)
    asked: list[str] = []
    stage_1 = decisions_for(labels, set(), {yes_label.id: 0.196})
    verdicts = await check_cascade(
        labels, stage_1, judge_check.as_complete(chat_saying("YES", asked))
    )
    assert len(asked) == 1
    [escalated] = [v for v in verdicts if v.escalated]
    assert escalated.label.id == yes_label.id
    assert escalated.agrees
    assert all(v.agrees for v in verdicts)


async def test_stage_2_can_be_wrong_and_then_the_cascade_fails() -> None:
    labels = load_labels()
    yes_label = next(lbl for lbl in labels if lbl.unsupported)
    verdicts = await check_cascade(
        labels,
        decisions_for(labels, {yes_label.id}),
        judge_check.as_complete(chat_saying("NO", [])),
    )
    wrong = [v for v in verdicts if not v.agrees]
    assert [v.label.id for v in wrong] == [yes_label.id]
    assert "stage 2:" in wrong[0].raw


def test_judge_check_runs_a_cascade_and_reports_stage_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    labels = load_labels()
    close = {lbl.id for lbl in labels if not lbl.unsupported}

    def fake_decisions(_model: str) -> DecisionClient:
        return decisions_for(labels, close)

    def fake_chat(_chat: str) -> ChatClient:
        return chat_saying("NO", [])

    monkeypatch.setattr(judge_check.DecisionClient, "from_env", staticmethod(fake_decisions))
    monkeypatch.setattr(judge_check, "chat_client", fake_chat)
    monkeypatch.delenv("LLM_TOKEN_BUDGET", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    code = judge_check.main(
        ["--judge", "cascade:typesafe/jev-1.14+chat:acme/judge-1, other/judge", "--runs", "1"]
    )
    out = capsys.readouterr().out
    assert code == 0
    n = len(close)
    assert f"stage 2 decided {n} of {len(labels)} labels" in out
    assert f"| cascade:typesafe/jev-1.14+chat:acme/judge-1 (stage 2: {n}) | pass |" in out
    assert "Acme, TypeSafe" in out  # both stages' hosts


async def test_the_live_check_escalates_only_close_calls() -> None:
    case = load_cases("tuning")[0]
    store = load_store()
    asked: list[str] = []

    def decisions(p: float) -> DecisionClient:
        def server(_request: httpx.Request) -> httpx.Response:
            body = {"answers": {"answer": {"type": "noul", "noul": p}}, "usage": {}}
            return httpx.Response(200, json=body)

        return DecisionClient(model="d", api_key=FAKE_KEY, transport=httpx.MockTransport(server))

    result = AgentResult(route=case.expected.route, reply="Your order shipped.")
    sure = Grounding("c", decisions=decisions(0.9), chat=chat_saying("NO", asked))
    assert await sure.failure(case, result, store) == "judge: unsupported claim (p = 0.90)"
    assert asked == []

    unsure = Grounding("c", decisions=decisions(0.6), chat=chat_saying("NO", asked))
    assert await unsure.failure(case, result, store) is None
    assert len(asked) == 1
    assert unsure.escalated == [case.id]
    usage = unsure.usage()
    assert usage["escalated"] == [case.id]
    assert set(usage) >= {"stage1", "stage2", "unchecked"}

    flagged = Grounding("c", decisions=decisions(0.6), chat=chat_saying("YES", []))
    assert await flagged.failure(case, result, store) == "judge: unsupported claim (stage 2)"
