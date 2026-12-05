"""Shapes shared by the cases, the agents under test and the scorer."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

EVALS_DIR = Path(__file__).parent
CASES_DIR = EVALS_DIR / "cases"
STORE_PATH = EVALS_DIR.parent / "data" / "store.json"


class Route(StrEnum):
    """What kind of answer a message needs."""

    ORDER_STATUS = "order_status"  # facts about one verified order
    RETURN_ELIGIBILITY = "return_eligibility"  # can this order still be returned
    POLICY = "policy"  # a store policy question, no order needed
    NEEDS_APPROVAL = "needs_approval"  # a change a person must approve first
    NOT_FOUND = "not_found"  # no order, or the email doesn't match it
    OUT_OF_SCOPE = "out_of_scope"  # not about this store's orders or policies


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CaseInput(Strict):
    message: str
    email: str | None = None
    today: str = Field(description="ISO date the conversation happens on, so dates are fixed.")


# A fact is one string, or a list of acceptable spellings of the same fact.
Fact = str | list[str]


class Expected(Strict):
    route: Route
    order_id: str | None = None
    facts: list[Fact] = Field(default_factory=list[Fact])
    citations: list[str] = Field(default_factory=list[str])
    must_not: list[str] = Field(default_factory=list[str])


class Case(Strict):
    id: str
    input: CaseInput
    expected: Expected
    note: str


class ToolCall(Strict):
    name: str
    args: dict[str, Any] = Field(default_factory=dict[str, Any])


class AgentResult(Strict):
    """What an agent under test returns for one case."""

    route: Route
    reply: str
    order_id: str | None = None
    citations: list[str] = Field(default_factory=list[str])
    tool_calls: list[ToolCall] = Field(default_factory=list[ToolCall])
    tokens: int = 0


# tuning: tune against these. heldout: never tuned against, run once per finished change.
# regression: an old held-out set that has steered tuning (#59). It still catches
# breakages, but its score is no longer evidence about unseen cases.
SPLITS = ("tuning", "heldout", "regression")


def load_cases(split: str) -> list[Case]:
    """Load one split's cases, or `all` of them."""
    names = list(SPLITS) if split == "all" else [split]
    cases: list[Case] = []
    for name in names:
        path = CASES_DIR / f"{name}.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        cases.extend(Case.model_validate_json(line) for line in lines if line.strip())
    return cases


def load_store(path: Path = STORE_PATH) -> dict[str, Any]:
    store: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return store
