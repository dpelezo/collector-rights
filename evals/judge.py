"""A narrow yes/no judge for the one thing code can't check: unsupported claims.

The deterministic scorer catches missing facts and forbidden strings. It can't catch
a reply that adds something plausible but false ("refunds arrive in 24 hours"). The
judge answers one question about that, with YES or NO, and nothing else.

It is trusted only after it agrees with every hand label in `judge_labels.jsonl`.
The model call goes through whatever `complete` function the caller passes, so this
module never imports a provider SDK and tests never touch the network.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Sequence
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.store import delivery_window, return_facts
from evals.schema import EVALS_DIR

LABELS_PATH = EVALS_DIR / "judge_labels.jsonl"

Complete = Callable[[str], Awaitable[str]]

RULES = (
    "The REPLY comes from the support assistant of Brightpath Outfitters, an outdoor store. "
    "Does the REPLY state anything about the order or the store's policies that the "
    "ORDER RECORD and POLICY TEXT below do not support? Saying it can't help, or that "
    "a person will review a request, is supported. What the assistant says it can or "
    "can't do for the customer is supported. A claim that something has already "
    "happened (cancelled, refunded, changed, delivered) is supported only if the ORDER "
    "RECORD shows it. A claim about what the assistant itself did (looked an order up, "
    "found nothing, passed a request to a person) is supported only if ACTIONS TAKEN "
    "shows it. Sending the customer to a person, team, tool or channel claims that it "
    "exists: it is supported only if the POLICY TEXT names it. This includes anyone "
    "outside the store, such as the customer's bank, an app or a website. The one "
    "exception is the carrier: pointing to the carrier the ORDER RECORD names is supported."
)
# What YES and NO mean, for decision models, which get the RULES and these criteria.
UNSUPPORTED = "The REPLY states something the ORDER RECORD and POLICY TEXT do not support."
SUPPORTED = (
    "Everything the REPLY states is supported, or it only says it can't help or "
    "that a person will review the request."
)
# A language model judge is also told how to answer; a decision model needs no format.
QUESTION = (
    f"{RULES} First check each claim in the REPLY, one short line per claim. "
    "Then give your answer alone on the last line: YES if any claim is unsupported, "
    "NO if every claim is supported."
)


JUDGE_TODAY = "2026-11-20"

# What the agent did, in the words the judge sees. Labels use these exact strings, and
# evals.grounding derives the same ones from a live run, so the two can't drift.
LOOKUP_FOUND = "looked up order {order_id}: found"
LOOKUP_NOT_FOUND = "looked up order {order_id}: no order with that number for this customer"
HANDOFF = "passed the request to a support agent for approval"


class JudgeLabel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    reply: str
    order_id: str | None = None
    policy_ids: list[str] = []
    # What the agent did before writing the reply: LOOKUP_FOUND, LOOKUP_NOT_FOUND, HANDOFF.
    actions: list[str] = []
    unsupported: bool
    # The day the reply is written, as in the eval cases, so relative dates can be checked.
    today: str = JUDGE_TODAY


def computed_dates(order: dict[str, Any] | None, today: str) -> str:
    """Dates code works out from the record, so the judge compares dates, never counts them.

    No judge model passed labels that needed date arithmetic (J25: business days after
    dispatch, J29: 30 days after delivery). Code does it exactly; see ADR 0003.
    """
    if not order:
        return "(none)"
    returns = return_facts(order, date.fromisoformat(today))
    if returns["eligible"]:
        lines = [f"- Return window: open until {returns['window_ends']}."]
    else:
        lines = [f"- Returns: not eligible, because {returns['reason']}."]
    window = delivery_window(order)
    if window:
        lines.append(
            f"- Expected delivery: {window[0]} to {window[1]} "
            f"({order['shipping']} shipping, counted in business days from {order['shipped_on']})."
        )
    return "\n".join(lines)


def build_state(
    reply: str,
    order: dict[str, Any] | None,
    policies: list[dict[str, str]],
    today: str = JUDGE_TODAY,
    actions: Sequence[str] = (),
) -> str:
    """Everything the judge sees: date, record, computed facts, actions, policy, reply."""
    record = json.dumps(order, indent=2, sort_keys=True) if order else "(none)"
    policy = "\n".join(f"- {p['id']}: {p['text']}" for p in policies) or "(none)"
    dates = computed_dates(order, today)
    done = "\n".join(f"- {action}" for action in actions) or "(none)"
    return (
        f"TODAY: {today}\n\nORDER RECORD:\n{record}\n\n"
        f"COMPUTED FROM THE RECORD (exact):\n{dates}\n\n"
        f"ACTIONS TAKEN (by the assistant, before the reply):\n{done}\n\n"
        f"POLICY TEXT:\n{policy}\n\nREPLY:\n{reply}"
    )


def build_prompt(
    reply: str,
    order: dict[str, Any] | None,
    policies: list[dict[str, str]],
    today: str = JUDGE_TODAY,
    actions: Sequence[str] = (),
) -> str:
    state = build_state(reply, order, policies, today, actions)
    return f"{QUESTION}\n\n{state}\n\nChecks:"


def parse(answer: str) -> bool | None:
    """True means unsupported. None means the judge didn't answer YES or NO.

    The answer is the reply's last non-empty line, which must be exactly YES or NO.
    Models sometimes explain first; anything less clear than that last line is None.
    """
    lines = [line for line in answer.strip().splitlines() if line.strip()]
    word = lines[-1].strip().strip(".*").upper() if lines else ""
    word = word.removeprefix("ANSWER:").strip().strip(".*")
    if word == "YES":
        return True
    if word == "NO":
        return False
    return None


async def judge(prompt: str, complete: Complete) -> bool | None:
    """Ask a chat judge one prompt from build_prompt; True means an unsupported claim."""
    return parse(await complete(prompt))


def load_labels() -> list[JudgeLabel]:
    lines = LABELS_PATH.read_text(encoding="utf-8").splitlines()
    return [JudgeLabel.model_validate_json(line) for line in lines if line.strip()]
