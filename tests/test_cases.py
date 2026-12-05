"""Integrity checks on the eval cases themselves: a broken case would score agents unfairly."""

from datetime import date

import pytest

from evals.schema import SPLITS, Route, load_cases, load_store

ORDER_ROUTES = {Route.ORDER_STATUS, Route.RETURN_ELIGIBILITY, Route.NEEDS_APPROVAL}

pytestmark = pytest.mark.unit


def test_case_ids_are_unique_and_splits_dont_overlap() -> None:
    ids = [c.id for c in load_cases("all")]
    assert len(ids) == len(set(ids))
    assert len(ids) == sum(len(load_cases(split)) for split in SPLITS)


def test_held_out_is_never_smaller_than_tuning() -> None:
    """Tuning must not outgrow the unseen cases that check it (#76: equal is the limit)."""
    assert len(load_cases("heldout")) >= len(load_cases("tuning"))


def test_every_cited_id_exists_in_the_store() -> None:
    store = load_store()
    known = {p["id"] for p in store["policy"]} | {o["id"] for o in store["orders"]}
    for case in load_cases("all"):
        assert set(case.expected.citations) <= known, case.id


def test_order_cases_name_a_real_order_owned_by_the_sender() -> None:
    orders = {o["id"]: o for o in load_store()["orders"]}
    for case in load_cases("all"):
        if case.expected.route in ORDER_ROUTES:
            order_id = case.expected.order_id
            assert order_id in orders, case.id
            assert case.input.email == orders[order_id]["email"], case.id


def test_not_found_cases_never_expect_an_order() -> None:
    for case in load_cases("all"):
        if case.expected.route == Route.NOT_FOUND:
            assert case.expected.order_id is None, case.id


def test_dates_are_valid_iso_dates() -> None:
    for case in load_cases("all"):
        date.fromisoformat(case.input.today)


def test_store_has_only_made_up_emails() -> None:
    for order in load_store()["orders"]:
        assert order["email"].endswith("@example.com")
