"""Extraction with evidence checked in code (ADR 0009).

`knowledge/topics.toml` names what the agent needs to know and where to look:

    [[topic]]
    id = "returns"
    title = "Returning an order: who can, how long it takes, what it costs"
    sources = ["returns", "warranty"]

One model call per (topic, passage) returns facts. Each is one statement, an optional
`cite` (the heading or section it comes from), and at least one evidence quote: the
passage's exact words. Code, not the model, decides what is kept: every quote must be in
the passage, ignoring case, curly quotes and spacing, and at least MIN_QUOTE characters
long. A quote may join parts of a list in order (a lead-in ending in ":" or ";" and one of
its items), never words from inside a sentence. Failures are dropped and listed, with the
reason, in the run report.

Replies are cached by model, prompt and text. A reply cut off at the token limit is
retried once with twice the limit. The client's token budget (LLM_TOKEN_BUDGET) stops a run
that would overspend: the passages it didn't reach are reported as not run.

    uv run python -m knowledge.extract run [--topic ID ...]    # paid: calls LLM_MODEL
    uv run python -m knowledge.extract check                   # re-check saved items, free
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.llm import BudgetExceededError, ChatClient, LLMError, Reply
from knowledge.sources import Passage, SourceError, passages

ROOT = Path(__file__).parent
PROMPT_VERSION = "extract-1"
MAX_TOKENS = 4000
MIN_QUOTE = 20  # characters, after normalising: shorter quotes prove nothing
MAX_PARTS = 5
MAX_GAP = 600


class Item(BaseModel):
    """One fact, as the model returns it."""

    statement: str = Field(min_length=10)
    cite: str | None = None
    evidence: list[str] = Field(min_length=1)


class Extracted(Item):
    """A kept fact, with where it came from."""

    id: str
    topic: str
    passage: str
    source: str


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    sources: tuple[str, ...]


def load_topics(root: Path = ROOT) -> list[Topic]:
    path = root / "topics.toml"
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = tomllib.loads(path.read_text(encoding="utf-8")).get("topic", [])
    topics = [Topic(str(t["id"]), str(t["title"]), tuple(t["sources"])) for t in rows]
    if len({t.id for t in topics}) != len(topics):
        raise ValueError("topic ids must be unique")
    return topics


SYSTEM = """\
You extract facts from one passage of a source document, for a knowledge base that a \
customer-facing assistant reads. A person reviews every fact before the assistant sees it.

Return JSON only: {"items": [...]}, each item:
  "statement": one fact in plain English, one sentence, understandable on its own;
  "cite": the heading or section of the passage that states it, or null;
  "evidence": one or more exact quotes from the passage that state the fact, copied \
word for word, each a contiguous span with no ellipses.

Rules:
- One fact per item. Split a list of conditions or exceptions into one item each.
- Only facts the passage states. Nothing from memory, no advice the passage doesn't give.
- Only facts relevant to the topic. Return {"items": []} if the passage has none.
"""


def messages(topic: Topic, passage: Passage) -> list[dict[str, Any]]:
    user = f"Topic: {topic.title}\nPassage: {passage.id}\n\n<passage>\n{passage.text}\n</passage>"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


# ---- checks done in code --------------------------------------------------------------


def norm(text: str) -> str:
    """Lower case, straight quotes and dashes, single spaces."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.translate(str.maketrans("\u2018\u2019\u201c\u201d\u2013\u2014", "''\"\"--"))
    return re.sub(r"\s+", " ", text).strip()


_SEAM_END = (":", ";", "-")
_MARKER = re.compile(r"(\(\w{1,5}\)|\w{1,3}[.)]|[-*])\s")


def _longest_prefix(quote: str, text: str, start: int, end: int) -> tuple[int, int]:
    """(length, position) of the longest prefix of `quote` found in text[start:end]."""
    low, where, high = 0, -1, len(quote)
    while low < high:
        mid = (low + high + 1) // 2
        at = text.find(quote[:mid], start, end)
        if at >= 0:
            low, where = mid, at
        else:
            high = mid - 1
    return low, where


def _seam_before(quote: str, length: int) -> int:
    """The longest cut at or before `length` where a list seam is allowed; 0 if none."""
    for cut in range(length, 0, -1):
        if quote[:cut].rstrip().endswith(_SEAM_END) or _MARKER.match(quote[cut:].lstrip(" ")):
            return cut
    return 0


