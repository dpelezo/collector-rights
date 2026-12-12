"""Knowledge blocks (#128): Markdown files, review by moving to published, releases."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from knowledge import blocks as kb
from knowledge.extract import Kind

pytestmark = pytest.mark.unit

QUOTE = "Not state that the consumer owes any debt"


def block(rule_id: str = "12cfr1006.10(b)(2):abc123", **changes: object) -> kb.Block:
    base: dict[str, object] = {
        "id": rule_id,
        "cite": "12 CFR 1006.10(b)(2)",
        "topics": ["location"],
        "sources": [{"source": "reg-f:1006.10", "evidence": [QUOTE]}],
        "fields": {"kind": Kind.RULE.value, "source_citations": ["12 CFR 1006.10(b)(2)"]},
        "statement": "A collector looking for you must not say you owe a debt.",
    }
    return kb.Block.model_validate({**base, **changes})


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for i, topic in enumerate(["location", "location", "remedies"]):
        b = block(f"12cfr1006.10(b)(2):abc12{i}", topics=[topic])
        kb.write_blocks([b], tmp_path / "draft")
    return tmp_path


def test_a_block_round_trips_through_markdown() -> None:
    b = block(related=["15usc1692b(2):ffffff"], eval_cases=["T03"])
    text = kb.render(b)
    assert text.startswith("---\nid: 12cfr1006.10(b)(2):abc123\n")
    assert text.endswith("---\nA collector looking for you must not say you owe a debt.\n")
    assert "approved" not in text  # a draft has no approval
    assert kb.parse(text) == b


def test_a_guidance_block_has_no_citation() -> None:
    b = block(
        "cfpb-stop:abcdef",
        cite=None,
        sources=[{"source": "cfpb-stop", "evidence": [QUOTE]}],
        fields={"kind": Kind.ACTION.value},
    )
    assert "cite" not in kb.render(b)
    assert "source_citations" not in kb.render(b)
    assert kb.parse(kb.render(b)).cite is None
    assert kb.parse(kb.render(b)).kind is Kind.ACTION


def test_file_names_come_from_ids_as_the_recipe_names_them() -> None:
    assert kb.file_stem("12cfr1006.14(b)(2)(i)(a):78b0f7") == "12cfr1006.14-b-2-i-a-78b0f7"
    assert kb.file_stem("comment6(b)(1)-1:aa") == "comment6-b-1--1-aa"  # ")" then "-"
    assert block("12cfr1006.14(a):413e19").filename == "12cfr1006.14-a-413e19.md"


def test_corpus_order_is_the_order_of_the_old_file_names() -> None:
    """Retrieval breaks ties by corpus order; every eval run used the old file-name order."""
    assert kb.legacy_slug("12cfr1006.14(b)(2)(i)(a):78b0f7") == "12cfr1006.14-b-2-i-a--78b0f7"
    rows = [
        block("12cfr1006.6(b)(1):5fc219", topics=["communications"]).data(),
        block("12cfr1006.18(a):000001", topics=["communications"]).data(),
        block("12cfr1006.1(c)(1):15c461", topics=["definitions"]).data(),
        block("12cfr1006.10(b)(2):abc123", topics=["communications"]).data(),
    ]
    ordered = [r["id"] for r in kb.corpus_order(rows)]
    assert ordered == [
        "12cfr1006.10(b)(2):abc123",
        "12cfr1006.18(a):000001",
        "12cfr1006.6(b)(1):5fc219",
        "12cfr1006.1(c)(1):15c461",
    ]


def test_a_file_without_frontmatter_is_refused() -> None:
    with pytest.raises(ValueError, match="frontmatter"):
        kb.parse("Just a statement.\n")


def test_approving_moves_stamps_and_appends_a_release(root: Path) -> None:
    moved = kb.approve("location", pr=21, date="2026-12-06", root=root)
    assert len(moved) == 2
    assert all(b.approved == kb.Approval(by="owner", pr=21, date="2026-12-06") for b in moved)
    assert not (root / "draft" / "location").exists()
    assert len(kb.read_blocks(root / "published")) == 2
    (line,) = kb.load_releases(root / "releases.jsonl")
    assert (line.id, line.blocks, line.supersedes, line.pr) == ("r0001", 2, None, 21)
    assert line.hash == kb.release_hash(kb.read_blocks(root / "published"))

    kb.approve("remedies", pr=22, date="2026-12-07", root=root)
    second = kb.load_releases(root / "releases.jsonl")[-1]
    assert (second.id, second.blocks, second.supersedes) == ("r0002", 3, "r0001")


def test_approving_one_passage_leaves_the_rest_as_drafts(root: Path) -> None:
    other = block(
        "15usc1692b(2):fff000",
        sources=[
            {
                "source": "fdcpa:1692b",
                "evidence": ["shall not state that such consumer owes any such debt"],
            }
        ],
        cite="15 U.S.C. 1692b(2)",
        fields={"kind": Kind.RULE.value, "source_citations": ["15 U.S.C. 1692b(2)"]},
    )
    kb.write_blocks([other], root / "draft")
    moved = kb.approve("location", pr=21, date="2026-12-06", passage="fdcpa:1692b", root=root)
    assert [b.id for b in moved] == ["15usc1692b(2):fff000"]
    assert len(kb.read_blocks(root / "draft" / "location")) == 2


def test_approving_nothing_is_refused(root: Path) -> None:
    with pytest.raises(ValueError, match="no drafts"):
        kb.approve("harassment", pr=1, date="2026-12-06", root=root)


def test_dropping_removes_the_draft_and_records_it(root: Path) -> None:
    kb.drop("12cfr1006.10(b)(2):abc120", pr=21, root=root)
    assert len(kb.read_blocks(root / "draft")) == 2
    assert kb.load_rejected(root / "rejected.jsonl")["12cfr1006.10(b)(2):abc120"]["pr"] == 21
    with pytest.raises(ValueError, match="no draft block"):
        kb.drop("nope", pr=21, root=root)


def test_a_rollback_line_points_current_at_an_earlier_release() -> None:
    lines = [
        kb.Release(id="r0001", hash="a", blocks=1, supersedes=None, pr=1, date="2026-12-06"),
        kb.Release(id="r0002", hash="b", blocks=2, supersedes="r0001", pr=2, date="2026-12-07"),
    ]
    assert kb.current(lines) == "r0002"
    back = kb.Release(
        id="r0003",
        hash="a",
        blocks=1,
        supersedes="r0002",
        pr=3,
        date="2026-12-08",
        rollback_to="r0001",
    )
    assert kb.current([*lines, back]) == "r0001"
    assert kb.current([]) is None


def test_release_problems_catch_edits_gaps_and_unknown_rollbacks() -> None:
    b = block(approved={"by": "owner", "pr": 1, "date": "2026-12-06"})
    good = kb.Release(
        id="r0001", hash=kb.release_hash([b]), blocks=1, supersedes=None, pr=1, date="2026-12-06"
    )
    assert kb.release_problems([good], [b]) == []
    edited = good.model_copy(update={"hash": "edited"})
    assert "hash doesn't match" in kb.release_problems([edited], [b])[0]
    skipped = good.model_copy(update={"id": "r0002"})
    assert "out of sequence" in kb.release_problems([skipped], [b])[0]
    wrong = kb.Release(
        id="r0002", hash=good.hash, blocks=1, supersedes=None, pr=2, date="2026-12-07"
    )
    assert any("supersedes None" in p for p in kb.release_problems([good, wrong], [b]))
    unknown = kb.Release(
        id="r0002",
        hash="x",
        blocks=1,
        supersedes="r0001",
        pr=2,
        date="2026-12-07",
        rollback_to="r0009",
    )
    assert any("unknown r0009" in p for p in kb.release_problems([good, unknown], [b]))
    assert kb.release_problems([], [b]) == ["published blocks without a release line"]


def test_block_problems_find_missing_quotes_and_bad_citations() -> None:
    assert kb.block_problems(block()) == []
    bad = block(
        cite="the FDCPA",
        sources=[{"source": "reg-f:1006.10", "evidence": ["words that are not in the passage"]}],
    )
    found = kb.block_problems(bad)
    assert any("quote not in" in p for p in found)
    assert any("unreadable citation" in p for p in found)
    assert kb.block_problems(block(sources=[{"source": "nope", "evidence": [QUOTE]}])) == [
        "unknown passage nope"
    ]
    assert kb.block_problems(block(fields={})) == ["fields.kind is missing"]
    two_citations = block(fields={"kind": "rule", "source_citations": ["a", "b"]})
    assert kb.block_problems(two_citations) == [
        "fields.source_citations doesn't have one entry per source"
    ]


def _repo_copy(tmp_path: Path) -> Path:
    """The repo's knowledge state, whatever review has published so far."""
    root = tmp_path / "knowledge"
    for name in ("draft", "published"):
        if (kb.ROOT / name).is_dir():
            shutil.copytree(kb.ROOT / name, root / name)
    for name in ("releases.jsonl", "rejected.jsonl"):
        if (kb.ROOT / name).is_file():
            shutil.copy(kb.ROOT / name, root / name)
    return root


