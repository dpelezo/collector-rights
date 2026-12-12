"""The legal side of review: drafts from the legal pipeline, and the checks the law needs.

Blocks, releases and the review commands are the agent-launchpad `knowledge` recipe's
(`knowledge/blocks.py`, agent-launchpad#142). This module adds what only this project
needs on top:

- **Drafts** come from the legal pipeline (`knowledge/legal/resolved/`), not from the
  recipe's resolve: one block per resolved rule, with its legal citation as `cite` and
  `fields.kind`, plus `fields.source_citations` when a source has one.
- **Approval can take one passage at a time** (`--passage`), for reviewing a long section.
- **Extra checks:** every quote is in its frozen passage, every citation reads as one,
  `fields.kind` is set, `source_citations` has one entry per source, a guidance block
  `explains` only published legal rules, and the drafts are what the pipeline gives.

    uv run python -m knowledge.legal.blocks draft
    uv run python -m knowledge.legal.blocks approve --topic T [--passage P] --pr N [--date D]
    uv run python -m knowledge.legal.blocks drop ID --pr N
    uv run python -m knowledge.legal.blocks check     # the recipe's checks, then these

`python -m knowledge.blocks check` runs the recipe's checks alone.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from evals.rights import covers, load_cases, norm_citation
from knowledge import blocks as recipe
from knowledge.blocks import (
    Approval,
    Block,
    Release,
    Source,
    current,
    file_stem,
    load_releases,
    next_release,
    parse,
    read_blocks,
    release_hash,
    release_problems,
    render,
    write_blocks,
)
from knowledge.legal.extract import Kind
from knowledge.legal.passages import passages
from knowledge.legal.resolve import OUT as RESOLVED
from knowledge.legal.resolve import Rule, load_rules

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "draft"
PUBLISHED = ROOT / "published"
REJECTED = ROOT / "rejected.jsonl"
RELEASES = ROOT / "releases.jsonl"

__all__ = [
    "Approval",
    "Block",
    "Release",
    "Source",
    "approve",
    "block_problems",
    "build_drafts",
    "current",
    "drop",
    "eval_cases",
    "explains_of",
    "file_stem",
    "kind_of",
    "load_rejected",
    "load_releases",
    "next_release",
    "parse",
    "problems",
    "read_blocks",
    "release_hash",
    "release_problems",
    "render",
    "to_block",
    "write_blocks",
]


def kind_of(block: Block) -> Kind:
    return Kind(block.fields["kind"])


def explains_of(block: Block) -> list[str]:
    return list(block.fields.get("explains", []))


def load_rejected(path: Path = REJECTED) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {row["id"]: row for row in rows}


# ---- building drafts ------------------------------------------------------------------


def eval_cases(citation: str | None) -> list[str]:
    """Rights cases whose expected citations this rule's citation covers."""
    cited = norm_citation(citation or "")
    if cited is None:
        return []
    found: list[str] = []
    for case in load_cases("all"):
        expected = [norm_citation(c) for group in case.expected.citations for c in group]
        if any(e and covers(cited, e) for e in expected):
            found.append(case.id)
    return sorted(found)


def to_block(rule: Rule, related: list[str]) -> Block:
    fields: dict[str, Any] = {"kind": rule.kind.value}
    if any(s.citation for s in rule.sources):
        fields["source_citations"] = [s.citation for s in rule.sources]
    return Block(
        id=rule.id,
        topics=rule.topics,
        sources=[Source(source=s.passage, evidence=s.evidence) for s in rule.sources],
        cite=rule.citation,
        related=related,
        eval_cases=eval_cases(rule.citation),
        fields=fields,
        statement=rule.statement,
    )


def build_drafts(
    resolved: Path = RESOLVED, published: Path = PUBLISHED, rejected: Path = REJECTED
) -> list[Block]:
    """Draft blocks for every resolved rule not yet published or dropped."""
    report = json.loads((resolved / "report.json").read_text(encoding="utf-8"))
    related: dict[str, list[str]] = {}
    for pair in report["near_duplicates"]["pairs"]:
        related.setdefault(pair["a"], []).append(pair["b"])
        related.setdefault(pair["b"], []).append(pair["a"])
    done = {b.id for b in read_blocks(published)} | set(load_rejected(rejected))
    return [
        to_block(rule, sorted(related.get(rule.id, [])))
        for rule in load_rules(resolved)
        if rule.id not in done
    ]


# ---- review ---------------------------------------------------------------------------


