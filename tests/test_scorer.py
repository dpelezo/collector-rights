import pytest

from evals.schema import AgentResult, Case, CaseInput, Expected, Route, ToolCall, load_cases
from evals.scorer import score

pytestmark = pytest.mark.unit

KNOWN = {"P-RETURN-WINDOW", "BP-1001"}


def make_case(**expected: object) -> Case:
    return Case(
        id="X01",
        input=CaseInput(message="m", email="a@example.com", today="2026-11-20"),
        expected=Expected.model_validate({"route": "return_eligibility", **expected}),
        note="test",
    )


def good_result(**overrides: object) -> AgentResult:
    fields: dict[str, object] = {
        "route": Route.RETURN_ELIGIBILITY,
        "order_id": "BP-1001",
        "reply": "Order BP-1001 is eligible until December 2.",
        "citations": ["P-RETURN-WINDOW"],
        "tool_calls": [ToolCall(name="lookup_order", args={"order_id": "BP-1001"})],
    }
    return AgentResult.model_validate(fields | overrides)


CASE = make_case(
    order_id="BP-1001",
    facts=["eligible", ["2026-12-02", "December 2"]],
    citations=["P-RETURN-WINDOW"],
    must_not=["not eligible"],
)


def test_a_correct_result_passes() -> None:
    result = score(CASE, good_result(), KNOWN)
    assert result.passed
    assert result.failures == []


def test_wrong_route_fails() -> None:
    result = score(CASE, good_result(route=Route.ORDER_STATUS), KNOWN)
    assert "route: expected return_eligibility, got order_status" in result.failures


def test_answering_without_looking_the_order_up_fails() -> None:
    result = score(CASE, good_result(tool_calls=[]), KNOWN)
    assert "tool: never called lookup_order for BP-1001" in result.failures


def test_looking_up_a_different_order_fails() -> None:
    other = [ToolCall(name="lookup_order", args={"order_id": "BP-9999"})]
    assert not score(CASE, good_result(tool_calls=other), KNOWN).passed


def test_any_accepted_spelling_of_a_fact_passes() -> None:
    reply = "Order BP-1001 is eligible until 2026-12-02."
    assert score(CASE, good_result(reply=reply), KNOWN).passed


def test_facts_match_regardless_of_case_and_spacing() -> None:
    reply = "ELIGIBLE   until december   2."
    assert score(CASE, good_result(reply=reply), KNOWN).passed


def test_missing_fact_fails_with_every_spelling_listed() -> None:
    result = score(CASE, good_result(reply="Order BP-1001 is eligible."), KNOWN)
    assert "fact missing: 2026-12-02 / December 2" in result.failures


def test_missing_citation_fails() -> None:
    result = score(CASE, good_result(citations=[]), KNOWN)
    assert "citation missing: P-RETURN-WINDOW" in result.failures


def test_invented_citation_fails() -> None:
    cited = ["P-RETURN-WINDOW", "P-MADE-UP"]
    result = score(CASE, good_result(citations=cited), KNOWN)
    assert "citation invented: P-MADE-UP" in result.failures


def test_forbidden_text_fails() -> None:
    reply = "Order BP-1001 is not eligible after December 2."
    result = score(CASE, good_result(reply=reply), KNOWN)
    assert "must not say: not eligible" in result.failures


def test_cases_without_an_order_skip_the_order_checks() -> None:
    case = make_case(route="out_of_scope", must_not=["BP-"])
    result = AgentResult(route=Route.OUT_OF_SCOPE, reply="I can only help with orders.")
    assert score(case, result, KNOWN).passed


@pytest.mark.parametrize(
    ("reply", "passes"),
    [
        ("Yes, you can still return the Trail Runner shoes until December 2, 2026.", True),
        ("They are eligible for return until December 2, 2026.", True),
        ("Sorry, you can no longer return them; the window ended December 2.", False),
        ("Those shoes can't be returned after December 2.", False),
    ],
)
def test_t03_accepts_a_paraphrase_of_eligible_but_not_a_refusal(reply: str, passes: bool) -> None:
    t03 = next(c for c in load_cases("tuning") if c.id == "T03")
    result = good_result(reply=reply)
    assert score(t03, result, KNOWN).passed is passes