def _unreviewed(tmp_path: Path) -> Path:
    """Every resolved rule as a draft, as before any review: independent of the repo's state."""
    root = tmp_path / "fresh"
    kb.write_blocks(
        kb.build_drafts(published=root / "published", rejected=root / "rejected.jsonl"),
        root / "draft",
    )
    return root


def _a_draft_topic(root: Path) -> str:
    return sorted(p.name for p in (root / "draft").iterdir() if p.is_dir())[0]


def test_the_repo_check_passes(tmp_path: Path) -> None:
    assert kb.problems() == []
    assert kb.problems(_repo_copy(tmp_path)) == []


def test_the_check_catches_a_hand_edited_draft(tmp_path: Path) -> None:
    root = _unreviewed(tmp_path)
    assert kb.problems(root) == []
    path = next(iter(sorted((root / "draft").rglob("*.md"))))
    path.write_text(path.read_text().rstrip("\n") + " Edited by hand.\n")
    assert "drafts are out of date" in kb.problems(root)[0]


def test_published_blocks_must_be_approved_and_named_by_id(tmp_path: Path) -> None:
    root = _unreviewed(tmp_path)
    topic = _a_draft_topic(root)
    kb.approve(topic, pr=999, date="2026-12-06", root=root)
    assert kb.problems(root) == []
    path = next((root / "published" / topic).rglob("*.md"))
    unstamped = kb.parse(path.read_text()).model_copy(update={"approved": None})
    path.write_text(kb.render(unstamped))
    found = kb.problems(root)
    assert any("published without an approval" in p for p in found)
    assert any("hash doesn't match" in p for p in found)
    path.rename(path.with_name("renamed.md"))
    assert any("file name doesn't match" in p for p in kb.problems(root))


