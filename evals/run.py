"""Run an agent over the eval cases and report every miss.

    uv run python -m evals.run --agent baseline --split all
    uv run python -m evals.run --agent baseline --split heldout --out .eval-runs/baseline.json

    OPENROUTER_API_KEY=... LLM_MODEL=... uv run python -m evals.run --agent live \
        --split tuning --runs 3
    LLM_RECORDING=replay LLM_RECORDING_PATH=... uv run python -m evals.run --agent live

`baseline` is free. `live` is the real agent: paid when it calls the model, free when it
replays a recorded run (LLM_RECORDING=replay).

`--runs N` runs every case N times. Agents aren't deterministic, and a customer meets
every run, so a case counts as passed only if it passed all N (pass^N); cases that pass
some runs but not all are listed as flaky (#30). `--judge` adds the judge's check for
unsupported claims to every case (evals/grounding.py); without it, only the
deterministic scorer runs. Compare runs judged the same way only (evals.compare warns).
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from app.agent import StoreAgent
from app.llm import ChatClient
from app.store import load_store as load_app_store
from evals.baseline import BaselineAgent
from evals.grounding import Grounding, SelfJudgeError
from evals.schema import SPLITS, AgentResult, Case, CaseInput, load_cases, load_store
from evals.scorer import CaseScore, score
from evals.stats import rate, wilson


class Agent(Protocol):
    name: str

    async def answer(self, message: CaseInput) -> AgentResult: ...


class LiveAgent:
    """The real agent, adapted to the eval's shapes."""

    name = "live"

    def __init__(self, agent: StoreAgent) -> None:
        self._agent = agent

    async def answer(self, message: CaseInput) -> AgentResult:
        reply = await self._agent.answer(
            message.message, message.email, date.fromisoformat(message.today)
        )
        return AgentResult.model_validate(reply.model_dump(mode="json"))


def build_agent(name: str) -> Agent:
    if name == "live":
        return LiveAgent(StoreAgent(ChatClient.from_env(), load_app_store()))
    return BaselineAgent(load_store())


def known_citations(store: dict[str, Any]) -> set[str]:
    """Ids an agent may cite: every policy section and every order."""
    return {p["id"] for p in store["policy"]} | {o["id"] for o in store["orders"]}


async def evaluate(
    agent: Agent, cases: list[Case], citations: set[str]
) -> tuple[list[CaseScore], int]:
    """Score every case. Returns the scores and the tokens the agent spent."""
    scores: list[CaseScore] = []
    tokens = 0
    for case in cases:
        result = await agent.answer(case.input)
        tokens += result.tokens
        scores.append(score(case, result, citations))
    return scores, tokens


async def evaluate_runs(
    agent: Agent,
    cases: list[Case],
    citations: set[str],
    runs: int = 1,
    grounding: Grounding | None = None,
) -> tuple[list[list[CaseScore]], int]:
    """Score every case `runs` times, adding the judge's check when there is one."""
    store = load_store()
    all_runs: list[list[CaseScore]] = []
    tokens = 0
    for _ in range(runs):
        scores: list[CaseScore] = []
        for case in cases:
            result = await agent.answer(case.input)
            tokens += result.tokens
            scored = score(case, result, citations)
            if grounding is not None:
                reason = await grounding.failure(case, result, store)
                if reason:
                    scored = replace(scored, passed=False, failures=[*scored.failures, reason])
            scores.append(scored)
        all_runs.append(scores)
    return all_runs, tokens


def every_run(all_runs: list[list[CaseScore]]) -> list[CaseScore]:
    """One score per case: passed only if it passed on every run, with every reason."""
    combined: list[CaseScore] = []
    for per_case in zip(*all_runs, strict=True):
        reasons = list(dict.fromkeys(f for s in per_case for f in s.failures))
        passed = all(s.passed for s in per_case)
        combined.append(CaseScore(case_id=per_case[0].case_id, passed=passed, failures=reasons))
    return combined


