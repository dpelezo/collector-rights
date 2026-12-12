"""The sources knowledge is extracted from: listed, fetched, frozen by hash (ADR 0009).

`knowledge/sources.toml` lists each source, either a page to fetch or a file in this repo:

    [[source]]
    id = "returns"
    url = "https://help.example.com/returns"

    [[source]]
    id = "warranty"
    path = "sources/warranty.md"      # relative to knowledge/

`fetch` downloads every URL and keeps its text in `knowledge/.cache/sources/`, which git
ignores: pages stay where their owners publish them. `knowledge/sources.lock.json` is
committed instead, with each source's URL, where it redirected to, when it was fetched,
and a hash of its text. Extraction and its checks read a source only when its text still
matches that hash, so evidence is always checked against the text it was taken from.

A fetch fails, rather than saving the page, when it returns an error, redirects to
another site, or looks like a bot challenge or an empty page.

    uv run python -m knowledge.sources fetch [--id ID ...]
    uv run python -m knowledge.sources fetch --keep-lock   # CI: texts only; changed ones fail
    uv run python -m knowledge.sources check
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).parent
LIST = ROOT / "sources.toml"
LOCK = ROOT / "sources.lock.json"
CACHE = ROOT / ".cache" / "sources"
USER_AGENT = "agent-launchpad knowledge fetcher"
OK = 200
SHORTEST_PAGE = 200  # characters of text; less is an empty or failed page
CHALLENGE = ("just a moment", "verify you are human", "enable javascript", "access denied")
PASSAGE_CHARS = 2400  # a passage is about this long, split at paragraph breaks


class SourceError(Exception):
    """A source that can't be used: unlisted, not fetched, or changed since it was locked."""


@dataclass(frozen=True)
class Source:
    id: str
    url: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class Passage:
    id: str  # "<source>#<n>", numbered from 1
    source: str
    text: str


def load(path: Path = LIST) -> list[Source]:
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = tomllib.loads(path.read_text(encoding="utf-8")).get("source", [])
    sources = [Source(str(r["id"]), r.get("url"), r.get("path")) for r in rows]
    ids = [s.id for s in sources]
    if len(ids) != len(set(ids)):
        raise SourceError("source ids must be unique")
    for source in sources:
        if (source.url is None) == (source.path is None):
            raise SourceError(f"source {source.id}: give exactly one of url and path")
    return sources


# ---- text -----------------------------------------------------------------------------


