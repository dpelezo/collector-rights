"""What the agent is shown (evals.retrieval): free, no model call."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.rights import Rule
from evals import retrieval
from evals.rights import Case

pytestmark = pytest.mark.unit


def case(case_id: str = "T90", **expected: object) -> Case:
    return Case.model_validate(
        {
            "id": case_id,
            "message": "Can a collector sue me on a time-barred debt?",
            "expected": {"route": "rule", "citations": [], "facts": [], **expected},
            "note": "test",
        }
    )


RULE = Rule(
    id="r1",
    text="A debt collector must not bring a legal action on a time-barred debt.",
    citation="12 CFR 1006.26(b)",
)
GUIDE = Rule(id="g1", text="You can sue a collector.", explained=("12 CFR 1006.30(a)(1)",))


def test_a_shown_citation_covers_the_expected_one_like_the_scorer() -> None:
    wanted = case(citations=[["12 CFR 1006.26"], ["12 CFR 1006.30(a)"]])
    got = retrieval.shown(wanted, [RULE, GUIDE])
    # (b) covers the section; the guidance rule counts with the rule it explains.
    assert (got.citations, got.citations_missed) == (2, [])


def test_a_parent_citation_does_not_cover_a_more_specific_one() -> None:
    wanted = case(citations=[["12 CFR 1006.26(b)(1)", "15 U.S.C. 1692e(5)"]])
    got = retrieval.shown(wanted, [RULE])
    assert got.citations_missed == ["12 CFR 1006.26(b)(1) or 15 U.S.C. 1692e(5)"]


def test_facts_are_found_in_the_shown_text_with_the_scorers_normalisation() -> None:
    wanted = case(facts=[["Legal action", "lawsuit"], "statute of limitations"])
    got = retrieval.shown(wanted, [RULE])
    assert got.facts == 2
    assert got.facts_missed == ["statute of limitations"]


def test_raw_chunks_are_not_checked_for_citations() -> None:
    wanted = case(citations=[["12 CFR 1006.26(b)"]], facts=["legal action"])
    got = retrieval.shown(wanted, [Rule(id="c1", text="no legal action")], cited=False)
    assert (got.citations, got.citations_missed, got.facts_missed) == (0, [], [])


def test_measure_uses_the_agents_own_retrieval_and_splits_by_id() -> None:
    cases = [
        case("T90", citations=[["12 CFR 1006.26(b)"]]),
        case("H90", facts=["opt out"]),
    ]
    noise = [Rule(id=f"n{i}", text=f"unrelated text number {i}") for i in range(3)]
    result = retrieval.measure("release", "r-test", [RULE, *noise], cases)
    assert result["k"] == 12
    assert result["cases"][0]["rules"] == ["r1"]  # only rules with a positive BM25 score
    assert result["summary"]["tuning"]["citations"].startswith("1/1 ")
    assert result["summary"]["heldout"] == {
        "citations": "n/a",
        "facts": result["summary"]["heldout"]["facts"],
    }
    assert result["summary"]["heldout"]["facts"].startswith("0/1 ")
    assert "H90: not shown: fact opt out" in retrieval.report(result)


def test_the_model_is_never_called() -> None:
    with pytest.raises(RuntimeError, match="never answers"):
        asyncio.run(retrieval.NoModel().complete([]))


def test_the_command_line_measures_the_current_release(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "retrieval.json"
    assert retrieval.main(["--split", "tuning", "--out", str(out)]) == 0
    saved = json.loads(out.read_text())
    assert saved["arm"] == "release"
    assert {c["case_id"][0] for c in saved["cases"]} == {"T"}
    assert "citations shown" in capsys.readouterr().out
