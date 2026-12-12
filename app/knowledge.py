"""Reviewed knowledge for the agent: a release client and a search tool (ADR 0009, #131).

The agent reads only a published release, and checks it before use: the content must hash
to what the release line says, so an edited or half-copied release is refused, not served.
A release comes from one of two places:

- **Files** (the default): `knowledge/releases.jsonl` and `knowledge/published/`, built and
  reviewed in this repo with `python -m knowledge.blocks`.
- **An MCP server** (`KNOWLEDGE_MCP_URL`): any server that serves the current release as
  the resource `knowledge://release/current`, such as KFaaS. `KNOWLEDGE_MCP_TOKEN`, when
  set, is sent as a bearer token.

With a release that has at least one block, the agent gets one read-only tool,
`search_knowledge`. A reply may cite a block only after the tool returned it. With no
release, the agent is exactly as it was.

This module never imports `knowledge/`: the agent reads releases, it never writes them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
from collections import Counter
from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import yaml

from app.agent import AgentTool, ToolResult
from app.hooks import Recipe

if TYPE_CHECKING:
    from app.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1] / "knowledge"
RELEASE_URI = "knowledge://release/current"
TOP_K = 5


class ReleaseError(Exception):
    """A release that can't be trusted: missing blocks, or content that doesn't match its hash."""


@dataclass(frozen=True)
class Fact:
    id: str
    statement: str
    cite: str
    topics: tuple[str, ...]
    # Where the fact comes from: each source's reference, in the block's order (a source
    # id, a URL or a passage id), so your agent can point a reader at it.
    sources: tuple[str, ...] = ()
    # The block's own `fields:` (a rule's kind, links to other facts), for your agent to
    # use; the recipe never reads them. Covered by the release hash like the rest.
    fields: dict[str, Any] = field(default_factory=dict[str, Any], hash=False)


@dataclass(frozen=True)
class Release:
    id: str
    hash: str
    facts: tuple[Fact, ...]


def release_hash(rows: Iterable[dict[str, Any]]) -> str:
    """The same hash `knowledge.blocks` writes on each release line."""
    ordered = sorted(rows, key=lambda row: str(row["id"]))
    body = json.dumps(ordered, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def checked(release_id: str, expected: str, rows: list[dict[str, Any]]) -> Release:
    """A release built from block rows, once their hash matches the release line's."""
    if release_hash(rows) != expected:
        raise ReleaseError(f"release {release_id}: its blocks don't match its hash")
    facts = tuple(
        Fact(
            id=str(row["id"]),
            statement=str(row["statement"]),
            cite=str(row.get("cite") or row["id"]),
            topics=tuple(str(t) for t in row.get("topics", [])),
            sources=tuple(str(s["source"]) for s in row.get("sources", [])),
            fields=dict(row.get("fields") or {}),
        )
        for row in sorted(rows, key=lambda row: str(row["id"]))
    )
    return Release(release_id, expected, facts)


def read_block(text: str) -> dict[str, Any]:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if match is None:
        raise ReleaseError("a block starts with --- frontmatter --- then the statement")
    front: dict[str, Any] = yaml.safe_load(match.group(1)) or {}
    return {**front, "statement": match.group(2).strip()}


class ReleaseSource(Protocol):
    async def load(self) -> Release | None:
        """The current release, checked; None when there is none yet."""
        ...


class FileSource:
    """The current release from `knowledge/` in this repo."""

    def __init__(self, root: Path = ROOT) -> None:
        self.root = root

    async def load(self) -> Release | None:
        return await asyncio.to_thread(self._load)

    def _load(self) -> Release | None:
        path = self.root / "releases.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
        lines = [line for line in lines if line.strip()]
        if not lines:
            return None
        last: dict[str, Any] = json.loads(lines[-1])
        current = str(last.get("rollback_to") or last["id"])
        blocks = sorted((self.root / "published").rglob("*.md"))
        rows = [read_block(p.read_text(encoding="utf-8")) for p in blocks]
        return checked(current, str(last["hash"]), rows)


class McpSource:
    """The current release from an MCP server's `knowledge://release/current` resource.

    The resource is JSON: `{"id": ..., "hash": ..., "blocks": [<block rows>]}`, each row the
    block as `knowledge.blocks` stores it. `server` is a URL, or in tests an in-process
    server; `token` is sent as `Authorization: Bearer` and never logged.
    """

    def __init__(self, server: Any, token: str | None = None) -> None:
        self.server = server
        self.token = token

    async def load(self) -> Release | None:
        from mcp import Client  # noqa: PLC0415 - only a deployment that sets the URL needs it

        async with Client(self._target()) as client:
            result = await client.read_resource(RELEASE_URI)
        texts = [str(getattr(c, "text", "")) for c in result.contents]
        payload: dict[str, Any] = json.loads("".join(texts))
        rows: list[dict[str, Any]] = list(payload.get("blocks") or [])
        if not payload.get("id"):
            return None
        return checked(str(payload["id"]), str(payload.get("hash", "")), rows)

    def _target(self) -> Any:
        if not (self.token and isinstance(self.server, str)):
            return self.server
        return _with_token(self.server, self.token)


