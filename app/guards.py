"""Guards for a public demo (#4): a daily dollar cap and a rate limit per visitor.

- **Daily cap.** Every model call is priced per input and output token, from prices you
  set. Spend is kept per UTC day in Postgres, so a restart doesn't reset it, and a new day
  starts at 0 at midnight UTC. Once today's spend reaches the cap, `/chat` refuses with a
  fixed message until midnight. The cap and the prices are required: with any of them
  unset, `/chat` refuses to run rather than run uncapped.
- **Rate limit.** At most `RATE_LIMIT_PER_MINUTE` requests per visitor in any 60 seconds.
  A visitor is the client IP, or the first value of the header named in
  `RATE_LIMIT_HEADER` when a host puts the real IP there (for example X-Forwarded-For).
  It's kept in memory, which is right for one instance; it resets on restart.

A guard's refusal is a fixed message. No model text ever appears in it.
"""

from __future__ import annotations

import os
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from fastapi import HTTPException

from app.agent import ChatModel
from app.hooks import ChatContext, Recipe
from app.llm import Reply
from app.runtime import ConnectionPool, Runtime

CAP_REACHED_MESSAGE = (
    "This demo has reached today's spending limit. It resets at midnight UTC; please try "
    "again then."
)
RATE_LIMITED_MESSAGE = "Too many messages in a short time. Please wait a minute and try again."
NOT_CONFIGURED_MESSAGE = (
    "The spending cap isn't configured: set DAILY_CAP_USD, PRICE_INPUT_USD_PER_MTOK and "
    "PRICE_OUTPUT_USD_PER_MTOK."
)
DEFAULT_RATE_LIMIT_PER_MINUTE = 10
WINDOW_SECONDS = 60.0
MILLION = 1_000_000


class GuardConfigError(Exception):
    """A required guard setting is missing or invalid."""


@dataclass(frozen=True)
class Pricing:
    """The daily cap and what one million input and output tokens cost, in US dollars."""

    daily_cap_usd: float
    input_usd_per_mtok: float
    output_usd_per_mtok: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * self.input_usd_per_mtok + output_tokens * self.output_usd_per_mtok
        ) / MILLION

    @classmethod
    def from_env(cls) -> Pricing:
        values: list[float] = []
        for name in ("DAILY_CAP_USD", "PRICE_INPUT_USD_PER_MTOK", "PRICE_OUTPUT_USD_PER_MTOK"):
            raw = os.environ.get(name, "").strip()
            try:
                value = float(raw)
            except ValueError:
                raise GuardConfigError(NOT_CONFIGURED_MESSAGE) from None
            if value < 0 or (name == "DAILY_CAP_USD" and value <= 0):
                raise GuardConfigError(f"{name} must be a positive number")
            values.append(value)
        return cls(*values)


@dataclass
class Meter:
    """Tokens used by the model calls of one request."""

    input_tokens: int = 0
    output_tokens: int = 0


_meter: ContextVar[Meter | None] = ContextVar("meter", default=None)


@contextmanager
def metering() -> Generator[Meter]:
    """Count the tokens of every model call made inside this block, in this task only."""
    meter = Meter()
    token = _meter.set(meter)
    try:
        yield meter
    finally:
        _meter.reset(token)


class MeteredModel:
    """A chat model that adds each call's tokens to the current request's meter."""

    def __init__(self, inner: ChatModel) -> None:
        self._inner = inner

    @property
    def used(self) -> int:
        return self._inner.used

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply:
        reply = await self._inner.complete(
            messages, tools, temperature=temperature, max_tokens=max_tokens
        )
        meter = _meter.get()
        if meter is not None:
            meter.input_tokens += int(reply.usage.get("prompt_tokens") or 0)
            meter.output_tokens += int(reply.usage.get("completion_tokens") or 0)
        return reply


class SpendLedger(Protocol):
    async def spent(self, day: date) -> float: ...

    async def add(self, day: date, usd: float) -> None: ...


@dataclass
class MemoryLedger:
    """Spend per day in memory, for running without a database. Resets on restart."""

    days: dict[date, float] = field(default_factory=dict[date, float])

    async def spent(self, day: date) -> float:
        return self.days.get(day, 0.0)

    async def add(self, day: date, usd: float) -> None:
        self.days[day] = self.days.get(day, 0.0) + usd


