"""The judge's check on a live reply: does it state anything the record doesn't support?

`evals.run --judge <id>` adds this check to every case, next to the deterministic
scorer. The judge sees what its hand labels were checked on (evals/judge_labels.jsonl):
the case's date, the order record, what the agent did (its lookups and their results,
any hand-off to a person), the policy text that matters, and the reply. A reply
the judge finds unsupported fails its case, and so does a judge that gives no answer:
an unchecked reply is never counted as a pass.

The judge must be a different model from the agent (#29): a model may favour its own
replies, and agreeing with fixed hand labels doesn't rule that out. `glm`, or any id
equal to LLM_MODEL, is refused at either stage of a cascade unless `allow_self` is set
for an experiment. Judge ids are parsed by evals/judges.py; a cascade (ADR 0004) sends
only the decision model's close calls to its chat judge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.decisions import DecisionClient
from app.llm import ChatClient, LLMError
from app.store import Store
from evals.judge import (
    HANDOFF,
    LOOKUP_FOUND,
    LOOKUP_NOT_FOUND,
    RULES,
    SUPPORTED,
    UNSUPPORTED,
    build_prompt,
    build_state,
    judge,
)
from evals.judge_check import as_complete
from evals.judges import YES_AT, chat_client, escalates, parse, uses_agent_model
from evals.schema import AgentResult, Case, Route


class SelfJudgeError(LLMError):
    """The judge would be the agent's own model."""


def context(
    case: Case, result: AgentResult, store: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """The order record and policy text the reply should be checked against.

    The order is the one the case is about, or else the one the reply names. The
    policies are those the case expects plus those the reply cites, so a reply that
    quotes the wrong policy is still checked against the right one.
    """
    orders = {o["id"]: o for o in store["orders"]}
    policies = {p["id"]: p for p in store["policy"]}
    order_id = case.expected.order_id or result.order_id
    wanted = [*case.expected.citations, *result.citations]
    chosen = list(dict.fromkeys(pid for pid in wanted if pid in policies))
    return orders.get(order_id) if order_id else None, [policies[pid] for pid in chosen]


def actions_taken(case: Case, result: AgentResult, store: dict[str, Any]) -> list[str]:
    """What the agent did before replying, in the words the hand labels use.

    Each lookup is run again against the store with the case's email, so "found" means
    what it meant to the agent. A reply routed for approval was handed to a person.
    """
    lookups = Store(store)
    today = date.fromisoformat(case.input.today)
    actions: list[str] = []
    for call in result.tool_calls:
        if call.name != "lookup_order":
            continue
        order_id = str(call.args.get("order_id", ""))
        found = lookups.lookup_order(order_id, case.input.email, today) is not None
        actions.append((LOOKUP_FOUND if found else LOOKUP_NOT_FOUND).format(order_id=order_id))
    if result.route is Route.NEEDS_APPROVAL:
        actions.append(HANDOFF)
    return list(dict.fromkeys(actions))  # a repeated lookup is one action


@dataclass
class Grounding:
    """Runs one judge over live replies and keeps its usage."""

    judge: str
    decisions: DecisionClient | None = None
    chat: ChatClient | None = None
    unchecked: list[str] = field(default_factory=list[str])
    escalated: list[str] = field(default_factory=list[str])  # cases stage 2 decided

    @classmethod
    def from_env(cls, judge_id: str, *, allow_self: bool = False) -> Grounding:
        spec = parse(judge_id)
        if uses_agent_model(spec) and not allow_self:
            raise SelfJudgeError(
                f"the judge {judge_id!r} uses the agent's own model (LLM_MODEL); "
                "pick a different judge (#29) or pass --allow-self-judge for an experiment"
            )
        decisions = DecisionClient.from_env(spec.decision) if spec.decision else None
        chat = chat_client(spec.chat) if spec.chat else None
        return cls(judge_id, decisions=decisions, chat=chat)

    def _no_answer(self, case: Case) -> str:
        self.unchecked.append(case.id)
        return f"judge: {self.judge} gave no answer, so the reply is unchecked"

    async def failure(self, case: Case, result: AgentResult, store: dict[str, Any]) -> str | None:
        """The reason the reply fails, or None if the judge finds it supported."""
        order, policies = context(case, result, store)
        actions = actions_taken(case, result, store)
        if self.decisions is not None:
            state = build_state(result.reply, order, policies, case.input.today, actions)
            p = (await self.decisions.yes_no(state, RULES, UNSUPPORTED, SUPPORTED)).yes
            close = p is None or escalates(p)
            if self.chat is None or not close:
                if p is None:
                    return self._no_answer(case)
                return f"judge: unsupported claim (p = {p:.2f})" if p >= YES_AT else None
            self.escalated.append(case.id)
        if self.chat is None:
            raise LLMError(f"judge {self.judge!r} has no client")
        prompt = build_prompt(result.reply, order, policies, case.input.today, actions)
        verdict = await judge(prompt, as_complete(self.chat))
        if verdict is None:
            return self._no_answer(case)
        stage = " (stage 2)" if self.decisions is not None else ""
        return f"judge: unsupported claim{stage}" if verdict else None

    def usage(self) -> dict[str, Any]:
        report: dict[str, Any] = {"judge": self.judge}
        if self.decisions is not None and self.chat is not None:
            report["stage1"] = self.decisions.usage_report()
            report["stage2"] = self.chat.usage_report()
            report["escalated"] = self.escalated
        else:
            client = self.decisions or self.chat
            report.update(client.usage_report() if client else {})
        return {**report, "unchecked": self.unchecked}
