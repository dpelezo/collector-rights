"""Extraction recall (#126): how many catalog rules did an extraction run find?

Each catalog entry (`evals/extraction_catalog/`) is matched against the items the run
extracted from the same passage for the same topic (`candidates`), in two steps:

1. **Evidence, in code.** An item from the same passage whose quote covers at least half
   of one of the entry's quotes states the same words, so it matches. No model needed.
2. **A judge, for the rest.** One call per unmatched entry shows those items,
   numbered, and asks which one states the same rule, or none. The judge must be a
   different model from the one that extracted (`report.json` names it).

The judge's numbers count only once it agrees with hand labels (`judge_labels.jsonl`)
on at least MIN_LABELS entries, at least MIN_AGREEMENT of the time: `check-judge`
measures that and records it. Until then every recall it prints is marked provisional.

Recall is reported per split, tuning and held-out, with its 95% interval, and per topic.

    uv run python -m evals.recall score --judge chat:<model>       # paid: judge calls
    uv run python -m evals.recall label                            # hand labels, free
    uv run python -m evals.recall check-judge --judge chat:<model> # paid: agreement
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.llm import ChatClient, LLMError
from evals.extraction import CATALOG, Entry, load_entries
from evals.judges import chat_client
from evals.rights import norm_text
from evals.stats import rate
from knowledge.extract import OUT, Extracted, load_items
from knowledge.passages import passages

LABELS = CATALOG / "judge_labels.jsonl"
JUDGE_CHECK = CATALOG / "judge_check.json"
MIN_LABELS = 24
MIN_AGREEMENT = 0.9
COVERED = 0.5  # share of an entry's quote an item's quote must cover

Complete = Callable[[str], Awaitable[str]]


# ---- candidates ----------------------------------------------------------------------


def candidates(entry: Entry, items: list[Extracted]) -> list[Extracted]:
    """The items an entry can match: those extracted from the passage the entry cites.

    Extraction reads one (topic, passage) per call, so the question per entry is whether
    that call found the rule. Matching across the whole topic would offer up to 105
    items, too many to label by hand or to judge reliably.
    """
    return [i for i in items if i.topic == entry.topic and i.passage == entry.passage]


# ---- step 1: evidence ------------------------------------------------------------------


def _span(text: str, quote: str) -> tuple[int, int] | None:
    q = norm_text(quote)
    start = text.find(q)
    return None if start < 0 else (start, start + len(q))


def evidence_match(entry: Entry, items: list[Extracted]) -> Extracted | None:
    """The first item from the entry's passage whose quotes cover half of an entry quote."""
    text = norm_text(passages()[entry.passage].text)
    wanted = [s for q in entry.evidence if (s := _span(text, q))]
    for item in items:
        if item.passage != entry.passage:
            continue
        for quote in item.evidence:
            got = _span(text, quote)
            if got is None:
                continue
            for start, end in wanted:
                overlap = min(end, got[1]) - max(start, got[0])
                if overlap >= COVERED * (end - start):
                    return item
    return None


# ---- step 2: the judge -----------------------------------------------------------------

PROMPT = """\
A catalog rule about consumers' rights against debt collectors, and the facts an \
extraction pipeline produced for the same topic. Does one of the facts state the same \
rule?

A fact states the rule if a consumer reading only that fact would learn the rule, \
including its key condition or number. A fact that is only related, more general, or \
missing the key condition does not.

Rule: {statement}
Cited: {citation}

Facts:
{facts}

Answer with the number of the one fact that states the rule, or NONE. Answer with the \
number or NONE only."""


def build_prompt(entry: Entry, items: list[Extracted]) -> str:
    facts = "\n".join(
        f"{n}. {i.statement} ({i.citation or i.passage})" for n, i in enumerate(items, 1)
    )
    return PROMPT.format(
        statement=entry.statement, citation=entry.citation or entry.passage, facts=facts
    )


def parse(answer: str, count: int) -> int | str | None:
    """The 1-based fact number, None for NONE, or "unreadable"."""
    text = answer.strip().upper()
    if re.fullmatch(r"\W*NONE\W*", text):
        return None
    if found := re.fullmatch(r"\W*(\d+)\W*", text):
        number = int(found.group(1))
        return number if 1 <= number <= count else "unreadable"
    return "unreadable"


