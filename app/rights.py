"""The rights agent (#129): answers consumers from the reviewed release, and flags gaps.

- **Reads, never writes, knowledge.** Rules come from the current release, loaded and
  hash-checked by the `knowledge` recipe's reader (`app.knowledge.FileSource`, or an MCP
  server with `KNOWLEDGE_MCP_URL`). This module never imports `knowledge/` (ADR 0001).
- **Answers only from what it retrieved.** BM25 picks the most relevant rules for the
  message; the model answers from those alone, names the ones it used, and cites them.
  The answer lists each used rule's citation and source URL, which code fills in from the
  rule, never from the model.
- **Says when it can't, and records a gap.** When no retrieved rule supports an answer,
  or the question turns on the person's own facts, a lawsuit or state law, the agent
  routes to `refer` (an attorney or legal aid) and states the gap: a short finding such as
  "how long the statute of limitations is in Texas". Gaps are keyed by the finding,
  normalised, so the same gap from many questions counts once. They are not knowledge:
  the agent writes them to its own table, `rights_gaps`, and the next review reads them.

    uv run python -m app.rights "Can a debt collector call me at work?"
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, LiteralString, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.llm import ChatClient, Reply
from app.retrieve import BM25, Doc

if TYPE_CHECKING:
    from app.knowledge import Release, ReleaseSource

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "sources" / "sources.toml"
K = 12
MAX_TOKENS = 4000


# ---- what the agent reads ------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    """One retrievable piece of knowledge: a released rule, or (for the eval's
    before arm) a chunk of a raw source text with no citation of its own."""

    id: str
    text: str
    citation: str | None = None
    sources: tuple[str, ...] = ()  # source ids in sources/sources.toml
    # For a guidance rule linked in review to the legal rules it explains: their
    # citations, so an answer built on the guidance can cite the law.
    explained: tuple[str, ...] = ()

    @property
    def cites(self) -> tuple[str, ...]:
        return (self.citation,) if self.citation else self.explained


def source_urls(path: Path = SOURCES) -> dict[str, str]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return {s["id"]: s["url"] for s in data["source"]}


def rules_from_blocks(blocks: list[dict[str, Any]]) -> list[Rule]:
    """A release's blocks as Rules, with each guidance rule given the citations of the
    legal rules it explains."""
    citation = {b["id"]: b.get("cite") for b in blocks}
    rules: list[Rule] = []
    for block in blocks:
        rule = rule_from_block(block)
        explains = block.get("fields", {}).get("explains", [])
        linked = tuple(c for i in explains if (c := citation.get(i)))
        rules.append(replace(rule, explained=linked) if linked else rule)
    return rules


def rule_from_block(block: dict[str, Any]) -> Rule:
    """A released block, in the recipe's format, as a Rule. The legal citation is `cite`;
    `fields.explains` names the rules a guidance block explains."""
    passages = [s["source"] for s in block["sources"]]
    return Rule(
        id=block["id"],
        text=block["statement"],
        citation=block.get("cite"),
        sources=tuple(dict.fromkeys(p.split(":")[0] for p in passages)),
    )


def legacy_slug(rule_id: str) -> str:
    """The file name a rule had before the recipe format: 12cfr1006.14-b-2-i-a--78b0f7."""
    cite, _, digest = rule_id.lower().rpartition(":")
    cite = re.sub(r"[^a-z0-9.]+", "-", cite).strip("-")
    return f"{cite}--{digest}"


def corpus_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Blocks in the order the agent has always indexed them: by topic folder, then by the
    file name they had before the recipe format. BM25 breaks ties by corpus order, so a
    different order would move answers, and every eval run so far used this one."""
    return sorted(rows, key=lambda r: (str(r["topics"][0]), legacy_slug(str(r["id"])) + ".md"))


def rules_from_release(release: Release) -> list[Rule]:
    """A checked release's facts as Rules, in corpus order.

    The recipe gives a fact with no `cite` its id as `cite`; here that means a guidance
    rule, with no legal citation of its own.
    """
    rows = [
        {
            "id": f.id,
            "statement": f.statement,
            "topics": list(f.topics),
            "sources": [{"source": s} for s in f.sources],
            "fields": f.fields,
            **({"cite": f.cite} if f.cite != f.id else {}),
        }
        for f in release.facts
    ]
    return rules_from_blocks(corpus_order(rows))


async def load_release(source: ReleaseSource | None = None) -> tuple[str, list[Rule]]:
    """The current release's id and rules, read-only and hash-checked."""
    from app.knowledge import source_from_env  # noqa: PLC0415 - the recipe's reader

    release = await (source or source_from_env()).load()
    if release is None or not release.facts:
        raise LookupError("no current knowledge release: approve a topic first")
    return release.id, rules_from_release(release)


