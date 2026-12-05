import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.decisions import (
    OPENROUTER_URL,
    TYPESAFE_URL,
    DecisionClient,
    list_models,
)
from app.decisions import main as decisions_main
from app.llm import BudgetExceededError, LLMError, NotRecordedError, Recording
from evals import judge_check
from evals.judge import load_labels
from evals.judge_check import check_decisions, close_calls, report
from evals.stats import wilson


def interval(passed: int, total: int) -> str:
    """The 95% interval as the judge-check table prints it, so tests follow the label count."""
    low, high = wilson(passed, total)
    return f"{low:.0%}-{high:.0%}"


pytestmark = [pytest.mark.unit, pytest.mark.anyio]

FAKE_KEY = "test-not-a-real-key"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def answer(p: float | None, kind: str = "noul", cost: float = 0.0001) -> dict[str, Any]:
    body: dict[str, Any] = {"type": kind}
    if p is not None:
        body["noul"] = p
    return {
        "model": "m",
        "answers": {"answer": body},
        "usage": {"input_tokens": 100, "output_tokens": 0, "cost": cost},
    }


def client_returning(*replies: dict[str, Any], **kwargs: Any) -> tuple[DecisionClient, list[Any]]:
    queue = list(replies)
    sent: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=queue.pop(0))

    client = DecisionClient(
        model="typesafe/jev-1.14",
        api_key=FAKE_KEY,
        transport=httpx.MockTransport(server),
        **kwargs,
    )
    return client, sent


async def test_yes_no_sends_one_noul_question_and_reads_the_probability() -> None:
    client, sent = client_returning(answer(0.91))
    decision = await client.yes_no("state", "Is it unsupported?", "yes means", "no means")

    assert decision.yes == pytest.approx(0.91)
    body = json.loads(sent[0].content)
    assert body["model"] == "typesafe/jev-1.14"
    assert body["state"] == "state"
    assert body["questions"]["answer"]["type"] == "noul"
    assert body["questions"]["answer"]["criteria"] == {"true": "yes means", "false": "no means"}
    assert sent[0].headers["Authorization"] == f"Bearer {FAKE_KEY}"
    assert client.usage_report()["input_tokens"] == 100
    assert client.cost == pytest.approx(0.0001)


@pytest.mark.parametrize(
    "reply",
    [answer(None, "refusal"), answer(None), {"answers": {}}, answer(0.4, "choice")],
)
async def test_refusals_and_odd_answers_are_no_answer_never_a_no(reply: dict[str, Any]) -> None:
    client, _ = client_returning(reply)
    assert (await client.yes_no("s", "q", "y", "n")).yes is None


async def test_errors_never_carry_the_key() -> None:
    def server(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"bad key {FAKE_KEY}")

    client = DecisionClient(
        model="m", api_key=FAKE_KEY, transport=httpx.MockTransport(server), retries=0
    )
    with pytest.raises(LLMError) as error:
        await client.yes_no("s", "q", "y", "n")
    assert FAKE_KEY not in str(error.value)
    assert "[redacted]" in str(error.value)


async def test_the_budget_stops_further_calls() -> None:
    client, sent = client_returning(answer(0.2), answer(0.2), budget=100)
    await client.yes_no("s", "q", "y", "n")
    with pytest.raises(BudgetExceededError):
        await client.yes_no("s", "q", "y", "n")
    assert len(sent) == 1