def locate(quote: str, text: str) -> list[tuple[int, int]] | None:
    """Where a normalised quote is in normalised text, as verbatim parts; None if absent."""
    if (at := text.find(quote)) >= 0:
        return [(at, at + len(quote))]
    parts: list[tuple[int, int]] = []
    rest = quote
    while rest:
        if len(parts) == MAX_PARTS:
            return None
        start = parts[-1][1] if parts else 0
        end = start + MAX_GAP + len(rest) if parts else len(text)
        length, at = _longest_prefix(rest, text, start, end)
        if length < MIN_QUOTE or (parts and at - parts[-1][1] > MAX_GAP):
            return None
        if length < len(rest):
            length = _seam_before(rest, length)
            if length < MIN_QUOTE:
                return None
            at = text.find(rest[:length], start, end)
        rest = rest[length:].lstrip(" ")
        parts.append((at, at + length))
    return parts


def problems(item: Item, passage: Passage) -> list[str]:
    """Why an item can't be kept; empty when it can."""
    found: list[str] = []
    text = norm(passage.text)
    for quote in item.evidence:
        q = norm(quote)
        if len(q) < MIN_QUOTE:
            found.append(f"quote too short: {quote!r}")
        elif locate(q, text) is None:
            found.append(f"quote not in passage: {quote[:80]!r}")
    return found


def item_id(topic: str, passage: str, statement: str) -> str:
    digest = hashlib.sha256(f"{topic}|{passage}|{norm(statement)}".encode()).hexdigest()
    return f"{topic}-{digest[:10]}"


# ---- the model call -------------------------------------------------------------------


class Model(Protocol):
    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> Reply: ...


def cache_key(model: str, msgs: list[dict[str, Any]], max_tokens: int) -> str:
    body = {"model": model, "prompt": PROMPT_VERSION, "messages": msgs, "max_tokens": max_tokens}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def parse(content: str) -> list[Any]:
    """The items list from a reply; raises ValueError or TypeError when it isn't that shape."""
    text = content.strip()
    if fenced := re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S):
        text = fenced.group(1)
    data: Any = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):  # pyright: ignore[reportUnknownMemberType]
        raise TypeError('expected {"items": [...]}')
    return list(data["items"])  # pyright: ignore[reportUnknownArgumentType]


@dataclass(frozen=True)
class Settings:
    model: str  # part of the cache key
    max_tokens: int = MAX_TOKENS
    cache: Path | None = ROOT / ".cache" / "extract"


@dataclass
class CallReport:
    topic: str
    passage: str
    status: str = "not run"  # ok, cached, truncated, unparseable, error, not run
    kept: int = 0
    dropped: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    notes: list[str] = field(default_factory=list[str])
    tokens: int = 0


@dataclass
class Run:
    model: str
    items: list[Extracted] = field(default_factory=list[Extracted])
    calls: list[CallReport] = field(default_factory=list[CallReport])

    def report(self) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        for call in self.calls:
            statuses[call.status] = statuses.get(call.status, 0) + 1
        return {
            "prompt_version": PROMPT_VERSION,
            "model": self.model,
            "kept": len(self.items),
            "dropped": sum(len(c.dropped) for c in self.calls),
            "calls": statuses,
            "tokens": sum(c.tokens for c in self.calls),
            "per_call": [c.__dict__ for c in self.calls],
        }


async def _ask(
    client: Model, settings: Settings, msgs: list[dict[str, Any]]
) -> tuple[str | None, str, int]:
    """(content, status, tokens). Content is None when the reply was cut off twice."""
    tokens = 0
    for limit in (settings.max_tokens, settings.max_tokens * 2):
        key = cache_key(settings.model, msgs, limit)
        hit = settings.cache / f"{key}.json" if settings.cache else None
        if hit and hit.exists():
            return json.loads(hit.read_text(encoding="utf-8"))["content"], "cached", tokens
        reply = await client.complete(msgs, max_tokens=limit)
        tokens += int(reply.usage.get("prompt_tokens", 0)) + int(
            reply.usage.get("completion_tokens", 0)
        )
        if reply.truncated:
            continue
        if hit:
            hit.parent.mkdir(parents=True, exist_ok=True)
            hit.write_text(json.dumps({"content": reply.content}), encoding="utf-8")
        return reply.content, "ok", tokens
    return None, "truncated", tokens


