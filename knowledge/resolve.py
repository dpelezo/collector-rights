"""Resolve extracted facts into draft blocks for review, deterministically. No model.

- **Exact duplicates are merged**, keeping every source: facts whose statements are equal
  once case, punctuation, plurals and filler words are ignored become one block, with each
  passage and its quotes kept as a source.
- **Near duplicates are linked, never merged**: blocks whose wording overlaps heavily
  (NEAR or more, by word sets) name each other in `related`, for the reviewer to keep
  one, both, or a merged rewording.
- **Conflicts are listed**: similar facts from different passages that give different
  numbers (14 days against 30, $5 against $10). Review decides which source is right;
  resolve never picks one.

Each block's id is its first topic plus a hash of its normalised statement, so the same
fact gets the same id in every build, and a reviewer's rewording keeps it. Facts already
published or dropped in review are not drafted again.

Writes `knowledge/draft/` and `knowledge/extracted/review.json` (near duplicates and
conflicts). `check` rebuilds both and fails if the committed files differ.

    uv run python -m knowledge.resolve draft
    uv run python -m knowledge.resolve check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from knowledge.blocks import Block, Source, read_blocks, render, write_blocks
from knowledge.extract import Extracted, load_items, norm

ROOT = Path(__file__).parent
NEAR = 0.6  # word-set overlap (Jaccard) for a near duplicate
SIMILAR = 0.4  # overlap, ignoring numbers, for two facts to be compared for a conflict
FILLER = frozenset(("a", "an", "the", "any", "such", "that", "which", "this", "these", "those"))
SHORTEST_PLURAL = 4  # "days" -> "day"; "bus" and "is" stay
NUMBER_WORDS = {
    w: str(n)
    for n, w in enumerate(
        (
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        )
    )
}
NUMBER = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?|\b(?:" + "|".join(NUMBER_WORDS) + r")\b")


def _singular(word: str) -> str:
    keep = word.endswith(("ss", "us", "is"))
    return word[:-1] if len(word) >= SHORTEST_PLURAL and word.endswith("s") and not keep else word


def words(statement: str) -> list[str]:
    """Lower-case words with punctuation, plurals and filler words removed."""
    text = re.sub(r"[^a-z0-9$% ]+", " ", norm(statement).replace("'", ""))
    return [_singular(w) for w in text.split() if w not in FILLER]


def key(statement: str) -> str:
    return " ".join(words(statement))


def numbers(statement: str) -> set[str]:
    found = {m.group(0).replace(",", "") for m in NUMBER.finditer(norm(statement))}
    return {NUMBER_WORDS.get(n, n) for n in found}


def block_id(topic: str, statement: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", topic.lower()).strip("-") or "fact"
    return f"{slug}-{hashlib.sha256(key(statement).encode()).hexdigest()[:8]}"


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def merge(items: Iterable[Extracted]) -> list[Block]:
    """One block per distinct statement, every item's passage kept as a source."""
    groups: dict[str, list[Extracted]] = {}
    for item in items:
        groups.setdefault(key(item.statement), []).append(item)
    built: list[Block] = []
    for group in groups.values():
        lead = min(group, key=lambda i: (i.passage, i.id))
        topics = list(dict.fromkeys(i.topic for i in sorted(group, key=lambda i: i.topic)))
        sources: dict[str, list[str]] = {}
        for item in sorted(group, key=lambda i: i.passage):
            quotes = sources.setdefault(item.passage, [])
            quotes += [q for q in item.evidence if q not in quotes]
        built.append(
            Block(
                id=block_id(topics[0], lead.statement),
                topics=topics,
                sources=[Source(source=p, evidence=q) for p, q in sources.items()],
                cite=next((i.cite for i in group if i.cite), None),
                statement=lead.statement,
            )
        )
    return sorted(built, key=lambda b: b.id)


