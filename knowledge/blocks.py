"""Knowledge blocks in Git, reviewed as pull requests, released append-only (#128).

A block is one Markdown file per rule: YAML frontmatter holds the facts (id, citation,
sources with their exact quotes, related rules, linked eval cases, approval), and the
body is the plain statement, so GitHub renders it readably.

    knowledge/draft/<topic>/<file>.md       built from knowledge/resolved/, not yet approved
    knowledge/published/<topic>/<file>.md   approved: moved here in a review pull request
    knowledge/rejected.jsonl                rules the owner dropped in review
    knowledge/releases.jsonl                append-only; the last line is the current release

Review is a pull request that moves a topic's blocks from draft to published, stamps
them as approved in that PR, and appends a release line. Merging the PR approves them.
Nothing here writes to a database: `knowledge.publish` loads the current release.

    uv run python -m knowledge.blocks draft
    uv run python -m knowledge.blocks approve --topic T [--passage P] --pr N [--on DATE]
    uv run python -m knowledge.blocks drop ID --pr N
    uv run python -m knowledge.blocks check
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from evals.rights import covers, load_cases, norm_citation
from knowledge.extract import Kind
from knowledge.passages import passages
from knowledge.resolve import OUT as RESOLVED
from knowledge.resolve import Rule, load_rules

ROOT = Path(__file__).parent
DRAFT = ROOT / "draft"
PUBLISHED = ROOT / "published"
REJECTED = ROOT / "rejected.jsonl"
RELEASES = ROOT / "releases.jsonl"


class BlockSource(BaseModel):
    passage: str
    citation: str | None = None  # None for a guidance page
    evidence: list[str] = Field(min_length=1)


class Approval(BaseModel):
    by: str
    pr: int
    on: str  # ISO date


class Block(BaseModel):
    id: str
    kind: Kind
    citation: str | None = None
    topics: list[str] = Field(min_length=1)
    sources: list[BlockSource] = Field(min_length=1)
    related: list[str] = Field(default_factory=list[str])
    # A guidance block can name the legal rules it explains, so an answer built on it
    # can cite the law. Linked in review, like any other change to a block.
    explains: list[str] = Field(default_factory=list[str])
    eval_cases: list[str] = Field(default_factory=list[str])
    version: int = 1
    approved: Approval | None = None
    statement: str = Field(min_length=10)

    def data(self) -> dict[str, Any]:
        """The block as stored and hashed; an empty `explains` is left out, so blocks
        without links read and hash exactly as before the field existed."""
        dumped = self.model_dump(mode="json")
        if not dumped["explains"]:
            del dumped["explains"]
        return dumped

    @property
    def topic(self) -> str:
        return self.topics[0]

    @property
    def filename(self) -> str:
        return slug(self.id) + ".md"


class Release(BaseModel):
    id: str
    hash: str
    rules: int
    supersedes: str | None
    pr: int
    on: str
    rollback_to: str | None = None


# ---- files ----------------------------------------------------------------------------


def slug(rule_id: str) -> str:
    """12cfr1006.14(b)(2)(i)(a):78b0f7 -> 12cfr1006.14-b-2-i-a--78b0f7."""
    cite, _, digest = rule_id.lower().rpartition(":")
    cite = re.sub(r"[^a-z0-9.]+", "-", cite).strip("-")
    return f"{cite}--{digest}"


def render(block: Block) -> str:
    front = block.model_dump(mode="json", exclude={"statement"}, exclude_none=True)
    if not front["explains"]:
        del front["explains"]
    head = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=100)
    return f"---\n{head}---\n{block.statement}\n"


def parse(text: str) -> Block:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if match is None:
        raise ValueError("a block starts with --- frontmatter --- then the statement")
    front: dict[str, Any] = yaml.safe_load(match.group(1)) or {}
    return Block.model_validate({**front, "statement": match.group(2).strip()})


def read_blocks(folder: Path) -> list[Block]:
    return [parse(p.read_text(encoding="utf-8")) for p in sorted(folder.rglob("*.md"))]


def write_blocks(blocks: list[Block], folder: Path) -> None:
    for block in blocks:
        path = folder / block.topic / block.filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render(block), encoding="utf-8")


def load_rejected(path: Path = REJECTED) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {row["id"]: row for row in rows}


def load_releases(path: Path = RELEASES) -> list[Release]:
    if not path.is_file():
        return []
    lines = path.read_text().splitlines()
    return [Release.model_validate_json(line) for line in lines if line.strip()]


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
    return Block(
        id=rule.id,
        kind=rule.kind,
        citation=rule.citation,
        topics=rule.topics,
        sources=[
            BlockSource(passage=s.passage, citation=s.citation, evidence=s.evidence)
            for s in rule.sources
        ],
        related=related,
        eval_cases=eval_cases(rule.citation),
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


# ---- releases -------------------------------------------------------------------------


def release_hash(blocks: list[Block]) -> str:
    """A hash of every published block's content; Postgres must read back the same."""
    rows = sorted((b.data() for b in blocks), key=lambda r: r["id"])
    body = json.dumps(rows, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


def current(releases: list[Release]) -> str | None:
    """The current release id: the last line, or the release a rollback line names."""
    if not releases:
        return None
    last = releases[-1]
    return last.rollback_to or last.id


def next_release(releases: list[Release], blocks: list[Block], pr: int, on: str) -> Release:
    number = len(releases) + 1
    return Release(
        id=f"r{number:04d}",
        hash=release_hash(blocks),
        rules=len(blocks),
        supersedes=current(releases),
        pr=pr,
        on=on,
    )


def approve(
    topic: str,
    pr: int,
    on: str,
    passage: str | None = None,
    root: Path = ROOT,
) -> list[Block]:
    """Move a topic's drafts (optionally one passage's) to published and append a release."""
    draft, published = root / "draft", root / "published"
    moved: list[Block] = []
    for path in sorted((draft / topic).glob("*.md")):
        block = parse(path.read_text(encoding="utf-8"))
        if passage and passage not in {s.passage for s in block.sources}:
            continue
        stamped = block.model_copy(update={"approved": Approval(by="owner", pr=pr, on=on)})
        target = published / topic / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render(stamped), encoding="utf-8")
        path.unlink()
        moved.append(stamped)
    if not moved:
        raise ValueError(
            f"no drafts for topic {topic!r}" + (f", passage {passage!r}" if passage else "")
        )
    if (draft / topic).is_dir() and not any((draft / topic).iterdir()):
        shutil.rmtree(draft / topic)
    releases = load_releases(root / "releases.jsonl")
    line = next_release(releases, read_blocks(published), pr, on)
    with (root / "releases.jsonl").open("a", encoding="utf-8") as out:
        out.write(line.model_dump_json() + "\n")
    return moved


