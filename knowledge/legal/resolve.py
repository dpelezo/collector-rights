"""Resolve extracted items into a draft release, deterministically (#127). No model.

- **Canonical ids, keyed by citation.** Each rule's id is its canonical citation
  (`12cfr1006.6(b)(1)(i)`, `15usc1692c(a)(1)`, `comment6(b)(1)-1`, or the guidance page's
  id) plus a short hash of its normalised statement, so the same rule gets the same id in
  every build and two rules from one paragraph get two ids.
- **Exact duplicates are merged**, keeping every source: items whose statements are equal
  once case, punctuation, plurals and filler words are ignored become one rule, with
  each item's passage, citation and quotes kept as a source.
- **Near duplicates are listed for review**, never merged: rules whose wording overlaps
  heavily (NEAR or more, by word sets), such as a CFPB page restating Reg F, or Reg F
  restating the FDCPA.
- **Conflicts are kept side by side**: similar rules from different passages that state
  the same kind of quantity (days, times of day, a count of calls, dollars, years) with
  values that share nothing (5 days against 7). Where the values overlap but differ
  (5 days against 5 and 10), one rule only states less: that's listed as differing
  detail, for review. Section and paragraph numbers are identifiers, not quantities.

Writes `knowledge/resolved/rules.jsonl` (the draft release) and `report.json` (the
validation report). `check` rebuilds both and fails if the committed files differ.

    uv run python -m knowledge.legal.resolve build
    uv run python -m knowledge.legal.resolve check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from evals.rights import norm_citation, norm_text
from knowledge.legal.extract import OUT as EXTRACTED
from knowledge.legal.extract import Extracted, Kind, load_items

OUT = Path(__file__).parent / "resolved"
NEAR = 0.6  # word-set overlap (Jaccard) for a near duplicate
SIMILAR = 0.4  # overlap, ignoring numbers, for two rules to be compared for a conflict

FILLER = frozenset(
    ("a", "an", "the", "any", "such", "that", "which", "this", "these", "those", "its", "their")
)
# Order for picking a merged rule's lead source: law before guidance, rule text first.
_SOURCE_RANK = {"reg-f": 0, "fdcpa": 1}


class Source(BaseModel):
    item: str
    topic: str
    passage: str
    source: str
    citation: str | None
    evidence: list[str]


class Rule(BaseModel):
    id: str
    kind: Kind
    statement: str
    citation: str | None
    topics: list[str]
    sources: list[Source]


# ---- normalising ----------------------------------------------------------------------


_SHORTEST_PLURAL = 4  # "days" -> "day"; "bus" and "is" stay


def _singular(word: str) -> str:
    if (
        len(word) >= _SHORTEST_PLURAL
        and word.endswith("s")
        and not word.endswith(("ss", "us", "is"))
    ):
        return word[:-1]
    return word


def words(statement: str) -> list[str]:
    """Lower-case words with punctuation, plurals and filler words removed."""
    text = re.sub(r"[^a-z0-9$ ]+", " ", norm_text(statement).replace("'", ""))
    return [_singular(w) for w in text.split() if w not in FILLER]


def key(statement: str) -> str:
    return " ".join(words(statement))


def citation_key(item: Extracted | Rule, source: str) -> str:
    canonical = norm_citation(item.citation) if item.citation else None
    return canonical or source


def rule_id(cite_key: str, statement: str) -> str:
    return f"{cite_key}:{hashlib.sha256(key(statement).encode()).hexdigest()[:6]}"


# ---- quantities -----------------------------------------------------------------------

_NUMBER_WORDS = {
    w: n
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
} | {"fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45, "sixty": 60, "ninety": 90}
_NUM = r"(\$[\d,]+(?:\.\d+)?|\d[\d,]*(?::\d\d)?|" + "|".join(_NUMBER_WORDS) + r")"
_UNITS = {
    "a.m.": "time",
    "p.m.": "time",
    "o'clock": "time",
    "day": "days",
    "days": "days",
    "business days": "days",
    "calendar days": "days",
    "time": "count",
    "times": "count",
    "year": "years",
    "years": "years",
    "month": "months",
    "months": "months",
}
_QUANTITY = re.compile(
    _NUM
    + r"[\s-]+("
    + "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True))
    + r")(?!\w)",
    re.I,
)
_DOLLARS = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
_CITES = re.compile(r"(§+\s*|section\s+|sections\s+|paragraphs?\s+)[\w.()\-, ]+", re.I)


def _value(raw: str) -> str:
    raw = raw.lower().replace(",", "").removesuffix(":00")  # 8:00 a.m. is 8 o'clock
    return str(_NUMBER_WORDS[raw]) if raw in _NUMBER_WORDS else raw.lstrip("$")


def quantities(statement: str) -> dict[str, set[str]]:
    """Kind of quantity -> values stated, ignoring section and paragraph references."""
    text = _CITES.sub(" ", norm_text(statement))
    found: dict[str, set[str]] = {}
    for number, unit in _QUANTITY.findall(text):
        found.setdefault(_UNITS[unit.lower()], set()).add(_value(number))
    for amount in _DOLLARS.findall(text):
        found.setdefault("dollars", set()).add(amount.replace(",", ""))
    return found


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def _content(statement: str) -> set[str]:
    return {w for w in words(statement) if not re.fullmatch(r"[\d$.,:]+", w)}


# ---- resolving ------------------------------------------------------------------------


def _lead(group: list[Extracted]) -> Extracted:
    def rank(item: Extracted) -> tuple[int, int]:
        comment = 1 if item.passage.startswith("reg-f:comment") else 0
        return (_SOURCE_RANK.get(item.source, 2), comment)

    return min(group, key=rank)


def merge(items: Iterable[Extracted]) -> list[Rule]:
    """Exact duplicates become one rule; order follows the first item of each group."""
    groups: dict[str, list[Extracted]] = {}
    for item in items:
        groups.setdefault(key(item.statement), []).append(item)
    rules: list[Rule] = []
    for group in groups.values():
        lead = _lead(group)
        sources = [
            Source(
                item=i.id,
                topic=i.topic,
                passage=i.passage,
                source=i.source,
                citation=i.citation,
                evidence=i.evidence,
            )
            for i in group
        ]
        rules.append(
            Rule(
                id=rule_id(citation_key(lead, lead.source), lead.statement),
                kind=lead.kind,
                statement=lead.statement,
                citation=lead.citation,
                topics=sorted({i.topic for i in group}),
                sources=sources,
            )
        )
    return rules


@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    overlap: float


def near_duplicates(rules: list[Rule]) -> list[Pair]:
    sets = [set(words(r.statement)) for r in rules]
    found: list[Pair] = []
    for i, first in enumerate(rules):
        for j in range(i + 1, len(rules)):
            score = _overlap(sets[i], sets[j])
            if score >= NEAR:
                found.append(Pair(first.id, rules[j].id, round(score, 3)))
    return found


def _passages(rule: Rule) -> set[str]:
    return {s.passage for s in rule.sources}


def conflicts(rules: list[Rule]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(conflicts, differing detail): similar rules from different passages stating the
    same kind of quantity with values that share nothing, or that overlap but differ."""
    found: list[dict[str, Any]] = []
    detail: list[dict[str, Any]] = []
    stated = [(r, quantities(r.statement), _content(r.statement)) for r in rules]
    stated = [s for s in stated if s[1]]
    for i, (a, qa, ca) in enumerate(stated):
        for b, qb, cb in stated[i + 1 :]:
            if _passages(a) & _passages(b) or _overlap(ca, cb) < SIMILAR:
                continue
            for kind in sorted(qa.keys() & qb.keys()):
                if qa[kind] != qb[kind]:
                    (detail if qa[kind] & qb[kind] else found).append(
                        {
                            "kind": kind,
                            "overlap": round(_overlap(ca, cb), 3),
                            "rules": [
                                {"id": a.id, "values": sorted(qa[kind]), "statement": a.statement},
                                {"id": b.id, "values": sorted(qb[kind]), "statement": b.statement},
                            ],
                        }
                    )
    return found, detail