def _with_token(url: str, token: str) -> AbstractAsyncContextManager[Any]:
    import httpx2  # noqa: PLC0415 - comes with mcp
    from mcp.client.streamable_http import streamable_http_client  # noqa: PLC0415

    headers = {"Authorization": f"Bearer {token}"}
    return streamable_http_client(url, http_client=httpx2.AsyncClient(headers=headers))


def source_from_env() -> ReleaseSource:
    url = os.environ.get("KNOWLEDGE_MCP_URL") or ""
    if url:
        return McpSource(url, os.environ.get("KNOWLEDGE_MCP_TOKEN") or None)
    return FileSource()


# ---- search ---------------------------------------------------------------------------

STOP = frozenset(
    (
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "has",
        "have",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "so",
        "than",
        "that",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
    )
)
SUFFIXES = ("ing", "ed", "es", "s")
SHORTEST_STEM = 3


def stem(word: str) -> str:
    """A light suffix strip, so "returned", "returns" and "return" match."""
    if word.endswith("ss"):
        return word
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= SHORTEST_STEM:
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    text = re.sub(r"(\d)([a-z])", r"\1 \2", text.lower())
    return [stem(w) for w in re.findall(r"[a-z0-9]+", text) if w not in STOP]


class Index:
    """BM25 over the release's statements: deterministic, no model, no extra dependency."""

    def __init__(self, facts: tuple[Fact, ...], k1: float = 1.5, b: float = 0.75) -> None:
        self.facts = facts
        self.k1, self.b = k1, b
        self.terms = [Counter(tokens(f"{f.statement} {' '.join(f.topics)}")) for f in facts]
        self.lengths = [sum(t.values()) for t in self.terms]
        self.average = sum(self.lengths) / len(facts) if facts else 0.0
        seen: Counter[str] = Counter()
        for terms in self.terms:
            seen.update(terms.keys())
        n = len(facts)
        self.idf = {t: math.log(1 + (n - df + 0.5) / (df + 0.5)) for t, df in seen.items()}

    def search(self, query: str, k: int = TOP_K) -> list[Fact]:
        """The k best facts with a positive score, best first; ties keep release order."""
        wanted = tokens(query)
        scored: list[tuple[float, int]] = []
        for i, terms in enumerate(self.terms):
            norm = 1 - self.b + self.b * self.lengths[i] / self.average
            score = sum(
                self.idf[t] * terms[t] * (self.k1 + 1) / (terms[t] + self.k1 * norm)
                for t in wanted
                if terms.get(t)
            )
            if score > 0:
                scored.append((score, -i))
        return [self.facts[-i] for _, i in sorted(scored, reverse=True)[:k]]


# ---- the recipe -----------------------------------------------------------------------

SEARCH_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "search_knowledge",
        "description": (
            "Search the reviewed knowledge release. Returns the best-matching facts, each "
            "with the id to cite it by. Read-only."
        ),
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to look up."}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}
GUIDANCE = (
    "For a question the policies above don't answer, call search_knowledge, state only "
    "what the facts it returns say, and cite the id of each fact you use."
)


class KnowledgeRecipe(Recipe):
    name = "knowledge"

    def __init__(self, source: ReleaseSource | None = None) -> None:
        self._source = source
        self.release: Release | None = None
        self.index: Index | None = None

    async def warm_up(self, runtime: Runtime) -> None:
        del runtime
        source = self._source or source_from_env()
        self.release = await source.load()  # a bad release fails warm-up, shown on /ready
        self.index = Index(self.release.facts) if self.release else None

    async def shut_down(self, runtime: Runtime) -> None:
        del runtime
        self.release = self.index = None

    def tools(self) -> list[AgentTool]:
        if self.release is None or not self.release.facts:
            return []
        return [AgentTool(SEARCH_SCHEMA, self.search, GUIDANCE)]

    async def search(self, args: dict[str, Any]) -> ToolResult:
        if self.index is None or self.release is None:
            return ToolResult({"release": None, "facts": []})
        found = self.index.search(str(args.get("query", "")))
        return ToolResult(
            {
                "release": self.release.id,
                "facts": [{"id": f.id, "cite": f.cite, "statement": f.statement} for f in found],
            },
            frozenset(f.id for f in found),
        )


RECIPE = KnowledgeRecipe()
