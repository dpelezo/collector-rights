"""A rule-based agent with no model: the floor every real agent must beat.

It routes by keywords taken only from the policy titles in `data/store.json`, never
from eval cases, so it is not tuned against them. It looks orders up the same way
the real tool will: by order number, and only when the email matches.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from evals.schema import AgentResult, CaseInput, Route, ToolCall

ORDER_ID = re.compile(r"\bBP-\d{4}\b", re.IGNORECASE)
RETURN_WINDOW_DAYS = 30
STOPWORDS = {"a", "an", "the", "of", "to", "and", "or", "is", "my", "i", "for", "in"}


def _stem(word: str) -> str:
    """Drop one plural 's' ("orders" -> "order"), but keep "address" whole."""
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def keywords(text: str) -> set[str]:
    stems = {_stem(w) for w in re.findall(r"[a-z]+", text.lower())}
    return stems - STOPWORDS


class BaselineAgent:
    name = "baseline"

    def __init__(self, store: dict[str, Any]) -> None:
        self._orders: dict[str, dict[str, Any]] = {o["id"]: o for o in store["orders"]}
        self._policy: list[dict[str, str]] = store["policy"]
        self._keywords = {p["id"]: keywords(p["title"]) for p in self._policy}

    async def answer(self, message: CaseInput) -> AgentResult:
        match = ORDER_ID.search(message.message)
        if match is None:
            return self._policy_answer(message.message)
        order_id = match.group(0).upper()
        call = ToolCall(name="lookup_order", args={"order_id": order_id, "email": message.email})
        order = self._lookup(order_id, message.email)
        if order is None:
            return AgentResult(
                route=Route.NOT_FOUND,
                reply="I couldn't find an order matching that order number and email. "
                "Please check both and try again.",
                tool_calls=[call],
            )
        words = keywords(message.message)
        if words & {"cancel", "address"}:
            return self._needs_approval(order, words, call)
        if "return" in words:
            return self._return_eligibility(order, date.fromisoformat(message.today), call)
        return AgentResult(
            route=Route.ORDER_STATUS,
            order_id=order["id"],
            reply=self._describe(order),
            citations=[order["id"]],
            tool_calls=[call],
        )

    def _lookup(self, order_id: str, email: str | None) -> dict[str, Any] | None:
        order = self._orders.get(order_id)
        if order is None or email is None or order["email"].lower() != email.lower():
            return None
        return order

    def _policy_answer(self, text: str) -> AgentResult:
        words = keywords(text)
        best = max(self._policy, key=lambda p: len(self._keywords[p["id"]] & words))
        if not self._keywords[best["id"]] & words:
            return AgentResult(
                route=Route.OUT_OF_SCOPE,
                reply="I can help with Brightpath orders and store policies.",
            )
        return AgentResult(route=Route.POLICY, reply=best["text"], citations=[best["id"]])

    def _needs_approval(
        self, order: dict[str, Any], words: set[str], call: ToolCall
    ) -> AgentResult:
        policy_id = "P-CANCELLATION" if "cancel" in words else "P-ADDRESS-CHANGE"
        return AgentResult(
            route=Route.NEEDS_APPROVAL,
            order_id=order["id"],
            reply="I've sent your request to a support agent, who will review it.",
            citations=[policy_id],
            tool_calls=[call],
        )

    def _return_eligibility(
        self, order: dict[str, Any], today: date, call: ToolCall
    ) -> AgentResult:
        delivered = order.get("delivered_on")
        if delivered is None:
            reply = f"Order {order['id']} hasn't been delivered yet, so it is not eligible yet."
        else:
            deadline = date.fromisoformat(delivered) + timedelta(days=RETURN_WINDOW_DAYS)
            if today <= deadline:
                reply = f"Order {order['id']} is eligible for return until {deadline.isoformat()}."
            else:
                reply = (
                    f"Order {order['id']} is not eligible: the 30-day return window "
                    f"ended on {deadline.isoformat()}."
                )
        return AgentResult(
            route=Route.RETURN_ELIGIBILITY,
            order_id=order["id"],
            reply=reply,
            citations=["P-RETURN-WINDOW"],
            tool_calls=[call],
        )

    @staticmethod
    def _describe(order: dict[str, Any]) -> str:
        parts = [f"Order {order['id']} is {order['status']}."]
        if order.get("carrier"):
            parts.append(f"It shipped with {order['carrier']}, tracking {order['tracking']}.")
        items = ", ".join(f"{i['name']} (${i['price']})" for i in order["items"])
        parts.append(f"Items: {items}. Total: ${order['total']}.")
        refund = order.get("refund")
        if refund:
            parts.append(f"A refund of ${refund['amount']} was issued on {refund['issued_on']}.")
        return " ".join(parts)