def near_duplicates(built: list[Block]) -> list[dict[str, Any]]:
    sets = [set(words(b.statement)) for b in built]
    pairs: list[dict[str, Any]] = []
    for i, a in enumerate(built):
        for j in range(i + 1, len(built)):
            score = _overlap(sets[i], sets[j])
            if score >= NEAR:
                pairs.append({"a": a.id, "b": built[j].id, "overlap": round(score, 2)})
    return pairs


def conflicts(built: list[Block]) -> list[dict[str, Any]]:
    """Similar facts from different passages whose numbers share nothing."""
    found: list[dict[str, Any]] = []
    info = [
        (set(words(b.statement)) - numbers(b.statement), numbers(b.statement), b) for b in built
    ]
    for i, (words_a, nums_a, a) in enumerate(info):
        for words_b, nums_b, b in info[i + 1 :]:
            far = {s.source for s in a.sources}.isdisjoint({s.source for s in b.sources})
            if (
                nums_a
                and nums_b
                and nums_a.isdisjoint(nums_b)
                and far
                and _overlap(words_a, words_b) >= SIMILAR
            ):
                found.append(
                    {"a": a.id, "b": b.id, "a_says": sorted(nums_a), "b_says": sorted(nums_b)}
                )
    return found


def build(root: Path = ROOT) -> tuple[list[Block], dict[str, Any]]:
    """Draft blocks for every fact not yet published or dropped, and the review notes."""
    built = merge(load_items(root / "extracted"))
    pairs = near_duplicates(built)
    related: dict[str, set[str]] = {}
    for pair in pairs:
        related.setdefault(pair["a"], set()).add(pair["b"])
        related.setdefault(pair["b"], set()).add(pair["a"])
    rejected = root / "rejected.jsonl"
    dropped = {
        json.loads(line)["id"]
        for line in (
            rejected.read_text(encoding="utf-8").splitlines() if rejected.is_file() else []
        )
        if line.strip()
    }
    done = {b.id for b in read_blocks(root / "published")} | dropped
    drafts = [
        b.model_copy(update={"related": sorted(related.get(b.id, set()) - dropped)})
        for b in built
        if b.id not in done
    ]
    review = {"near_duplicates": pairs, "conflicts": conflicts(built)}
    return drafts, review


def review_text(review: dict[str, Any]) -> str:
    return json.dumps(review, indent=2, ensure_ascii=False) + "\n"


def write(root: Path = ROOT) -> tuple[list[Block], dict[str, Any]]:
    drafts, review = build(root)
    if (root / "draft").exists():
        shutil.rmtree(root / "draft")
    write_blocks(drafts, root / "draft")
    (root / "extracted").mkdir(parents=True, exist_ok=True)
    (root / "extracted" / "review.json").write_text(review_text(review), encoding="utf-8")
    return drafts, review


def problems(root: Path = ROOT) -> list[str]:
    drafts, review = build(root)
    found: list[str] = []
    on_disk = {b.id: render(b) for b in read_blocks(root / "draft")}
    if on_disk != {b.id: render(b) for b in drafts}:
        found.append("drafts are out of date: run `python -m knowledge.resolve draft`")
    path = root / "extracted" / "review.json"
    if review["near_duplicates"] or review["conflicts"] or path.is_file():
        saved = path.read_text(encoding="utf-8") if path.is_file() else ""
        if saved != review_text(review):
            found.append(
                "extracted/review.json is out of date: run `python -m knowledge.resolve draft`"
            )
    return found


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.resolve")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("draft", help="rebuild knowledge/draft/ from knowledge/extracted/")
    sub.add_parser("check", help="the committed drafts match a fresh build")
    args = parser.parse_args(argv)
    if args.command == "draft":
        drafts, review = write(root)
        print(
            f"{len(drafts)} draft blocks, {len(review['near_duplicates'])} near duplicates, "
            f"{len(review['conflicts'])} conflicts."
        )
        return 0
    found = problems(root)
    for line in found:
        print(line)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
