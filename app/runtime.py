"""What the process holds between requests, and how it starts and stops (core).

Lifecycle rules (#3), each one a bug we hit in helpdesk-copilot (docs/traps.md):

- Warm-up runs once, as a background task: blocking setup (reading the store file) runs in a
  thread, never on the event loop, and requests wait for that one task, never start their own.
- Whatever a recipe opens (a database pool, a checkpointer) lives in `RUNTIME` for the life of
  the process. The lifespan opens it and closes it, never a local context manager that closes
  it as soon as startup returns.
- A failed warm-up is reported on `/ready` and as a 503 on `/chat`, never raised or retried.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

from fastapi import HTTPException
from langgraph.checkpoint.base import BaseCheckpointSaver

from app.agent import ChatModel, StoreAgent
from app.hooks import Recipe
from app.llm import ChatClient, LLMError
from app.store import Store, load_store
from app.telemetry import TracedModel

logger = logging.getLogger(__name__)

WARMUP_WAIT_SECONDS = 30.0


class ConnectionPool(Protocol):
    """What recipes need from a database pool: a connection to borrow and give back."""

    def connection(self, timeout: float | None = None) -> AbstractAsyncContextManager[Any]: ...


@dataclass
class Runtime:
    """What the process holds open between requests. Recipes fill the optional slots."""

    recipes: list[Recipe] = field(default_factory=list[Recipe])
    store: Store | None = None
    # Set by the postgres recipe; other recipes may use the pool once warm-up has run.
    pool: ConnectionPool | None = None
    checkpointer: BaseCheckpointSaver[str] | None = None
    warmup: asyncio.Task[None] | None = None
    error: str | None = None
    agents: dict[str, StoreAgent] = field(default_factory=dict[str, StoreAgent])

    @property
    def ready(self) -> bool:
        return self.warmup is not None and self.warmup.done() and self.error is None


RUNTIME = Runtime()


async def warm_up(runtime: Runtime) -> None:
    """Load the store, then run each recipe's warm-up in list order."""
    try:
        runtime.store = await asyncio.to_thread(load_store)
        for recipe in runtime.recipes:
            await recipe.warm_up(runtime)
    except Exception as error:  # reported on /ready and /chat, never raised
        runtime.error = f"{type(error).__name__}: {error}"
        logger.exception("warm-up failed")


async def shut_down(runtime: Runtime) -> None:
    """Stop warm-up if it's still running, then shut recipes down in reverse order."""
    if runtime.warmup is not None and not runtime.warmup.done():
        runtime.warmup.cancel()
    for recipe in reversed(runtime.recipes):
        await recipe.shut_down(runtime)
    runtime.pool = runtime.checkpointer = runtime.warmup = runtime.store = None
    runtime.error = None
    runtime.agents.clear()


def get_agent() -> StoreAgent:
    """Built on first use, so the app starts (and /health answers) without a model key."""
    key = "postgres" if RUNTIME.checkpointer is not None else "memory"
    if key not in RUNTIME.agents:
        store = RUNTIME.store or load_store()
        model: ChatModel = TracedModel(ChatClient.from_env())
        for recipe in RUNTIME.recipes:
            model = recipe.wrap_model(model)
        tools = [tool for recipe in RUNTIME.recipes for tool in recipe.tools()]
        RUNTIME.agents[key] = StoreAgent(model, store, RUNTIME.checkpointer, tools)
    return RUNTIME.agents[key]


async def agent_dependency() -> StoreAgent:
    """The agent, once warm-up has finished; a 503 with the reason otherwise."""
    if RUNTIME.warmup is not None:  # no lifespan (some tests): nothing to wait for
        try:
            await asyncio.wait_for(asyncio.shield(RUNTIME.warmup), WARMUP_WAIT_SECONDS)
        except TimeoutError:
            raise HTTPException(status_code=503, detail="still starting up") from None
    if RUNTIME.error is not None:
        raise HTTPException(status_code=503, detail=f"startup failed: {RUNTIME.error}")
    try:
        return get_agent()
    except LLMError as error:
        raise HTTPException(status_code=503, detail=f"model not configured: {error}") from None