class _Html(HTMLParser):
    """Visible text, one block per line; scripts, styles and navigation dropped."""

    SKIP = frozenset(("script", "style", "noscript", "nav", "header", "footer", "svg"))
    BLOCK = frozenset(
        ("p", "div", "li", "br", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6")
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n\n" if tag.startswith("h") or tag == "p" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def tidy(text: str) -> str:
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def html_text(raw: bytes) -> str:
    parser = _Html()
    parser.feed(raw.decode("utf-8", errors="replace"))
    return tidy("".join(parser.parts))


def page_problems(url: str, status: int, final_url: str, text: str) -> list[str]:
    found: list[str] = []
    if status != OK:
        found.append(f"status {status}")
    if urlsplit(final_url).hostname != urlsplit(url).hostname:
        found.append(f"redirected to another site: {final_url}")
    if len(text.strip()) < SHORTEST_PAGE:
        found.append(f"only {len(text.strip())} characters of text")
    head = text[:2000].lower()
    found += [f"looks like a bot challenge ({c!r})" for c in CHALLENGE if c in head]
    return found


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---- fetch and lock -------------------------------------------------------------------


def load_lock(path: Path = LOCK) -> dict[str, dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save_lock(lock: dict[str, dict[str, Any]], path: Path = LOCK) -> None:
    path.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def fetch(
    sources: list[Source], client: httpx.Client, root: Path = ROOT, now: str | None = None
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Fetch every URL source and hash every file source. Returns (lock, failures)."""
    now = now or dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat()
    lock = load_lock(root / "sources.lock.json")
    failures: list[str] = []
    cache = root / ".cache" / "sources"
    for source in sources:
        if source.path is not None:
            file = root / source.path
            if not file.is_file():
                failures.append(f"{source.id}: no file {source.path}")
                continue
            text = file.read_text(encoding="utf-8")
            lock[source.id] = {"path": source.path, "sha256": sha256(text)}
            continue
        url = str(source.url)
        try:
            response = client.get(url, follow_redirects=True)
        except httpx.HTTPError as error:
            failures.append(f"{source.id}: {type(error).__name__}: {error}")
            continue
        raw_type = response.headers.get("content-type", "")
        text = html_text(response.content) if "html" in raw_type else tidy(response.text)
        if found := page_problems(url, response.status_code, str(response.url), text):
            failures.append(f"{source.id}: " + "; ".join(found))
            continue
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{source.id}.txt").write_text(text, encoding="utf-8")
        lock[source.id] = {
            "url": url,
            "final_url": str(response.url),
            "fetched": now,
            "sha256": sha256(text),
        }
    return lock, failures


def text_of(source_id: str, root: Path = ROOT) -> str:
    """A source's text, only if it still matches the hash it was locked with."""
    entry = load_lock(root / "sources.lock.json").get(source_id)
    if entry is None:
        raise SourceError(f"source {source_id}: not in sources.lock.json; run fetch")
    file = (
        root / entry["path"]
        if "path" in entry
        else root / ".cache" / "sources" / f"{source_id}.txt"
    )
    if not file.is_file():
        raise SourceError(f"source {source_id}: no text at {file.relative_to(root)}; run fetch")
    text = file.read_text(encoding="utf-8")
    if sha256(text) != entry["sha256"]:
        raise SourceError(f"source {source_id}: changed since it was locked; fetch and review")
    return text


def split(source_id: str, text: str, size: int = PASSAGE_CHARS) -> list[Passage]:
    """Passages of about `size` characters, cut only at blank lines."""
    chunks: list[str] = []
    current = ""
    for block in (b.strip() for b in text.split("\n\n")):
        if not block:
            continue
        if current and len(current) + len(block) + 2 > size:
            chunks.append(current)
            current = block
        else:
            current = f"{current}\n\n{block}" if current else block
    if current:
        chunks.append(current)
    return [Passage(f"{source_id}#{n}", source_id, c) for n, c in enumerate(chunks, 1)]


def passages(root: Path = ROOT) -> dict[str, Passage]:
    """Every passage of every listed source, by id."""
    found: dict[str, Passage] = {}
    for source in load(root / "sources.toml"):
        for passage in split(source.id, text_of(source.id, root)):
            found[passage.id] = passage
    return found


def problems(root: Path = ROOT) -> list[str]:
    """Each listed source is locked, and its text (where present) matches its hash."""
    found: list[str] = []
    lock = load_lock(root / "sources.lock.json")
    listed = load(root / "sources.toml")
    for source in listed:
        if source.id not in lock:
            found.append(f"{source.id}: listed but never fetched")
            continue
        try:
            text_of(source.id, root)
        except SourceError as error:
            if "no text" not in str(error):  # a fresh clone has no cache; that's fine
                found.append(str(error))
    found += [
        f"{i}: locked but no longer listed" for i in sorted(set(lock) - {s.id for s in listed})
    ]
    return found


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.sources")
    sub = parser.add_subparsers(dest="command", required=True)
    get = sub.add_parser("fetch", help="fetch URL sources and lock every source's hash")
    get.add_argument("--id", action="append", help="only these source ids")
    get.add_argument(
        "--keep-lock",
        action="store_true",
        help="fetch the texts but keep sources.lock.json; fail if a text no longer matches it",
    )
    sub.add_parser("check", help="every source locked, cached text unchanged")
    args = parser.parse_args(argv)

    if args.command == "fetch":
        sources = load(root / "sources.toml")
        if args.id:
            sources = [s for s in sources if s.id in set(args.id)]
        locked = load_lock(root / "sources.lock.json")
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30) as client:
            lock, failures = fetch(sources, client, root)
        if args.keep_lock:
            failures += [
                f"{s.id}: changed since it was locked; fetch, extract and review again"
                for s in sources
                if s.id in lock and lock[s.id]["sha256"] != locked.get(s.id, {}).get("sha256")
            ]
        else:
            save_lock(lock, root / "sources.lock.json")
        for line in failures:
            print(line)
        print(f"{len(sources) - len(failures)} of {len(sources)} sources locked.")
        return 1 if failures else 0
    found = problems(root)
    for line in found:
        print(line)
    print(f"{len(load(root / 'sources.toml'))} sources, {len(found)} problems.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
