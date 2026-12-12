"""Knowledge blocks in Git, reviewed as pull requests, released append-only (ADR 0009).

A block is one fact in one Markdown file. YAML frontmatter holds what the fact rests on:
its id, topics, the sources it came from with their exact quotes, related blocks, the eval
cases it should keep passing, any fields of your own, and who approved it. The body is
the plain statement, so GitHub shows a block readably in review.

    knowledge/draft/<topic>/<id>.md       not yet approved
    knowledge/published/<topic>/<id>.md   approved: moved here in a review pull request
    knowledge/rejected.jsonl              blocks review dropped
    knowledge/releases.jsonl              append-only; the last line is the current release

Review is a pull request that moves a topic's drafts to published, stamps them with that
PR, and appends a release line. Merging it approves them. The agent reads only published
blocks of the current release (`app/knowledge.py`), and never imports this package.

    uv run python -m knowledge.blocks approve --topic T --pr N [--by NAME] [--date DATE]
    uv run python -m knowledge.blocks drop ID --pr N [--by NAME]
    uv run python -m knowledge.blocks rollback RELEASE --pr N [--date DATE]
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

ROOT = Path(__file__).parent
# Any id without spaces or slashes: "returns-window", or a legal one like "12cfr1006.14(a):413e19".
ID = re.compile(r"^[^\s/\\]+$")
UNSAFE = re.compile(r"[^a-z0-9._-]+")


def file_stem(block_id: str) -> str:
    """The id as a file name: lower case, each run of other characters replaced by "-".

    An id made only of lower-case letters, digits, ".", "_" and "-" is its own file name.
    """
    return UNSAFE.sub("-", block_id.lower())


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1)  # a source id or URL from your sources list
    evidence: list[str] = Field(min_length=1)  # the source's exact words


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    by: str = Field(min_length=1)
    pr: int
    date: str  # ISO date


class Block(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID.pattern)
    topics: list[str] = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)
    cite: str | None = None  # how a reply cites it (a policy number, a section); else the id
    related: list[str] = Field(default_factory=list[str])
    eval_cases: list[str] = Field(default_factory=list[str])
    # Your project's own keys (a rule's kind, the rules a guidance page explains, a
    # citation per source). Hashed with the block and given to the agent as `Fact.fields`;
    # the recipe never reads them. Left out of the file when empty.
    fields: dict[str, Any] = Field(default_factory=dict[str, Any])
    version: int = 1
    approved: Approval | None = None
    statement: str = Field(min_length=10)

    def data(self) -> dict[str, Any]:
        """The block as stored and hashed. Unset fields are left out, exactly as in the file.

        An empty `fields` is left out too, so a block that doesn't use it hashes as it did
        before `fields` existed.
        """
        data = self.model_dump(mode="json", exclude_none=True)
        if not data.get("fields"):
            data.pop("fields", None)
        return data

    @property
    def topic(self) -> str:
        return self.topics[0]

    @property
    def filename(self) -> str:
        return f"{file_stem(self.id)}.md"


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


def load_releases(path: Path) -> list[Release]:
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Release.model_validate_json(line) for line in lines if line.strip()]


def append_line(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as out:
        out.write(line + "\n")


# ---- releases -------------------------------------------------------------------------


def release_hash(rows: list[dict[str, Any]]) -> str:
    """A hash of every published block, as stored. `app/knowledge.py` computes the same."""
    ordered = sorted(rows, key=lambda row: str(row["id"]))
    body = json.dumps(ordered, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def current(releases: list[Release]) -> str | None:
    """The current release id: the last line's, or the release a rollback line names."""
    if not releases:
        return None
    last = releases[-1]
    return last.rollback_to or last.id


def next_release(releases: list[Release], blocks: list[Block], pr: int, date: str) -> Release:
    return Release(
        id=f"r{len(releases) + 1:04d}",
        hash=release_hash([b.data() for b in blocks]),
        blocks=len(blocks),
        supersedes=current(releases),
        pr=pr,
        date=date,
    )


def approve(topic: str, pr: int, date: str, by: str = "owner", root: Path = ROOT) -> list[Block]:
    """Move a topic's drafts to published, stamped with the review PR, and append a release."""
    draft, published = root / "draft", root / "published"
    moved: list[Block] = []
    for path in sorted((draft / topic).glob("*.md")):
        block = parse(path.read_text(encoding="utf-8"))
        stamped = block.model_copy(update={"approved": Approval(by=by, pr=pr, date=date)})
        target = published / topic / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render(stamped), encoding="utf-8")
        path.unlink()
        moved.append(stamped)
    if not moved:
        raise ValueError(f"no drafts for topic {topic!r}")
    if not any((draft / topic).iterdir()):
        shutil.rmtree(draft / topic)
    releases = load_releases(root / "releases.jsonl")
    line = next_release(releases, read_blocks(published), pr, date)
    append_line(root / "releases.jsonl", line.model_dump_json())
    return moved