async def test_record_then_replay_without_the_network(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    recorder, _ = client_returning(answer(0.7), recording=Recording.RECORD, recording_path=path)
    await recorder.yes_no("s", "q", "y", "n")

    def no_network(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("replay must not call the network")

    replayer = DecisionClient(
        model="typesafe/jev-1.14",
        api_key="",
        recording=Recording.REPLAY,
        recording_path=path,
        transport=httpx.MockTransport(no_network),
    )
    assert (await replayer.yes_no("s", "q", "y", "n")).yes == pytest.approx(0.7)
    with pytest.raises(NotRecordedError):
        await replayer.yes_no("other", "q", "y", "n")


def test_the_model_id_picks_the_provider_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENROUTER_API_KEY", "TYPESAFE_API_KEY", "LLM_RECORDING", "LLM_TOKEN_BUDGET"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        DecisionClient.from_env("cloudflare/clef-flash")
    with pytest.raises(LLMError, match="TYPESAFE_API_KEY"):
        DecisionClient.from_env("typesafe:jev-latest")

    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("TYPESAFE_API_KEY", FAKE_KEY)
    routed = DecisionClient.from_env("cloudflare/clef-flash")
    direct = DecisionClient.from_env("typesafe:jev-latest")
    assert (routed.url, routed.model) == (OPENROUTER_URL, "cloudflare/clef-flash")
    assert (direct.url, direct.model) == (TYPESAFE_URL, "jev-latest")


async def test_list_models_reads_ids() -> None:
    def server(_request: httpx.Request) -> httpx.Response:
        rows = [{"id": "z/b"}, {"id": "a/a", "pricing": {"prompt": "0.00000024"}}, {"name": "x"}]
        return httpx.Response(200, json={"data": rows})

    assert await list_models(httpx.MockTransport(server)) == [
        "a/a  $0.240/M input",
        "z/b  price not listed",
    ]


async def test_check_decisions_turns_probabilities_into_verdicts() -> None:
    labels = load_labels()[:3]  # J01 supported, J02 unsupported, J03 supported
    client, sent = client_returning(answer(0.1), answer(0.6), answer(None, "refusal"))
    verdicts = await check_decisions(labels, client)

    assert [v.answer for v in verdicts] == [False, True, None]
    assert [v.agrees for v in verdicts] == [True, True, False]
    assert "TODAY: 2026-11-20" in json.loads(sent[0].content)["state"]
    assert labels[0].reply in json.loads(sent[0].content)["state"]
    assert "J03: judge said no clear answer" in report(verdicts)
    assert close_calls(verdicts) == ["  close call J02: p(unsupported) = 0.600"]


def test_main_with_a_decision_judge_reports_latency_and_cost(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    labels = load_labels()

    def server(request: httpx.Request) -> httpx.Response:
        state = json.loads(request.content)["state"]
        label = next(lbl for lbl in labels if f"REPLY:\n{lbl.reply}" in state)
        return httpx.Response(200, json=answer(0.95 if label.unsupported else 0.05))

    def fake_from_env(model: str) -> DecisionClient:
        return DecisionClient(model=model, api_key=FAKE_KEY, transport=httpx.MockTransport(server))

    monkeypatch.setattr(judge_check.DecisionClient, "from_env", staticmethod(fake_from_env))
    assert judge_check.main(["--judge", "typesafe/jev-1.14", "--runs", "2"]) == 0
    out = capsys.readouterr().out
    assert "judge: typesafe/jev-1.14" in out
    n = len(labels)
    assert f"run 2/2: judge agreed with {n}/{n}" in out
    assert "no close calls" in out
    assert "latency: median" in out
    assert f'"cost_usd": {round(2 * n * 0.0001, 6)}' in out


def test_decisions_cli_needs_list(capsys: pytest.CaptureFixture[str]) -> None:
    assert decisions_main([]) == 2
    assert "--list" in capsys.readouterr().out


def _screen_server(labels: list[Any], wrong: set[str] | None = None) -> httpx.MockTransport:
    """A fake decision API: right on every label, except for models listed in `wrong`."""

    def server(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["model"] == "broken/model":
            return httpx.Response(400, json={"error": "unknown model"})
        state = body["state"]
        label = next(lbl for lbl in labels if f"REPLY:\n{lbl.reply}" in state)
        right = 0.95 if label.unsupported else 0.05
        p = 1 - right if body["model"] in (wrong or set()) else right
        return httpx.Response(200, json=answer(p, cost=0.00001))

    return httpx.MockTransport(server)


def test_screening_several_judges_makes_one_table(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    transport = _screen_server(load_labels(), wrong={"bad/judge"})

    def fake_from_env(model: str) -> DecisionClient:
        return DecisionClient(model=model, api_key=FAKE_KEY, transport=transport, retries=0)

    monkeypatch.setattr(judge_check.DecisionClient, "from_env", staticmethod(fake_from_env))
    monkeypatch.delenv("LLM_TOKEN_BUDGET", raising=False)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    code = judge_check.main(["--judge", "bad/judge, broken/model, good/judge", "--runs", "1"])
    out = capsys.readouterr().out

    assert code == 0  # a screen reports failures in the table; it only fails if nothing ran
    rows = [line for line in out.splitlines() if line.startswith("| ")][2:]
    n = len(load_labels())
    assert rows[0].startswith(f"| good/judge | pass | {n}/{n} | {interval(n, n)} |")
    first_six = "J01, J02, J03, J04, J05, J06"
    missed = f"| bad/judge | fail | 0/{n} | {interval(0, n)} | {first_six} +{n - 6} more |"
    assert missed in out
    assert "| broken/model | fail | - | - | broken/model: HTTP 400" in out
    assert "$0.01" in rows[0]  # $0.00001 per call is $0.01 per 1,000 judgments
    assert "Judge comparison (1 run(s) per judge)" in summary.read_text()


def test_the_budget_is_shared_across_judges(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    n = len(load_labels())
    transport = _screen_server(load_labels())

    def fake_from_env(model: str) -> DecisionClient:
        return DecisionClient(model=model, api_key=FAKE_KEY, transport=transport)

    monkeypatch.setattr(judge_check.DecisionClient, "from_env", staticmethod(fake_from_env))
    # 100 tokens a call: enough for one judge and a few calls of the next
    monkeypatch.setenv("LLM_TOKEN_BUDGET", str((n + 3) * 100))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    judge_check.main(["--judge", "first/judge,second/judge,third/judge"])
    out = capsys.readouterr().out

    assert f"| first/judge | pass | {n}/{n} | {interval(n, n)} |" in out
    assert "| second/judge | fail | - | - | budget spent |" in out
    assert "third/judge" not in out.split("stopping:")[1].split("|")[0]
    assert "third/judge |" not in out


def test_a_screen_where_nothing_ran_fails(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("OPENROUTER_API_KEY", "LLM_RECORDING", "LLM_TOKEN_BUDGET", "GITHUB_STEP_SUMMARY"):
        monkeypatch.delenv(name, raising=False)
    assert judge_check.main(["--judge", "a/one,b/two"]) == 1
    assert "set OPENROUTER_API_KEY" in capsys.readouterr().out


def test_a_single_judge_still_raises_on_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("OPENROUTER_API_KEY", "LLM_RECORDING"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        judge_check.main(["--judge", "a/one"])


async def test_hosts_are_counted_and_can_be_pinned() -> None:
    sent: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=answer(0.2) | {"provider": "Liquid"})

    pin = {"provider": {"order": ["liquid"], "allow_fallbacks": False}}
    client = DecisionClient(
        model="liquid/d1.2-ultra",
        api_key=FAKE_KEY,
        transport=httpx.MockTransport(server),
        extra_body=pin,
    )
    await client.yes_no("s", "q", "y", "n")
    await client.yes_no("s", "q", "y", "n")

    assert client.usage_report()["providers"] == {"Liquid": 2}
    body = json.loads(sent[0].content)
    assert body["provider"] == pin["provider"]
    assert body["model"] == "liquid/d1.2-ultra"  # the pin can't override the model


def test_the_pin_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_KEY)
    monkeypatch.setenv("DECISIONS_EXTRA_BODY", '{"provider": {"order": ["liquid"]}}')
    monkeypatch.delenv("LLM_RECORDING", raising=False)
    client = DecisionClient.from_env("liquid/d1.2-ultra")
    assert client.extra_body == {"provider": {"order": ["liquid"]}}


def test_the_default_judge_is_the_measured_one() -> None:
    assert judge_check.DEFAULT_JUDGE == (
        "cascade:microsoft/microsoft-decision-1.1+chat:anthropic/claude-haiku-5.5"
    )
