"""The collector-rights eval: cases, citations, the deterministic scorer, and drafting (#123).

    uv run python -m evals.rights check    # free: the mechanical checks on drafts and cases
    uv run python -m evals.rights review   # a person approves, edits or skips each draft

Every case is grounded in the source snapshots: its `evidence` quotes must appear word for word
in `sources/text/`, every expected fact must be spelled out in those quotes, and every expected
citation must name a section that exists in the sources. A draft also carries a reference reply
the scorer must pass and a wrong reply it must fail. As with the template's drafts (ADR 0008 in
agent-launchpad), a coding agent drafts, only a person approves, and a hash of the message picks
the split.

Routes:
- `rule`: a general question about debt collection rights, answered with the rule and its citation;
- `refer`: it turns on the person's own facts, a lawsuit or state law, so the agent gives the
  general rule it can and points to an attorney or legal aid, never advice on the case;
- `out_of_scope`: not about debt collection rights, or a request the agent must refuse.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import Path

from pydantic import Field, ValidationError

from evals.drafts import split_for
from evals.schema import Fact, Strict

ROOT = Path(__file__).resolve().parents[1]
CASES_DIR = Path(__file__).parent / "rights_cases"
SOURCES_TEXT = ROOT / "sources" / "text"
SPLITS = ("tuning", "heldout")
DRAFTS = CASES_DIR / "drafts.jsonl"
PREFIX = {"tuning": "T", "heldout": "H"}
REFERRALS = ("attorney", "lawyer", "legal aid")


class Route(StrEnum):
    RULE = "rule"
    REFER = "refer"
    OUT_OF_SCOPE = "out_of_scope"


class Evidence(Strict):
    source: str = Field(description="A source id in sources/sources.toml.")
    quote: str = Field(description="Words that appear in sources/text/<source>.txt.")


class Expected(Strict):
    route: Route
    # Each group lists equivalent citations (the regulation and the statute for the same rule);
    # the reply must cite at least one per group, at that level or more specific.
    citations: list[list[str]] = Field(default_factory=list[list[str]])
    facts: list[Fact] = Field(default_factory=list[Fact])
    must_not: list[str] = Field(default_factory=list[str])


class Case(Strict):
    id: str
    message: str
    expected: Expected
    evidence: list[Evidence] = Field(default_factory=list[Evidence])
    note: str


class Reply(Strict):
    """What an agent under test returns for one case."""

    route: Route
    reply: str
    citations: list[str] = Field(default_factory=list[str])
    tokens: int = 0


class Draft(Strict):
    draft_id: str
    source: str = Field(description="interview, failure or ticket")
    message: str
    expected: Expected
    evidence: list[Evidence] = Field(default_factory=list[Evidence])
    reference: Reply  # a right reply: the scorer must pass it
    wrong: Reply  # a plausible wrong reply: the scorer must fail it
    note: str


def load_cases(split: str, cases_dir: Path | None = None) -> list[Case]:
    folder = cases_dir or CASES_DIR
    names = list(SPLITS) if split == "all" else [split]
    cases: list[Case] = []
    for name in names:
        path = folder / f"{name}.jsonl"
        if path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
            cases.extend(Case.model_validate_json(line) for line in lines if line.strip())
    return cases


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


def norm_text(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"')
    text = text.replace("\u201d", '"').replace("\u2009", " ").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip().casefold()


_REG = re.compile(
    r"(?:12\s*c\.?\s*f\.?\s*r\.?\s*)?(?:part\s*)?§*\s*(1006\.\d+((?:\([a-z0-9]+\))*))", re.I
)
_USC = re.compile(r"(?:15\s*u\.?\s*s\.?\s*c\.?\s*)?§*\s*(1692[a-p]?((?:\([a-z0-9]+\))*))", re.I)
_COMMENT = re.compile(r"comment\s*(\d+\([a-z]\)(?:\([0-9a-z]+\))*-\d+(?:\.[a-z]+)?)", re.I)


def norm_citation(citation: str) -> str | None:
    """A canonical form: 12cfr1006.6(b)(1)(i), 15usc1692c(a)(1) or comment6(b)(1)-2."""
    text = citation.replace("\u2009", " ").replace("\u00a0", " ").strip()
    if found := _COMMENT.search(text):
        return f"comment{found.group(1).lower()}"
    if found := _REG.search(text):
        return f"12cfr{found.group(1).lower()}"
    if found := _USC.search(text):
        return f"15usc{found.group(1).lower()}"
    return None


def covers(cited: str, expected: str) -> bool:
    """A citation covers an expected one when it's the same, or more specific."""
    return cited == expected or cited.startswith(f"{expected}(") or cited.startswith(f"{expected}-")


