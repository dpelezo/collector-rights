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
        "kind": Kind.RULE,
        "citation": "12 CFR 1006.10(b)(2)",
        "topics": ["location"],
        "sources": [
            {"passage": "reg-f:1006.10", "citation": "12 CFR 1006.10(b)(2)", "evidence": [QUOTE]}
        ],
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
        "cfpb-stop:abcdef", citation=None, sources=[{"passage": "cfpb-stop", "evidence": [QUOTE]}]
    )
    assert "citation" not in kb.render(b)
    assert kb.parse(kb.render(b)).citation is None


def test_file_names_come_from_ids() -> None:
    assert kb.slug("12cfr1006.14(b)(2)(i)(a):78b0f7") == "12cfr1006.14-b-2-i-a--78b0f7"
    assert kb.slug("comment6(b)(1)-1:aa") == "comment6-b-1-1--aa"


def test_a_file_without_frontmatter_is_refused() -> None:
    with pytest.raises(ValueError, match="frontmatter"):
        kb.parse("Just a statement.\n")


def test_approving_moves_stamps_and_appends_a_release(root: Path) -> None:
    moved = kb.approve("location", pr=21, on="2026-12-06", root=root)
    assert len(moved) == 2
    assert all(b.approved == kb.Approval(by="owner", pr=21, on="2026-12-06") for b in moved)
    assert not (root / "draft" / "location").exists()
    assert len(kb.read_blocks(root / "published")) == 2
    (line,) = kb.load_releases(root / "releases.jsonl")
    assert (line.id, line.rules, line.supersedes, line.pr) == ("r0001", 2, None, 21)
    assert line.hash == kb.release_hash(kb.read_blocks(root / "published"))

    kb.approve("remedies", pr=22, on="2026-12-07", root=root)
    second = kb.load_releases(root / "releases.jsonl")[-1]
    assert (second.id, second.rules, second.supersedes) == ("r0002", 3, "r0001")


def test_approving_one_passage_leaves_the_rest_as_drafts(root: Path) -> None:
    other = block(
        "15usc1692b(2):fff000",
        sources=[
            {
                "passage": "fdcpa:1692b",
                "citation": "15 U.S.C. 1692b(2)",
                "evidence": ["shall not state that such consumer owes any such debt"],
            }
        ],
    )
    kb.write_blocks([other], root / "draft")
    moved = kb.approve("location", pr=21, on="2026-12-06", passage="fdcpa:1692b", root=root)
    assert [b.id for b in moved] == ["15usc1692b(2):fff000"]
    assert len(kb.read_blocks(root / "draft" / "location")) == 2


def test_approving_nothing_is_refused(root: Path) -> None:
    with pytest.raises(ValueError, match="no drafts"):
        kb.approve("harassment", pr=1, on="2026-12-06", root=root)


def test_dropping_removes_the_draft_and_records_it(root: Path) -> None:
    kb.drop("12cfr1006.10(b)(2):abc120", pr=21, root=root)
    assert len(kb.read_blocks(root / "draft")) == 2
    assert kb.load_rejected(root / "rejected.jsonl")["12cfr1006.10(b)(2):abc120"]["pr"] == 21
    with pytest.raises(ValueError, match="no draft block"):
        kb.drop("nope", pr=21, root=root)


def test_a_rollback_line_points_current_at_an_earlier_release() -> None:
    lines = [
        kb.Release(id="r0001", hash="a", rules=1, supersedes=None, pr=1, on="2026-12-06"),
        kb.Release(id="r0002", hash="b", rules=2, supersedes="r0001", pr=2, on="2026-12-07"),
    ]
    assert kb.current(lines) == "r0002"
    back = kb.Release(
        id="r0003",
        hash="a",
        rules=1,
        supersedes="r0002",
        pr=3,
        on="2026-12-08",
        rollback_to="r0001",
    )
    assert kb.current([*lines, back]) == "r0001"
    assert kb.current([]) is None


def test_release_problems_catch_edits_gaps_and_unknown_rollbacks() -> None:
    b = block(approved={"by": "owner", "pr": 1, "on": "2026-12-06"})
    good = kb.Release(
        id="r0001", hash=kb.release_hash([b]), rules=1, supersedes=None, pr=1, on="2026-12-06"
    )
    assert kb.release_problems([good], [b]) == []
    edited = good.model_copy(update={"hash": "edited"})
    assert "hash doesn't match" in kb.release_problems([edited], [b])[0]
    skipped = good.model_copy(update={"id": "r0002"})
    assert "out of sequence" in kb.release_problems([skipped], [b])[0]
    wrong = kb.Release(id="r0002", hash=good.hash, rules=1, supersedes=None, pr=2, on="2026-12-07")
    assert any("supersedes None" in p for p in kb.release_problems([good, wrong], [b]))
    unknown = kb.Release(
        id="r0002",
        hash="x",
        rules=1,
        supersedes="r0001",
        pr=2,
        on="2026-12-07",
        rollback_to="r0009",
    )
    assert any("unknown r0009" in p for p in kb.release_problems([good, unknown], [b]))
    assert kb.release_problems([], [b]) == ["published blocks without a release line"]


def test_block_problems_find_missing_quotes_and_bad_citations() -> None:
    assert kb.block_problems(block()) == []
    bad = block(
        citation="the FDCPA",
        sources=[{"passage": "reg-f:1006.10", "evidence": ["words that are not in the passage"]}],
    )
    found = kb.block_problems(bad)
    assert any("quote not in" in p for p in found)
    assert any("unreadable citation" in p for p in found)
    assert kb.block_problems(block(sources=[{"passage": "nope", "evidence": [QUOTE]}])) == [
        "unknown passage nope"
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
    kb.approve(topic, pr=999, on="2026-12-06", root=root)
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
    linked = block(explains=["15usc1692b(2):fff000"])
    assert "explains" not in kb.render(plain)
    assert "explains" not in plain.data()
    assert "explains:\n- 15usc1692b(2):fff000\n" in kb.render(linked)
    assert kb.parse(kb.render(linked)) == linked
    assert kb.release_hash([plain]) != kb.release_hash([linked])


def test_the_hash_of_a_block_without_links_is_unchanged() -> None:
    b = block()
    legacy = sorted([b.model_dump(mode="json", exclude={"explains"})], key=lambda r: r["id"])
    import hashlib  # noqa: PLC0415
    import json as _json  # noqa: PLC0415

    body = _json.dumps(legacy, sort_keys=True, ensure_ascii=False)
    assert kb.release_hash([b]) == hashlib.sha256(body.encode()).hexdigest()


def test_explains_must_name_a_published_legal_rule(tmp_path: Path) -> None:
    root = _repo_copy(tmp_path)
    path = next(iter(sorted((root / "published").rglob("cfpb-*.md"))))
    guidance = kb.parse(path.read_text())
    other_guidance = next(
        b for b in kb.read_blocks(root / "published") if not b.citation and b.id != guidance.id
    )
    path.write_text(
        kb.render(guidance.model_copy(update={"explains": [other_guidance.id, "nope:000000"]}))
    )
    found = kb.problems(root)
    assert any(
        f"explains {other_guidance.id}, which isn't a published legal rule" in p for p in found
    )
    assert any("explains nope:000000" in p for p in found)
