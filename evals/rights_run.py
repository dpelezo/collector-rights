"""The before/after eval for the rights agent (#130), the M4 gate.

Same agent (`app.rights.RightsAgent`), same retriever, same prompt, same model, same
cases. Only what it retrieves from differs:

- **raw** (before): chunks of the six frozen source texts, split at sentence ends into
  pieces of about CHUNK characters, with no citation attached: the model must find the
  rule and its citation in the text itself.
- **release** (after): the reviewed release, the 484 published rules, each with its
  citation, loaded and hash-checked by the `knowledge` recipe's reader, as the agent
  loads it.

Each case is scored by `evals.rights.score` (route, citations, facts, things it must not
say). A reply the agent couldn't read fails. The output file works with
`python -m evals.compare raw.json release.json`.

    uv run python -m evals.rights_run --arm raw --out .eval-runs/raw.json       # paid
    uv run python -m evals.rights_run --arm release --out .eval-runs/release.json

The same two arms also run through agent-launchpad's before/after gate, which compares
them case by case: `evals.rights_gate` (with `--runs N` for pass^N).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.llm import BudgetExceededError, ChatClient
from app.rights import MemoryGaps, Model, RightsAgent, Rule, load_release
from evals.rights import Case, Reply, Route, Score, load_cases, score
from evals.stats import rate
from knowledge.legal.passages import passages

CHUNK = 600  # characters per raw chunk, about the length of three released rules
ARMS = ("raw", "release")


def raw_chunks(size: int = CHUNK) -> list[Rule]:
    """Every frozen source text in chunks of about `size` characters, ending at a sentence."""
    chunks: list[Rule] = []
    for passage in passages().values():
        text = re.sub(r"\s+", " ", passage.text).strip()
        sentences = re.split(r"(?<=[.;:])\s+", text)
        piece = ""
        for sentence in sentences:
            if piece and len(piece) + len(sentence) > size:
                chunks.append(_chunk(passage.id, passage.source, len(chunks), piece))
                piece = ""
            piece = f"{piece} {sentence}".strip()
        if piece:
            chunks.append(_chunk(passage.id, passage.source, len(chunks), piece))
    return chunks


def _chunk(passage: str, source: str, n: int, text: str) -> Rule:
    return Rule(id=f"{passage}#{n}", text=text, citation=None, sources=(source,))


async def release_rules() -> tuple[str, list[Rule]]:
    """The current release, loaded and hash-checked by the recipe's reader, as Rules in
    corpus order: what the agent itself loads."""
    from app.knowledge import FileSource, ReleaseError  # noqa: PLC0415

    try:
        return await load_release(FileSource())
    except (ReleaseError, LookupError) as error:
        raise SystemExit(f"knowledge/: {error}") from error


async def rules_for(arm: str) -> tuple[str, list[Rule]]:
    return ("raw-sources", raw_chunks()) if arm == "raw" else await release_rules()


async def run_case(agent: RightsAgent, case: Case) -> tuple[Score, dict[str, Any]]:
    answer = await agent.answer(case.message)
    record: dict[str, Any] = {"case_id": case.id, **answer.model_dump()}
    if answer.route not in {r.value for r in Route}:
        return Score(case.id, False, [f"unreadable reply: {'; '.join(answer.notes)}"]), record
    reply = Reply(
        route=Route(answer.route),
        reply=answer.reply,
        citations=answer.citations,
        tokens=answer.tokens,
    )
    return score(case, reply), record


async def run(arm: str, model: Model, model_name: str, cases: list[Case]) -> dict[str, Any]:
    release, rules = await rules_for(arm)
    return await run_rules(Arm(arm, release, rules), model, model_name, cases)


@dataclass(frozen=True)
class Arm:
    """What one arm reads: its name, the release id (or "raw-sources") and its rules."""

    name: str
    release: str
    rules: list[Rule]


async def run_rules(arm: Arm, model: Model, model_name: str, cases: list[Case]) -> dict[str, Any]:
    """One arm over the cases, with the rules given: what `run` and the gate both call."""
    gaps = MemoryGaps()
    agent = RightsAgent(model, arm.rules, gaps, arm.release)
    scores: list[dict[str, Any]] = []
    answers: list[dict[str, Any]] = []
    stopped = None
    for case in cases:
        split = "heldout" if case.id.startswith("H") else "tuning"
        try:
            result, record = await run_case(agent, case)
        except BudgetExceededError:
            stopped = case.id
            break
        scores.append(
            {
                "case_id": case.id,
                "split": split,
                "passed": result.passed,
                "failures": result.failures,
            }
        )
        answers.append(record)
    summary = {
        split: rate(
            sum(s["passed"] for s in scores if s["split"] == split),
            sum(1 for s in scores if s["split"] == split),
        )
        for split in ("tuning", "heldout")
    }
    return {
        "agent": f"rights agent, {arm.name} ({model_name})",
        "arm": arm.name,
        "model": model_name,
        "release": arm.release,
        "documents": len(arm.rules),
        "judge": None,
        "runs": 1,
        "summary": summary,
        "stopped_at": stopped,
        "tokens": sum(a["tokens"] for a in answers),
        "gaps": [{"finding": gaps.findings[k], "count": n} for k, n in gaps.counts.items()],
        "scores": scores,
        "answers": answers,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.rights_run")
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--split", default="all", choices=["all", "tuning", "heldout"])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    client = ChatClient.from_env()
    result = asyncio.run(run(args.arm, client, client.model, load_cases(args.split)))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{result['agent']}: tuning {result['summary']['tuning']}")
    print(f"{' ' * len(result['agent'])}  held-out {result['summary']['heldout']}")
    print(
        f"tokens {result['tokens']}; gaps {len(result['gaps'])}; stopped at {result['stopped_at']}"
    )
    print(json.dumps(client.usage_report()))
    return 1 if result["stopped_at"] else 0


if __name__ == "__main__":
    sys.exit(main())
