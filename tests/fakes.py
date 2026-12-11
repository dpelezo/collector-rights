"""A scripted stand-in for the model client, so agent tests never touch the network."""

from __future__ import annotations

import json
from typing import Any

from app.llm import Reply


def tool_call(name: str, args: dict[str, Any] | str, call_id: str = "c1") -> dict[str, Any]:
    arguments = args if isinstance(args, str) else json.dumps(args)
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def calls(*tool_calls: dict[str, Any], tokens: int = 10) -> Reply:
    return Reply(
        message={"role": "assistant", "content": "", "tool_calls": list(tool_calls)},
        usage={"prompt_tokens": tokens, "completion_tokens": 0},
    )


def text(content: str, tokens: int = 10) -> Reply:
    return Reply(
        message={"role": "assistant", "content": content},
        usage={"prompt_tokens": tokens, "completion_tokens": 0},
    )


class ScriptedModel:
    """Replies from a script, one per call, and remembers every request."""

    def __init__(self, *replies: Reply) -> None:
        self._replies = list(replies)
        self.requests: list[list[dict[str, Any]]] = []
        self.tools: list[list[dict[str, Any]] | None] = []
        self._used = 0

    @property
    def used(self) -> int:
        return self._used

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply:
        del temperature, max_tokens
        self.tools.append(tools)
        self.requests.append([dict(m) for m in messages])
        reply = self._replies.pop(0)
        self._used += int(reply.usage.get("prompt_tokens", 0))
        return reply
