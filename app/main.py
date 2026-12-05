"""The API (core): `/health`, `/ready` and `/chat`, plus whatever the recipes add.

The core knows no recipe by name. It calls every recipe in `app/recipes.py` through the
hooks in `app/hooks.py`: routes when the app is built, startup and warm-up when it starts,
before, around and after each chat, and shut-down when it stops. How the process starts and
stops is in `app/runtime.py`.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from app.agent import AgentReply, StoreAgent
from app.hooks import ChatContext
from app.llm import ChatClient, LLMError
from app.recipes import RECIPES
from app.runtime import (
    RUNTIME,
    WARMUP_WAIT_SECONDS,
    Runtime,
    agent_dependency,
    get_agent,
    shut_down,
    warm_up,
)
from app.telemetry import content_enabled, tracer

__all__ = [
    "RUNTIME",
    "WARMUP_WAIT_SECONDS",
    "ChatClient",
    "LLMError",
    "Runtime",
    "agent_dependency",
    "app",
    "get_agent",
    "lifespan",
    "warm_up",
]

RUNTIME.recipes = RECIPES


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    for recipe in RUNTIME.recipes:
        recipe.startup()
    RUNTIME.warmup = asyncio.create_task(warm_up(RUNTIME))
    try:
        yield
    finally:
        await shut_down(RUNTIME)


app = FastAPI(title="launchpad example agent", lifespan=lifespan)
for _recipe in RECIPES:
    _router = _recipe.routes()
    if _router is not None:
        app.include_router(_router)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    email: str | None = Field(default=None, max_length=254)


class ChatResponse(AgentReply):
    """The agent's reply, plus the thread its steps were saved under (None without a database)."""

    thread_id: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for the host and for `docker compose`: up, even while warming up."""
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, object]:
    """Readiness: warm-up finished, and whether steps are saved to Postgres."""
    return {
        "ready": RUNTIME.ready,
        "checkpointer": "postgres" if RUNTIME.checkpointer is not None else "none",
        "error": RUNTIME.error,
    }


async def chat_context(request: ChatRequest, http: Request) -> ChatContext:
    """The chat as recipes see it; each recipe's `before_chat` may refuse it here."""
    chat = ChatContext(
        http=http,
        message=request.message,
        email=request.email,
        thread_id=str(uuid4()) if RUNTIME.checkpointer is not None else None,
    )
    for recipe in RUNTIME.recipes:
        await recipe.before_chat(chat)
    return chat


@app.post("/chat")
async def chat(
    chat: Annotated[ChatContext, Depends(chat_context)],
    agent: Annotated[StoreAgent, Depends(agent_dependency)],
) -> ChatResponse:
    today = datetime.now(UTC).date()
    with tracer.start_as_current_span("chat") as span:
        span.set_attribute("thread_id", chat.thread_id or "")
        span.set_attribute("signed_in", chat.email is not None)
        if content_enabled():
            span.set_attribute("message", chat.message)
        try:
            async with AsyncExitStack() as stack:
                for recipe in RUNTIME.recipes:
                    await stack.enter_async_context(recipe.around_chat(chat))
                chat.reply = await agent.answer(chat.message, chat.email, today, chat.thread_id)
        except LLMError as error:
            raise HTTPException(status_code=502, detail=f"model call failed: {error}") from None
        finally:
            span.set_attribute("input_tokens", chat.input_tokens)
            span.set_attribute("output_tokens", chat.output_tokens)
            span.set_attribute("cost_usd", chat.cost_usd)
        reply = chat.reply
        span.set_attribute("route", reply.route.value)
        span.set_attribute("order_id", reply.order_id or "")
        span.set_attribute("citations", reply.citations)
        if content_enabled():
            span.set_attribute("reply", reply.reply)
    for recipe in RUNTIME.recipes:
        await recipe.after_reply(chat)
    return ChatResponse(**reply.model_dump(), thread_id=chat.thread_id)
