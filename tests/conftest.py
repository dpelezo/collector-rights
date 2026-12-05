"""Fixtures every test gets."""

# >>> recipe: guards
from collections.abc import Iterator

import pytest

from app import guards


@pytest.fixture(autouse=True)
def guard_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every test gets a cap and prices (required config) and a fresh ledger and limiter."""
    monkeypatch.setenv("DAILY_CAP_USD", "1.00")
    monkeypatch.setenv("PRICE_INPUT_USD_PER_MTOK", "0.50")
    monkeypatch.setenv("PRICE_OUTPUT_USD_PER_MTOK", "2.00")
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    monkeypatch.delenv("RATE_LIMIT_HEADER", raising=False)
    guards.RECIPE.ledger = guards.MemoryLedger()
    guards.RECIPE.limiter = None
    yield
    guards.RECIPE.ledger = guards.MemoryLedger()
    guards.RECIPE.limiter = None


# <<< recipe: guards