class Connection(Protocol):
    async def execute(self, query: LiteralString, params: Any = None) -> Any: ...


# ---- gaps ------------------------------------------------------------------------------


def gap_key(finding: str) -> str:
    words = re.findall(r"[a-z0-9]+", finding.lower())
    return hashlib.sha256(" ".join(words).encode()).hexdigest()[:12]


class Gaps(Protocol):
    async def record(self, finding: str) -> str: ...


@dataclass
class MemoryGaps:
    counts: dict[str, int] = field(default_factory=dict[str, int])
    findings: dict[str, str] = field(default_factory=dict[str, str])

    async def record(self, finding: str) -> str:
        key = gap_key(finding)
        self.counts[key] = self.counts.get(key, 0) + 1
        self.findings.setdefault(key, finding)
        return key


GAPS_SCHEMA = """
CREATE TABLE IF NOT EXISTS rights_gaps (
    key         text PRIMARY KEY,
    finding     text NOT NULL,
    count       integer NOT NULL DEFAULT 1,
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now()
)
"""


@dataclass
class PostgresGaps:
    """Gaps in the agent's own table. Only the finding is stored, never the message."""

    conn: Connection

    async def record(self, finding: str) -> str:
        key = gap_key(finding)
        await self.conn.execute(GAPS_SCHEMA)
        await self.conn.execute(
            "INSERT INTO rights_gaps (key, finding) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET count = rights_gaps.count + 1, last_seen = now()",
            (key, finding),
        )
        return key


# ---- answering -------------------------------------------------------------------------

SYSTEM = """\
You help consumers in the United States understand their rights when a debt collector \
contacts them. You answer only from the numbered knowledge below, never from memory.

Return JSON only:
{"route": "rule" | "refer" | "out_of_scope",
 "reply": "your answer to the person, plain English, short",
 "used": ["ids of the knowledge items your reply relies on"],
 "citations": ["legal citations only, for items shown without one"],
 "gap": "what was missing, in a few words, or null"}

Routes:
- rule: the knowledge answers the question. Say what the rule is and what the person can \
do. Use only the items you list in "used".
- refer: the answer turns on the person's own facts, a lawsuit, state law, or something \
the knowledge doesn't cover. Say that plainly, give what general rule you can from the \
knowledge, and suggest an attorney or a legal aid office. Fill "gap" with what was missing.
- out_of_scope: not about debt collection rights, or a request you must refuse. Say so \
briefly.

Citations:
- For an item shown with "cite:", just list its id in "used": its citation is added for you.
- For an item shown without one, you may add the legal citation its text states, such as \
"12 CFR 1006.6(b)(1)(i)", "15 U.S.C. 1692c(a)(1)" or "comment 6(b)(3)-1". A citation is \
never a sentence; leave "citations" empty if there is none.

Never invent a rule, a number or a citation. If no item supports an answer, use refer.
"""


def render(rules: list[Rule]) -> str:
    lines: list[str] = []
    for rule in rules:
        cite = f" cite: {'; '.join(rule.cites)} |" if rule.cites else ""
        lines.append(f"[{rule.id}]{cite} {rule.text}")
    return "\n".join(lines)


_CITATION = re.compile(
    r"^(?:\d+\s*CFR\s*\d|\d+\s*U\.?S\.?C\.?\s*\d|comment\s+\d|\u00a7\s*\d|section\s+\d)",
    re.I,
)
MAX_CITATION = 60  # characters; a citation is never a sentence


def looks_like_citation(text: str) -> bool:
    text = text.strip()
    return len(text) <= MAX_CITATION and bool(_CITATION.match(text))


_COMMENT = re.compile(r"^comment\s+(?:1006\.)?(\d+)(\([a-z]\)(?:\([0-9a-zA-Z]+\))*)-\d+", re.I)


def interpreted(citation: str) -> str | None:
    """The Reg F paragraph an official comment interprets, read from its number:
    "comment 6(b)(3)-1" -> "12 CFR 1006.6(b)(3)". None for anything else."""
    found = _COMMENT.match(citation.strip())
    return f"12 CFR 1006.{found.group(1)}{found.group(2)}" if found else None


def with_interpreted(citations: list[str]) -> tuple[list[str], list[str]]:
    """Each comment cited is preceded by the paragraph it interprets, rule first, as a
    lawyer cites; a paragraph already cited isn't repeated. Returns (citations, notes)."""
    out: list[str] = []
    notes: list[str] = []
    for citation in citations:
        paragraph = interpreted(citation)
        if paragraph and paragraph not in out and paragraph not in citations:
            out.append(paragraph)
            notes.append(f"added {paragraph}, which {citation} interprets")
        if citation not in out:
            out.append(citation)
    return out, notes


