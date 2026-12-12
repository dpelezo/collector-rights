"""What the rights agent is shown, measured for free: no model call.

The agent can only cite a rule, and state a fact, that its retrieval put in front of it
(`RightsAgent.retrieve`, the top K by BM25 for the user's message). This measures that
for every case, through the agent's own retrieval:

- **citations shown**: for each expected citation group, whether a shown rule's citation
  covers it, the way the scorer checks a reply (`evals.rights.covers`). A guidance rule
  counts with the citations of the rules it explains, as the agent may cite them. The raw
  arm's chunks carry no citation, so this is release only.
- **facts shown**: for each expected fact, whether one of its spellings appears in the
  text of the shown rules (the scorer's text normalisation).

A miss here explains a failed reply before any model is involved: the rule wasn't shown.
A hit doesn't mean the reply will pass. Use it to compare knowledge or retrieval changes
on the tuning split; read the held-out numbers only, never choose by them.

    uv run python -m evals.retrieval --split tuning
    uv run python -m evals.retrieval --arm raw --split all --out .eval-runs/retrieval.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.rights import MemoryGaps, RightsAgent, Rule
from evals.rights import SPLITS, Case, load_cases, norm_citation, norm_text
from evals.rights import covers as covers_citation
from evals.rights_run import ARMS, rules_for
from evals.stats import rate


@dataclass(frozen=True)
class Shown:
    """What one case's retrieval showed: the misses, and how many groups it checked."""

    case_id: str
    rules: list[str]
    citations: int
    citations_missed: list[str] = field(default_factory=list[str])
    facts: int = 0
    facts_missed: list[str] = field(default_factory=list[str])


def shown(case: Case, rules: list[Rule], *, cited: bool = True) -> Shown:
    """Which of the case's expected citations and facts these shown rules contain."""
    cites = [c for r in rules for raw in r.cites if (c := norm_citation(raw))]
    missed_cites: list[str] = []
    groups = case.expected.citations if cited else []
    for group in groups:
        wanted = [w for w in (norm_citation(raw) for raw in group) if w]
        if not any(covers_citation(c, w) for c in cites for w in wanted):
            missed_cites.append(" or ".join(group))
    text = norm_text(" ".join(r.text for r in rules))
    missed_facts: list[str] = []
    for fact in case.expected.facts:
        spellings = [fact] if isinstance(fact, str) else fact
        if not any(norm_text(s) in text for s in spellings):
            missed_facts.append(" / ".join(spellings))
    return Shown(
        case_id=case.id,
        rules=[r.id for r in rules],
        citations=len(groups),
        citations_missed=missed_cites,
        facts=len(case.expected.facts),
        facts_missed=missed_facts,
    )


def split_of(case: Case) -> str:
    """The case's split, from its id, as `evals.rights_run` reads it."""
    return "heldout" if case.id.startswith("H") else "tuning"


class NoModel:
    """Retrieval never calls the model; answering with this one would fail loudly."""

    async def complete(self, *args: object, **kwargs: object) -> Any:
        del args, kwargs
        raise RuntimeError("evals.retrieval never answers, it only retrieves")


def measure(arm: str, release: str, rules: list[Rule], cases: list[Case]) -> dict[str, Any]:
    """Every case through the agent's own retrieval over these rules."""
    agent = RightsAgent(model=NoModel(), rules=rules, gaps=MemoryGaps(), release=release)
    results = [shown(c, agent.retrieve(c.message), cited=arm != "raw") for c in cases]
    summary: dict[str, dict[str, str]] = {}
    for split in SPLITS:
        ids = {c.id for c in cases if split_of(c) == split}
        if not ids:
            continue
        mine = [s for s in results if s.case_id in ids]
        cite_total = sum(s.citations for s in mine)
        fact_total = sum(s.facts for s in mine)
        summary[split] = {
            "citations": rate(cite_total - sum(len(s.citations_missed) for s in mine), cite_total)
            if cite_total
            else "n/a",
            "facts": rate(fact_total - sum(len(s.facts_missed) for s in mine), fact_total),
        }
    return {
        "arm": arm,
        "release": release,
        "k": agent.k,
        "rules": len(rules),
        "summary": summary,
        "cases": [s.__dict__ for s in results],
    }


def report(result: dict[str, Any]) -> str:
    lines = [f"{result['arm']} ({result['release']}, {result['rules']} rules, top {result['k']})"]
    for split, numbers in result["summary"].items():
        lines.append(f"  {split}: citations shown {numbers['citations']}")
        lines.append(f"  {' ' * len(split)}  facts shown     {numbers['facts']}")
    for case in result["cases"]:
        missed = [f"citation {c}" for c in case["citations_missed"]]
        missed += [f"fact {f}" for f in case["facts_missed"]]
        if missed:
            lines.append(f"  {case['case_id']}: not shown: {'; '.join(missed)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.retrieval", description=__doc__)
    parser.add_argument("--arm", choices=ARMS, default="release")
    parser.add_argument("--split", default="tuning", choices=["all", "tuning", "heldout"])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    release, rules = asyncio.run(rules_for(args.arm))
    result = measure(args.arm, release, rules, load_cases(args.split))
    print(report(result))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
