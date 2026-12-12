"""Extraction with evidence checked in code (#126).

One model call per (topic, passage) returns typed items: a rule, who it applies to, an
exception, an example, or what the consumer can do. Each item carries its citation and
at least one evidence quote, the exact words from the passage.

Code, not the model, decides what is kept:
- every quote must appear in the passage (ignoring case, curly quotes and spacing);
- a law passage's items must cite that section (rule text or its commentary);
- a guidance page's items carry no citation, since the page is the source.

Items that fail are dropped and listed in the run report with the reason. Replies are
cached by model, prompt and text, a reply cut off at the token limit is retried once with
twice the limit, and the client's token budget (LLM_TOKEN_BUDGET) stops a run that would
overspend: the passages it didn't reach are reported as not run.

    uv run python -m knowledge.legal.extract run [--topic ID ...] [--out DIR]
    uv run python -m knowledge.legal.extract check [--out DIR]   # re-check saved items, free
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import sys
import tomllib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field, ValidationError

from app.llm import BudgetExceededError, ChatClient, LLMError, Reply
from evals.rights import norm_citation, norm_text, section_of
from knowledge.legal.passages import ROOT, Passage, passages

PROMPT_VERSION = "extract-1"  # the prompt, not the checks: replay still matches
TOPICS = Path(__file__).parent / "topics.toml"
OUT = Path(__file__).parent / "extracted"
CACHE = ROOT / ".cache" / "extract"
MAX_TOKENS = 6000
MIN_QUOTE = 20  # characters, after normalising: shorter quotes prove nothing
# A quote may join verbatim parts of a list in order, as when a model joins a list's
# lead-in ("must not falsely represent or imply that:") to one of its items ("(iii) Any
# individual is an attorney"). A seam is allowed only there: the part before it ends with
# ":", ";" or a dash, or the part after it starts with a list marker such as "(iii)". So
# a join can't drop words from inside a sentence, such as a "not". Each part is at least
# MIN_QUOTE characters and starts within MAX_GAP characters of the previous one's end.
MAX_PARTS = 5
MAX_GAP = 600


class Kind(StrEnum):
    RULE = "rule"
    APPLIES_TO = "applies_to"
    EXCEPTION = "exception"
    EXAMPLE = "example"
    ACTION = "action"


class Item(BaseModel):
    """One fact, as the model returns it."""

    kind: Kind
    statement: str = Field(min_length=10)
    citation: str | None = None
    evidence: list[str] = Field(min_length=1)


class Extracted(Item):
    """A kept item, with where it came from."""

    id: str
    topic: str
    passage: str
    source: str


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    passages: tuple[str, ...]


def load_topics(path: Path = TOPICS) -> list[Topic]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    topics = [Topic(t["id"], t["title"], tuple(t["passages"])) for t in data["topic"]]
    known = passages()
    for topic in topics:
        if missing := [p for p in topic.passages if p not in known]:
            raise ValueError(f"topic {topic.id}: unknown passages {missing}")
    if len({t.id for t in topics}) != len(topics):
        raise ValueError("topic ids must be unique")
    return topics


SYSTEM = """\
You extract facts about consumers' rights against debt collectors from one passage of US \
law or government guidance, for a knowledge base that a consumer-facing assistant reads.

Return JSON only: {"items": [...]}, each item:
  "kind": one of "rule" (what a debt collector must or must not do), "applies_to" (who or \
what a rule covers), "exception" (when a rule does not apply), "example" (a concrete \
illustration the passage gives), "action" (something the consumer can do);
  "statement": one fact in plain English, one sentence, understandable on its own;
  "citation": the most specific section and paragraph that states it, written as \
"12 CFR 1006.6(b)(1)", "comment 6(b)(1)-2" or "15 U.S.C. 1692c(a)(1)"; null for a \
guidance page;
  "evidence": one or more exact quotes from the passage that state the fact, copied \
word for word, each a contiguous span with no ellipses.