def flaky(all_runs: list[list[CaseScore]]) -> list[str]:
    """Cases that passed some runs but not all: the ones worth reading first."""
    return [
        per_case[0].case_id
        for per_case in zip(*all_runs, strict=True)
        if any(s.passed for s in per_case) and not all(s.passed for s in per_case)
    ]


def report_runs(cases: list[Case], all_runs: list[list[CaseScore]]) -> str:
    """Per-run rates, pass^N, flaky cases, then the usual report on pass^N."""
    if len(all_runs) == 1:
        return report(cases, all_runs[0])
    total = len(cases)
    lines = [
        f"run {i}: {rate(sum(s.passed for s in run), total)}" for i, run in enumerate(all_runs, 1)
    ]
    shaky = flaky(all_runs)
    lines += [
        f"flaky (passed some runs, not all): {', '.join(shaky) or '-'}",
        "",
        f"pass^{len(all_runs)}, every run must pass:",
        report(cases, every_run(all_runs)),
    ]
    return "\n".join(lines)


def report(cases: list[Case], scores: list[CaseScore]) -> str:
    by_route: dict[str, list[bool]] = defaultdict(list)
    for case, result in zip(cases, scores, strict=True):
        by_route[case.expected.route].append(result.passed)
    passed = sum(s.passed for s in scores)
    lines = [f"passed {rate(passed, len(scores))}", "", "by route:"]
    lines += [f"  {route:<20} {rate(sum(r), len(r))}" for route, r in sorted(by_route.items())]
    misses = [s for s in scores if not s.passed]
    if misses:
        lines += ["", "misses:"]
        for miss in misses:
            lines.append(f"  {miss.case_id}")
            lines += [f"    - {reason}" for reason in miss.failures]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", default="baseline", choices=["baseline", "live"])
    parser.add_argument("--split", default="all", choices=[*SPLITS, "all"])
    parser.add_argument("--runs", type=int, default=1, help="run every case this many times")
    parser.add_argument("--judge", help="decision model that checks replies for unsupported claims")
    parser.add_argument(
        "--allow-self-judge",
        action="store_true",
        help="let the agent's own model judge it (experiments only, see #29)",
    )
    parser.add_argument("--out", type=Path, help="write per-case results as JSON")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    try:
        grounding = (
            Grounding.from_env(args.judge, allow_self=args.allow_self_judge) if args.judge else None
        )
    except SelfJudgeError as error:
        # A setup mistake, not a crash: say what to change, and spend nothing.
        parser.error(
            f"{error}. The judge checks the agent's replies; the agent's own model "
            "comes from LLM_MODEL. Pick a judge that passed judge-check (evals/results/README.md)."
        )
    cases = load_cases(args.split)
    agent = build_agent(args.agent)
    all_runs, tokens = asyncio.run(
        evaluate_runs(agent, cases, known_citations(load_store()), args.runs, grounding)
    )
    judged = f"  judge: {args.judge}" if args.judge else "  judge: none"
    print(
        f"agent: {agent.name}  split: {args.split}  runs: {args.runs}{judged}  tokens: {tokens:,}"
    )
    print(report_runs(cases, all_runs))
    if grounding is not None:
        print("judge usage:", json.dumps(grounding.usage()))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        combined = every_run(all_runs)
        passed = sum(s.passed for s in combined)
        payload = {
            "agent": agent.name,
            "split": args.split,
            "runs": args.runs,
            "judge": args.judge,
            "tokens": tokens,
            "passed": passed,
            "total": len(combined),
            "interval_95": list(wilson(passed, len(combined))),
            "passed_per_run": [sum(s.passed for s in run) for run in all_runs],
            "flaky": flaky(all_runs),
            "scores": [asdict(s) for s in combined],
        }
        if grounding is not None:
            payload["judge_usage"] = grounding.usage()
        args.out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
