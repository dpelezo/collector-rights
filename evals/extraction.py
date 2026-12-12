"""The extraction catalog (#126): the rules extraction should find, made by hand.

Extraction recall is measured against this catalog: for each entry, did the run extract
an item stating the same rule? Each entry names its topic and the passage that states
it, with a citation (law only) and exact quotes that code checks against that passage.

Entries are drafted into `evals/extraction_catalog/drafts.jsonl`. A person approves each
one; a hash of its statement, not the drafter, puts it in tuning or held-out. An agent
never approves an entry or chooses its split (AGENTS.md).

    uv run python -m evals.extraction check     # every draft and entry, free
    uv run python -m evals.extraction review    # approve, edit or skip each draft
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from evals.drafts import split_for
from evals.rights import norm_citation, norm_text, section_of
from knowledge.legal.extract import load_topics
from knowledge.legal.passages import passages

CATALOG = Path(__file__).parent / "extraction_catalog"
DRAFTS = CATALOG / "drafts.jsonl"
SPLITS = ("tuning", "heldout")
PREFIX = {"tuning": "CT", "heldout": "CH"}
MIN_QUOTE = 20


class Rule(BaseModel):
    """What an entry says; shared by drafts and approved entries."""

    topic: str
    statement: str = Field(min_length=10)
    passage: str
    citation: str | None = None
    evidence: list[str] = Field(min_length=1)


class Draft(Rule):
    draft_id: str


class Entry(Rule):
    id: str


def load_entries(split: str = "all", folder: Path | None = None) -> list[Entry]:
    folder = folder or CATALOG
    names = SPLITS if split == "all" else (split,)
    found: list[Entry] = []
    for name in names:
        path = folder / f"{name}.jsonl"
        if path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
            found += [Entry.model_validate_json(line) for line in lines if line.strip()]
    return found


def load_drafts(path: Path | None = None) -> list[Draft]:
    path = path or DRAFTS
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Draft.model_validate_json(line) for line in lines if line.strip()]


def save_drafts(drafts: list[Draft], path: Path | None = None) -> None:
    path = path or DRAFTS
    if not drafts:
        path.unlink(missing_ok=True)
        return
    path.write_text("".join(d.model_dump_json() + "\n" for d in drafts), encoding="utf-8")


def _cited_section(canonical: str) -> str:
    if found := re.match(r"comment(\d+)", canonical):
        return f"1006.{found.group(1)}"
    return section_of(canonical).removeprefix("12cfr").removeprefix("15usc")


def problems(rule: Rule, others: list[Rule]) -> list[str]:
    """Why a rule can't join the catalog; empty when it can."""
    found: list[str] = []
    topics = {t.id: t for t in load_topics()}
    topic = topics.get(rule.topic)
    if topic is None:
        return [f"unknown topic {rule.topic!r}"]
    if rule.passage not in topic.passages:
        return [f"passage {rule.passage!r} isn't read by topic {rule.topic!r}"]
    passage = passages()[rule.passage]
    text = norm_text(passage.text)
    for quote in rule.evidence:
        q = norm_text(quote)
        if len(q) < MIN_QUOTE:
            found.append(f"quote too short: {quote!r}")
        elif q not in text:
            found.append(f"quote not in {rule.passage}: {quote[:80]!r}")
    if passage.is_law:
        canonical = norm_citation(rule.citation or "")
        if canonical is None:
            found.append(f"citation missing or unreadable: {rule.citation!r}")
        elif _cited_section(canonical) != passage.section:
            found.append(f"cites {rule.citation!r}, outside {passage.section}")
    elif rule.citation:
        found.append("a guidance entry has no citation")
    statement = norm_text(rule.statement)
    if any(norm_text(o.statement) == statement for o in others):
        found.append("the same statement is already in the catalog")
    return found


def next_id(split: str, existing: list[Entry]) -> str:
    prefix = PREFIX[split]
    numbers = [int(e.id[2:]) for e in existing if e.id.startswith(prefix) and e.id[2:].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:02d}"


