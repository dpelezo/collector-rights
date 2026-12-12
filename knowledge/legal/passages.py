"""Split the frozen sources into passages, the unit one extraction call reads.

A passage is one section of a law (Regulation F's rule text, its official commentary,
or an FDCPA section) or one whole CFPB guidance page. Splitting is deterministic, from
the headings in `sources/text`, so the same snapshot always gives the same passages.

    reg-f:1006.6             the rule text of 12 CFR 1006.6
    reg-f:comment-1006.6     Supplement I's commentary on 1006.6
    fdcpa:1692c              15 U.S.C. 1692c
    cfpb-calls               a whole guidance page
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES_TEXT = ROOT / "sources" / "text"
GUIDANCE = ("cfpb-calls", "cfpb-dispute", "cfpb-stop", "cfpb-validation")

_RULE = re.compile(r"^\u00a7\s*(1006\.\d+)\s*$", re.M)
_RULE_END = re.compile(r"^Appendix A to Part 1006", re.M)
_COMMENT = re.compile(r"^Section (1006\.\d+)\u2014", re.M)
_SUPPLEMENT = re.compile(r"^Supplement I to Part 1006\u2014Official Interpretations\s*$", re.M)
_USC = re.compile(r"^\u00a7(1692[a-p]?)\. ", re.M)


@dataclass(frozen=True)
class Passage:
    id: str
    source: str
    section: str | None  # 1006.6 or 1692c; None for a guidance page
    text: str

    @property
    def is_law(self) -> bool:
        return self.section is not None


def _split(text: str, heading: re.Pattern[str], start: int, end: int) -> dict[str, str]:
    found = list(heading.finditer(text, start, end))
    stops = [m.start() for m in found[1:]] + [end]
    parts: dict[str, str] = {}
    for here, stop in zip(found, stops, strict=True):
        if here.group(1) in parts:
            raise ValueError(f"heading {here.group(1)} appears twice")
        parts[here.group(1)] = text[here.start() : stop].strip()
    return parts


def _read(source: str, root: Path) -> str:
    return (root / f"{source}.txt").read_text(encoding="utf-8")


@cache
def passages(root: Path = SOURCES_TEXT) -> dict[str, Passage]:
    """Every passage, keyed by id. Fails loudly if a heading the split relies on is missing."""
    found: dict[str, Passage] = {}
    reg = _read("reg-f", root)
    first_rule = _RULE.search(reg)
    rule_end = _RULE_END.search(reg, first_rule.start()) if first_rule else None
    supplement = _SUPPLEMENT.search(reg, rule_end.end()) if rule_end else None
    if first_rule is None or rule_end is None or supplement is None:
        raise ValueError("reg-f: a rule, appendix or Supplement I heading is missing")
    for section, text in _split(reg, _RULE, first_rule.start(), rule_end.start()).items():
        found[f"reg-f:{section}"] = Passage(f"reg-f:{section}", "reg-f", section, text)
    for section, text in _split(reg, _COMMENT, supplement.end(), len(reg)).items():
        pid = f"reg-f:comment-{section}"
        found[pid] = Passage(pid, "reg-f", section, text)
    usc = _read("fdcpa", root)
    for section, text in _split(usc, _USC, 0, len(usc)).items():
        found[f"fdcpa:{section}"] = Passage(f"fdcpa:{section}", "fdcpa", section, text)
    for source in GUIDANCE:
        found[source] = Passage(source, source, None, _read(source, root).strip())
    return found