class PostgresLedger:
    """Spend per UTC day in Postgres, so the cap survives a restart."""

    def __init__(self, pool: ConnectionPool) -> None:
        self._pool = pool

    async def setup(self) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS daily_spend "
                "(day date PRIMARY KEY, usd numeric NOT NULL DEFAULT 0)"
            )

    async def spent(self, day: date) -> float:
        async with self._pool.connection() as conn:
            cursor = await conn.execute("SELECT usd FROM daily_spend WHERE day = %s", (day,))
            row = await cursor.fetchone()
        return float(row["usd"]) if row else 0.0

    async def add(self, day: date, usd: float) -> None:
        async with self._pool.connection() as conn:
            await conn.execute(
                "INSERT INTO daily_spend (day, usd) VALUES (%s, %s) "
                "ON CONFLICT (day) DO UPDATE SET usd = daily_spend.usd + EXCLUDED.usd",
                (day, usd),
            )


def utc_today(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(UTC).date()


def seconds_until_midnight_utc(now: datetime | None = None) -> int:
    now = (now or datetime.now(UTC)).astimezone(UTC)
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
    return max(1, int((midnight - now).total_seconds()))


class RateLimiter:
    """A sliding 60-second window per visitor, in memory."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.per_minute = per_minute
        self._clock = clock
        self._seen: dict[str, deque[float]] = {}

    def allow(self, visitor: str) -> bool:
        now = self._clock()
        seen = self._seen.setdefault(visitor, deque())
        while seen and now - seen[0] >= WINDOW_SECONDS:
            seen.popleft()
        if len(seen) >= self.per_minute:
            return False
        seen.append(now)
        return True

    @classmethod
    def from_env(cls) -> RateLimiter:
        raw = os.environ.get("RATE_LIMIT_PER_MINUTE", "").strip()
        try:
            per_minute = int(raw) if raw else DEFAULT_RATE_LIMIT_PER_MINUTE
        except ValueError:
            raise GuardConfigError("RATE_LIMIT_PER_MINUTE must be a whole number") from None
        if per_minute < 1:
            raise GuardConfigError("RATE_LIMIT_PER_MINUTE must be at least 1")
        return cls(per_minute)


def visitor_id(headers: dict[str, str], client_host: str | None) -> str:
    """The visitor's IP: from the header in RATE_LIMIT_HEADER when set, else the client."""
    header = os.environ.get("RATE_LIMIT_HEADER", "").strip().lower()
    if header and headers.get(header):
        return headers[header].split(",")[0].strip()
    return client_host or "unknown"


class GuardsRecipe(Recipe):
    """The rate limit and the daily cap, checked before `/chat` calls the model (#4)."""

    name = "guards"

    def __init__(self) -> None:
        self.ledger: SpendLedger = MemoryLedger()
        self.limiter: RateLimiter | None = None

    async def warm_up(self, runtime: Runtime) -> None:
        if runtime.pool is not None:  # with Postgres, the cap survives a restart
            ledger = PostgresLedger(runtime.pool)
            await ledger.setup()
            self.ledger = ledger

    async def shut_down(self, runtime: Runtime) -> None:
        del runtime
        self.ledger = MemoryLedger()
        self.limiter = None

    def wrap_model(self, model: ChatModel) -> ChatModel:
        return MeteredModel(model)

    async def before_chat(self, chat: ChatContext) -> None:
        """Rate limit, then the daily cap. Refusals are fixed messages, never model text."""
        if self.limiter is None:
            try:
                self.limiter = RateLimiter.from_env()
            except GuardConfigError as error:
                raise HTTPException(status_code=503, detail=str(error)) from None
        client = chat.http.client.host if chat.http.client else None
        if not self.limiter.allow(visitor_id(dict(chat.http.headers), client)):
            raise HTTPException(
                status_code=429,
                detail=RATE_LIMITED_MESSAGE,
                headers={"Retry-After": str(int(WINDOW_SECONDS))},
            )
        try:
            pricing = Pricing.from_env()
        except GuardConfigError as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        if await self.ledger.spent(utc_today()) >= pricing.daily_cap_usd:
            raise HTTPException(
                status_code=503,
                detail=CAP_REACHED_MESSAGE,
                headers={"Retry-After": str(seconds_until_midnight_utc())},
            )
        chat.state[self.name] = pricing

    @asynccontextmanager
    async def around_chat(self, chat: ChatContext) -> AsyncGenerator[None]:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Count the model's tokens, and add what they cost even when the answer fails."""
        pricing: Pricing = chat.state[self.name]
        with metering() as meter:
            try:
                yield
            finally:
                chat.input_tokens, chat.output_tokens = meter.input_tokens, meter.output_tokens
                chat.cost_usd = pricing.cost(meter.input_tokens, meter.output_tokens)
                if chat.cost_usd > 0:
                    await self.ledger.add(utc_today(), chat.cost_usd)


RECIPE = GuardsRecipe()
