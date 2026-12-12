"""The rights agent in agent-launchpad's before/after gate (`evals.knowledge_gate`, #142).

The recipe's gate runs two arms over the same cases and compares them case by case. This
module supplies the two parts that are this project's own, so the gate measures exactly
what `evals.rights_run` always measured:

- `raw()`: the raw arm, this project's chunks of the six frozen sources
  (`rights_run.raw_chunks`), served as a release. The recipe's default raw arm cuts
  `knowledge/sources.toml`, which this project doesn't use.
- `evaluate()`: the rights agent and the rights scorer, over the split's cases.

    KNOWLEDGE_GATE_EVALUATE=evals.rights_gate:evaluate
    KNOWLEDGE_GATE_RAW=evals.rights_gate:raw
    uv run python -m evals.knowledge_gate --split all --runs 1      # paid

`--runs N` runs every case N times per arm; a case passes only if it passes every run
(pass^N), and each run's own scores are kept under `per_run`.
"""

from __future__ import annotations

from typing import Any

from app.knowledge import Fact, Release
from app.rights import Rule, rules_from_release
from evals.knowledge_gate import GateRun
from evals.rights import load_cases
from evals.rights_run import Arm, raw_chunks, run_rules
from evals.stats import rate

RAW_RELEASE = "raw-sources"


class RawChunks:
    """The raw arm: this project's chunks of the frozen sources, in their own order."""

    async def load(self) -> Release | None:
        facts = tuple(
            Fact(id=r.id, statement=r.text, cite=r.id, topics=(), sources=r.sources)
            for r in raw_chunks()
        )
        return Release(RAW_RELEASE, "", facts) if facts else None


def raw() -> RawChunks:
    return RawChunks()


def rules_for(release: Release) -> list[Rule]:
    """The arm's rules: raw chunks as they were cut, or the release's rules in corpus order."""
    if release.id == RAW_RELEASE:
        return [
            Rule(id=f.id, text=f.statement, citation=None, sources=f.sources) for f in release.facts
        ]
    return rules_from_release(release)


async def evaluate(arm: str, release: Release, run: GateRun) -> dict[str, Any]:
    """Score one arm: the rights agent on the split's cases, `run.runs` times."""
    cases = load_cases(run.split)
    rules = rules_for(release)
    name = str(getattr(run.client, "model", "model"))
    runs = [
        await run_rules(Arm(arm, release.id, rules), run.client, name, cases)
        for _ in range(run.runs)
    ]
    first = runs[0]
    passed = {
        s["case_id"]: all(o["passed"] for o in _by_case(runs, s["case_id"]))
        for s in first["scores"]
    }
    scores = [{**s, "passed": passed[s["case_id"]]} for s in first["scores"]]
    summary = {
        split: rate(
            sum(s["passed"] for s in scores if s["split"] == split),
            sum(1 for s in scores if s["split"] == split),
        )
        for split in ("tuning", "heldout")
    }
    print(f"knowledge: {arm}  release: {release.id}  runs: {run.runs}  {summary}")
    return {
        **first,
        "runs": run.runs,
        "summary": summary,
        "stopped_at": next((r["stopped_at"] for r in runs if r["stopped_at"]), None),
        "tokens": sum(r["tokens"] for r in runs),
        "scores": scores,
        "per_run": [r["scores"] for r in runs],
    }


def _by_case(runs: list[dict[str, Any]], case_id: str) -> list[dict[str, Any]]:
    return [s for r in runs for s in r["scores"] if s["case_id"] == case_id]