Rules:
- One fact per item. Split a list of prohibitions into one item each.
- Only facts the passage states. Nothing from memory, no advice the passage doesn't give.
- Only facts relevant to the topic. Return {"items": []} if the passage has none.
- Skip definitions of terms unless the topic is about who or what is covered.
"""


def messages(topic: Topic, passage: Passage) -> list[dict[str, Any]]:
    kind = f"law, {passage.source} section {passage.section}" if passage.is_law else "guidance page"
    user = (
        f"Topic: {topic.title}\n"
        f"Passage: {passage.id} ({kind})\n\n"
        f"<passage>\n{passage.text}\n</passage>"
    )
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


# ---- checks done in code --------------------------------------------------------------


def _cited_section(canonical: str) -> str:
    """12cfr1006.6(b) -> 1006.6; comment6(b)-1 -> 1006.6; 15usc1692c(a) -> 1692c."""
    if found := re.match(r"comment(\d+)", canonical):
        return f"1006.{found.group(1)}"
    return section_of(canonical).removeprefix("12cfr").removeprefix("15usc")


def norm(text: str) -> str:
    """norm_text, plus "( e.g." read as "(e.g.": PDF and HTML text breaks lines there."""
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", norm_text(text)))


_SEAM_END = (":", ";", "\u2014", "-")
_MARKER = re.compile(r"\(\w{1,5}\)")


def _longest_prefix(quote: str, text: str, start: int, end: int) -> tuple[int, int]:
    """(length, position) of the longest prefix of `quote` found in text[start:end]."""
    low, where = 0, -1
    high = len(quote)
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
    """Where a quote is in a passage (both normalised with `norm`), as verbatim parts.

    One part when the quote is there whole; several when it joins parts of a list (see
    MAX_PARTS); None when it isn't there.
    """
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
    if passage.is_law:
        canonical = norm_citation(item.citation or "")
        if canonical is None:
            found.append(f"citation missing or unreadable: {item.citation!r}")
        elif _cited_section(canonical) != passage.section:
            found.append(f"cites {item.citation!r}, outside {passage.section}")
    return found


def item_id(topic: str, passage: str, statement: str) -> str:
    digest = hashlib.sha256(f"{topic}|{passage}|{norm_text(statement)}".encode()).hexdigest()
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
    """The items list from a reply; raises ValueError when the reply isn't that shape."""
    text = content.strip()
    if fenced := re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S):
        text = fenced.group(1)
    data = json.loads(text)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):  # pyright: ignore[reportUnknownMemberType]
        raise TypeError('expected {"items": [...]}')
    return list(data["items"])  # pyright: ignore[reportUnknownArgumentType]


@dataclass(frozen=True)
class Settings:
    model: str  # part of the cache key; the client already knows which model it calls
    max_tokens: int = MAX_TOKENS
    cache: Path | None = CACHE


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
        dropped = sum(len(c.dropped) for c in self.calls)
        statuses: dict[str, int] = {}
        for call in self.calls:
            statuses[call.status] = statuses.get(call.status, 0) + 1
        return {
            "prompt_version": PROMPT_VERSION,
            "model": self.model,
            "kept": len(self.items),
            "dropped": dropped,
            "calls": statuses,
            "tokens": sum(c.tokens for c in self.calls),
            "per_call": [c.__dict__ for c in self.calls],
        }


async def _ask(
    client: Model, settings: Settings, msgs: list[dict[str, Any]]
) -> tuple[str | None, str, int]:
    """(content, status, tokens). Content is None when the reply was cut off twice."""
    tokens = 0
    cache = settings.cache
    for limit in (settings.max_tokens, settings.max_tokens * 2):
        key = cache_key(settings.model, msgs, limit)
        hit = cache / f"{key}.json" if cache else None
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
    except (ValueError, TypeError) as exc:
        report.status = "unparseable"
        report.notes.append(str(exc)[:200])
        return [], report
    kept: list[Extracted] = []
    seen: set[str] = set()
    text = norm(passage.text)
    for raw_entry in raw:
        entry = raw_entry
        if isinstance(entry, dict) and isinstance(entry.get("evidence"), str):  # pyright: ignore[reportUnknownMemberType]
            entry = {**entry, "evidence": [entry["evidence"]]}  # pyright: ignore[reportUnknownVariableType]
            report.notes.append("read a single quote given as a string as a list of one")
        try:
            item = Item.model_validate(entry)
        except ValidationError as exc:
            report.dropped.append(
                {"item": entry, "reasons": [f"invalid: {exc.errors()[0]['msg']}"]}
            )
            continue
        if not passage.is_law and item.citation:
            report.notes.append(f"removed citation {item.citation!r} from a guidance item")
            item = item.model_copy(update={"citation": None})
        if reasons := problems(item, passage):
            report.dropped.append({"item": item.model_dump(mode="json"), "reasons": reasons})
            continue
        for quote in item.evidence:
            if len(located := locate(norm(quote), text) or []) > 1:
                report.notes.append(f"quote joined from {len(located)} parts: {quote[:60]!r}")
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


