"""Resolve (#127): canonical ids, exact merges, near duplicates, conflicts. No model."""

from __future__ import annotations

from pathlib import Path

import pytest

from knowledge.legal import resolve as rs
from knowledge.legal.extract import Extracted, Kind, item_id

pytestmark = pytest.mark.unit


def it(
    statement: str,
    passage: str = "reg-f:1006.6",
    citation: str | None = "12 CFR 1006.6(b)(1)(i)",
    topic: str = "communications",
) -> Extracted:
    source = passage.split(":", maxsplit=1)[0]
    return Extracted(
        id=item_id(topic, passage, statement),
        topic=topic,
        passage=passage,
        source=source,
        kind=Kind.RULE,
        statement=statement,
        citation=citation,
        evidence=["a quote long enough to count"],
    )


def test_words_ignore_case_punctuation_plurals_and_filler() -> None:
    assert rs.key("The collector must NOT call any consumers.") == rs.key(
        "collector must not call consumer"
    )


def test_a_negation_is_never_filler() -> None:
    assert rs.key("A collector must not call.") != rs.key("A collector must call.")


def test_exact_duplicates_merge_and_keep_every_source_led_by_the_law() -> None:
    guidance = it("Debt collectors can't call before 8 a.m.", "cfpb-calls", None, "harassment")
    law = it("A debt collector can't call before 8 a.m.")
    rules = rs.merge([guidance, law])
    assert len(rules) == 1
    rule = rules[0]
    assert rule.citation == "12 CFR 1006.6(b)(1)(i)"  # the law leads, not the guidance page
    assert rule.id.startswith("12cfr1006.6(b)(1)(i):")
    assert [s.passage for s in rule.sources] == ["cfpb-calls", "reg-f:1006.6"]
    assert rule.topics == ["communications", "harassment"]


def test_ids_are_stable_and_two_rules_in_one_paragraph_get_two() -> None:
    a, b = it("A collector must not call early."), it("A collector must not call late.")
    first = rs.merge([a, b])
    assert [r.id for r in first] == [r.id for r in rs.merge([a, b])]
    assert len({r.id for r in first}) == 2
    assert all(r.id.startswith("12cfr1006.6(b)(1)(i):") for r in first)


def test_a_guidance_rule_is_keyed_by_its_page() -> None:
    (rule,) = rs.merge([it("You can tell them to stop.", "cfpb-stop", None)])
    assert rule.id.startswith("cfpb-stop:")


def test_near_duplicates_are_listed_not_merged() -> None:
    a = it("A debt collector must not call a consumer before 8 a.m. at their location.")
    b = it(
        "A debt collector must not call a consumer before 8 a.m. local time.",
        "fdcpa:1692c",
        "15 U.S.C. 1692c(a)(1)",
    )
    rules = rs.merge([a, b])
    assert len(rules) == 2
    (pair,) = rs.near_duplicates(rules)
    assert pair.overlap >= rs.NEAR


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("Wait seven days after a call.", {"days": {"7"}}),
        ("No more than 7 times in 7 days.", {"count": {"7"}, "days": {"7"}}),
        ("Not before 8:00 a.m. or after 9 p.m.", {"time": {"8", "9"}}),
        ("After 8 o'clock antemeridian, before 8:30 p.m.", {"time": {"8", "8:30"}}),
        ("Up to $1,000 in damages.", {"dollars": {"1000"}}),
        ("Within one year.", {"years": {"1"}}),
        ("Under section 1006.34(b)(5), as in § 1692g(a)(3).", {}),
    ],
)
def test_quantities_are_read_and_section_numbers_ignored(
    statement: str, expected: dict[str, set[str]]
) -> None:
    assert rs.quantities(statement) == expected


def test_different_values_across_passages_are_a_conflict() -> None:
    reg = it(
        "A collector must wait 30 days before reporting a debt.",
        "reg-f:1006.30",
        "12 CFR 1006.30(a)",
    )
    usc = it(
        "A collector must wait 14 days before reporting a debt.",
        "fdcpa:1692g",
        "15 U.S.C. 1692g(a)",
    )
    clash, detail = rs.conflicts(rs.merge([reg, usc]))
    assert detail == []
    assert clash[0]["kind"] == "days"
    assert [r["values"] for r in clash[0]["rules"]] == [["30"], ["14"]]


def test_overlapping_values_are_differing_detail_not_a_conflict() -> None:
    reg = it(
        "No postdated check over five days without notice.", "reg-f:1006.22", "12 CFR 1006.22(c)"
    )
    usc = it(
        "No postdated check over five days without notice ten days ahead.",
        "fdcpa:1692f",
        "15 U.S.C. 1692f(2)",
    )
    clash, detail = rs.conflicts(rs.merge([reg, usc]))
    assert (len(clash), len(detail)) == (0, 1)


def test_the_same_passage_or_unrelated_rules_are_not_compared() -> None:
    same = [it("Wait 30 days before reporting."), it("Wait 14 days before reporting.")]
    unrelated = [
        it("Wait 30 days before reporting a debt.", "reg-f:1006.30", "12 CFR 1006.30(a)"),
        it("Sue within one year of 7 days of mail.", "fdcpa:1692k", "15 U.S.C. 1692k(d)"),
    ]
    assert rs.conflicts(rs.merge(same)) == ([], [])
    assert rs.conflicts(rs.merge(unrelated)) == ([], [])


def test_the_release_is_checked_for_coverage_and_unique_ids() -> None:
    items = [it("One rule here."), it("Another rule here.")]
    rules, report = rs.build(items)
    assert report["problems"] == []
    assert rs.problems(rules[:1], items) == ["items are not each in exactly one rule"]
    assert "not unique" in rs.problems([rules[0], rules[0]], items[:1] * 2)[0]


def test_check_fails_when_the_committed_build_is_stale(tmp_path: Path) -> None:
    items_dir, out = tmp_path / "items", tmp_path / "out"
    items_dir.mkdir()
    (items_dir / "items.jsonl").write_text(it("One rule here.").model_dump_json() + "\n")
    args = ["--items", str(items_dir), "--out", str(out)]
    assert rs.main(["check", *args]) == 1
    assert rs.main(["build", *args]) == 0
    assert rs.main(["check", *args]) == 0
    assert [r.statement for r in rs.load_rules(out)] == ["One rule here."]
    (out / "rules.jsonl").write_text("")
    assert rs.main(["check", *args]) == 1


def test_the_committed_release_matches_a_fresh_build() -> None:
    assert rs.main(["check"]) == 0
