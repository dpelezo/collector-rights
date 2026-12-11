"""How a recipe plugs into the app (ADR 0001, ADR 0006).

The core app (the agent, the store, `/health`, `/ready` and `/chat`) knows nothing about any
recipe. Each recipe is one `Recipe` object, listed in `app/recipes.py`. The core calls the
same hooks on every listed recipe, in list order:

- `routes()`: extra endpoints, added once when the app is built.
- `startup()`: quick process setup, before warm-up starts (tracing).
- `warm_up(runtime)`: setup that may be slow, in the background warm-up task. Recipes earlier
  in the list run first, so a recipe that opens the database comes before those that use it.
- `shut_down(runtime)`: when the app stops, in reverse order.
- `wrap_model(model)`: wrap the chat model the agent uses (metering).
- `tools()`: read-only tools the agent may call, with the ids each result lets it cite.
- `before_chat(chat)`: may refuse a chat by raising `HTTPException`, before the model is called.
- `around_chat(chat)`: an async context manager around the agent's answer. It is exited even
  when the answer fails, in reverse order, so it's where work that must always happen goes.
- `after_reply(chat)`: after a reply, before it's returned (recording an approval).

Every hook does nothing by default, so a recipe overrides only what it needs.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request

from app.agent import AgentReply, AgentTool, ChatModel

if TYPE_CHECKING:
    from app.runtime import Runtime


@dataclass
class ChatContext:
    """One `/chat` request, as the recipes see it."""

    http: Request
    message: str
    email: str | None
    thread_id: str | None
    reply: AgentReply | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    # Per-request values a recipe keeps between its own hooks, keyed by recipe name.
    state: dict[str, Any] = field(default_factory=dict[str, Any])


class Recipe:
    """A recipe with every hook a no-op. Subclass it and override what the recipe needs."""

    name = "recipe"

    def routes(self) -> APIRouter | None:
        return None

    def startup(self) -> None:
        return None

    async def warm_up(self, runtime: Runtime) -> None:
        del runtime

    async def shut_down(self, runtime: Runtime) -> None:
        del runtime

    def wrap_model(self, model: ChatModel) -> ChatModel:
        return model

    def tools(self) -> list[AgentTool]:
        return []

    async def before_chat(self, chat: ChatContext) -> None:
        del chat

    def around_chat(self, chat: ChatContext) -> AbstractAsyncContextManager[None]:
        del chat
        return nullcontext()

    async def after_reply(self, chat: ChatContext) -> None:
        del chat
