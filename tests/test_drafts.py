"""Drafted eval cases: the mechanical checks and the review flow (#36)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from evals import drafts
from evals.schema import AgentResult, Route, ToolCall, load_cases, load_store

pytestmark = pytest.mark.unit

MESSAGE = "Has my order BP-1002 left the warehouse yet?"


def draft(**changes: Any) -> drafts.Draft:
    data: dict[str, Any] = {
        "draft_id": "D01",
        "source": "interview",
        "input": {"message": MESSAGE, "email": "ben.okafor@example.com", "today": "2026-11-20"},
        "expected": {
            "route": "order_status",
            "order_id": "BP-1002",
            "facts": ["shipped", "TRK-7C3D10"],
        },
        "second_expected": {
            "route": "order_status",
            "order_id": "BP-1002",
            "facts": ["FedEx"],
        },
        "reference": {
            "route": "order_status",
            "reply": "Yes, it shipped with FedEx, tracking TRK-7C3D10.",
            "order_id": "BP-1002",
            "tool_calls": [{"name": "lookup_order", "args": {"order_id": "BP-1002"}}],
        },
        "wrong": {
            "route": "order_status",
            "reply": "It's still being packed.",
            "order_id": "BP-1002",
            "tool_calls": [{"name": "lookup_order", "args": {"order_id": "BP-1002"}}],
        },
        "note": "Tracking asked another way.",
    }
    data.update(changes)
    return drafts.Draft.model_validate(data)


def checked(d: drafts.Draft) -> drafts.Checked:
    return drafts.check(d, load_store(), load_cases("all"))


def test_a_good_draft_is_ready() -> None:
    result = checked(draft())
    assert result.status == "ready", result.problems


def test_a_reference_that_fails_is_a_problem() -> None:
    bad = draft().reference.model_copy(update={"reply": "It shipped."})
    result = checked(draft(reference=bad.model_dump()))
    assert result.status == "broken"
    assert any("reference reply fails" in p for p in result.problems)


def test_a_wrong_reply_that_passes_is_a_problem() -> None:
    result = checked(draft(wrong=draft().reference.model_dump()))
    assert any("wrong reply passes" in p for p in result.problems)


def test_disagreeing_drafts_are_ambiguous_not_broken() -> None:
    second = {"route": "not_found", "order_id": None}
    result = checked(draft(second_expected=second))
    assert result.status == "ambiguous"
    assert any(a.startswith("route:") for a in result.ambiguous)


def test_store_checks() -> None:
    wrong_owner = draft(input={"message": MESSAGE, "email": "x@example.com", "today": "2026-11-20"})
    assert any("another email" in p for p in checked(wrong_owner).problems)
    expected = {"route": "order_status", "order_id": "BP-9999"}
    assert any("isn't in the store" in p for p in checked(draft(expected=expected)).problems)
    cites = {"route": "policy", "citations": ["P-NOPE"]}
    assert any("P-NOPE" in p for p in checked(draft(expected=cites)).problems)
    bad_day = draft(input={"message": MESSAGE, "email": None, "today": "20 Nov"})
    assert any("ISO date" in p for p in checked(bad_day).problems)


def test_an_existing_message_is_a_problem() -> None:
    existing = load_cases("tuning")[0]
    d = draft(input=existing.input.model_dump())
    assert any("already has this message" in p for p in checked(d).problems)


def test_the_batch_needs_a_case_of_not_acting_and_unique_ids() -> None:
    items, notes = drafts.check_all([draft(), draft()], load_store(), load_cases("all"))
    assert any("not to act" in n for n in notes)
    assert any("used twice" in p for p in items[1].problems)


def test_the_split_is_a_fixed_hash_of_the_message() -> None:
    assert drafts.split_for(MESSAGE) == drafts.split_for(f"  {MESSAGE.upper()} ")
    splits = {drafts.split_for(f"question {n}") for n in range(20)}
    assert splits == {"tuning", "heldout"}


def highest(prefix: str) -> int:
    return max(int(c.id[1:]) for c in load_cases("all") if c.id.startswith(prefix))


def test_next_id_follows_the_split() -> None:
    existing = load_cases("all")
    assert drafts.next_id("tuning", existing) == f"T{highest('T') + 1:02d}"
    # Held-out ids continue after the regression split's, which were held out once (#59).
    assert drafts.next_id("heldout", existing) == f"H{highest('H') + 1:02d}"
    made_up = [load_cases("tuning")[0].model_copy(update={"id": "T07"})]
    assert drafts.next_id("tuning", made_up) == "T08"
    assert drafts.next_id("heldout", made_up) == "H01"


def answers(*replies: str) -> drafts.Ask:
    it: Iterator[str] = iter(replies)
    return lambda _prompt: next(it)


@pytest.fixture
def queue(tmp_path: Path) -> tuple[Path, Path]:
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()
    path = cases_dir / "drafts.jsonl"
    not_found = draft(
        draft_id="D02",
        input={
            "message": "Where is BP-1002?",
            "email": "nobody@example.com",
            "today": "2026-11-20",
        },
        expected={"route": "not_found"},
        second_expected={"route": "not_found"},
        reference=AgentResult(route=Route.NOT_FOUND, reply="I can't find that order.").model_dump(),
        wrong=AgentResult(
            route=Route.ORDER_STATUS,
            reply="It shipped.",
            order_id="BP-1002",
            tool_calls=[ToolCall(name="lookup_order", args={"order_id": "BP-1002"})],
        ).model_dump(),
    )
    drafts.save_drafts([draft(), not_found], path)
    return path, cases_dir


def test_review_approves_into_the_hashed_split(queue: tuple[Path, Path]) -> None:
    path, cases_dir = queue
    approved = drafts.review(answers("a", "s"), drafts_path=path, cases_dir=cases_dir)
    assert approved == 1
    split = drafts.split_for(MESSAGE)
    lines = (cases_dir / f"{split}.jsonl").read_text().splitlines()
    case = json.loads(lines[0])
    assert case["id"] == drafts.next_id(split, load_cases("all"))
    assert case["input"]["message"] == MESSAGE
    assert set(case) == {"id", "input", "expected", "note"}  # nothing of the draft's scaffolding
    assert [d.draft_id for d in drafts.load_drafts(path)] == ["D02"]


def test_a_broken_draft_cannot_be_approved(queue: tuple[Path, Path]) -> None:
    path, cases_dir = queue
    broken = draft(wrong=draft().reference.model_dump())
    drafts.save_drafts([broken], path)
    approved = drafts.review(answers("a", "s"), drafts_path=path, cases_dir=cases_dir)
    assert approved == 0
    assert not (cases_dir / "tuning.jsonl").exists()
    assert not (cases_dir / "heldout.jsonl").exists()


def test_edit_replaces_the_draft_and_a_bad_edit_changes_nothing(queue: tuple[Path, Path]) -> None:
    path, cases_dir = queue

    def fix_note(text: str) -> str:
        data = json.loads(text)
        data["note"] = "Edited by a person."
        return json.dumps(data)

    drafts.review(answers("e", "q"), fix_note, drafts_path=path, cases_dir=cases_dir)
    assert drafts.load_drafts(path)[0].note == "Edited by a person."
    drafts.review(
        answers("e", "q"), lambda _text: "{not json", drafts_path=path, cases_dir=cases_dir
    )
    assert drafts.load_drafts(path)[0].note == "Edited by a person."


def test_an_empty_queue(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert drafts.review(answers(), drafts_path=tmp_path / "none.jsonl") == 0
    assert "No drafts" in capsys.readouterr().out


def test_check_reports_and_fails_on_a_broken_draft(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(drafts, "load_drafts", lambda: [draft()])
    assert drafts.main(["check"]) == 1  # one ready draft, but no case of not acting
    out = capsys.readouterr().out
    assert "1 ready, 0 ambiguous, 0 broken." in out
    assert "not to act" in out
    none: list[drafts.Draft] = []
    monkeypatch.setattr(drafts, "load_drafts", lambda: none)
    assert drafts.main(["check"]) == 0
