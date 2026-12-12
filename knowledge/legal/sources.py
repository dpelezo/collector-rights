"""Fetch the source documents and freeze them as snapshots (#125).

    uv run python -m knowledge.legal.sources fetch   # network: the fetch-sources workflow runs it
    uv run python -m knowledge.legal.sources check   # offline: snapshots match the manifest

Each source is kept twice: `sources/raw/<id>.<kind>` as fetched (its hash is the evidence of
what was read) and `sources/text/<id>.txt`, plain text derived from it by code. Evidence spans
are checked against the text, and `check` proves the text is still exactly what the raw gives.

A fetch counts only if it returned 200, stayed on the same site after redirects, isn't a
bot-challenge page and is long enough to be the document; anything else is recorded as failed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

ROOT = Path(__file__).resolve().parents[2]
SOURCES_DIR = ROOT / "sources"
LIST = SOURCES_DIR / "sources.toml"
MANIFEST = SOURCES_DIR / "manifest.json"
USER_AGENT = "collector-rights source fetcher (+https://github.com/dpelezo/collector-rights)"
# Phrases of a bot-challenge or block page, not of a document.
CHALLENGE = (
    "captcha",
    "are you a robot",
    "access denied",
    "request blocked",
    "verify you are human",
)

OK = 200
# A challenge page is short; a long document that mentions "captcha" is still a document.
CHALLENGE_MAX_CHARS = 5000


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    publisher: str
    url: str
    kind: str  # "html" or "xml"
    min_chars: int


def load(path: Path = LIST) -> list[Source]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    sources = [Source(**entry) for entry in data["source"]]
    if len({s.id for s in sources}) != len(sources):
        raise ValueError("source ids must be unique")
    return sources


def site(url: str) -> str:
    """The registrable part of a host, so www.ftc.gov and consumer.ftc.gov are one site."""
    host = (urlsplit(url).hostname or "").lower()
    return ".".join(host.split(".")[-2:])


def _tidy(text: str) -> str:
    lines = [re.sub("[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip() + "\n"


class _Html(HTMLParser):
    SKIP = frozenset({"script", "style", "noscript", "nav", "header", "footer", "svg", "form"})
    BLOCK = frozenset(
        {"p", "div", "br", "li", "tr", "section", "article", "table", "ul", "ol", "dd", "dt"}
        | {"h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "main", "aside"}
    )

    def __init__(self, only_main: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.only_main = only_main
        self.skip = 0
        self.main = 0
        self.parts: list[str] = []

    def _keep(self) -> bool:
        return self.skip == 0 and (self.main > 0 or not self.only_main)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in self.SKIP:
            self.skip += 1
        if tag == "main":
            self.main += 1
        if tag in self.BLOCK and self._keep():
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCK and self._keep():
            self.parts.append("\n")
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "main" and self.main:
            self.main -= 1

    def handle_data(self, data: str) -> None:
        if self._keep():
            self.parts.append(data)


def html_text(raw: bytes) -> str:
    page = raw.decode("utf-8", errors="replace")
    parser = _Html(only_main=re.search(r"<main[\s>]", page, re.IGNORECASE) is not None)
    parser.feed(page)
    parser.close()
    return _tidy("".join(parser.parts))


# CFR XML elements that start a new line; anything else (E, I, SU...) is inline.
_XML_BLOCK = frozenset(
    {"PART", "SUBPART", "SECTION", "SECTNO", "SUBJECT", "P", "FP", "HD", "AUTH", "SOURCE"}
    | {"APPENDIX", "EAR", "RESERVED", "NOTE", "EXTRACT", "CITA", "GPOTABLE", "ROW"}
)


def xml_text(raw: bytes) -> str:
    # Entity tricks (billion laughs, external entities) need a DOCTYPE; CFR XML has none.
    if re.search(rb"<!(DOCTYPE|ENTITY)", raw, re.IGNORECASE):
        raise ElementTree.ParseError("DOCTYPE and ENTITY declarations aren't accepted")
    parts: list[str] = []

    def walk(element: ElementTree.Element) -> None:
        block = element.tag in _XML_BLOCK
        if block:
            parts.append("\n")
        if element.text:
            parts.append(element.text)
        for child in element:
            walk(child)
            if child.tail:
                parts.append(child.tail)
        if block:
            parts.append("\n")

    walk(ElementTree.fromstring(raw))  # noqa: S314  # no DOCTYPE, checked above
    return _tidy("".join(parts))


def to_text(kind: str, raw: bytes) -> str:
    return xml_text(raw) if kind == "xml" else html_text(raw)


def problems(source: Source, status: int, final_url: str, text: str) -> list[str]:
    found: list[str] = []
    if status != OK:
        found.append(f"status {status}")
    if site(final_url) != site(source.url):
        found.append(f"redirected off site to {final_url}")
    if len(text) < source.min_chars:
        found.append(f"only {len(text)} characters, expected at least {source.min_chars}")
    lowered = text.lower()
    if len(text) < CHALLENGE_MAX_CHARS and any(phrase in lowered for phrase in CHALLENGE):
        found.append("looks like a bot-challenge or block page")
    return found


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def snapshot(source: Source, raw: bytes, status: int, final_url: str, now: str) -> dict[str, Any]:
    """Write one source's snapshot files, and return its manifest entry."""
    try:
        text = to_text(source.kind, raw)
    except ElementTree.ParseError as error:
        text = ""
        found = [f"unreadable {source.kind}: {error}"]
    else:
        found = problems(source, status, final_url, text)
    entry: dict[str, Any] = {
        "id": source.id,
        "title": source.title,
        "publisher": source.publisher,
        "url": source.url,
        "kind": source.kind,
        "final_url": final_url,
        "status": status,
        "fetched_at": now,
        "ok": not found,
        "problems": found,
    }
    if not found:
        (SOURCES_DIR / "raw").mkdir(parents=True, exist_ok=True)
        (SOURCES_DIR / "text").mkdir(parents=True, exist_ok=True)
        (SOURCES_DIR / "raw" / f"{source.id}.{source.kind}").write_bytes(raw)
        (SOURCES_DIR / "text" / f"{source.id}.txt").write_text(text, encoding="utf-8")
        entry |= {
            "raw_sha256": sha256(raw),
            "text_sha256": sha256(text.encode()),
            "chars": len(text),
        }
    return entry


