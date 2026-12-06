"""Extraction recall: evidence matches in code, a judge for the rest, hand-label checks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals import recall as r
from evals.extraction import Entry
from knowledge.extract import Extracted, Kind, item_id

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

NOT_OWE = "Not state that the consumer owes any debt"
ONCE = (
    "must not communicate more than once with such person unless requested to do so by such person"
)


def entry(eid: str = "CT01", quote: str = NOT_OWE, **changes: object) -> Entry:
    base: dict[str, object] = {
        "id": eid,
        "topic": "location",
        "passage": "reg-f:1006.10",
        "citation": "12 CFR 1006.10(b)(2)",
        "statement": "A collector looking for you must not say you owe a debt.",
        "evidence": [quote],
    }
    return Entry.model_validate({**base, **changes})


def item(
    statement: str, quote: str, passage: str = "reg-f:1006.10", topic: str = "location"
) -> Extracted:
    return Extracted(
        id=item_id(topic, passage, statement),
        topic=topic,
        passage=passage,
        source=passage.split(":", maxsplit=1)[0],
        kind=Kind.RULE,
        statement=statement,
        citation="12 CFR 1006.10(b)",
        evidence=[quote],
    )


def answers(*replies: str) -> tuple[r.Complete, list[str]]:
    queue, prompts = list(replies), list[str]()

    async def complete(prompt: str) -> str:
        prompts.append(prompt)
        return queue.pop(0)

    return complete, prompts


async def test_an_item_quoting_the_same_words_matches_without_the_judge() -> None:
    complete, prompts = answers()
    found = item(
        "Don't tell third parties about the debt.", "state that the consumer owes any debt"
    )
    m = await r.match(entry(), [found], complete)
    assert (m.item, m.how, prompts) == (found.id, "evidence", [])


async def test_a_short_overlap_isnt_enough_and_goes_to_the_judge() -> None:
    other = item("Contact a third party once.", ONCE)
    complete, prompts = answers("NONE")
    m = await r.match(entry(), [other], complete)
    assert (m.found, m.how) == (False, "judge")
    assert "1. Contact a third party once." in prompts[0]


async def test_items_from_another_passage_are_not_candidates() -> None:
    elsewhere = item("Same rule, other law.", NOT_OWE, passage="fdcpa:1692b")
    complete, prompts = answers()
    m = await r.match(entry(), [elsewhere], complete)
    assert (m.found, m.how, prompts) == (False, "none", [])


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("2", 2),
        (" 1. ", 1),
        ("NONE", None),
        ("none.", None),
        ("7", "unreadable"),
        ("maybe 1", "unreadable"),
    ],
)
def test_judge_answers_are_parsed_strictly(answer: str, expected: int | str | None) -> None:
    assert r.parse(answer, 3) == expected


async def test_an_unreadable_answer_is_not_a_match() -> None:
    complete, _ = answers("I think the second")
    m = await r.match(entry(), [item("x" * 12, ONCE)], complete)
    assert (m.found, m.how) == (False, "unreadable")


async def test_a_topic_with_no_items_misses_without_a_call() -> None:
    complete, prompts = answers()
    m = await r.match(entry(), [item("Other topic.", ONCE, topic="harassment")], complete)
    assert (m.how, prompts) == ("none", [])


async def test_summary_reports_recall_per_split_with_intervals() -> None:
    complete, _ = answers("NONE")
    matches = await r.score(
        [entry(), entry("CH01", ONCE, statement="Once only.")],
        [item("Don't say they owe.", NOT_OWE)],
        complete,
    )
    text = r.summary(matches, valid=False)
    assert text.startswith("PROVISIONAL")
    assert "recall tuning: 1/1" in text
    assert "recall heldout: 0/1" in text
    assert "95% CI" in text
    assert "missed (tuning only): none" in text
    assert "PROVISIONAL" not in r.summary(matches, valid=True)


async def test_the_judge_check_compares_with_hand_labels() -> None:
    a = item("Don't say they owe.", NOT_OWE)
    labels = [r.Label(entry="CT01", item=a.id), r.Label(entry="CH01", item=None)]
    entries = [entry(), entry("CH01", ONCE, statement="Once only.")]
    complete, _ = answers("1", "1")
    result = await r.check_judge(labels, entries, [a], complete)
    assert (result.agreed, result.total) == (1, 2)
    assert result.disagreements == [f"CH01: label None, judge {a.id}"]
    assert not result.passed  # fewer than MIN_LABELS


def test_agreement_needs_enough_labels_and_ninety_percent() -> None:
    assert r.Agreement(24, 24, []).passed
    assert r.Agreement(22, 24, []).passed is (22 >= 0.9 * 24)
    assert not r.Agreement(23, 23, []).passed


def test_a_judge_check_is_tied_to_its_labels_and_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = item("Don't say they owe.", NOT_OWE)
    labels = [r.Label(entry="CT01", item=a.id)]
    record = tmp_path / "judge_check.json"
    monkeypatch.setattr(r, "JUDGE_CHECK", record)
    assert not r.judge_is_valid("chat:x", labels, [a])
    record.write_text(
        json.dumps({"judge": "chat:x", "passed": True, "labels_hash": r.labels_hash(labels, [a])})
    )
    assert r.judge_is_valid("chat:x", labels, [a])
    assert not r.judge_is_valid("chat:y", labels, [a])
    assert not r.judge_is_valid("chat:x", [*labels, r.Label(entry="CH01", item=None)], [a])


def test_labelling_saves_answers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a = item("Don't say they owe.", NOT_OWE)
    monkeypatch.setattr(
        r, "load_entries", lambda: [entry(), entry("CH01", ONCE, statement="Once only.")]
    )

    def items(_: Path) -> list[Extracted]:
        return [a]

    monkeypatch.setattr(r, "load_items", items)
    path = tmp_path / "labels.jsonl"
    replies = iter(["1", "n"])
    assert r.label(lambda _: next(replies), path=path) == 2
    assert [(lb.entry, lb.item) for lb in r.load_labels(path)] == [("CT01", a.id), ("CH01", None)]
    assert r.label(lambda _: "q", path=path) == 0  # already labelled entries aren't asked again


def test_the_judge_must_differ_from_the_extraction_model(tmp_path: Path) -> None:
    (tmp_path / "report.json").write_text(json.dumps({"model": "z-ai/glm-5.2"}))
    with pytest.raises(SystemExit):
        r.main(["score", "--judge", "chat:z-ai/glm-5.2", "--out", str(tmp_path)])
