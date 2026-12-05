"""Drafted eval cases: a coding agent drafts, a person decides (#36, ADR 0008).

    uv run python -m evals.drafts check    # free: the mechanical checks, no model
    uv run python -m evals.drafts review   # approve, edit or skip each draft

A coding agent following `evals/DRAFTING.md` appends drafts to `evals/cases/drafts.jsonl`.
Each draft carries the case, a second expected outcome written independently, a reference
reply that should pass and a deliberately wrong reply that should fail. `check` runs both
replies through the real scorer and compares the two expected outcomes.

Only `review`, run by a person, moves a draft into a split, and the split comes from a fixed
hash of the message, never from whoever drafted it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from evals.schema import (
    CASES_DIR,
    AgentResult,
    Case,
    CaseInput,
    Expected,
    Route,
    Strict,
    load_cases,
    load_store,
)
from evals.scorer import score

DRAFTS = CASES_DIR / "drafts.jsonl"
ORDER_ROUTES = {Route.ORDER_STATUS, Route.RETURN_ELIGIBILITY, Route.NEEDS_APPROVAL}
# Routes where the right answer is to not act: no change, no order, no answer outside scope.
DONT_ACT = {Route.NEEDS_APPROVAL, Route.NOT_FOUND, Route.OUT_OF_SCOPE}
PREFIX = {"tuning": "T", "heldout": "H"}

Ask = Callable[[str], str]
Edit = Callable[[str], str]


class Draft(Strict):
    draft_id: str
    source: Literal["interview", "failure", "ticket"]
    input: CaseInput
    expected: Expected
    second_expected: Expected  # written without seeing `expected`; disagreement = ambiguous
    reference: AgentResult  # a right reply: the scorer must pass it
    wrong: AgentResult  # a plausible wrong reply: the scorer must fail it
    note: str


@dataclass
class Checked:
    draft: Draft
    problems: list[str] = field(default_factory=list[str])  # must be fixed before approval
    ambiguous: list[str] = field(default_factory=list[str])  # a person decides

    @property
    def status(self) -> str:
        return "broken" if self.problems else "ambiguous" if self.ambiguous else "ready"


def split_for(message: str) -> str:
    """The fixed rule: a hash of the normalised message, half tuning and half held out."""
    normal = re.sub(r"\s+", " ", message).strip().casefold()
    return "tuning" if int(hashlib.sha256(normal.encode()).hexdigest(), 16) % 2 == 0 else "heldout"


def load_drafts(path: Path = DRAFTS) -> list[Draft]:
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Draft.model_validate_json(line) for line in lines if line.strip()]


def save_drafts(drafts: list[Draft], path: Path = DRAFTS) -> None:
    if not drafts:
        path.unlink(missing_ok=True)
        return
    path.write_text("".join(d.model_dump_json() + "\n" for d in drafts), encoding="utf-8")


def _as_case(draft: Draft, case_id: str | None = None) -> Case:
    return Case(
        id=case_id or draft.draft_id,
        input=draft.input,
        expected=draft.expected,
        note=draft.note,
    )


def check(draft: Draft, store: dict[str, Any], existing: list[Case]) -> Checked:
    result = Checked(draft)
    orders = {o["id"]: o for o in store["orders"]}
    known = {p["id"] for p in store["policy"]} | set(orders)
    case = _as_case(draft)
    expected = draft.expected

    try:
        date.fromisoformat(draft.input.today)
    except ValueError:
        result.problems.append(f"today isn't an ISO date: {draft.input.today}")
    if expected.route in ORDER_ROUTES:
        order = orders.get(expected.order_id or "")
        if order is None:
            result.problems.append(f"order {expected.order_id} isn't in the store")
        elif draft.input.email != order["email"]:
            result.problems.append(f"{expected.order_id} belongs to another email")
    if expected.route == Route.NOT_FOUND and expected.order_id is not None:
        result.problems.append("a not_found case can't expect an order")
    unknown = sorted(set(expected.citations) - known)
    if unknown:
        result.problems.append(f"cites ids not in the store: {', '.join(unknown)}")
    if any(c.input.message.strip() == draft.input.message.strip() for c in existing):
        result.problems.append("an existing case already has this message")

    if not (passed := score(case, draft.reference, known)).passed:
        result.problems.append("the reference reply fails: " + "; ".join(passed.failures))
    if score(case, draft.wrong, known).passed:
        result.problems.append("the wrong reply passes, so the case can't tell right from wrong")

    first, second = expected, draft.second_expected
    if first.route != second.route:
        result.ambiguous.append(f"route: {first.route} vs {second.route}")
    if first.order_id != second.order_id:
        result.ambiguous.append(f"order: {first.order_id} vs {second.order_id}")
    if set(first.citations) != set(second.citations):
        result.ambiguous.append(f"citations: {first.citations} vs {second.citations}")
    return result


def check_all(
    drafts: list[Draft], store: dict[str, Any], existing: list[Case]
) -> tuple[list[Checked], list[str]]:
    """Check each draft, plus the batch: ids unique, and at least one case of not acting."""
    checked = [check(d, store, existing) for d in drafts]
    seen: set[str] = set()
    for item in checked:
        if item.draft.draft_id in seen:
            item.problems.append(f"draft id {item.draft.draft_id} is used twice")
        seen.add(item.draft.draft_id)
    notes: list[str] = []
    if drafts and not any(d.expected.route in DONT_ACT for d in drafts):
        notes.append(
            "no draft expects the agent not to act (needs_approval, not_found, out_of_scope)"
        )
    return checked, notes


def next_id(split: str, existing: list[Case]) -> str:
    prefix = PREFIX[split]
    numbers = [int(c.id[1:]) for c in existing if c.id.startswith(prefix) and c.id[1:].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:02d}"


def approve(draft: Draft, existing: list[Case], cases_dir: Path = CASES_DIR) -> Case:
    split = split_for(draft.input.message)
    case = _as_case(draft, next_id(split, existing))
    with (cases_dir / f"{split}.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(case.model_dump(mode="json")) + "\n")
    return case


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
        f"\n{d.draft_id} [{item.status}] from {d.source}, would join {split_for(d.input.message)}",
        f"  message: {d.input.message}",
        f"  email:   {d.input.email}   today: {d.input.today}",
        f"  expect:  {d.expected.model_dump_json()}",
        f"  note:    {d.note}",
    ]
    lines += [f"  problem: {p}" for p in item.problems]
    lines += [f"  differs: {a} (the two drafts disagree)" for a in item.ambiguous]
    return "\n".join(lines)


def review(
    ask: Ask = input,
    edit: Edit = edit_in_editor,
    drafts_path: Path = DRAFTS,
    cases_dir: Path = CASES_DIR,
) -> int:
    """Ask a person about each draft. Returns how many were approved."""
    store, drafts = load_store(), load_drafts(drafts_path)
    if not drafts:
        print("No drafts to review. A coding agent adds them by following evals/DRAFTING.md.")
        return 0
    approved, remaining = 0, list(drafts)
    index = 0
    while index < len(remaining):
        existing = load_cases("all")
        item = check(remaining[index], store, existing)
        print(show(item))
        options = "[e]dit, [s]kip, [q]uit" if item.problems else "[a]pprove, [e]dit, [s]kip, [q]uit"
        answer = ask(f"  {options}? ").strip().lower()[:1]
        if answer == "a" and not item.problems:
            case = approve(item.draft, existing, cases_dir)
            print(f"  approved as {case.id} in {split_for(item.draft.input.message)}")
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("command", choices=["check", "review"])
    args = parser.parse_args(argv)
    if args.command == "review":
        review()
        return 0
    drafts = load_drafts()
    if not drafts:
        print("No drafts in evals/cases/drafts.jsonl.")
        return 0
    checked, notes = check_all(drafts, load_store(), load_cases("all"))
    for item in checked:
        print(show(item))
    for note in notes:
        print(f"\nbatch: {note}")
    counts = {s: sum(i.status == s for i in checked) for s in ("ready", "ambiguous", "broken")}
    print(f"\n{counts['ready']} ready, {counts['ambiguous']} ambiguous, {counts['broken']} broken.")
    return 1 if counts["broken"] or notes else 0


if __name__ == "__main__":
    sys.exit(main())
