"""The source fetcher (#125): extraction, the fetch checks and the committed snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest

from knowledge.legal import sources

pytestmark = pytest.mark.unit

PAGE = b"""<html><head><title>t</title><script>var x = 1;</script></head><body>
<nav>Menu Home About</nav>
<main><h1>When can a debt collector call me?</h1>
<p>Generally   not before 8 a.m.\xc2\xa0or after 9 p.m.</p>
<ul><li>More than seven times</li><li>Within seven days</li></ul>
<noscript>Enable JavaScript</noscript></main>
<footer>Contact us</footer></body></html>"""

CFR = b"""<PART><HD>PART 1006</HD><SECTION><SECTNO>\xc2\xa7 1006.6</SECTNO>
<SUBJECT>Communications.</SUBJECT><P>(b)(1) A time before 8:00 a.m. and after
<E T="03">9:00 p.m.</E> local time is inconvenient.</P></SECTION></PART>"""


def source(**changes: object) -> sources.Source:
    fields: dict[str, object] = {
        "id": "cfpb-calls",
        "title": "Calls",
        "publisher": "CFPB",
        "url": "https://www.consumerfinance.gov/ask-cfpb/x/",
        "kind": "html",
        "min_chars": 20,
    }
    fields.update(changes)
    return sources.Source(**fields)  # type: ignore[arg-type]


def test_html_keeps_main_and_drops_scripts_and_navigation() -> None:
    text = sources.html_text(PAGE)
    assert "When can a debt collector call me?" in text
    assert "Generally not before 8 a.m. or after 9 p.m." in text
    assert "- More than seven times" in text
    for gone in ("var x", "Menu Home", "Contact us", "Enable JavaScript"):
        assert gone not in text


def test_cfr_xml_keeps_sections_and_inline_emphasis() -> None:
    text = sources.xml_text(CFR)
    assert "§ 1006.6\n\nCommunications." in text
    assert "A time before 8:00 a.m. and after\n9:00 p.m. local time is inconvenient." in text


def test_xml_with_entity_declarations_is_refused() -> None:
    bomb = b'<!DOCTYPE x [<!ENTITY a "aaaa">]><P>&a;</P>'
    with pytest.raises(ET.ParseError, match="DOCTYPE"):
        sources.xml_text(bomb)
    entry = sources.snapshot(source(kind="xml"), bomb, 200, source().url, "now")
    assert entry["ok"] is False
    assert "unreadable xml" in entry["problems"][0]


def test_a_good_fetch_has_no_problems() -> None:
    assert sources.problems(source(), 200, "https://www.consumerfinance.gov/x/", "a" * 50) == []


def test_bad_fetches_are_named() -> None:
    assert sources.problems(source(), 404, source().url, "a" * 50) == ["status 404"]
    off = sources.problems(source(), 200, "https://example.com/x", "a" * 50)
    assert off == ["redirected off site to https://example.com/x"]
    short = sources.problems(source(min_chars=100), 200, source().url, "a" * 50)
    assert short == ["only 50 characters, expected at least 100"]
    challenge = sources.problems(source(), 200, source().url, "Please verify you are human " * 3)
    assert challenge == ["looks like a bot-challenge or block page"]


def test_redirects_within_a_site_are_fine() -> None:
    ftc = source(url="https://www.ftc.gov/debt")
    assert sources.problems(ftc, 200, "https://consumer.ftc.gov/articles/debt", "a" * 50) == []


def test_fetch_writes_snapshots_and_a_manifest_that_check_accepts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "SOURCES_DIR", tmp_path)
    pages = {"https://a.gov/page": PAGE, "https://a.gov/missing": b"no"}

    def reply(request: httpx.Request) -> httpx.Response:
        body = pages.get(str(request.url))
        return httpx.Response(200 if body != b"no" else 404, content=body or b"")

    good, gone = (
        source(id="good", url="https://a.gov/page"),
        source(id="gone", url="https://a.gov/missing"),
    )
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        entries = sources.fetch([good, gone], client)
    assert [e["ok"] for e in entries] == [True, False]
    assert (tmp_path / "text" / "good.txt").read_text().startswith("When can")
    assert not (tmp_path / "raw" / "gone.html").exists()

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"sources": entries[:1]}))
    assert sources.check(manifest) == []
    (tmp_path / "text" / "good.txt").write_text("edited by hand\n")
    assert any("text isn't what the raw" in p for p in sources.check(manifest))


def test_the_source_list_loads_with_unique_ids() -> None:
    listed = sources.load()
    assert len({s.id for s in listed}) == len(listed) >= 5
    assert {s.kind for s in listed} <= {"html", "xml"}


def test_committed_snapshots_match_the_manifest() -> None:
    if not sources.MANIFEST.exists():
        pytest.skip("no snapshots fetched yet")
    assert sources.check() == []