def drop(rule_id: str, pr: int, root: Path = ROOT) -> None:
    """Record that review dropped a rule, and remove its draft."""
    found = [p for p in (root / "draft").rglob("*.md") if parse(p.read_text()).id == rule_id]
    if not found:
        raise ValueError(f"no draft block {rule_id!r}")
    for path in found:
        path.unlink()
    with (root / "rejected.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"id": rule_id, "by": "owner", "pr": pr}) + "\n")


# ---- checks ---------------------------------------------------------------------------


def block_problems(block: Block) -> list[str]:
    found: list[str] = []
    from knowledge.extract import locate, norm  # noqa: PLC0415 - avoids a heavier import at load

    known = passages()
    for source in block.sources:
        passage = known.get(source.passage)
        if passage is None:
            found.append(f"unknown passage {source.passage}")
            continue
        text = norm(passage.text)
        found += [
            f"quote not in {source.passage}: {q[:60]!r}"
            for q in source.evidence
            if locate(norm(q), text) is None
        ]
    if block.citation and norm_citation(block.citation) is None:
        found.append(f"unreadable citation {block.citation!r}")
    return found


def problems(root: Path = ROOT, resolved: Path = RESOLVED) -> list[str]:
    """Everything CI checks, free: drafts current, blocks grounded, releases consistent."""
    found: list[str] = []
    published = read_blocks(root / "published")
    drafts = read_blocks(root / "draft")
    ids = [b.id for b in [*published, *drafts]]
    if len(ids) != len(set(ids)):
        found.append("a rule is both draft and published, or appears twice")
    expected = build_drafts(resolved, root / "published", root / "rejected.jsonl")
    if {b.id: render(b) for b in drafts} != {b.id: render(b) for b in expected}:
        found.append("drafts are out of date: run `python -m knowledge.blocks draft`")
    law = {b.id for b in published if b.citation}
    for block in published:
        found += [
            f"{block.id}: explains {target}, which isn't a published legal rule"
            for target in block.explains
            if target not in law
        ]
        if block.approved is None:
            found.append(f"{block.id}: published without an approval")
        found += [f"{block.id}: {p}" for p in block_problems(block)]
    for path in (root / "published").rglob("*.md"):
        if path.name != parse(path.read_text()).filename:
            found.append(f"{path.name}: file name doesn't match its id")
    found += release_problems(load_releases(root / "releases.jsonl"), published)
    return found


def release_problems(releases: list[Release], published: list[Block]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for n, line in enumerate(releases, 1):
        if line.id != f"r{n:04d}" or line.id in seen:
            found.append(f"release line {n}: id {line.id} out of sequence")
        if line.supersedes != current(releases[: n - 1]):
            found.append(f"release {line.id}: supersedes {line.supersedes}, not the current one")
        if line.rollback_to and line.rollback_to not in seen:
            found.append(f"release {line.id}: rolls back to unknown {line.rollback_to}")
        seen.add(line.id)
    last = next((r for r in reversed(releases) if not r.rollback_to), None)
    if last and published and last.hash != release_hash(published):
        found.append(f"release {last.id}: hash doesn't match the published blocks")
    if published and not releases:
        found.append("published blocks without a release line")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.blocks")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("draft", help="rebuild knowledge/draft/ from knowledge/resolved/")
    ok = sub.add_parser("approve", help="move a topic's drafts to published (a review PR)")
    ok.add_argument("--topic", required=True)
    ok.add_argument("--passage")
    ok.add_argument("--pr", type=int, required=True)
    ok.add_argument("--on", default=dt.date.today().isoformat())
    no = sub.add_parser("drop", help="drop a draft rule in review")
    no.add_argument("id")
    no.add_argument("--pr", type=int, required=True)
    sub.add_parser("check", help="drafts current, blocks grounded, releases consistent")
    args = parser.parse_args(argv)

    if args.command == "draft":
        if DRAFT.exists():
            shutil.rmtree(DRAFT)
        blocks = build_drafts()
        write_blocks(blocks, DRAFT)
        print(f"{len(blocks)} draft blocks written.")
    elif args.command == "approve":
        moved = approve(args.topic, args.pr, args.on, args.passage)
        print(f"{len(moved)} blocks approved in PR #{args.pr}; release {load_releases()[-1].id}.")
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
            f"current release {current(load_releases()) or 'none'}, {len(found)} problems."
        )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