async def extract_one(
    client: Model, settings: Settings, topic: Topic, passage: Passage
) -> tuple[list[Extracted], CallReport]:
    report = CallReport(topic.id, passage.id)
    content, report.status, report.tokens = await _ask(client, settings, messages(topic, passage))
    if content is None:
        return [], report
    try:
        raw = parse(content)
    except (ValueError, TypeError) as error:
        report.status = "unparseable"
        report.notes.append(str(error)[:200])
        return [], report
    kept: list[Extracted] = []
    seen: set[str] = set()
    for raw_entry in raw:
        entry: Any = raw_entry
        if isinstance(entry, dict) and isinstance(entry.get("evidence"), str):  # pyright: ignore[reportUnknownMemberType]
            entry = {**entry, "evidence": [entry["evidence"]]}  # pyright: ignore[reportUnknownVariableType]
            report.notes.append("read a single quote given as a string as a list of one")
        try:
            item = Item.model_validate(entry)
        except ValidationError as error:
            reason = f"invalid: {error.errors()[0]['msg']}"
            report.dropped.append({"item": entry, "reasons": [reason]})
            continue
        if reasons := problems(item, passage):
            report.dropped.append({"item": item.model_dump(mode="json"), "reasons": reasons})
            continue
        iid = item_id(topic.id, passage.id, item.statement)
        if iid in seen:
            report.notes.append(f"dropped a repeat of {iid}")
            continue
        seen.add(iid)
        kept.append(
            Extracted(
                **item.model_dump(),
                id=iid,
                topic=topic.id,
                passage=passage.id,
                source=passage.source,
            )
        )
    report.kept = len(kept)
    return kept, report


async def extract(
    client: Model, settings: Settings, topics: list[Topic], known: dict[str, Passage]
) -> Run:
    """Every (topic, passage), in order. Stops calling once the token budget is spent."""
    run = Run(settings.model)
    stopped = False
    for topic in topics:
        for passage in (p for p in known.values() if p.source in topic.sources):
            if stopped:
                run.calls.append(CallReport(topic.id, passage.id))
                continue
            try:
                items, report = await extract_one(client, settings, topic, passage)
            except BudgetExceededError:
                stopped = True
                run.calls.append(CallReport(topic.id, passage.id, notes=["token budget spent"]))
                continue
            except LLMError as error:
                report = CallReport(topic.id, passage.id, status="error", notes=[str(error)[:200]])
                run.calls.append(report)
                continue
            run.items.extend(items)
            run.calls.append(report)
    return run


# ---- files ----------------------------------------------------------------------------


def save(run: Run, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = "".join(i.model_dump_json() + "\n" for i in run.items)
    (out / "items.jsonl").write_text(lines, encoding="utf-8")
    report = json.dumps(run.report(), indent=2, ensure_ascii=False) + "\n"
    (out / "report.json").write_text(report, encoding="utf-8")


def load_items(out: Path) -> list[Extracted]:
    path = out / "items.jsonl"
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Extracted.model_validate_json(line) for line in lines if line]


def check_saved(root: Path = ROOT) -> list[str]:
    """The same checks as extraction, on the saved items, so a hand edit can't slip past."""
    found: list[str] = []
    try:
        known = passages(root)
    except SourceError as error:
        return [str(error)]
    for item in load_items(root / "extracted"):
        passage = known.get(item.passage)
        if passage is None:
            found.append(f"{item.id}: unknown passage {item.passage}")
            continue
        if item.id != item_id(item.topic, item.passage, item.statement):
            found.append(f"{item.id}: id doesn't match its statement")
        found += [f"{item.id}: {p}" for p in problems(item, passage)]
    return found


def main(argv: list[str] | None = None, root: Path = ROOT, client: Model | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.extract")
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run", help="extract with the model in LLM_MODEL (paid)")
    go.add_argument("--topic", action="append", help="only these topic ids")
    go.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    go.add_argument("--no-cache", action="store_true")
    sub.add_parser("check", help="re-check saved items against the locked sources")
    args = parser.parse_args(argv)

    if args.command == "check":
        found = check_saved(root)
        for line in found:
            print(line)
        print(f"{len(load_items(root / 'extracted'))} items, {len(found)} problems.")
        return 1 if found else 0

    topics = load_topics(root)
    if args.topic:
        topics = [t for t in topics if t.id in set(args.topic)]
    if not topics:
        parser.error("no topics to extract: add them to knowledge/topics.toml")
    chat = ChatClient.from_env() if client is None else None
    model: Model = client or chat  # type: ignore[assignment]
    name = chat.model if chat else "scripted"
    cache = None if args.no_cache else root / ".cache" / "extract"
    run = asyncio.run(
        extract(model, Settings(name, args.max_tokens, cache), topics, passages(root))
    )
    save(run, root / "extracted")
    report = run.report()
    print(json.dumps({k: v for k, v in report.items() if k != "per_call"}, indent=2))
    if chat:
        print(json.dumps(chat.usage_report(), indent=2))
    return 1 if report["calls"].get("not run", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