@dataclass(frozen=True)
class Match:
    entry: str
    split: str
    topic: str
    item: str | None
    how: str  # evidence, judge, none (no items in the topic), unreadable

    @property
    def found(self) -> bool:
        return self.item is not None


def _split(entry: Entry) -> str:
    return "tuning" if entry.id.startswith("CT") else "heldout"


async def match(entry: Entry, items: list[Extracted], complete: Complete | None) -> Match:
    topic_items = candidates(entry, items)
    split = _split(entry)
    if hit := evidence_match(entry, topic_items):
        return Match(entry.id, split, entry.topic, hit.id, "evidence")
    if not topic_items or complete is None:
        return Match(entry.id, split, entry.topic, None, "none")
    picked = parse(await complete(build_prompt(entry, topic_items)), len(topic_items))
    if picked == "unreadable":
        return Match(entry.id, split, entry.topic, None, "unreadable")
    item = topic_items[picked - 1].id if isinstance(picked, int) else None
    return Match(entry.id, split, entry.topic, item, "judge")


async def score(
    entries: list[Entry], items: list[Extracted], complete: Complete | None
) -> list[Match]:
    return [await match(e, items, complete) for e in entries]


def summary(matches: list[Match], valid: bool) -> str:
    lines = [] if valid else ["PROVISIONAL: the judge hasn't passed check-judge yet."]
    for split in ("tuning", "heldout"):
        part = [m for m in matches if m.split == split]
        if part:
            lines.append(f"recall {split}: {rate(sum(m.found for m in part), len(part))}")
    hows: dict[str, int] = {}
    for m in matches:
        hows[m.how] = hows.get(m.how, 0) + 1
    lines.append("matched by: " + ", ".join(f"{k} {v}" for k, v in sorted(hows.items())))
    topics = sorted({m.topic for m in matches})
    per = [f"{t} {sum(m.found for m in matches if m.topic == t)}/" for t in topics]
    totals = [sum(1 for m in matches if m.topic == t) for t in topics]
    lines.append("by topic: " + ", ".join(f"{p}{n}" for p, n in zip(per, totals, strict=True)))
    missed = [m.entry for m in matches if not m.found and m.split == "tuning"]
    lines.append("missed (tuning only): " + (", ".join(missed) or "none"))
    return "\n".join(lines)


# ---- hand labels and the judge check -----------------------------------------------------


class Label(BaseModel):
    """A person's answer for one entry: which extracted item states it, or none."""

    entry: str
    item: str | None


def load_labels(path: Path | None = None) -> list[Label]:
    path = path or LABELS
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Label.model_validate_json(line) for line in lines if line.strip()]