def test_eval_cases_link_by_citation() -> None:
    linked = kb.eval_cases("12 CFR 1006.6(b)(1)(i)")
    assert linked  # the call-time cases expect 1006.6(b)(1)
    assert kb.eval_cases(None) == []
    assert kb.eval_cases("not a citation") == []


def test_draft_check_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert kb.main(["check"]) == 0
    out = capsys.readouterr().out
    published, drafts = (int(n) for n in re.findall(r"(\d+) (?:published|drafts)", out))
    assert published + drafts + len(kb.load_rejected()) == 488
    assert out.endswith("0 problems.\n")


# ---- guidance blocks can name the legal rules they explain --------------------------


def test_explains_round_trips_and_is_left_out_when_empty() -> None:
    plain = block()
    linked = block(fields={"kind": "rule", "explains": ["15usc1692b(2):fff000"]})
    assert "explains" not in kb.render(plain)
    assert "explains" not in plain.data()["fields"]
    assert linked.explains == ["15usc1692b(2):fff000"]
    assert "  explains:\n  - 15usc1692b(2):fff000\n" in kb.render(linked)
    assert kb.parse(kb.render(linked)) == linked
    assert kb.release_hash([plain]) != kb.release_hash([linked])


def test_the_hash_is_the_recipes() -> None:
    """agent-launchpad's `knowledge` recipe hashes `data()` the same way (agent-launchpad#142)."""
    b = block()
    rows = sorted([b.data()], key=lambda r: r["id"])
    import hashlib  # noqa: PLC0415
    import json as _json  # noqa: PLC0415

    body = _json.dumps(rows, sort_keys=True, ensure_ascii=False)
    assert kb.release_hash([b]) == hashlib.sha256(body.encode()).hexdigest()
    assert "fields" not in block(fields={}).data()


def test_related_must_name_a_rule_that_exists(tmp_path: Path) -> None:
    root = _repo_copy(tmp_path)
    path = next(iter(sorted((root / "published").rglob("*.md"))))
    b = kb.parse(path.read_text())
    path.write_text(kb.render(b.model_copy(update={"related": [*b.related, "gone:000000"]})))
    assert f"{b.id}: related gone:000000 doesn't exist" in kb.problems(root)


def test_explains_must_name_a_published_legal_rule(tmp_path: Path) -> None:
    root = _repo_copy(tmp_path)
    path = next(iter(sorted((root / "published").rglob("cfpb-*.md"))))
    guidance = kb.parse(path.read_text())
    other_guidance = next(
        b for b in kb.read_blocks(root / "published") if not b.cite and b.id != guidance.id
    )
    fields = {**guidance.fields, "explains": [other_guidance.id, "nope:000000"]}
    path.write_text(kb.render(guidance.model_copy(update={"fields": fields})))
    found = kb.problems(root)
    assert any(
        f"explains {other_guidance.id}, which isn't a published legal rule" in p for p in found
    )
    assert any("explains nope:000000" in p for p in found)