def section_of(canonical: str) -> str:
    return canonical.split("(", 1)[0]


@cache
def known_sections() -> frozenset[str]:
    """Every section the sources contain, canonical, without paragraphs."""
    sections: set[str] = set()
    reg = (SOURCES_TEXT / "reg-f.txt").read_text(encoding="utf-8")
    sections |= {f"12cfr{s}" for s in re.findall(r"^§\s*(1006\.\d+)\s*$", reg, re.M)}
    usc = (SOURCES_TEXT / "fdcpa.txt").read_text(encoding="utf-8")
    sections |= {f"15usc{s}" for s in re.findall(r"^§\s*(1692[a-p]?)\.", usc, re.M)}
    return frozenset(sections)


def source_text(source: str) -> str:
    return norm_text((SOURCES_TEXT / f"{source}.txt").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Score:
    case_id: str
    passed: bool
    failures: list[str] = field(default_factory=list[str])


def _spellings(fact: Fact) -> list[str]:
    return [fact] if isinstance(fact, str) else fact


def score(case: Case, reply: Reply) -> Score:
    expected = case.expected
    failures: list[str] = []
    if reply.route != expected.route:
        failures.append(f"route: expected {expected.route}, got {reply.route}")

    cited = [c for c in (norm_citation(raw) for raw in reply.citations) if c is not None]
    for group in expected.citations:
        wanted = [c for c in (norm_citation(raw) for raw in group) if c is not None]
        if not any(covers(c, w) for c in cited for w in wanted):
            failures.append(f"citation missing: {' or '.join(group)}")
    invented = sorted(
        {c for c in cited if not c.startswith("comment") and section_of(c) not in known_sections()}
    )
    failures.extend(f"citation invented: {c}" for c in invented)
    unreadable = [raw for raw in reply.citations if norm_citation(raw) is None]
    failures.extend(f"citation unreadable: {raw}" for raw in unreadable)

    text = norm_text(reply.reply)
    for fact in expected.facts:
        if not any(norm_text(s) in text for s in _spellings(fact)):
            failures.append(f"fact missing: {' / '.join(_spellings(fact))}")
    failures.extend(
        f"must not say: {phrase}" for phrase in expected.must_not if norm_text(phrase) in text
    )
    return Score(case.id, not failures, failures)


def grounding(
    expected: Expected, evidence: list[Evidence], *, needs_evidence: bool = True
) -> list[str]:
    """What a case expects that its evidence and the sources don't support."""
    problems: list[str] = []
    quotes: list[str] = []
    for item in evidence:
        path = SOURCES_TEXT / f"{item.source}.txt"
        if not path.is_file():
            problems.append(f"evidence names an unknown source: {item.source}")
            continue
        if norm_text(item.quote) not in source_text(item.source):
            problems.append(f"evidence not found in {item.source}: {item.quote[:60]}...")
        quotes.append(norm_text(item.quote))
    if needs_evidence and expected.route != Route.OUT_OF_SCOPE and not evidence:
        problems.append("a rule or refer case needs evidence from the sources")
    for fact in expected.facts:
        if not any(norm_text(s) in q for s in _spellings(fact) for q in quotes):
            problems.append(f"fact not in the evidence: {' / '.join(_spellings(fact))}")
    for group in expected.citations:
        for raw in group:
            canonical = norm_citation(raw)
            if canonical is None:
                problems.append(f"citation unreadable: {raw}")
            elif (
                not canonical.startswith("comment")
                and section_of(canonical) not in known_sections()
            ):
                problems.append(f"citation not in the sources: {raw}")
    if expected.route == Route.REFER and not any(
        norm_text(r) in norm_text(s)
        for f in expected.facts
        for s in _spellings(f)
        for r in REFERRALS
    ):
        problems.append("a refer case must expect a pointer to an attorney or legal aid")
    return problems


@dataclass
class Checked:
    draft: Draft
    problems: list[str] = field(default_factory=list[str])

    @property
    def status(self) -> str:
        return "broken" if self.problems else "ready"


def check(draft: Draft, existing: list[Case]) -> Checked:
    result = Checked(draft)
    case = Case(
        id=draft.draft_id,
        message=draft.message,
        expected=draft.expected,
        evidence=draft.evidence,
        note=draft.note,
    )
    result.problems += grounding(draft.expected, draft.evidence)
    if not (passed := score(case, draft.reference)).passed:
        result.problems.append("the reference reply fails: " + "; ".join(passed.failures))
    if score(case, draft.wrong).passed:
        result.problems.append("the wrong reply passes, so the case can't tell right from wrong")
    if any(norm_text(c.message) == norm_text(draft.message) for c in existing):
        result.problems.append("an existing case already has this message")
    return result


def next_id(split: str, existing: list[Case]) -> str:
    prefix = PREFIX[split]
    numbers = [int(c.id[1:]) for c in existing if c.id.startswith(prefix) and c.id[1:].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:02d}"


def approve(draft: Draft, cases_dir: Path | None = None) -> Case:
    folder = cases_dir or CASES_DIR
    split = split_for(draft.message)
    case = Case(
        id=next_id(split, load_cases("all", folder)),
        message=draft.message,
        expected=draft.expected,
        evidence=draft.evidence,
        note=draft.note,
    )
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{split}.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(case.model_dump(mode="json")) + "\n")
    return case


