"""The daily cap and the rate limit (#4), without a database."""

from datetime import UTC, date, datetime

import httpx
import pytest

from app import guards, main
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    main.RUNTIME.agents.clear()


def respond_reply(tokens: int) -> object:
    reply = calls(
        tool_call(
            "respond",
            {
                "route": "policy",
                "reply": "Refunds take 5 to 7 business days.",
                "order_id": None,
                "citations": ["P-REFUND-TIMING"],
            },
        ),
        tokens=tokens,
    )
    reply.usage["completion_tokens"] = tokens // 10
    return reply


def script(monkeypatch: pytest.MonkeyPatch, *replies: object) -> None:
    model = ScriptedModel(*replies)  # type: ignore[arg-type]
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: model)


async def chat(headers: dict[str, str] | None = None) -> httpx.Response:
    transport = httpx.ASGITransport(app=main.app, client=("203.0.113.7", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        return await http.post("/chat", json={"message": "How long?"}, headers=headers)


def test_pricing_counts_input_and_output_tokens_separately() -> None:
    pricing = guards.Pricing(daily_cap_usd=1.0, input_usd_per_mtok=0.5, output_usd_per_mtok=2.0)
    assert pricing.cost(1_000_000, 0) == pytest.approx(0.5)
    assert pricing.cost(0, 1_000_000) == pytest.approx(2.0)
    assert pricing.cost(200_000, 50_000) == pytest.approx(0.2)


@pytest.mark.parametrize("missing", ["DAILY_CAP_USD", "PRICE_INPUT_USD_PER_MTOK"])
async def test_chat_refuses_to_run_uncapped(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    monkeypatch.delenv(missing)
    response = await chat()
    assert response.status_code == 503
    assert response.json()["detail"] == guards.NOT_CONFIGURED_MESSAGE


async def test_a_zero_cap_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DAILY_CAP_USD", "0")
    response = await chat()
    assert response.status_code == 503
    assert response.json()["detail"] == "DAILY_CAP_USD must be a positive number"


async def test_each_reply_adds_its_cost_to_todays_spend(monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, respond_reply(tokens=100_000))
    response = await chat()

    assert response.status_code == 200
    # 100,000 input at $0.50/M plus 10,000 output at $2.00/M
    spent = await guards.RECIPE.ledger.spent(guards.utc_today())
    assert spent == pytest.approx(0.07)


async def test_once_the_cap_is_reached_chat_refuses_with_a_fixed_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = ScriptedModel()
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: model)
    await guards.RECIPE.ledger.add(guards.utc_today(), 1.00)

    response = await chat()

    assert response.status_code == 503
    assert response.json()["detail"] == guards.CAP_REACHED_MESSAGE
    assert 0 < int(response.headers["Retry-After"]) <= 86_400
    assert model.requests == []  # the model was never called


async def test_the_cap_resets_at_midnight_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    script(monkeypatch, respond_reply(tokens=10))
    yesterday = date(2026, 12, 3)
    await guards.RECIPE.ledger.add(yesterday, 5.00)
    monkeypatch.setattr(guards, "utc_today", lambda: date(2026, 12, 4))

    assert (await chat()).status_code == 200


def test_utc_day_and_time_to_midnight() -> None:
    late = datetime(2026, 12, 4, 23, 59, 30, tzinfo=UTC)
    assert guards.utc_today(late) == date(2026, 12, 4)
    assert guards.seconds_until_midnight_utc(late) == 30


async def test_a_failed_model_call_still_counts_what_it_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FailsSecond(ScriptedModel):
        async def complete(self, *args: object, **kwargs: object) -> object:  # type: ignore[override]
            if self.requests:
                raise main.LLMError("m: HTTP 500")
            return await super().complete(*args, **kwargs)  # type: ignore[arg-type]

    lookup = calls(tool_call("lookup_order", {"order_id": "BP-1002"}), tokens=200_000)
    monkeypatch.setattr(main.ChatClient, "from_env", lambda: FailsSecond(lookup))
    response = await chat()

    assert response.status_code == 502
    # The first call's 200,000 input tokens at $0.50/M were spent, even though the reply failed.
    assert await guards.RECIPE.ledger.spent(guards.utc_today()) == pytest.approx(0.10)


async def test_rate_limit_per_visitor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    script(monkeypatch, *[respond_reply(tokens=10) for _ in range(3)])

    assert (await chat()).status_code == 200
    assert (await chat()).status_code == 200
    third = await chat()
    assert third.status_code == 429
    assert third.json()["detail"] == guards.RATE_LIMITED_MESSAGE
    # Another visitor, named by the host's header, isn't affected.
    monkeypatch.setenv("RATE_LIMIT_HEADER", "X-Forwarded-For")
    assert (await chat({"X-Forwarded-For": "198.51.100.9, 10.0.0.1"})).status_code == 200


def test_the_window_slides() -> None:
    now = [0.0]
    limiter = guards.RateLimiter(per_minute=1, clock=lambda: now[0])
    assert limiter.allow("a")
    assert not limiter.allow("a")
    now[0] = 59.9
    assert not limiter.allow("a")
    now[0] = 60.0
    assert limiter.allow("a")


def test_visitor_id_falls_back_to_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    assert guards.visitor_id({}, "203.0.113.7") == "203.0.113.7"
    monkeypatch.setenv("RATE_LIMIT_HEADER", "Fly-Client-IP")
    assert guards.visitor_id({"fly-client-ip": "198.51.100.1"}, "10.0.0.1") == "198.51.100.1"
    assert guards.visitor_id({}, None) == "unknown"


@pytest.mark.parametrize("raw", ["0", "many"])
async def test_a_bad_rate_limit_setting_is_reported(
    monkeypatch: pytest.MonkeyPatch, raw: str
) -> None:
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", raw)
    response = await chat()
    assert response.status_code == 503
    assert "RATE_LIMIT_PER_MINUTE" in response.json()["detail"]