def approve(
    topic: str,
    pr: int,
    date: str,
    passage: str | None = None,
    root: Path = ROOT,
) -> list[Block]:
    """Move a topic's drafts (optionally one passage's) to published and append a release.

    The recipe's `approve` without `--passage`; with it, only that passage's drafts move.
    """
    if passage is None:
        return recipe.approve(topic, pr, date, by="owner", root=root)
    draft, published = root / "draft", root / "published"
    moved: list[Block] = []
    for path in sorted((draft / topic).glob("*.md")):
        block = parse(path.read_text(encoding="utf-8"))
        if passage not in {s.source for s in block.sources}:
            continue
        stamped = block.model_copy(update={"approved": Approval(by="owner", pr=pr, date=date)})
        target = published / topic / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render(stamped), encoding="utf-8")
        path.unlink()
        moved.append(stamped)
    if not moved:
        raise ValueError(f"no drafts for topic {topic!r}, passage {passage!r}")
    if (draft / topic).is_dir() and not any((draft / topic).iterdir()):
        shutil.rmtree(draft / topic)
    releases = load_releases(root / "releases.jsonl")
    line = next_release(releases, read_blocks(published), pr, date)
    recipe.append_line(root / "releases.jsonl", line.model_dump_json())
    return moved


def drop(rule_id: str, pr: int, root: Path = ROOT) -> None:
    """Record that review dropped a rule, and remove its draft (the recipe's `drop`)."""
    recipe.drop(rule_id, pr, by="owner", root=root)


# ---- checks ---------------------------------------------------------------------------


def block_problems(block: Block) -> list[str]:
    found: list[str] = []
    from knowledge.legal.extract import locate, norm  # noqa: PLC0415 - a heavier import

    known = passages()
    for source in block.sources:
        passage = known.get(source.source)
        if passage is None:
            found.append(f"unknown passage {source.source}")
            continue
        text = norm(passage.text)
        found += [
            f"quote not in {source.source}: {q[:60]!r}"
            for q in source.evidence
            if locate(norm(q), text) is None
        ]
    if block.cite and norm_citation(block.cite) is None:
        found.append(f"unreadable citation {block.cite!r}")
    if "kind" not in block.fields:
        found.append("fields.kind is missing")
    cites = block.fields.get("source_citations")
    if cites is not None and len(cites) != len(block.sources):
        found.append("fields.source_citations doesn't have one entry per source")
    return found


def problems(root: Path = ROOT, resolved: Path = RESOLVED) -> list[str]:
    """The recipe's checks, then the legal ones: drafts current, blocks grounded, links."""
    found = recipe.problems(root)
    published = read_blocks(root / "published")
    drafts = read_blocks(root / "draft")
    expected = build_drafts(resolved, root / "published", root / "rejected.jsonl")
    if {b.id: render(b) for b in drafts} != {b.id: render(b) for b in expected}:
        found.append("drafts are out of date: run `python -m knowledge.legal.blocks draft`")
    law = {b.id for b in published if b.cite}
    for block in published:
        found += [
            f"{block.id}: explains {target}, which isn't a published legal rule"
            for target in explains_of(block)
            if target not in law
        ]
        found += [f"{block.id}: {p}" for p in block_problems(block)]
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.legal.blocks")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("draft", help="rebuild knowledge/draft/ from knowledge/legal/resolved/")
    ok = sub.add_parser("approve", help="move a topic's drafts to published (a review PR)")
    ok.add_argument("--topic", required=True)
    ok.add_argument("--passage")
    ok.add_argument("--pr", type=int, required=True)
    ok.add_argument("--date", default=dt.date.today().isoformat())
    no = sub.add_parser("drop", help="drop a draft rule in review")
    no.add_argument("id")
    no.add_argument("--pr", type=int, required=True)
    sub.add_parser("check", help="the recipe's checks, then the legal ones")
    args = parser.parse_args(argv)

    if args.command == "draft":
        if DRAFT.exists():
            shutil.rmtree(DRAFT)
        blocks = build_drafts()
        write_blocks(blocks, DRAFT)
        print(f"{len(blocks)} draft blocks written.")
    elif args.command == "approve":
        moved = approve(args.topic, args.pr, args.date, args.passage)
        latest = load_releases(RELEASES)[-1].id
        print(f"{len(moved)} blocks approved in PR #{args.pr}; release {latest}.")
    elif args.command == "drop":
        drop(args.id, args.pr)
        print(f"dropped {args.id}.")
    found = problems()
    for line in found:
        print(line)
    if args.command == "check":
        published, drafts = read_blocks(PUBLISHED), read_blocks(DRAFT)
        print(
            f"{len(published)} published, {len(drafts)} drafts, "
            f"current release {current(load_releases(RELEASES)) or 'none'}, "
            f"{len(found)} problems."
        )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