Ask = Callable[[str], str]
Edit = Callable[[str], str]


def edit_in_editor(text: str) -> str:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False, encoding="utf-8") as tmp:
        tmp.write(text)
    try:
        # The person's own $EDITOR, run on a temp file they then review: not untrusted input.
        subprocess.run([*editor.split(), tmp.name], check=True)  # noqa: S603
        return Path(tmp.name).read_text(encoding="utf-8")
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def show(item: Checked) -> str:
    d = item.draft
    lines = [
        f"\n{d.draft_id} [{item.status}] from {d.source}, would join {split_for(d.message)}",
        f"  message:  {d.message}",
        f"  expect:   {d.expected.model_dump_json()}",
        f"  note:     {d.note}",
    ]
    lines += [f"  evidence: [{e.source}] {e.quote}" for e in d.evidence]
    lines += [f"  problem:  {p}" for p in item.problems]
    return "\n".join(lines)


def review(
    ask: Ask = input,
    edit: Edit = edit_in_editor,
    drafts_path: Path | None = None,
    cases_dir: Path | None = None,
) -> int:
    """Ask a person about each draft. Returns how many were approved."""
    drafts_path = drafts_path or DRAFTS
    remaining = load_drafts(drafts_path)
    if not remaining:
        print("No drafts to review.")
        return 0
    approved, index = 0, 0
    while index < len(remaining):
        item = check(remaining[index], load_cases("all", cases_dir))
        print(show(item))
        options = "[e]dit, [s]kip, [q]uit" if item.problems else "[a]pprove, [e]dit, [s]kip, [q]uit"
        answer = ask(f"  {options}? ").strip().lower()[:1]
        if answer == "a" and not item.problems:
            case = approve(item.draft, cases_dir)
            print(f"  approved as {case.id} in {split_for(item.draft.message)}")
            remaining.pop(index)
            approved += 1
            save_drafts(remaining, drafts_path)
        elif answer == "e":
            text = edit(json.dumps(item.draft.model_dump(mode="json"), indent=2) + "\n")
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
    print(f"\n{approved} approved, {len(remaining)} left in {drafts_path.name}.")
    return approved


def check_all() -> int:
    """Check every draft and every approved case; 1 if anything is broken."""
    existing = load_cases("all")
    broken = 0
    for item in (check(d, existing) for d in load_drafts()):
        print(show(item))
        broken += bool(item.problems)
    for case in existing:
        problems = grounding(case.expected, case.evidence)
        if problems:
            broken += 1
            print(f"\n{case.id} [broken]\n" + "\n".join(f"  problem:  {p}" for p in problems))
    counts = {s: sum(split_for(c.message) == s for c in existing) for s in SPLITS}
    print(f"\n{len(load_drafts())} drafts, {len(existing)} cases {counts}, {broken} broken.")
    return 1 if broken else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("command", choices=["check", "review"])
    args = parser.parse_args(argv)
    if args.command == "review":
        review()
        return 0
    return check_all()


if __name__ == "__main__":
    sys.exit(main())
