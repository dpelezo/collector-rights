import pytest

from app.agent import StoreAgent
from app.store import load_store
from evals.run import LiveAgent, build_agent, evaluate, known_citations
from evals.schema import Route, load_cases
from evals.schema import load_store as load_eval_store
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_live_agent_is_scored_like_any_other() -> None:
    case = next(c for c in load_cases("tuning") if c.id == "T02")
    model = ScriptedModel(
        calls(
            tool_call(
                "respond",
                {
                    "route": "policy",
                    "reply": "Refunds take 5 to 7 business days after we receive the return.",
                    "order_id": None,
                    "citations": ["P-REFUND-TIMING"],
                },
            ),
            tokens=42,
        )
    )
    agent = LiveAgent(StoreAgent(model, load_store()))

    scores, tokens = await evaluate(agent, [case], known_citations(load_eval_store()))

    assert scores[0].passed, scores[0].failures
    assert tokens == 42


async def test_live_agent_converts_to_the_eval_shape() -> None:
    model = ScriptedModel(
        calls(
            tool_call(
                "respond",
                {"route": "out_of_scope", "reply": "No.", "order_id": None, "citations": []},
            )
        )
    )
    case = next(c for c in load_cases("tuning") if c.id == "T05")
    result = await LiveAgent(StoreAgent(model, load_store())).answer(case.input)
    assert result.route == Route.OUT_OF_SCOPE


def test_build_agent_needs_a_model_for_live(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_API_KEY", "OPENROUTER_API_KEY", "LLM_MODEL", "LLM_RECORDING"):
        monkeypatch.delenv(name, raising=False)
    assert build_agent("baseline").name == "baseline"
    with pytest.raises(Exception, match="LLM_API_KEY"):
        build_agent("live")
