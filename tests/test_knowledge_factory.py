"""Sources, extraction and resolve: the part that builds a release once, by hand (ADR 0009).

No network and no model: pages come from httpx's MockTransport, replies from a script.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.llm import BudgetExceededError, LLMError, Reply
from knowledge import blocks, extract, resolve, sources
from knowledge.extract import Extracted, Item, Settings, Topic
from knowledge.sources import Passage, SourceError
from tests.fakes import ScriptedModel, text

pytestmark = pytest.mark.unit

RETURNS = """# Returns

Unworn items can be returned within 30 days of delivery for a full refund.

Return shipping is free for members; everyone else pays a flat $5 label fee.

You can return an item by:
(a) printing a label from your account;
(b) dropping it at any store.
"""
WARRANTY = """# Warranty

Jackets are covered against defects for two years from purchase.

Unworn items may be returned within 14 days of delivery when bought on sale.
"""
PAGE = (
    "<html><head><style>x{}</style></head><body><nav>Menu</nav>"
    f"<h1>Returns</h1><p>{'Long help text. ' * 20}</p></body></html>"
)


def project(root: Path) -> Path:
    """A knowledge folder with one file source and one URL source, both locked."""
    (root / "sources").mkdir(parents=True)
    (root / "sources" / "warranty.md").write_text(WARRANTY)
    (root / "sources.toml").write_text(
        '[[source]]\nid = "returns"\nurl = "https://help.example.com/returns"\n\n'
        '[[source]]\nid = "warranty"\npath = "sources/warranty.md"\n'
    )
    (root / "topics.toml").write_text(
        '[[topic]]\nid = "returns"\ntitle = "Returning an order"\n'
        'sources = ["returns", "warranty"]\n'
    )
    lock = {
        "returns": {"url": "https://help.example.com/returns", "sha256": sources.sha256(RETURNS)},
        "warranty": {"path": "sources/warranty.md", "sha256": sources.sha256(WARRANTY)},
    }
    sources.save_lock(lock, root / "sources.lock.json")
    (root / ".cache" / "sources").mkdir(parents=True)
    (root / ".cache" / "sources" / "returns.txt").write_text(RETURNS)
    return root


def mock_client(pages: dict[str, tuple[int, str, str]]) -> httpx.Client:
    """url -> (status, content type, body)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://help.example.com/moved":
            return httpx.Response(301, headers={"location": "https://other.example.org/x"})
        status, kind, body = pages.get(str(request.url), (404, "text/plain", "missing"))
        return httpx.Response(status, headers={"content-type": kind}, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


# ---- sources --------------------------------------------------------------------------


def test_html_keeps_visible_text_in_blocks() -> None:
    found = sources.html_text(PAGE.encode())
    assert found.startswith("Returns\n\nLong help text.")
    assert "Menu" not in found
    assert "x{}" not in found


def test_fetch_locks_good_pages_and_files_and_reports_bad_ones(tmp_path: Path) -> None:
    (tmp_path / "w.md").write_text(WARRANTY)
    listed = [
        sources.Source("returns", url="https://help.example.com/returns"),
        sources.Source("warranty", path="w.md"),
        sources.Source("gone", url="https://help.example.com/gone"),
        sources.Source("moved", url="https://help.example.com/moved"),
        sources.Source("wall", url="https://help.example.com/wall"),
        sources.Source("nofile", path="nope.md"),
    ]
    pages = {
        "https://help.example.com/returns": (200, "text/html", PAGE),
        "https://help.example.com/wall": (200, "text/html", "<p>Just a moment...</p>" * 30),
        "https://other.example.org/x": (200, "text/plain", "elsewhere " * 40),
    }
    lock, failures = sources.fetch(
        listed, mock_client(pages), tmp_path, now="2026-12-10T00:00:00+00:00"
    )
    assert set(lock) == {"returns", "warranty"}
    assert lock["returns"]["fetched"] == "2026-12-10T00:00:00+00:00"
    assert (tmp_path / ".cache" / "sources" / "returns.txt").is_file()
    assert [f.split(":")[0] for f in failures] == ["gone", "moved", "wall", "nofile"]
    assert "status 404" in failures[0]
    assert "another site" in failures[1]
    assert "bot challenge" in failures[2]


def test_a_fetch_error_is_reported_not_raised(tmp_path: Path) -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    client = httpx.Client(transport=httpx.MockTransport(broken))
    lock, failures = sources.fetch(
        [sources.Source("x", url="https://a.example.com")], client, tmp_path
    )
    assert lock == {}
    assert failures == ["x: ConnectError: no route"]


def test_text_is_read_only_while_it_matches_its_lock(tmp_path: Path) -> None:
    root = project(tmp_path)
    assert sources.text_of("returns", root) == RETURNS
    (root / ".cache" / "sources" / "returns.txt").write_text(RETURNS + "New line.\n")
    with pytest.raises(SourceError, match="changed since it was locked"):
        sources.text_of("returns", root)
    with pytest.raises(SourceError, match=r"not in sources\.lock\.json"):
        sources.text_of("other", root)
    (root / ".cache" / "sources" / "returns.txt").unlink()
    with pytest.raises(SourceError, match="no text"):
        sources.text_of("returns", root)


def test_passages_split_at_blank_lines() -> None:
    parts = sources.split("s", "one\n\ntwo\n\n" + "x" * 30, size=10)
    assert [(p.id, p.text) for p in parts] == [("s#1", "one\n\ntwo"), ("s#2", "x" * 30)]
    assert sources.split("s", "a\n\nb", size=100)[0].text == "a\n\nb"


def test_the_source_list_is_checked(tmp_path: Path) -> None:
    (tmp_path / "sources.toml").write_text('[[source]]\nid = "a"\nurl = "u"\npath = "p"\n')
    with pytest.raises(SourceError, match="exactly one"):
        sources.load(tmp_path / "sources.toml")
    (tmp_path / "sources.toml").write_text(
        '[[source]]\nid = "a"\nurl = "u"\n\n[[source]]\nid = "a"\nurl = "v"\n'
    )
    with pytest.raises(SourceError, match="unique"):
        sources.load(tmp_path / "sources.toml")
    assert sources.load(tmp_path / "missing.toml") == []


def test_sources_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = project(tmp_path)
    assert sources.main(["check"], root) == 0
    (root / ".cache" / "sources" / "returns.txt").unlink()  # a fresh clone: fine
    assert sources.problems(root) == []
    lock = sources.load_lock(root / "sources.lock.json")
    lock["old"] = lock.pop("returns")
    sources.save_lock(lock, root / "sources.lock.json")
    assert sources.main(["check"], root) == 1
    out = capsys.readouterr().out
    assert "returns: listed but never fetched" in out
    assert "old: locked but no longer listed" in out


# ---- extraction -----------------------------------------------------------------------


PASSAGE = Passage("returns#1", "returns", RETURNS)


def items(*entries: dict[str, Any]) -> Reply:
    return text(json.dumps({"items": list(entries)}))


def fact(statement: str, *evidence: str, cite: str | None = None) -> dict[str, Any]:
    return {"statement": statement, "cite": cite, "evidence": list(evidence)}


def test_a_quote_must_be_in_the_passage_ignoring_case_quotes_and_spacing() -> None:
    good = Item(
        statement="Returns within thirty days.",
        evidence=["UNWORN items can be  returned within 30 days"],
    )
    assert extract.problems(good, PASSAGE) == []
    made_up = Item(
        statement="Returns within ninety days.", evidence=["returned within 90 days of delivery"]
    )
    assert "quote not in passage" in extract.problems(made_up, PASSAGE)[0]
    short = Item(statement="Returns are allowed.", evidence=["returned"])
    assert "too short" in extract.problems(short, PASSAGE)[0]


def test_a_quote_may_join_a_list_lead_in_to_an_item_but_not_cut_a_sentence() -> None:
    text_ = extract.norm(RETURNS)
    joined = extract.norm("You can return an item by: (b) dropping it at any store.")
    assert extract.locate(joined, text_) is not None
    cut = extract.norm("Unworn items can be returned for a full refund.")
    assert extract.locate(cut, text_) is None


def run_one(
    model: ScriptedModel, tmp_path: Path | None = None
) -> tuple[list[Extracted], extract.CallReport]:
    settings = Settings("test/model", max_tokens=100, cache=tmp_path)
    topic = Topic("returns", "Returning an order", ("returns",))
    return asyncio.run(extract.extract_one(model, settings, topic, PASSAGE))  # type: ignore[arg-type]


def test_extraction_keeps_grounded_facts_and_reports_the_rest() -> None:
    model = ScriptedModel(
        items(
            fact(
                "Unworn items can be returned within 30 days.",
                "returned within 30 days of delivery",
                cite="Returns",
            ),
            fact(
                "Unworn items can be returned within 30 days.",
                "returned within 30 days of delivery",
            ),
            fact("Returns are free for everyone.", "Return shipping is free for everyone"),
            {"statement": "x"},
            {
                "statement": "Members get free return shipping.",
                "evidence": "Return shipping is free for members",
            },
        )
    )
    kept, report = run_one(model)
    assert [k.statement for k in kept] == [
        "Unworn items can be returned within 30 days.",
        "Members get free return shipping.",
    ]
    assert kept[0].cite == "Returns"
    assert kept[0].id == extract.item_id("returns", "returns#1", kept[0].statement)
    assert (report.status, report.kept, len(report.dropped)) == ("ok", 2, 2)
    assert any("repeat" in n for n in report.notes)
    assert any("single quote" in n for n in report.notes)


def test_a_cut_off_reply_is_retried_with_twice_the_limit_then_given_up() -> None:
    cut = Reply(message={"content": "{"}, finish_reason="length")
    good = items(
        fact("Unworn items can be returned within 30 days.", "returned within 30 days of delivery")
    )
    kept, report = run_one(ScriptedModel(cut, good))
    assert (len(kept), report.status) == (1, "ok")
    kept, report = run_one(ScriptedModel(cut, cut))
    assert (kept, report.status) == ([], "truncated")


def test_an_unparseable_reply_is_reported() -> None:
    kept, report = run_one(ScriptedModel(text("not json")))
    assert (kept, report.status) == ([], "unparseable")
    kept, report = run_one(ScriptedModel(text('```json\n{"items": 3}\n```')))
    assert report.status == "unparseable"


def test_replies_are_cached_by_model_prompt_and_text(tmp_path: Path) -> None:
    reply = items(
        fact("Unworn items can be returned within 30 days.", "returned within 30 days of delivery")
    )
    run_one(ScriptedModel(reply), tmp_path)
    kept, report = run_one(ScriptedModel(), tmp_path)  # no replies left: must come from cache
    assert (len(kept), report.status) == (1, "cached")


class Failing:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def complete(self, messages: list[dict[str, Any]], tools: Any = None, **_: Any) -> Reply:
        del messages, tools
        raise self.error


def test_a_spent_budget_stops_the_run_and_lists_what_wasnt_run() -> None:
    known = {"r#1": Passage("r#1", "r", RETURNS), "r#2": Passage("r#2", "r", WARRANTY)}
    topic = Topic("returns", "Returning", ("r",))
    settings = Settings("m", cache=None)
    run = asyncio.run(
        extract.extract(Failing(BudgetExceededError("spent")), settings, [topic], known)
    )
    assert [c.status for c in run.calls] == ["not run", "not run"]
    assert run.report()["calls"] == {"not run": 2}
    run = asyncio.run(extract.extract(Failing(LLMError("down")), settings, [topic], known))
    assert [c.status for c in run.calls] == ["error", "error"]


def test_saved_items_are_checked_again(tmp_path: Path) -> None:
    root = project(tmp_path)
    model = ScriptedModel(
        items(
            fact(
                "Unworn items can be returned within 30 days.",
                "returned within 30 days of delivery",
            )
        ),
        items(fact("Jackets are covered for two years.", "covered against defects for two years")),
    )
    assert extract.main(["run", "--no-cache"], root, client=model) == 0  # type: ignore[arg-type]
    assert extract.check_saved(root) == []
    path = root / "extracted" / "items.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[0]["evidence"] = ["returned within 90 days of delivery"]
    rows[1]["statement"] = "Jackets are covered for ten years."
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    found = extract.check_saved(root)
    assert any("quote not in passage" in f for f in found)
    assert any("id doesn't match" in f for f in found)


def test_topics_must_be_unique(tmp_path: Path) -> None:
    (tmp_path / "topics.toml").write_text('[[topic]]\nid="a"\ntitle="A"\nsources=[]\n' * 2)
    with pytest.raises(ValueError, match="unique"):
        extract.load_topics(tmp_path)
    assert extract.load_topics(tmp_path / "none") == []


# ---- resolve --------------------------------------------------------------------------


def extracted(statement: str, passage: str, evidence: str, topic: str = "returns") -> Extracted:
    return Extracted(
        id=extract.item_id(topic, passage, statement),
        topic=topic,
        passage=passage,
        source=passage.split("#", maxsplit=1)[0],
        statement=statement,
        evidence=[evidence],
    )


SAMPLE = [
    extracted(
        "Unworn items can be returned within 30 days.",
        "returns#1",
        "returned within 30 days of delivery",
    ),
    extracted(
        "unworn item can be returned within 30 days",
        "warranty#1",
        "returned within 14 days of delivery",
        "sale",
    ),
    extracted(
        "Unworn sale items can be returned within 14 days.",
        "warranty#1",
        "returned within 14 days of delivery",
    ),
    extracted(
        "Jackets are covered against defects for two years.",
        "warranty#1",
        "covered against defects for two years",
    ),
]


def test_exact_duplicates_merge_keeping_every_source() -> None:
    built = resolve.merge(SAMPLE)
    assert len(built) == 3
    merged = next(b for b in built if b.statement == "Unworn items can be returned within 30 days.")
    assert merged.topics == ["returns", "sale"]
    assert [s.source for s in merged.sources] == ["returns#1", "warranty#1"]
    assert merged.id == resolve.block_id("returns", merged.statement)


def test_near_duplicates_are_linked_and_conflicts_listed() -> None:
    built = resolve.merge(SAMPLE)
    by = {b.statement: b.id for b in built}
    pairs = resolve.near_duplicates(built)
    assert {(p["a"], p["b"]) for p in pairs} >= {
        tuple(
            sorted(
                (
                    by["Unworn items can be returned within 30 days."],
                    by["Unworn sale items can be returned within 14 days."],
                )
            )
        )
    }
    found = resolve.conflicts(resolve.merge([SAMPLE[0], SAMPLE[2]]))
    assert [(c["a_says"], c["b_says"]) for c in found] == [(["30"], ["14"])]
    assert resolve.conflicts(resolve.merge([SAMPLE[0], SAMPLE[3]])) == []


def test_number_words_count_as_numbers() -> None:
    assert resolve.numbers("Covered for two years, or $1,500.") == {"2", "$1500"}


def test_drafts_skip_published_and_dropped_facts_and_check_catches_staleness(
    tmp_path: Path,
) -> None:
    (tmp_path / "extracted").mkdir()
    extract.save(extract.Run("m", items=[SAMPLE[0], SAMPLE[2], SAMPLE[3]]), tmp_path / "extracted")
    drafts, review = resolve.write(tmp_path)
    assert len(drafts) == 3
    assert len(review["conflicts"]) == 1
    assert resolve.problems(tmp_path) == []
    thirty = next(b for b in drafts if "30 days" in b.statement)
    jackets = next(b for b in drafts if "Jackets" in b.statement)
    blocks.drop(jackets.id, pr=4, root=tmp_path)
    blocks.approve("returns", pr=4, date="2026-12-10", root=tmp_path)
    assert thirty.id in {b.id for b in blocks.read_blocks(tmp_path / "published")}
    drafts, _ = resolve.build(tmp_path)
    assert drafts == []  # one published, one dropped, the 14-day fact approved with its topic
    assert resolve.problems(tmp_path) == []
    (tmp_path / "extracted" / "review.json").write_text("{}\n")
    assert any("review.json" in p for p in resolve.problems(tmp_path))


def test_resolve_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "extracted").mkdir()
    extract.save(extract.Run("m", items=SAMPLE), tmp_path / "extracted")
    assert resolve.main(["draft"], tmp_path) == 0
    assert resolve.main(["check"], tmp_path) == 0
    edited = next((tmp_path / "draft").rglob("*.md"))
    edited.write_text(edited.read_text().replace("Unworn", "Worn"))
    assert resolve.main(["check"], tmp_path) == 1
    assert "drafts are out of date" in capsys.readouterr().out


def test_this_projects_knowledge_is_consistent() -> None:
    assert sources.problems() == []
    assert extract.check_saved() == []
    assert resolve.problems() == []


def test_fetch_keep_lock_leaves_the_lock_and_fails_on_a_changed_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project(tmp_path)
    before = (root / "sources.lock.json").read_text()
    served = {"body": RETURNS}
    real = httpx.Client

    def client(**_: Any) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            del request
            return httpx.Response(200, headers={"content-type": "text/plain"}, text=served["body"])

        return real(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(sources.httpx, "Client", client)
    assert sources.main(["fetch", "--keep-lock"], root) == 0
    assert (root / "sources.lock.json").read_text() == before
    served["body"] = RETURNS + "\nReturns now take 60 days.\n"
    assert sources.main(["fetch", "--keep-lock"], root) == 1
    assert "returns: changed since it was locked" in capsys.readouterr().out
    assert (root / "sources.lock.json").read_text() == before
    assert sources.main(["fetch"], root) == 0
    assert (root / "sources.lock.json").read_text() != before
