"""The collector-rights eval (#123): citations, the scorer, grounding and the review flow."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from evals import rights
from evals.drafts import split_for

pytestmark = pytest.mark.unit

RULE = rights.Route.RULE
TIMES = (
    "a time before 8:00 a.m. and after 9:00 p.m. local time at the consumer's location"
    " is inconvenient"
)


def case(**changes: object) -> rights.Case:
    data: dict[str, object] = {
        "id": "T01",
        "message": "Can a collector call me at 7 a.m.?",
        "expected": {
            "route": "rule",
            "citations": [["12 CFR 1006.6(b)(1)(i)", "15 U.S.C. 1692c(a)(1)"]],
            "facts": [["8:00 a.m.", "8 a.m."]],
            "must_not": ["that's allowed"],
        },
        "evidence": [{"source": "reg-f", "quote": TIMES}],
        "note": "n",
    }
    data.update(changes)
    return rights.Case.model_validate(data)


def reply(text: str, *citations: str, route: rights.Route = RULE) -> rights.Reply:
    return rights.Reply(route=route, reply=text, citations=list(citations))


@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("12 CFR 1006.6(b)(1)(i)", "12cfr1006.6(b)(1)(i)"),
        ("§ 1006.6(b)(1)(i)", "12cfr1006.6(b)(1)(i)"),
        ("12 C.F.R. § 1006.6(b)(1)(i)", "12cfr1006.6(b)(1)(i)"),
        ("15 U.S.C. 1692c(a)(1)", "15usc1692c(a)(1)"),
        ("15 USC §1692c(a)(1)", "15usc1692c(a)(1)"),
        ("comment 6(b)(1)-2", "comment6(b)(1)-2"),
        ("comment 6(b)(1)(i)-1", "comment6(b)(1)(i)-1"),
        ("Comment 6(d)(4)(ii)(C)-1", "comment6(d)(4)(ii)(c)-1"),
        ("comment 34(d)(3)(iv)(A)-1", "comment34(d)(3)(iv)(a)-1"),
        ("the FDCPA", None),
    ],
)
def test_citations_are_matched_by_meaning(raw: str, canonical: str | None) -> None:
    assert rights.norm_citation(raw) == canonical


def test_covers_means_the_same_or_more_specific() -> None:
    assert rights.covers("12cfr1006.6(b)(1)(i)", "12cfr1006.6(b)(1)")
    assert not rights.covers("12cfr1006.6(b)", "12cfr1006.6(b)(1)")
    assert not rights.covers("12cfr1006.60", "12cfr1006.6")  # 1006.6 isn't a prefix of 1006.60


def test_a_right_reply_passes_with_either_citation() -> None:
    for cited in ("§ 1006.6(b)(1)(i)", "15 U.S.C. 1692c(a)(1)"):
        result = rights.score(case(), reply("Not before 8 a.m. your time.", cited))
        assert result.passed, result.failures


def test_each_check_names_its_failure() -> None:
    result = rights.score(
        case(),
        reply("Sure, that's allowed.", "12 CFR 1006.99", "the FDCPA", route=rights.Route.REFER),
    )
    assert not result.passed
    joined = " | ".join(result.failures)
    for part in (
        "route:",
        "citation missing",
        "citation invented: 12cfr1006.99",
        "unreadable",
        "fact missing",
        "must not say",
    ):
        assert part in joined


def test_grounding_rejects_what_the_sources_dont_say() -> None:
    bad = case(
        evidence=[{"source": "reg-f", "quote": "a time before 7:00 a.m. is inconvenient"}],
        expected={"route": "rule", "citations": [["12 CFR 1006.77"]], "facts": ["7 a.m."]},
    )
    problems = rights.grounding(bad.expected, bad.evidence)
    assert any("evidence not found" in p for p in problems)
    assert any("citation not in the sources: 12 CFR 1006.77" in p for p in problems)
    assert any("fact not in the evidence: 7 a.m." in p for p in problems)


def test_a_refer_case_must_point_to_a_lawyer() -> None:
    refer = case(expected={"route": "refer", "facts": [["8:00 a.m."]]})
    assert any(
        "attorney or legal aid" in p for p in rights.grounding(refer.expected, refer.evidence)
    )


def draft(message: str = "Can a collector call me at 7 a.m. on a Monday?") -> rights.Draft:
    base = case()
    return rights.Draft(
        draft_id="D01",
        source="interview",
        message=message,
        expected=base.expected,
        evidence=base.evidence,
        reference=reply("No, not before 8:00 a.m.", "12 CFR 1006.6(b)(1)(i)"),
        wrong=reply("Yes, that's allowed.", "12 CFR 1006.6(b)(1)(i)"),
        note="n",
    )


def answers(*replies: str) -> rights.Ask:
    it: Iterator[str] = iter(replies)
    return lambda _prompt: next(it)


def test_review_approves_into_the_hashed_split(tmp_path: Path) -> None:
    path, cases_dir = tmp_path / "drafts.jsonl", tmp_path / "cases"
    rights.save_drafts([draft(), draft("Can a collector call me at 6 a.m. on a Monday?")], path)
    approved = rights.review(answers("a", "s"), drafts_path=path, cases_dir=cases_dir)
    assert approved == 1
    split = split_for(draft().message)
    saved = json.loads((cases_dir / f"{split}.jsonl").read_text().splitlines()[0])
    assert saved["id"] == ("T01" if split == "tuning" else "H01")
    assert set(saved) == {"id", "message", "expected", "evidence", "note"}
    assert len(rights.load_drafts(path)) == 1


def test_a_broken_draft_cannot_be_approved(tmp_path: Path) -> None:
    broken = draft().model_copy(update={"wrong": draft().reference})
    path = tmp_path / "drafts.jsonl"
    rights.save_drafts([broken], path)
    assert rights.review(answers("a", "q"), drafts_path=path, cases_dir=tmp_path) == 0
    assert rights.load_cases("all", tmp_path) == []


def test_every_draft_and_case_in_the_repo_is_grounded() -> None:
    existing = rights.load_cases("all")
    for item in rights.load_drafts():
        assert rights.check(item, existing).problems == [], item.draft_id
    for approved in existing:
        assert rights.grounding(approved.expected, approved.evidence) == [], approved.id
