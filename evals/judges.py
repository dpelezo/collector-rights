"""Which judge a judge id names: a decision model, a chat model, or a cascade of the two.

    glm                                  the agent's chat model (LLM_MODEL), for experiments
    chat:<model id>                      a chat model through OpenRouter
    <model id>                           a decision model (app/decisions.py)
    cascade:<decision id>+chat:<model>   ADR 0004: the decision model scores every reply,
                                         and only its close calls go to the chat model

A chat judge gets its own host pin, JUDGE_CHAT_EXTRA_BODY, never the agent's
LLM_EXTRA_BODY: a host pin belongs to one model.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from app.llm import (
    ChatClient,
    LLMError,
    _extra_body,  # pyright: ignore[reportPrivateUsage]
)

GLM = "glm"
CHAT = "chat:"
CASCADE = "cascade:"
# A decision model answers with a probability of YES (unsupported). At or above YES_AT it
# counts as YES. Within CLOSE_CALL of YES_AT it is a close call (ADR 0003 rule 3): a
# decision-only judge with one can't be the default. A cascade sends a wider band to its
# chat model, ESCALATE of YES_AT (ADR 0004, amended): stage 1 scored J46 at 0.196,
# confidently wrong just outside the close-call band, so stage 2 never saw it.
YES_AT = 0.5
CLOSE_CALL = 0.3
ESCALATE = 0.4


@dataclass(frozen=True)
class JudgeSpec:
    """A parsed judge id: at least one of `decision` and `chat` is set."""

    name: str
    decision: str | None = None
    chat: str | None = None  # "glm" or a chat model id

    @property
    def is_cascade(self) -> bool:
        return self.decision is not None and self.chat is not None


def parse(name: str) -> JudgeSpec:
    name = name.strip()
    if name.startswith(CASCADE):
        first, sep, second = name.removeprefix(CASCADE).partition("+")
        if not sep or not first.strip() or not second.strip():
            raise LLMError(f"a cascade is cascade:<decision model>+<chat judge>, not {name!r}")
        stage2 = parse(second)
        if stage2.chat is None or stage2.decision is not None:
            raise LLMError(f"stage 2 of {name!r} must be glm or chat:<model>")
        stage1 = parse(first)
        if stage1.decision is None:
            raise LLMError(f"stage 1 of {name!r} must be a decision model id")
        return JudgeSpec(name, decision=stage1.decision, chat=stage2.chat)
    if name == GLM:
        return JudgeSpec(name, chat=GLM)
    if name.startswith(CHAT):
        model = name.removeprefix(CHAT).strip()
        if not model:
            raise LLMError("chat: needs a model id, as in chat:<provider>/<model>")
        return JudgeSpec(name, chat=model)
    if not name:
        raise LLMError("empty judge id")
    return JudgeSpec(name, decision=name)


def is_close(probability: float) -> bool:
    return abs(probability - YES_AT) < CLOSE_CALL


def escalates(probability: float) -> bool:
    """Whether a cascade's stage 1 score goes to its chat model (0.1 < p < 0.9)."""
    return abs(probability - YES_AT) < ESCALATE


def chat_client(chat: str) -> ChatClient:
    """The chat judge's client. `glm` keeps the agent's settings; any other model gets
    JUDGE_CHAT_EXTRA_BODY as its host pin."""
    if chat == GLM:
        return ChatClient.from_env()
    client = ChatClient.from_env(chat)
    client.extra_body = _extra_body(os.environ.get("JUDGE_CHAT_EXTRA_BODY") or "{}")
    return client


def uses_agent_model(spec: JudgeSpec) -> bool:
    """True if any stage is the agent's own model (#29)."""
    agent = (os.environ.get("LLM_MODEL") or "").strip()
    ids = [i for i in (spec.decision, spec.chat) if i]
    return GLM in ids or (bool(agent) and agent in ids)