def approve(draft: Draft, folder: Path | None = None) -> Entry:
    folder = folder or CATALOG
    split = split_for(draft.statement)
    entry = Entry(
        id=next_id(split, load_entries("all", folder)),
        **draft.model_dump(exclude={"draft_id"}),
    )
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{split}.jsonl").open("a", encoding="utf-8") as out:
        out.write(entry.model_dump_json() + "\n")
    return entry


@dataclass
class Checked:
    draft: Draft
    problems: list[str] = field(default_factory=list[str])


def show(item: Checked) -> str:
    d = item.draft
    lines = [
        f"\n{d.draft_id} [{'broken' if item.problems else 'ok'}] {d.topic}, "
        f"would join {split_for(d.statement)}",
        f"  rule:     {d.statement}",
        f"  cites:    {d.citation or '(guidance page)'} in {d.passage}",
    ]
    lines += [f"  evidence: {q}" for q in d.evidence]
    lines += [f"  problem:  {p}" for p in item.problems]
    return "\n".join(lines)


Ask = Callable[[str], str]
Edit = Callable[[str], str]


def review(
    ask: Ask = input,
    edit: Edit | None = None,
    drafts_path: Path | None = None,
    folder: Path | None = None,
) -> int:
    """Ask a person about each draft. Returns how many were approved."""
    from evals.rights import edit_in_editor  # noqa: PLC0415 - only the interactive path needs it

    edit = edit or edit_in_editor
    remaining = load_drafts(drafts_path)
    if not remaining:
        print("No drafts to review.")
        return 0
    approved, index = 0, 0
    while index < len(remaining):
        draft = remaining[index]
        item = Checked(draft, problems(draft, [*load_entries("all", folder)]))
        print(show(item))
        options = "[e]dit, [s]kip, [q]uit" if item.problems else "[a]pprove, [e]dit, [s]kip, [q]uit"
        answer = ask(f"  {options}? ").strip().lower()[:1]
        if answer == "a" and not item.problems:
            entry = approve(draft, folder)
            print(f"  approved as {entry.id}")
            remaining.pop(index)
            approved += 1
            save_drafts(remaining, drafts_path)
        elif answer == "e":
            text = edit(json.dumps(draft.model_dump(mode="json"), indent=2) + "\n")
            try:
                remaining[index] = Draft.model_validate_json(text)
                save_drafts(remaining, drafts_path)
            except ValidationError as error:
                print(f"  not saved, the edit isn't a valid draft:\n{error}")
        elif answer == "s":
            index += 1
        elif answer == "q":
            break
        else:
            print("  choose one of the letters shown")
    print(f"\n{approved} approved, {len(remaining)} drafts left.")
    return approved


def check_all(drafts_path: Path | None = None, folder: Path | None = None) -> int:
    """Check every draft and entry; 1 if anything is broken."""
    entries = load_entries("all", folder)
    drafts = load_drafts(drafts_path)
    broken = 0
    for i, entry in enumerate(entries):
        if found := problems(entry, [*entries[:i]]):
            broken += 1
            print(f"{entry.id}: {'; '.join(found)}")
    for i, draft in enumerate(drafts):
        if found := problems(draft, [*entries, *drafts[:i]]):
            broken += 1
            print(show(Checked(draft, found)))
    counts = {s: len(load_entries(s, folder)) for s in SPLITS}
    by_topic: dict[str, int] = {}
    for rule in [*entries, *drafts]:
        by_topic[rule.topic] = by_topic.get(rule.topic, 0) + 1
    print(f"{len(drafts)} drafts, {len(entries)} entries {counts}, {broken} broken.")
    print("by topic: " + ", ".join(f"{t} {n}" for t, n in sorted(by_topic.items())))
    return 1 if broken else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.extraction")
    parser.add_argument("command", choices=["check", "review"])
    args = parser.parse_args(argv)
    if args.command == "review":
        review()
        return 0
    return check_all()


if __name__ == "__main__":
    sys.exit(main())
