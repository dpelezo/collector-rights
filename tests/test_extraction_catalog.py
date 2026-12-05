"""The extraction catalog: drafts are checked in code, a person approves, a hash splits."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals import extraction as cat
from evals.drafts import split_for

pytestmark = pytest.mark.unit

QUOTE = "Not state that the consumer owes any debt"


def draft(**changes: object) -> cat.Draft:
    base: dict[str, object] = {
        "draft_id": "K01",
        "topic": "location",
        "passage": "reg-f:1006.10",
        "citation": "12 CFR 1006.10(b)(2)",
        "statement": "When looking for a consumer, a collector must not say they owe a debt.",
        "evidence": [QUOTE],
    }
    return cat.Draft.model_validate({**base, **changes})


def test_a_good_draft_has_no_problems() -> None:
    assert cat.problems(draft(), []) == []


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"topic": "nope"}, "unknown topic"),
        ({"passage": "fdcpa:1692c"}, "isn't read by topic"),
        ({"evidence": ["a sentence the passage never says at all"]}, "quote not in"),
        ({"evidence": ["owes any debt"]}, "quote too short"),
        ({"citation": None}, "citation missing"),
        ({"citation": "12 CFR 1006.6(b)"}, "outside 1006.10"),
        ({"citation": "comment 10(b)(2)-1"}, ""),  # commentary of the same section is fine
    ],
)
def test_problems_are_found_in_code(changes: dict[str, object], problem: str) -> None:
    found = cat.problems(draft(**changes), [])
    if problem:
        assert any(problem in p for p in found), found
    else:
        assert found == []


def test_a_guidance_entry_has_no_citation() -> None:
    stop = "Keep in mind, though, that you could still owe the debt."
    ok = draft(topic="communications", passage="cfpb-stop", citation=None, evidence=[stop])
    assert cat.problems(ok, []) == []
    cited = ok.model_copy(update={"citation": "15 U.S.C. 1692c(c)"})
    assert cat.problems(cited, []) == ["a guidance entry has no citation"]


def test_a_repeated_statement_is_refused() -> None:
    assert "already in the catalog" in cat.problems(draft(), [draft()])[0]


def test_approval_lets_the_hash_choose_the_split_and_numbers_entries(tmp_path: Path) -> None:
    first = cat.approve(draft(), tmp_path)
    split = split_for(draft().statement)
    assert first.id == f"{cat.PREFIX[split]}01"
    second = cat.approve(draft(statement=draft().statement + " Again."), tmp_path)
    assert {e.id for e in cat.load_entries("all", tmp_path)} == {first.id, second.id}
    assert len({first.id, second.id}) == 2


def test_review_approves_skips_and_saves(tmp_path: Path) -> None:
    drafts_path = tmp_path / "drafts.jsonl"
    broken = draft(
        draft_id="K02", statement="Broken one.", evidence=["not in the passage, not at all"]
    )
    cat.save_drafts([draft(), broken], drafts_path)
    answers = iter(["a", "s"])
    approved = cat.review(lambda _: next(answers), drafts_path=drafts_path, folder=tmp_path)
    assert approved == 1
    assert [d.draft_id for d in cat.load_drafts(drafts_path)] == ["K02"]
    assert len(cat.load_entries("all", tmp_path)) == 1


def test_a_broken_draft_cant_be_approved(tmp_path: Path) -> None:
    drafts_path = tmp_path / "drafts.jsonl"
    cat.save_drafts([draft(evidence=["not in the passage, not at all"])], drafts_path)
    answers = iter(["a", "q"])
    assert cat.review(lambda _: next(answers), drafts_path=drafts_path, folder=tmp_path) == 0


def test_review_edits_a_draft(tmp_path: Path) -> None:
    drafts_path = tmp_path / "drafts.jsonl"
    cat.save_drafts([draft()], drafts_path)

    def edit(text: str) -> str:
        data = json.loads(text)
        data["statement"] = "Edited by the owner."
        return json.dumps(data)

    answers = iter(["e", "q"])
    cat.review(lambda _: next(answers), edit, drafts_path, tmp_path)
    assert cat.load_drafts(drafts_path)[0].statement == "Edited by the owner."


def test_check_all_counts_and_flags(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drafts_path = tmp_path / "drafts.jsonl"
    cat.save_drafts([draft(), draft(draft_id="K02", topic="nope")], drafts_path)
    assert cat.check_all(drafts_path, tmp_path) == 1
    assert "1 broken" in capsys.readouterr().out


def test_every_draft_and_entry_in_the_repo_is_grounded() -> None:
    assert cat.check_all() == 0