def problems(rules: list[Rule], items: list[Extracted]) -> list[str]:
    """What would make the draft release invalid."""
    found: list[str] = []
    ids = [r.id for r in rules]
    if len(ids) != len(set(ids)):
        found.append("rule ids are not unique")
    used = [s.item for r in rules for s in r.sources]
    if sorted(used) != sorted(i.id for i in items):
        found.append("items are not each in exactly one rule")
    found += [f"{r.id}: no sources" for r in rules if not r.sources]
    return found


def build(items: list[Extracted]) -> tuple[list[Rule], dict[str, Any]]:
    rules = merge(items)
    merged = [r for r in rules if len(r.sources) > 1]
    near = near_duplicates(rules)
    by_id = {r.id: r for r in rules}
    clash, detail = conflicts(rules)
    report: dict[str, Any] = {
        "items": len(items),
        "rules": len(rules),
        "merged": {
            "rules": len(merged),
            "items": sum(len(r.sources) for r in merged),
            "groups": [{"id": r.id, "items": [s.item for s in r.sources]} for r in merged],
        },
        "near_duplicates": {
            "threshold": NEAR,
            "pairs": [
                {**p.__dict__, "statements": [by_id[p.a].statement, by_id[p.b].statement]}
                for p in near
            ],
        },
        "conflicts": clash,
        "differing_detail": detail,
        "problems": problems(rules, items),
    }
    return rules, report


# ---- files ----------------------------------------------------------------------------


def render(rules: list[Rule], report: dict[str, Any]) -> dict[str, str]:
    return {
        "rules.jsonl": "".join(r.model_dump_json() + "\n" for r in rules),
        "report.json": json.dumps(report, indent=2, ensure_ascii=False) + "\n",
    }


def load_rules(out: Path = OUT) -> list[Rule]:
    path = out / "rules.jsonl"
    if not path.exists():
        return []
    return [Rule.model_validate_json(line) for line in path.read_text().splitlines() if line]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.legal.resolve")
    parser.add_argument("command", choices=["build", "check"])
    parser.add_argument("--items", type=Path, default=EXTRACTED)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    items = load_items(args.items)
    rules, report = build(items)
    files = render(rules, report)
    if args.command == "build":
        args.out.mkdir(parents=True, exist_ok=True)
        for name, text in files.items():
            (args.out / name).write_text(text, encoding="utf-8")
    else:
        stale = [
            n
            for n, t in files.items()
            if not (args.out / n).exists() or (args.out / n).read_text() != t
        ]
        if stale:
            print(f"out of date: {', '.join(stale)}; run `python -m knowledge.legal.resolve build`")
            return 1
    print(
        f"{report['items']} items -> {report['rules']} rules; "
        f"{report['merged']['rules']} merged from {report['merged']['items']} items; "
        f"{len(report['near_duplicates']['pairs'])} near-duplicate pairs; "
        f"{len(report['conflicts'])} conflicts; "
        f"{len(report['differing_detail'])} with differing detail; "
        f"{len(report['problems'])} problems."
    )
    return 1 if report["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