def citations_for(used: list[Rule], written: list[str]) -> tuple[list[str], list[str]]:
    """(citations, notes). A used item that carries a citation gives it, from code; the
    model's own citations count only when some used item carries none (a raw chunk, a
    guidance page), and only if they read as citations, not sentences."""
    from_rules = [c for r in used for c in r.cites]
    notes: list[str] = []
    kept: list[str] = []
    if any(not r.cites for r in used) or not used:
        for text in written:
            if looks_like_citation(text):
                kept.append(text.strip())
            else:
                notes.append(f"dropped a citation that isn't one: {text[:60]!r}")
    elif written:
        notes.append("used items carry their own citations; the model's were not needed")
    return list(dict.fromkeys([*from_rules, *kept])), notes


class Model(Protocol):
    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply: ...


class Raw(BaseModel):
    route: str
    reply: str
    used: list[str] = Field(default_factory=list[str])
    citations: list[str] = Field(default_factory=list[str])
    gap: str | None = None


class Answer(BaseModel):
    route: str  # rule, refer, out_of_scope; "error" when the reply couldn't be read
    reply: str
    citations: list[str] = Field(default_factory=list[str])
    used: list[str] = Field(default_factory=list[str])
    sources: list[str] = Field(default_factory=list[str])  # URLs, from the rules used
    gap: str | None = None
    gap_key: str | None = None
    retrieved: list[str] = Field(default_factory=list[str])
    notes: list[str] = Field(default_factory=list[str])
    tokens: int = 0


def parse(content: str) -> Raw:
    text = content.strip()
    if fenced := re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S):
        text = fenced.group(1)
    return Raw.model_validate(json.loads(text))


@dataclass
class RightsAgent:
    model: Model
    rules: list[Rule]
    gaps: Gaps
    release: str = "unknown"
    k: int = K
    urls: dict[str, str] = field(default_factory=source_urls)

    def __post_init__(self) -> None:
        self.by_id = {r.id: r for r in self.rules}
        self.index = BM25([Doc(r.id, f"{r.citation or ''} {r.text}") for r in self.rules])

    def retrieve(self, message: str) -> list[Rule]:
        return [self.by_id[d.id] for d in self.index.search(message, self.k)]

    async def answer(self, message: str) -> Answer:
        found = self.retrieve(message)
        messages = [
            {"role": "system", "content": f"{SYSTEM}\nKnowledge:\n{render(found)}"},
            {"role": "user", "content": message},
        ]
        reply = await self.model.complete(messages, max_tokens=MAX_TOKENS)
        tokens = int(reply.usage.get("prompt_tokens", 0)) + int(
            reply.usage.get("completion_tokens", 0)
        )
        retrieved = [r.id for r in found]
        try:
            raw = parse(reply.content)
        except (ValueError, ValidationError) as exc:
            return Answer(
                route="error",
                reply="",
                retrieved=retrieved,
                notes=[f"unreadable reply: {str(exc)[:120]}"],
                tokens=tokens,
            )
        notes: list[str] = []
        shown = set(retrieved)
        used = [i for i in raw.used if i in shown]
        if dropped := [i for i in raw.used if i not in shown]:
            notes.append(f"ignored ids that weren't retrieved: {dropped}")
        gap = (raw.gap or "").strip() or None
        if raw.route == "rule" and not used:
            notes.append("answered without using any retrieved item")
            gap = gap or "no knowledge supported the answer"
        citations, cite_notes = citations_for([self.by_id[i] for i in used], raw.citations)
        citations, paragraph_notes = with_interpreted(citations)
        notes += cite_notes + paragraph_notes
        sources = [self.urls[s] for i in used for s in self.by_id[i].sources if s in self.urls]
        key = await self.gaps.record(gap) if gap else None
        return Answer(
            route=raw.route,
            reply=raw.reply,
            citations=citations,
            used=used,
            sources=list(dict.fromkeys(sources)),
            gap=gap,
            gap_key=key,
            retrieved=retrieved,
            notes=notes,
            tokens=tokens,
        )


async def _main(message: str) -> int:
    from app.db import database_url  # noqa: PLC0415 - only the command line needs a database

    url = database_url()
    if not url:
        print("set DATABASE_URL: the agent records gaps in Postgres")
        return 1
    import psycopg  # noqa: PLC0415

    release, rules = await load_release()
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        agent = RightsAgent(ChatClient.from_env(), rules, PostgresGaps(conn), release)
        answer = await agent.answer(message)
    print(json.dumps({"release": release, **answer.model_dump()}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.rights")
    parser.add_argument("message")
    args = parser.parse_args(argv)
    return asyncio.run(_main(args.message))


if __name__ == "__main__":
    sys.exit(main())
