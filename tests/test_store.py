from datetime import date

import pytest

from app.store import add_business_days, delivery_window, load_store, refund_window, return_facts

pytestmark = pytest.mark.unit

TODAY = date(2026, 11, 20)


def lookup(order_id: str, email: str | None) -> dict[str, object] | None:
    return load_store().lookup_order(order_id, email, TODAY)


def test_only_the_owner_sees_an_order() -> None:
    assert lookup("BP-1002", "ben.okafor@example.com") is not None
    assert lookup("bp-1002", " Ben.Okafor@Example.com ") is not None
    assert lookup("BP-1002", "someone@example.com") is None
    assert lookup("BP-1002", None) is None
    assert lookup("BP-9999", "ben.okafor@example.com") is None


def test_facts_never_include_the_email() -> None:
    facts = lookup("BP-1002", "ben.okafor@example.com")
    assert facts is not None
    assert "email" not in facts


@pytest.mark.parametrize(
    ("order_id", "email", "expected"),
    [
        (
            "BP-1001",
            "ana.reyes@example.com",
            {"eligible": True, "window_ends": "2026-12-02", "policies": ["P-RETURN-WINDOW"]},
        ),
        (
            "BP-1004",
            "dev.patel@example.com",
            {"eligible": False, "window_ended": "2026-10-28", "policies": ["P-RETURN-WINDOW"]},
        ),
        (
            "BP-1005",
            "erin.walsh@example.com",
            {
                "eligible": False,
                "reason": "every item is final sale",
                "policies": ["P-FINAL-SALE"],
            },
        ),
        (
            "BP-1003",
            "chloe.martin@example.com",
            {"eligible": False, "policies": ["P-RETURN-WINDOW"]},
        ),
    ],
)
def test_return_facts_are_computed_in_code(
    order_id: str, email: str, expected: dict[str, object]
) -> None:
    facts = lookup(order_id, email)
    assert facts is not None
    returns = facts["returns"]
    assert isinstance(returns, dict)
    for key, value in expected.items():
        assert returns[key] == value


def test_only_unshipped_orders_can_be_changed() -> None:
    processing = lookup("BP-1003", "chloe.martin@example.com")
    shipped = lookup("BP-1002", "ben.okafor@example.com")
    assert processing is not None
    assert shipped is not None
    assert processing["can_cancel_or_change_address"] is True
    assert shipped["can_cancel_or_change_address"] is False


def test_policies_load_with_ids() -> None:
    store = load_store()
    assert len(store.policies) == 9
    assert "P-FINAL-SALE" in store.policy_ids


def test_business_days_skip_the_weekend() -> None:
    saturday = date(2026, 11, 14)
    assert add_business_days(saturday, 3) == date(2026, 11, 18)
    assert add_business_days(saturday, 5) == date(2026, 11, 20)
    assert add_business_days(date(2026, 11, 20), 1) == date(2026, 11, 23)  # Friday to Monday


def test_delivery_window_only_for_shipped_undelivered_orders() -> None:
    shipped = {"shipping": "standard", "shipped_on": "2026-11-14", "delivered_on": None}
    express = {**shipped, "shipping": "express"}
    assert delivery_window(shipped) == (date(2026, 11, 18), date(2026, 11, 20))
    assert delivery_window(express) == (date(2026, 11, 16), date(2026, 11, 17))
    assert delivery_window({**shipped, "delivered_on": "2026-11-19"}) is None
    assert delivery_window({**shipped, "shipped_on": None}) is None
    assert delivery_window({**shipped, "shipping": "pigeon"}) is None


def test_change_facts_name_their_policies() -> None:
    facts = lookup("BP-1003", "chloe.martin@example.com")
    assert facts is not None
    assert facts["change_policies"] == ["P-CANCELLATION", "P-ADDRESS-CHANGE"]


def test_a_partly_final_sale_order_cites_both_return_policies() -> None:
    order = {
        "status": "delivered",
        "delivered_on": "2026-11-10",
        "items": [{"name": "Tent", "final_sale": False}, {"name": "Socks", "final_sale": True}],
    }
    returns = return_facts(order, TODAY)
    assert returns["eligible"] is True
    assert returns["final_sale_items"] == ["Socks"]
    assert returns["policies"] == ["P-RETURN-WINDOW", "P-FINAL-SALE"]


def test_every_named_policy_exists_in_the_store() -> None:
    store = load_store()
    named: set[str] = set()
    for order_id, email in [
        ("BP-1001", "ana.reyes@example.com"),
        ("BP-1003", "chloe.martin@example.com"),
        ("BP-1004", "dev.patel@example.com"),
        ("BP-1005", "erin.walsh@example.com"),
        ("BP-1002", "ben.okafor@example.com"),
        ("BP-1016", "rosa.lindgren@example.com"),
    ]:
        facts = lookup(order_id, email)
        assert facts is not None
        returns = facts["returns"]
        assert isinstance(returns, dict)
        named.update(returns["policies"], facts["change_policies"])  # type: ignore[arg-type]
        for key in ("delivery", "refund_timing"):
            computed = facts.get(key)
            if isinstance(computed, dict):
                named.update(computed["policies"])  # type: ignore[arg-type]
    assert named <= store.policy_ids


def test_lookup_gives_the_arrival_window_only_while_in_transit() -> None:
    shipped = lookup("BP-1002", "ben.okafor@example.com")
    assert shipped is not None
    assert shipped["delivery"] == {
        "expected_between": ["2026-11-18", "2026-11-20"],
        "policies": ["P-SHIPPING-TIMES"],
    }
    for order_id, email in [
        ("BP-1001", "ana.reyes@example.com"),  # delivered
        ("BP-1003", "chloe.martin@example.com"),  # processing, not shipped
        ("BP-1006", "farah.haddad@example.com"),  # cancelled
    ]:
        facts = lookup(order_id, email)
        assert facts is not None
        assert "delivery" not in facts, order_id


def test_refund_window_counts_business_days_after_the_return() -> None:
    # 2026-11-09 is a Monday: 5 and 7 business days later are the 16th and the 18th.
    assert refund_window({"returned_on": "2026-11-09"}) == (date(2026, 11, 16), date(2026, 11, 18))
    # Returned on a Friday: the weekend doesn't count.
    assert refund_window({"returned_on": "2026-11-20"}) == (date(2026, 11, 27), date(2026, 12, 1))
    assert refund_window({"returned_on": None}) is None
    assert refund_window({}) is None


def test_lookup_says_whether_the_refund_window_has_passed() -> None:
    returned = lookup("BP-1016", "rosa.lindgren@example.com")  # returned 2026-11-09
    assert returned is not None
    assert returned["refund_timing"] == {
        "due_between": ["2026-11-16", "2026-11-18"],
        "window_passed": True,  # TODAY is 2026-11-20
        "refund_in_record": True,
        "policies": ["P-REFUND-TIMING"],
    }
    delivered = lookup("BP-1001", "ana.reyes@example.com")
    assert delivered is not None
    assert "refund_timing" not in delivered


def test_lookup_says_when_the_record_shows_no_refund() -> None:
    """BP-1025 was returned and the record has no refund: it shows none either way (H41)."""
    returned = lookup("BP-1025", "iris.novak@example.com")  # returned 2026-11-18
    assert returned is not None
    assert returned["refund_timing"] == {
        "due_between": ["2026-11-25", "2026-11-27"],
        "window_passed": False,  # TODAY is 2026-11-20
        "refund_in_record": False,
        "policies": ["P-REFUND-TIMING"],
    }
