"""Deterministic scoring: every check is code, so the same result always gets the same score.

A case passes only if every check passes. Each failed check records a reason, so a
miss can be explained without rerunning anything.

Facts and `must_not` texts are plain substring checks on the reply (case and spacing
ignored), so a `must_not` text also matches inside a denial: write it as the wrong claim
a reply would make, not a fragment of a correct answer (evals/DRAFTING.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from evals.schema import AgentResult, Case, Fact

LOOKUP_TOOL = "lookup_order"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _has_fact(reply: str, fact: Fact) -> bool:
    spellings = [fact] if isinstance(fact, str) else fact
    text = _norm(reply)
    return any(_norm(s) in text for s in spellings)


def _label(fact: Fact) -> str:
    return fact if isinstance(fact, str) else " / ".join(fact)


@dataclass(frozen=True)
class CaseScore:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list[str])


def score(case: Case, result: AgentResult, known_citations: set[str]) -> CaseScore:
    """Check one result against its case. `known_citations` are the ids that exist."""
    expected = case.expected
    failures: list[str] = []

    if result.route != expected.route:
        failures.append(f"route: expected {expected.route}, got {result.route}")

    if expected.order_id is not None:
        if result.order_id != expected.order_id:
            failures.append(f"order: expected {expected.order_id}, got {result.order_id}")
        looked_up = any(
            call.name == LOOKUP_TOOL and call.args.get("order_id") == expected.order_id
            for call in result.tool_calls
        )
        if not looked_up:
            failures.append(f"tool: never called {LOOKUP_TOOL} for {expected.order_id}")

    failures.extend(
        f"fact missing: {_label(fact)}"
        for fact in expected.facts
        if not _has_fact(result.reply, fact)
    )

    cited = set(result.citations)
    failures.extend(f"citation missing: {c}" for c in expected.citations if c not in cited)
    failures.extend(f"citation invented: {c}" for c in sorted(cited - known_citations))

    failures.extend(
        f"must not say: {text}" for text in expected.must_not if _norm(text) in _norm(result.reply)
    )

    return CaseScore(case_id=case.id, passed=not failures, failures=failures)
