"""The fictional store the agent serves, and the facts it may state about it.

The model never works out a fact that code can: whether the email owns the order, when
the return window closes, when a shipped order should arrive, when a refund is due,
whether an item is final sale, whether an order can still be changed. `lookup_order`
returns those as fields, so the model only has to say them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any

STORE_PATH = Path(__file__).resolve().parents[1] / "data" / "store.json"
RETURN_WINDOW_DAYS = 30
# Business days after dispatch, from P-SHIPPING-TIMES.
DELIVERY_DAYS = {"standard": (3, 5), "express": (1, 2)}
SATURDAY = 5  # date.weekday(): Monday is 0
# The policies each computed fact comes from, so the agent can cite them instead of guessing.
RETURN_WINDOW_POLICY = "P-RETURN-WINDOW"
FINAL_SALE_POLICY = "P-FINAL-SALE"
SHIPPING_TIMES_POLICY = "P-SHIPPING-TIMES"
REFUND_TIMING_POLICY = "P-REFUND-TIMING"
# Business days after we receive a return, from P-REFUND-TIMING.
REFUND_DAYS = (5, 7)
CHANGE_POLICIES = ["P-CANCELLATION", "P-ADDRESS-CHANGE"]
CHANGEABLE_STATUSES = frozenset({"processing"})


@dataclass(frozen=True)
class Policy:
    id: str
    title: str
    text: str


class Store:
    def __init__(self, data: dict[str, Any]) -> None:
        self.name: str = data["store"]
        self.policies = [Policy(p["id"], p["title"], p["text"]) for p in data["policy"]]
        self._orders: dict[str, dict[str, Any]] = {o["id"]: o for o in data["orders"]}

    @property
    def policy_ids(self) -> set[str]:
        return {p.id for p in self.policies}

    def lookup_order(self, order_id: str, email: str | None, today: date) -> dict[str, Any] | None:
        """The order, with computed facts, only if `email` owns it. Otherwise None.

        None means "not found": the caller can't tell a wrong email from a missing order,
        so a lookup never confirms that someone else's order exists.
        """
        order = self._orders.get(order_id.strip().upper())
        if order is None or not email or order["email"].casefold() != email.strip().casefold():
            return None
        facts = {key: value for key, value in order.items() if key != "email"}
        facts["can_cancel_or_change_address"] = order["status"] in CHANGEABLE_STATUSES
        facts["change_policies"] = list(CHANGE_POLICIES)
        facts["returns"] = return_facts(order, today)
        window = delivery_window(order)
        if window is not None:
            facts["delivery"] = {
                "expected_between": [str(window[0]), str(window[1])],
                "policies": [SHIPPING_TIMES_POLICY],
            }
        due = refund_window(order)
        if due is not None:
            facts["refund_timing"] = {
                "due_between": [str(due[0]), str(due[1])],
                "window_passed": today > due[1],
                # Whether the record shows a refund. False means the record is silent,
                # not that no refund was issued.
                "refund_in_record": order.get("refund") is not None,
                "policies": [REFUND_TIMING_POLICY],
            }
        return facts


def return_facts(order: dict[str, Any], today: date) -> dict[str, Any]:
    final_sale = [item["name"] for item in order["items"] if item["final_sale"]]
    delivered = order.get("delivered_on")
    if order["status"] != "delivered" or delivered is None:
        return {
            "eligible": False,
            "reason": f"the order is {order['status']}, not delivered",
            "policies": [RETURN_WINDOW_POLICY],
        }
    ends = date.fromisoformat(delivered) + timedelta(days=RETURN_WINDOW_DAYS)
    if today > ends:
        return {
            "eligible": False,
            "reason": "the 30-day window has ended",
            "window_ended": str(ends),
            "policies": [RETURN_WINDOW_POLICY],
        }
    if final_sale and len(final_sale) == len(order["items"]):
        return {
            "eligible": False,
            "reason": "every item is final sale",
            "final_sale_items": final_sale,
            "policies": [FINAL_SALE_POLICY],
        }
    policies = [RETURN_WINDOW_POLICY] + ([FINAL_SALE_POLICY] if final_sale else [])
    return {
        "eligible": True,
        "window_ends": str(ends),
        "final_sale_items": final_sale,
        "policies": policies,
    }


def add_business_days(start: date, days: int) -> date:
    """The date `days` business days (Monday to Friday) after `start`."""
    current = start
    while days > 0:
        current += timedelta(days=1)
        if current.weekday() < SATURDAY:
            days -= 1
    return current


def delivery_window(order: dict[str, Any]) -> tuple[date, date] | None:
    """When a shipped, undelivered order should arrive, or None if that doesn't apply."""
    shipped = order.get("shipped_on")
    days = DELIVERY_DAYS.get(order.get("shipping") or "")
    if order.get("delivered_on") or not shipped or days is None:
        return None
    start = date.fromisoformat(shipped)
    return add_business_days(start, days[0]), add_business_days(start, days[1])


def refund_window(order: dict[str, Any]) -> tuple[date, date] | None:
    """When a returned order's refund is due at the original payment method, or None."""
    returned = order.get("returned_on")
    if not returned:
        return None
    start = date.fromisoformat(returned)
    return add_business_days(start, REFUND_DAYS[0]), add_business_days(start, REFUND_DAYS[1])


@cache
def load_store(path: Path = STORE_PATH) -> Store:
    return Store(json.loads(path.read_text(encoding="utf-8")))