def drop(block_id: str, pr: int, by: str = "owner", root: Path = ROOT) -> None:
    """Record that review dropped a draft, and remove it."""
    found = [p for p in (root / "draft").rglob("*.md") if parse(p.read_text()).id == block_id]
    if not found:
        raise ValueError(f"no draft block {block_id!r}")
    for path in found:
        path.unlink()
    append_line(root / "rejected.jsonl", json.dumps({"id": block_id, "by": by, "pr": pr}))


def rollback(to: str, pr: int, date: str, root: Path = ROOT) -> Release:
    """Point the current release back at an earlier one. Nothing is deleted.

    The published files must also be put back as they were at `to` (revert the pull
    requests after it); `check` fails until they match its hash.
    """
    releases = load_releases(root / "releases.jsonl")
    target = next((r for r in releases if r.id == to), None)
    if target is None:
        raise ValueError(f"no release {to!r}")
    line = Release(
        id=f"r{len(releases) + 1:04d}",
        hash=target.hash,
        blocks=target.blocks,
        supersedes=current(releases),
        pr=pr,
        date=date,
        rollback_to=to,
    )
    append_line(root / "releases.jsonl", line.model_dump_json())
    return line


# ---- checks ---------------------------------------------------------------------------


def problems(root: Path = ROOT) -> list[str]:
    """What CI checks, without a model: ids unique, blocks approved, releases consistent."""
    found: list[str] = []
    published = read_blocks(root / "published")
    drafts = read_blocks(root / "draft")
    ids = [b.id for b in [*published, *drafts]]
    found += [f"{i}: appears twice" for i in sorted({i for i in ids if ids.count(i) > 1})]
    known = set(ids)
    stems: dict[str, list[str]] = {}
    for block in [*published, *drafts]:
        stems.setdefault(block.filename, []).append(block.id)
    found += [
        f"{', '.join(sorted(set(same)))}: share the file name {name}"
        for name, same in sorted(stems.items())
        if len(set(same)) > 1
    ]
    for block in published:
        if block.approved is None:
            found.append(f"{block.id}: published without an approval")
        found += [f"{block.id}: related {r} doesn't exist" for r in block.related if r not in known]
    for path in (root / "published").rglob("*.md"):
        if path.name != parse(path.read_text(encoding="utf-8")).filename:
            found.append(f"{path.name}: file name doesn't match its id")
    found += release_problems(load_releases(root / "releases.jsonl"), published)
    return found


def release_problems(releases: list[Release], published: list[Block]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for n, line in enumerate(releases, 1):
        if line.id != f"r{n:04d}":
            found.append(f"release line {n}: id {line.id} out of sequence")
        if line.supersedes != current(releases[: n - 1]):
            found.append(f"release {line.id}: supersedes {line.supersedes}, not the current one")
        if line.rollback_to and line.rollback_to not in seen:
            found.append(f"release {line.id}: rolls back to unknown {line.rollback_to}")
        seen.add(line.id)
    if releases and releases[-1].hash != release_hash([b.data() for b in published]):
        found.append(f"release {releases[-1].id}: hash doesn't match the published blocks")
    if published and not releases:
        found.append("published blocks without a release line")
    return found


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    today = dt.date.today().isoformat()
    parser = argparse.ArgumentParser(prog="python -m knowledge.blocks")
    sub = parser.add_subparsers(dest="command", required=True)
    ok = sub.add_parser("approve", help="move a topic's drafts to published (a review PR)")
    ok.add_argument("--topic", required=True)
    ok.add_argument("--pr", type=int, required=True)
    ok.add_argument("--by", default="owner")
    ok.add_argument("--date", default=today)
    no = sub.add_parser("drop", help="drop a draft block in review")
    no.add_argument("id")
    no.add_argument("--pr", type=int, required=True)
    no.add_argument("--by", default="owner")
    back = sub.add_parser("rollback", help="make an earlier release current again")
    back.add_argument("release")
    back.add_argument("--pr", type=int, required=True)
    back.add_argument("--date", default=today)
    sub.add_parser("check", help="ids unique, blocks approved, releases consistent")
    args = parser.parse_args(argv)

    try:
        if args.command == "approve":
            moved = approve(args.topic, args.pr, args.date, args.by, root)
            print(f"{len(moved)} blocks approved in PR #{args.pr}.")
        elif args.command == "drop":
            drop(args.id, args.pr, args.by, root)
            print(f"dropped {args.id}.")
        elif args.command == "rollback":
            line = rollback(args.release, args.pr, args.date, root)
            print(f"release {line.id} points back to {args.release}.")
    except ValueError as error:
        print(error)
        return 1
    found = problems(root)
    for line in found:
        print(line)
    releases = load_releases(root / "releases.jsonl")
    print(
        f"{len(read_blocks(root / 'published'))} published, "
        f"{len(read_blocks(root / 'draft'))} drafts, "
        f"current release {current(releases) or 'none'}, {len(found)} problems."
    )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
