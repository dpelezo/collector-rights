"""Knowledge blocks in Git, reviewed as pull requests, released append-only (#128).

A block is one Markdown file per rule, in the agent-launchpad `knowledge` recipe's format
(agent-launchpad#142): YAML frontmatter holds the facts (id, `cite`, sources with their
exact quotes, related rules, linked eval cases, approval), and the body is the plain
statement, so GitHub renders it readably. What the recipe doesn't define lives under
`fields:`: the rule's `kind`, the legal rules a guidance block `explains`, and
`source_citations`, one per source in order, when any source has one.

    knowledge/draft/<topic>/<file>.md       built from knowledge/resolved/, not yet approved
    knowledge/published/<topic>/<file>.md   approved: moved here in a review pull request
    knowledge/rejected.jsonl                rules the owner dropped in review
    knowledge/releases.jsonl                append-only; the last line is the current release

Review is a pull request that moves a topic's blocks from draft to published, stamps
them as approved in that PR, and appends a release line. Merging the PR approves them.
Nothing here writes to a database: `knowledge.publish` loads the current release.

    uv run python -m knowledge.blocks draft
    uv run python -m knowledge.blocks approve --topic T [--passage P] --pr N [--date DATE]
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
from pydantic import BaseModel, ConfigDict, Field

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


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str  # a passage id, such as "reg-f:1006.14"
    evidence: list[str] = Field(min_length=1)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: str
    pr: int
    date: str  # ISO date


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    topics: list[str] = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)
    cite: str | None = None  # the legal citation; None for a guidance page
    related: list[str] = Field(default_factory=list[str])
    eval_cases: list[str] = Field(default_factory=list[str])
    # This project's own keys: kind, explains, source_citations (see the module docstring).
    fields: dict[str, Any] = Field(default_factory=dict[str, Any])
    version: int = 1
    approved: Approval | None = None
    statement: str = Field(min_length=10)

    def data(self) -> dict[str, Any]:
        """The block as stored and hashed, as the recipe defines it: unset keys and an
        empty `fields` are left out, exactly as in the file."""
        data = self.model_dump(mode="json", exclude_none=True)
        if not data.get("fields"):
            data.pop("fields", None)
        return data

    @property
    def kind(self) -> Kind:
        return Kind(self.fields["kind"])

    @property
    def explains(self) -> list[str]:
        return list(self.fields.get("explains", []))

    @property
    def topic(self) -> str:
        return self.topics[0]

    @property
    def filename(self) -> str:
        return file_stem(self.id) + ".md"


class Release(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    hash: str
    blocks: int
    supersedes: str | None
    pr: int
    date: str
    rollback_to: str | None = None


# ---- files ----------------------------------------------------------------------------


def file_stem(rule_id: str) -> str:
    """The recipe's file name for an id: 12cfr1006.14(b)(2)(i)(a):78b0f7 ->
    12cfr1006.14-b-2-i-a-78b0f7."""
    return re.sub(r"[^a-z0-9._-]+", "-", rule_id.lower())


def legacy_slug(rule_id: str) -> str:
    """The file name a rule had before the recipe format: 12cfr1006.14-b-2-i-a--78b0f7.

    Kept only for `corpus_order`: the retriever breaks ties by corpus order, and every
    eval run so far used the order these names gave.
    """
    cite, _, digest = rule_id.lower().rpartition(":")
    cite = re.sub(r"[^a-z0-9.]+", "-", cite).strip("-")
    return f"{cite}--{digest}"


def corpus_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocks in the order the agent has always indexed them: by topic folder, then by the
    file name they had before the recipe format. Changing it would move retrieval ties."""
    return sorted(rows, key=lambda r: (str(r["topics"][0]), legacy_slug(str(r["id"])) + ".md"))


def render(block: Block) -> str:
    front = {k: v for k, v in block.data().items() if k != "statement"}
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


def next_release(releases: list[Release], blocks: list[Block], pr: int, date: str) -> Release:
    number = len(releases) + 1
    return Release(
        id=f"r{number:04d}",
        hash=release_hash(blocks),
        blocks=len(blocks),
        supersedes=current(releases),
        pr=pr,
        date=date,
    )


def approve(
    topic: str,
    pr: int,
    date: str,
    passage: str | None = None,
    root: Path = ROOT,
) -> list[Block]:
    """Move a topic's drafts (optionally one passage's) to published and append a release."""
    draft, published = root / "draft", root / "published"
    moved: list[Block] = []
    for path in sorted((draft / topic).glob("*.md")):
        block = parse(path.read_text(encoding="utf-8"))
        if passage and passage not in {s.source for s in block.sources}:
            continue
        stamped = block.model_copy(update={"approved": Approval(by="owner", pr=pr, date=date)})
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
    line = next_release(releases, read_blocks(published), pr, date)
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
    law = {b.id for b in published if b.cite}
    for block in published:
        found += [
            f"{block.id}: explains {target}, which isn't a published legal rule"
            for target in block.explains
            if target not in law
        ]
        if block.approved is None:
            found.append(f"{block.id}: published without an approval")
        found += [
            f"{block.id}: related {r} doesn't exist" for r in block.related if r not in set(ids)
        ]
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
    ok.add_argument("--date", default=dt.date.today().isoformat())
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
        moved = approve(args.topic, args.pr, args.date, args.passage)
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