async def extract(client: Model, settings: Settings, topics: list[Topic]) -> Run:
    """Every (topic, passage), in order. Stops calling once the token budget is spent."""
    run = Run(settings.model)
    known = passages()
    stopped = False
    for topic in topics:
        for pid in topic.passages:
            if stopped:
                run.calls.append(CallReport(topic.id, pid))
                continue
            try:
                items, report = await extract_one(client, settings, topic, known[pid])
            except BudgetExceededError:
                stopped = True
                run.calls.append(CallReport(topic.id, pid, notes=["token budget spent"]))
                continue
            except LLMError as exc:
                run.calls.append(CallReport(topic.id, pid, status="error", notes=[str(exc)[:200]]))
                continue
            run.items.extend(items)
            run.calls.append(report)
    return run


# ---- files ----------------------------------------------------------------------------


def save(run: Run, out: Path = OUT) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = "".join(i.model_dump_json() + "\n" for i in run.items)
    (out / "items.jsonl").write_text(lines, encoding="utf-8")
    report = json.dumps(run.report(), indent=2, ensure_ascii=False) + "\n"
    (out / "report.json").write_text(report, encoding="utf-8")


def load_items(out: Path = OUT) -> list[Extracted]:
    path = out / "items.jsonl"
    if not path.exists():
        return []
    return [Extracted.model_validate_json(line) for line in path.read_text().splitlines() if line]


def check_saved(out: Path = OUT) -> list[str]:
    """Problems with saved items: the same checks as extraction, so edits can't slip past."""
    known = passages()
    found: list[str] = []
    for item in load_items(out):
        passage = known.get(item.passage)
        if passage is None:
            found.append(f"{item.id}: unknown passage {item.passage}")
            continue
        if item.id != item_id(item.topic, item.passage, item.statement):
            found.append(f"{item.id}: id doesn't match its statement")
        found += [f"{item.id}: {p}" for p in problems(item, passage)]
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.legal.extract")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="extract with the model in LLM_MODEL (paid)")
    run_p.add_argument("--topic", action="append", help="only these topic ids")
    run_p.add_argument("--out", type=Path, default=OUT)
    run_p.add_argument("--max-tokens", type=int, default=MAX_TOKENS)
    run_p.add_argument("--no-cache", action="store_true")
    check_p = sub.add_parser("check", help="re-check saved items against the sources")
    check_p.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)

    if args.command == "check":
        found = check_saved(args.out)
        for line in found:
            print(line)
        print(f"{len(load_items(args.out))} items, {len(found)} problems.")
        return 1 if found else 0

    topics = load_topics()
    if args.topic:
        topics = [t for t in topics if t.id in set(args.topic)]
        if not topics:
            parser.error(f"no topics match {args.topic}")
    client = ChatClient.from_env()
    settings = Settings(client.model, args.max_tokens, None if args.no_cache else CACHE)
    run = asyncio.run(extract(client, settings, topics))
    save(run, args.out)
    report = run.report()
    print(json.dumps({k: v for k, v in report.items() if k != "per_call"}, indent=2))
    print(json.dumps(client.usage_report(), indent=2))
    not_run = report["calls"].get("not run", 0)
    return 1 if not_run else 0


if __name__ == "__main__":
    sys.exit(main())
