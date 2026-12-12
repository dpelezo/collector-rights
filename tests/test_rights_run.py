"""The before/after eval runner (#130): both arms, scoring, budget. Scripted model only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.llm import BudgetExceededError, Reply
from evals import rights_run as rr
from evals.rights import load_cases
from tests.fakes import ScriptedModel, text

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

T01 = next(c for c in load_cases("tuning") if c.id == "T01")
RIGHT = {
    "route": "rule",
    "reply": "No. Calls before 8 a.m. your local time are presumed inconvenient.",
    "used": [],
    "citations": ["12 CFR 1006.6(b)(1)(i)"],
}


def said(**fields: Any) -> Reply:
    return text(json.dumps(RIGHT | fields))


def test_raw_chunks_cover_every_source_without_citations() -> None:
    chunks = rr.raw_chunks()
    assert {c.sources[0] for c in chunks} == {
        "reg-f",
        "fdcpa",
        "cfpb-calls",
        "cfpb-dispute",
        "cfpb-stop",
        "cfpb-validation",
    }
    assert all(c.citation is None for c in chunks)
    assert len({c.id for c in chunks}) == len(chunks)
    assert max(len(c.text) for c in chunks) < 3 * rr.CHUNK  # one long sentence can overrun


async def test_the_release_arm_reads_the_published_release() -> None:
    from knowledge.blocks import read_blocks  # noqa: PLC0415

    release, rules = await rr.release_rules()
    assert release.startswith("r")
    assert len(rules) == len(
        read_blocks(Path(__file__).resolve().parents[1] / "knowledge" / "published")
    )
    assert all(r.text for r in rules)


@pytest.mark.parametrize("arm", rr.ARMS)
async def test_a_right_reply_passes_and_a_wrong_route_fails(arm: str) -> None:
    result = await rr.run(arm, ScriptedModel(said(), said(route="refer")), "m", [T01, T01])
    assert [s["passed"] for s in result["scores"]] == [True, False]
    assert "route: expected rule, got refer" in result["scores"][1]["failures"][0]
    assert result["summary"]["tuning"].startswith("1/2")
    assert result["arm"] == arm
    assert result["runs"] == 1


async def test_an_unreadable_reply_fails() -> None:
    result = await rr.run("release", ScriptedModel(text("not json")), "m", [T01])
    assert result["scores"][0]["passed"] is False
    assert "unreadable reply" in result["scores"][0]["failures"][0]


async def test_gaps_are_reported_with_the_results() -> None:
    model = ScriptedModel(said(route="refer", gap="State law on garnishment"))
    result = await rr.run("release", model, "m", [T01])
    assert result["gaps"] == [{"finding": "State law on garnishment", "count": 1}]


class Spent(ScriptedModel):
    async def complete(self, messages: list[dict[str, Any]], *args: Any, **kwargs: Any) -> Reply:
        if self.requests:
            raise BudgetExceededError("budget spent")
        return await super().complete(messages, *args, **kwargs)


async def test_a_spent_budget_stops_the_run_and_says_where() -> None:
    held = next(c for c in load_cases("heldout"))
    result = await rr.run("release", Spent(said()), "m", [T01, held])
    assert result["stopped_at"] == held.id
    assert [s["case_id"] for s in result["scores"]] == ["T01"]


async def test_the_output_works_with_compare() -> None:
    from evals.compare import compare  # noqa: PLC0415

    before = await rr.run("raw", ScriptedModel(said(route="refer")), "m", [T01])
    after = await rr.run("release", ScriptedModel(said()), "m", [T01])
    report, same = compare(before, after)
    assert same
    assert "fixed:  1  T01" in report