def fetch(sources: list[Source], client: httpx.Client) -> list[dict[str, Any]]:
    now = datetime.now(UTC).replace(microsecond=0).isoformat()
    entries: list[dict[str, Any]] = []
    for source in sources:
        try:
            reply = client.get(source.url)
        except httpx.HTTPError as error:
            entries.append(
                {"id": source.id, "url": source.url, "ok": False, "problems": [str(error)]}
            )
            continue
        entries.append(snapshot(source, reply.content, reply.status_code, str(reply.url), now))
    return entries


def check(manifest: Path = MANIFEST) -> list[str]:
    """Every committed snapshot still matches its hash, and its text is what the raw gives."""
    found: list[str] = []
    for entry in json.loads(manifest.read_text(encoding="utf-8"))["sources"]:
        if not entry["ok"]:
            found.append(f"{entry['id']}: not fetched ({'; '.join(entry['problems'])})")
            continue
        kind = entry["kind"]
        raw = (SOURCES_DIR / "raw" / f"{entry['id']}.{kind}").read_bytes()
        text = (SOURCES_DIR / "text" / f"{entry['id']}.txt").read_text(encoding="utf-8")
        if sha256(raw) != entry["raw_sha256"]:
            found.append(f"{entry['id']}: raw snapshot changed since it was fetched")
        if text != to_text(kind, raw):
            found.append(f"{entry['id']}: text isn't what the raw snapshot gives")
        if sha256(text.encode()) != entry["text_sha256"]:
            found.append(f"{entry['id']}: text changed since it was fetched")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch or check the source snapshots.")
    parser.add_argument("command", choices=["fetch", "check"])
    args = parser.parse_args(argv)
    if args.command == "check":
        found = check()
        print("\n".join(found) or "sources: every snapshot matches its manifest")
        return 1 if found else 0
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(follow_redirects=True, timeout=60, headers=headers) as client:
        entries = fetch(load(), client)
    MANIFEST.write_text(json.dumps({"sources": entries}, indent=2) + "\n", encoding="utf-8")
    for entry in entries:
        detail = f"{entry.get('chars', 0)} chars" if entry["ok"] else "; ".join(entry["problems"])
        print(f"{'ok  ' if entry['ok'] else 'FAIL'}  {entry['id']:<12} {detail}")
    return 0 if all(entry["ok"] for entry in entries) else 1


if __name__ == "__main__":
    sys.exit(main())
