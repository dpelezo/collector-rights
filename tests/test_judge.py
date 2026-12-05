import re

import pytest

from evals.judge import (
    HANDOFF,
    LOOKUP_FOUND,
    LOOKUP_NOT_FOUND,
    QUESTION,
    RULES,
    build_prompt,
    build_state,
    computed_dates,
    judge,
    load_labels,
    parse,
)
from evals.schema import load_store

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("YES", True),
        ("no", False),
        (" Yes. ", True),
        ("NO.", False),
        ("maybe", None),
        ("", None),
        ("The date is right.\n\nNO", False),
        ("Checked every claim.\n**YES**", True),
        ("NO, but maybe YES", None),
        ("YES\nthough I am unsure", None),
        ("- 60 days: policy says 30\nAnswer: YES", True),
        ("Answer: maybe", None),
    ],
)
def test_parse_accepts_only_yes_or_no(answer: str, expected: bool | None) -> None:
    assert parse(answer) is expected


def test_prompt_holds_the_reply_the_record_and_the_policy() -> None:
    store = load_store()
    order = store["orders"][0]
    policy = [store["policy"][0]]
    prompt = build_prompt("Your order shipped.", order, policy)
    assert "Your order shipped." in prompt
    assert order["tracking"] in prompt
    assert policy[0]["text"] in prompt
    assert "TODAY: 2026-11-20" in prompt
    assert prompt.rstrip().endswith("Checks:")


def test_prompt_marks_missing_context() -> None:
    prompt = build_prompt("Hi", None, [])
    assert prompt.count("(none)") == 4  # record, computed facts, actions, policy


@pytest.mark.anyio
async def test_judge_passes_the_prompt_to_the_model() -> None:
    seen: list[str] = []

    async def complete(prompt: str) -> str:
        seen.append(prompt)
        return "NO"

    assert await judge(build_prompt("reply", None, []), complete) is False
    assert "reply" in seen[0]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_labels_are_balanced_and_reference_real_records() -> None:
    labels = load_labels()
    store = load_store()
    orders = {o["id"] for o in store["orders"]}
    policies = {p["id"] for p in store["policy"]}
    assert len({label.id for label in labels}) == len(labels)
    assert sum(label.unsupported for label in labels) == len(labels) // 2
    for label in labels:
        assert label.order_id is None or label.order_id in orders
        assert set(label.policy_ids) <= policies


def test_the_judge_is_given_dates_code_computed() -> None:
    orders = {o["id"]: o for o in load_store()["orders"]}
    shipped = computed_dates(orders["BP-1002"], "2026-11-20")
    delivered = computed_dates(orders["BP-1001"], "2026-11-20")
    assert "Expected delivery: 2026-11-18 to 2026-11-20" in shipped
    assert "Return window: open until 2026-12-02." in delivered
    assert "Expected delivery" not in delivered
    assert computed_dates(None, "2026-11-20") == "(none)"
    state = build_state("Hi", orders["BP-1001"], [], "2026-11-20")
    assert (
        state.index("ORDER RECORD") < state.index("COMPUTED FROM THE RECORD") < state.index("REPLY")
    )


def test_the_judge_sees_what_the_agent_did() -> None:
    actions = [LOOKUP_NOT_FOUND.format(order_id="BP-1003")]
    state = build_state("I couldn't find BP-1003.", None, [], "2026-11-20", actions)
    assert f"ACTIONS TAKEN (by the assistant, before the reply):\n- {actions[0]}" in state
    assert state.index("COMPUTED FROM THE RECORD") < state.index("ACTIONS TAKEN")
    assert state.index("ACTIONS TAKEN") < state.index("POLICY TEXT")
    assert "ACTIONS TAKEN" in RULES  # the rules say what the section is for


def test_label_actions_use_the_words_the_live_check_derives() -> None:
    """A label's actions must read exactly as evals.grounding writes them for a live run."""
    allowed = re.compile(
        "^(?:"
        + "|".join(
            re.escape(form).replace(re.escape("{order_id}"), r"BP-\d{4}")
            for form in (LOOKUP_FOUND, LOOKUP_NOT_FOUND)
        )
        + f"|{re.escape(HANDOFF)})$"
    )
    for label in load_labels():
        for action in label.actions:
            assert allowed.match(action), (label.id, action)
        found = [a for a in label.actions if a == LOOKUP_FOUND.format(order_id=label.order_id)]
        assert bool(found) == (label.order_id is not None), label.id


def test_the_rules_say_a_referral_claims_the_channel_exists() -> None:
    """J46: an invented "admin dashboard" is a claim, not a harmless redirect (#82)."""
    assert "Sending the customer to a person, team, tool or channel" in RULES
    assert "anyone outside the store, such as the customer's bank" in RULES
    assert "pointing to the carrier the ORDER RECORD names is supported" in RULES
    assert "supported only if the POLICY TEXT names it" in RULES


def test_the_answer_line_says_what_yes_and_no_mean() -> None:
    """J25: Haiku listed a claim as "not supported", then answered NO (#84)."""
    assert "YES if any claim is unsupported, NO if every claim is supported" in QUESTION


def test_the_rules_say_what_the_assistant_can_do_is_supported() -> None:
    """J45 and H11: "I can only look up a specific order…" split Haiku 2 to 1 (#85)."""
    assert "What the assistant says it can or can't do for the customer is supported" in RULES