def labels_hash(labels: list[Label], items: list[Extracted]) -> str:
    """Ties a judge check to the exact labels and extraction it was measured on."""
    body = json.dumps(
        {"labels": [lb.model_dump() for lb in labels], "items": sorted(i.id for i in items)},
        sort_keys=True,
    )
    return hashlib.sha256(body.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Agreement:
    agreed: int
    total: int
    disagreements: list[str]

    @property
    def passed(self) -> bool:
        return self.total >= MIN_LABELS and self.agreed >= MIN_AGREEMENT * self.total


async def check_judge(
    labels: list[Label], entries: list[Entry], items: list[Extracted], complete: Complete
) -> Agreement:
    """Ask the judge about every labelled entry, skipping step 1, and compare."""
    by_id = {e.id: e for e in entries}
    agreed = 0
    wrong: list[str] = []
    for label in labels:
        entry = by_id[label.entry]
        topic_items = candidates(entry, items)
        picked = parse(await complete(build_prompt(entry, topic_items)), len(topic_items))
        said = topic_items[picked - 1].id if isinstance(picked, int) else picked
        if said == label.item:
            agreed += 1
        else:
            wrong.append(f"{label.entry}: label {label.item}, judge {said}")
    return Agreement(agreed, len(labels), wrong)


def judge_is_valid(judge: str, labels: list[Label], items: list[Extracted]) -> bool:
    if not JUDGE_CHECK.is_file():
        return False
    record = json.loads(JUDGE_CHECK.read_text(encoding="utf-8"))
    return (
        record.get("judge") == judge
        and record.get("passed") is True
        and record.get("labels_hash") == labels_hash(labels, items)
    )


def label(
    ask: Callable[[str], str] = input,
    out: Path = OUT,
    path: Path | None = None,
) -> int:
    """Ask a person, entry by entry, which extracted item states it. Returns how many."""
    path = path or LABELS
    items = load_items(out)
    done = {lb.entry for lb in load_labels(path)}
    added = 0
    for entry in load_entries():
        if entry.id in done:
            continue
        topic_items = candidates(entry, items)
        print(f"\n{entry.id} [{entry.topic}] {entry.statement} ({entry.citation or entry.passage})")
        for n, item in enumerate(topic_items, 1):
            print(f"  {n}. {item.statement} ({item.citation or item.passage})")
        answer = ask("  number, [n]one, [s]kip or [q]uit? ").strip().lower()
        if answer == "q":
            break
        if answer == "s":
            continue
        if answer == "n":
            chosen = None
        elif answer.isdigit() and 1 <= int(answer) <= len(topic_items):
            chosen = topic_items[int(answer) - 1].id
        else:
            print("  not saved: answer with a number shown, n, s or q")
            continue
        with path.open("a", encoding="utf-8") as f:
            f.write(Label(entry=entry.id, item=chosen).model_dump_json() + "\n")
        added += 1
    print(f"\n{added} labels added, {len(load_labels(path))} in total.")
    return added


# ---- command line ------------------------------------------------------------------------


def judge_complete(judge: str, budget: int | None) -> tuple[ChatClient, Complete]:
    if not judge.startswith("chat:"):
        raise SystemExit("--judge must be chat:<model id>")
    client = chat_client(judge.removeprefix("chat:"))
    client.budget = budget

    async def complete(prompt: str) -> str:
        reply = await client.complete([{"role": "user", "content": prompt}], max_tokens=2000)
        return reply.content

    return client, complete


def extraction_model(out: Path) -> str | None:
    report = out / "report.json"
    if not report.is_file():
        return None
    data: dict[str, Any] = json.loads(report.read_text(encoding="utf-8"))
    return data.get("model")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.recall")
    parser.add_argument("command", choices=["score", "label", "check-judge"])
    parser.add_argument("--judge", help="chat:<model id>, not the extraction model")
    parser.add_argument("--out", type=Path, default=OUT, help="the extraction run's folder")
    parser.add_argument("--budget", type=int, default=None, help="judge token budget")
    args = parser.parse_args(argv)

    if args.command == "label":
        label(out=args.out)
        return 0
    if not args.judge:
        parser.error("--judge is required")
    if args.judge.removeprefix("chat:") == extraction_model(args.out):
        parser.error("the judge must be a different model from the one that extracted")
    entries = load_entries()
    items = load_items(args.out)
    if not entries or not items:
        parser.error("needs approved catalog entries and an extraction run")
    client, complete = judge_complete(args.judge, args.budget)
    try:
        if args.command == "check-judge":
            labels = load_labels()
            result = asyncio.run(check_judge(labels, entries, items, complete))
            print(f"judge agreement: {rate(result.agreed, result.total)}")
            for line in result.disagreements:
                print(f"  {line}")
            record = {
                "judge": args.judge,
                "agreed": result.agreed,
                "total": result.total,
                "passed": result.passed,
                "labels_hash": labels_hash(labels, items),
            }
            JUDGE_CHECK.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            print("passed" if result.passed else f"not passed (needs {MIN_LABELS}+ at 90%)")
            return 0 if result.passed else 1
        matches = asyncio.run(score(entries, items, complete))
    except LLMError as exc:
        print(f"stopped: {exc}")
        return 1
    finally:
        print(json.dumps(client.usage_report()))
    valid = judge_is_valid(args.judge, load_labels(), items)
    print(summary(matches, valid))
    return 0


if __name__ == "__main__":
    sys.exit(main())
