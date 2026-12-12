"""The rights agent (#129): answers from retrieved rules, cites them, flags gaps.

Every model reply is scripted; nothing calls a live model.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from app import rights as ra
from app.knowledge import Fact, Release
from tests.fakes import ScriptedModel, text

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

RULES = [
    ra.Rule(
        "12cfr1006.6(b)(1)(i):aaaaaa",
        "A debt collector must not call before 8 a.m. or after 9 p.m. local time.",
        "12 CFR 1006.6(b)(1)(i)",
        ("reg-f",),
    ),
    ra.Rule(
        "15usc1692c(a)(3):bbbbbb",
        "A debt collector may not call you at work if your employer forbids it.",
        "15 U.S.C. 1692c(a)(3)",
        ("fdcpa",),
    ),
    ra.Rule(
        "cfpb-stop:cccccc",
        "You can write a letter telling a debt collector to stop contacting you.",
        None,
        ("cfpb-stop",),
    ),
]
URLS = {
    "reg-f": "https://example.gov/reg-f",
    "fdcpa": "https://example.gov/fdcpa",
    "cfpb-stop": "https://example.gov/stop",
}


def agent(*replies: Any, k: int = ra.K) -> tuple[ra.RightsAgent, ScriptedModel, ra.MemoryGaps]:
    model, gaps = ScriptedModel(*replies), ra.MemoryGaps()
    return ra.RightsAgent(model, RULES, gaps, "r0010", k=k, urls=URLS), model, gaps


def said(**fields: Any) -> Any:
    return text(
        json.dumps(
            {"route": "rule", "reply": "No.", "used": [], "citations": [], "gap": None} | fields
        )
    )


async def test_a_supported_answer_cites_the_rules_used_with_their_sources() -> None:
    a, model, gaps = agent(
        said(
            used=[RULES[1].id],
            citations=["15 U.S.C. 1692c(a)(3)"],
            reply="Not if your employer forbids it.",
        )
    )
    answer = await a.answer("Can a collector call me at work?")
    assert answer.route == "rule"
    assert answer.citations == ["15 U.S.C. 1692c(a)(3)"]
    assert answer.sources == ["https://example.gov/fdcpa"]
    assert answer.gap is None
    assert gaps.counts == {}
    system = model.requests[0][0]["content"]
    assert "[15usc1692c(a)(3):bbbbbb] cite: 15 U.S.C. 1692c(a)(3) | A debt collector" in system
    assert answer.retrieved[0] == RULES[1].id


async def test_only_retrieved_rules_reach_the_model() -> None:
    a, model, _ = agent(said(), k=1)
    await a.answer("call me at work")
    system = model.requests[0][0]["content"]
    assert RULES[1].id in system
    assert RULES[0].id not in system
    assert RULES[2].id not in system


async def test_ids_that_werent_retrieved_are_ignored_and_noted() -> None:
    a, _, _ = agent(said(used=["made-up:000000", RULES[1].id]), k=1)
    answer = await a.answer("call me at work")
    assert answer.used == [RULES[1].id]
    assert "weren't retrieved" in answer.notes[0]


async def test_a_refer_records_a_gap_keyed_by_the_finding() -> None:
    reply = said(
        route="refer",
        reply="That depends on Texas law; ask legal aid.",
        gap="Statute of limitations in Texas",
    )
    a, _, gaps = agent(reply, reply)
    first = await a.answer("Is my debt too old in Texas?")
    again = await a.answer("How old can a debt be in Texas before they can't sue?")
    assert first.gap_key == again.gap_key == ra.gap_key("statute of limitations in texas!")
    assert gaps.counts == {first.gap_key: 2}


async def test_a_rule_answer_without_any_rule_is_flagged_as_a_gap() -> None:
    a, _, gaps = agent(said(reply="Probably fine."))
    answer = await a.answer("Can they call me at 7 a.m.?")
    assert answer.gap == "no knowledge supported the answer"
    assert "without using any retrieved item" in answer.notes[0]
    assert len(gaps.counts) == 1


async def test_a_guidance_rule_gives_its_page_as_the_source() -> None:
    a, _, _ = agent(said(used=[RULES[2].id], reply="Write them a letter."))
    assert (await a.answer("how do I stop a debt collector contacting me")).sources == [
        "https://example.gov/stop"
    ]


@pytest.mark.parametrize("content", ["not json", '{"reply": "no route"}', "[]"])
async def test_an_unreadable_reply_is_an_error_not_a_guess(content: str) -> None:
    a, _, gaps = agent(text(content))
    answer = await a.answer("call me at work")
    assert (answer.route, answer.reply) == ("error", "")
    assert "unreadable reply" in answer.notes[0]
    assert gaps.counts == {}


async def test_a_fenced_reply_is_read() -> None:
    a, _, _ = agent(
        text(
            "```json\n"
            + json.dumps({"route": "out_of_scope", "reply": "I can't help with that."})
            + "\n```"
        )
    )
    assert (await a.answer("what's the weather")).route == "out_of_scope"


def test_a_released_block_becomes_a_rule() -> None:
    rule = ra.rule_from_block(
        {
            "id": "x:1",
            "statement": "A rule.",
            "cite": "12 CFR 1006.6(e)",
            "sources": [
                {"source": "reg-f:1006.6"},
                {"source": "reg-f:comment-1006.6"},
                {"source": "cfpb-stop"},
            ],
        }
    )
    assert rule == ra.Rule("x:1", "A rule.", "12 CFR 1006.6(e)", ("reg-f", "cfpb-stop"))


def test_source_urls_come_from_the_sources_file() -> None:
    urls = ra.source_urls()
    assert set(urls) >= {
        "reg-f",
        "fdcpa",
        "cfpb-calls",
        "cfpb-dispute",
        "cfpb-stop",
        "cfpb-validation",
    }
    assert all(u.startswith("https://") for u in urls.values())


class Cursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    async def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class Conn:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows, self.queries = rows, list[str]()

    async def execute(self, query: str, params: Any = None) -> Cursor:
        del params
        self.queries.append(query)
        return Cursor(self.rows)


class Fixed:
    """A release source serving one release, as the recipe's FileSource would after its check."""

    def __init__(self, release: Release | None) -> None:
        self.release = release

    async def load(self) -> Release | None:
        return self.release


def fact(fid: str, cite: str | None, topic: str, sources: tuple[str, ...], **fields: Any) -> Fact:
    return Fact(
        id=fid,
        statement=f"Statement of {fid}.",
        cite=cite or fid,  # the recipe's reader: no `cite` means the id
        topics=(topic,),
        sources=sources,
        fields={"kind": "rule", **fields},
    )


async def test_the_release_comes_through_the_recipes_reader_in_corpus_order() -> None:
    law = fact(
        "12cfr1006.6(b)(1)(i):aaaaaa", "12 CFR 1006.6(b)(1)(i)", "communications", ("reg-f:1006.6",)
    )
    guidance = fact(
        "cfpb-calls:bbbbbb",
        None,
        "communications",
        ("cfpb-calls", "reg-f:1006.6"),
        explains=[law.id],
    )
    other = fact(
        "12cfr1006.1(c)(1):cccccc", "12 CFR 1006.1(c)(1)", "definitions", ("reg-f:1006.1",)
    )
    release, rules = await ra.load_release(Fixed(Release("r0013", "h", (other, law, guidance))))
    assert release == "r0013"
    assert [r.id for r in rules] == [law.id, guidance.id, other.id]  # topic, then old file name
    by_id = {r.id: r for r in rules}
    assert by_id[law.id].citation == "12 CFR 1006.6(b)(1)(i)"
    assert by_id[guidance.id].citation is None
    assert by_id[guidance.id].cites == ("12 CFR 1006.6(b)(1)(i)",)
    assert by_id[guidance.id].sources == ("cfpb-calls", "reg-f")


async def test_no_release_is_an_error() -> None:
    with pytest.raises(LookupError, match="no current knowledge release"):
        await ra.load_release(Fixed(None))


async def test_the_agent_reads_the_same_rules_as_the_eval() -> None:
    from evals.rights_run import release_rules  # noqa: PLC0415

    release, rules = await ra.load_release()
    assert (release, rules) == await release_rules()


def test_corpus_order_is_the_order_of_the_old_file_names() -> None:
    """Retrieval breaks ties by corpus order; every eval run used the old file-name order."""
    assert ra.legacy_slug("12cfr1006.14(b)(2)(i)(a):78b0f7") == "12cfr1006.14-b-2-i-a--78b0f7"
    rows = [
        {"id": "12cfr1006.6(b)(1):5fc219", "topics": ["communications"]},
        {"id": "12cfr1006.18(a):000001", "topics": ["communications"]},
        {"id": "12cfr1006.1(c)(1):15c461", "topics": ["definitions"]},
        {"id": "12cfr1006.10(b)(2):abc123", "topics": ["communications"]},
    ]
    ordered = [r["id"] for r in ra.corpus_order(rows)]
    assert ordered == [
        "12cfr1006.10(b)(2):abc123",
        "12cfr1006.18(a):000001",
        "12cfr1006.6(b)(1):5fc219",
        "12cfr1006.1(c)(1):15c461",
    ]


async def test_postgres_gaps_store_only_the_finding() -> None:
    conn = Conn([])
    key = await ra.PostgresGaps(conn).record("Statute of limitations in Texas")
    insert = next(q for q in conn.queries if q.lstrip().startswith("INSERT"))
    assert "rights_gaps (key, finding)" in insert
    assert key == ra.gap_key("statute of limitations in texas")


def test_the_command_line_needs_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert ra.main(["Can they call me at work?"]) == 1
    assert "set DATABASE_URL" in capsys.readouterr().out


# ---- citations: from code when the knowledge carries them ------------------------------

CHUNK = ra.Rule(
    "reg-f:1006.6#3", "a time before 8:00 a.m. and after 9:00 p.m. local time", None, ("reg-f",)
)


async def test_used_rules_give_their_citations_whatever_the_model_writes() -> None:
    pasted = f"(15 U.S.C. 1692c(a)(3)) {RULES[1].text}"
    a, _, _ = agent(said(used=[RULES[1].id], citations=[pasted]))
    answer = await a.answer("Can a collector call me at work?")
    assert answer.citations == ["15 U.S.C. 1692c(a)(3)"]
    assert answer.notes[-1] == "used items carry their own citations; the model's were not needed"


async def test_a_rule_cited_without_writing_any_citation_is_still_cited() -> None:
    a, _, _ = agent(said(used=[RULES[0].id, RULES[1].id], citations=[]))
    answer = await a.answer("call me at work early in the morning")
    assert set(answer.citations) == {"12 CFR 1006.6(b)(1)(i)", "15 U.S.C. 1692c(a)(3)"}


async def test_for_items_without_citations_only_real_citations_are_kept() -> None:
    model, gaps = (
        ScriptedModel(
            said(
                used=[CHUNK.id],
                citations=[
                    "12 CFR 1006.6(b)(1)(i)",
                    "In the absence of knowledge of circumstances to the contrary, a time",
                ],
            )
        ),
        ra.MemoryGaps(),
    )
    a = ra.RightsAgent(model, [CHUNK], gaps, urls=URLS)
    answer = await a.answer("They called before 8 a.m.")
    assert answer.citations == ["12 CFR 1006.6(b)(1)(i)"]
    assert "isn't one" in answer.notes[-1]


@pytest.mark.parametrize(
    ("text", "ok"),
    [
        ("12 CFR 1006.6(b)(1)(i)", True),
        ("15 U.S.C. 1692c(a)(1)", True),
        ("15 USC 1692g", True),
        ("comment 6(b)(3)-1", True),
        ("\u00a7 1006.14(b)", True),
        ("Debt collectors are generally prohibited from contacting you before 8 a.m.", False),
        (
            "12 CFR 1006.6 says a debt collector must not call you before 8 a.m. or after 9 p.m.",
            False,
        ),
        ("the FDCPA", False),
    ],
)
def test_what_reads_as_a_citation(text: str, ok: bool) -> None:
    assert ra.looks_like_citation(text) is ok


# ---- a comment cited brings the paragraph it interprets --------------------------------


@pytest.mark.parametrize(
    ("comment", "paragraph"),
    [
        ("comment 6(b)(3)-1", "12 CFR 1006.6(b)(3)"),
        ("comment 22(f)(4)-1", "12 CFR 1006.22(f)(4)"),
        ("comment 6(b)(1)(i)-2", "12 CFR 1006.6(b)(1)(i)"),
        ("comment 6(d)(4)(ii)(C)-1", "12 CFR 1006.6(d)(4)(ii)(C)"),
        ("comment 1006.30(a)(1)-3.i", "12 CFR 1006.30(a)(1)"),
        ("Comment 14(b)(3)(ii)-1", "12 CFR 1006.14(b)(3)(ii)"),
        ("12 CFR 1006.6(b)(3)", None),
        ("15 U.S.C. 1692c(a)(3)", None),
        ("comment on the rule", None),
    ],
)
def test_a_comment_names_the_paragraph_it_interprets(comment: str, paragraph: str | None) -> None:
    assert ra.interpreted(comment) == paragraph


def test_the_paragraph_comes_first_and_is_not_repeated() -> None:
    cites, notes = ra.with_interpreted(
        ["comment 6(b)(3)-1", "comment 6(b)(3)-2", "15 U.S.C. 1692c(a)(3)"]
    )
    assert cites == [
        "12 CFR 1006.6(b)(3)",
        "comment 6(b)(3)-1",
        "comment 6(b)(3)-2",
        "15 U.S.C. 1692c(a)(3)",
    ]
    assert notes == ["added 12 CFR 1006.6(b)(3), which comment 6(b)(3)-1 interprets"]
    already, none = ra.with_interpreted(["12 CFR 1006.6(b)(3)", "comment 6(b)(3)-1"])
    assert (already, none) == (["12 CFR 1006.6(b)(3)", "comment 6(b)(3)-1"], [])


async def test_an_answer_citing_a_comment_also_cites_its_paragraph() -> None:
    comment = ra.Rule(
        "comment6(b)(3)-1:dddddd",
        "Saying you can't take personal calls at work is enough.",
        "comment 6(b)(3)-1",
        ("reg-f",),
    )
    model, gaps = ScriptedModel(said(used=[comment.id])), ra.MemoryGaps()
    answer = await ra.RightsAgent(model, [comment], gaps, urls=URLS).answer(
        "can they call me at work"
    )
    assert answer.citations == ["12 CFR 1006.6(b)(3)", "comment 6(b)(3)-1"]


# ---- a guidance rule linked to the law cites that law ------------------------------------


def _block(
    bid: str, statement: str, citation: str | None, passage: str, explains: list[str] | None = None
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "id": bid,
        "statement": statement,
        "sources": [{"source": passage}],
        "fields": {"kind": "rule"},
    }
    if citation:
        block["cite"] = citation
    if explains:
        block["fields"]["explains"] = explains
    return block


def test_rules_from_blocks_give_guidance_the_citations_it_explains() -> None:
    rules = ra.rules_from_blocks(
        [
            _block("law:1", "No calls before 8 a.m.", "12 CFR 1006.6(b)(1)(i)", "reg-f:1006.6"),
            _block(
                "cfpb-calls:1",
                "They can't call you before 8 a.m.",
                None,
                "cfpb-calls",
                ["law:1", "missing:0"],
            ),
            _block("cfpb-stop:1", "Write them a letter.", None, "cfpb-stop"),
        ]
    )
    assert [r.cites for r in rules] == [
        ("12 CFR 1006.6(b)(1)(i)",),
        ("12 CFR 1006.6(b)(1)(i)",),
        (),
    ]


async def test_an_answer_built_on_linked_guidance_cites_the_law() -> None:
    rules = ra.rules_from_blocks(
        [
            _block("law:1", "No calls before 8 a.m.", "12 CFR 1006.6(b)(1)(i)", "reg-f:1006.6"),
            _block(
                "cfpb-calls:1",
                "Debt collectors can't call you before 8 a.m.",
                None,
                "cfpb-calls",
                ["law:1"],
            ),
        ]
    )
    model, gaps = (
        ScriptedModel(said(used=["cfpb-calls:1"], citations=["a pasted sentence, not a citation"])),
        ra.MemoryGaps(),
    )
    agent_ = ra.RightsAgent(
        model, rules, gaps, urls={**URLS, "cfpb-calls": "https://example.gov/calls"}
    )
    answer = await agent_.answer("can they call before 8am")
    assert answer.citations == ["12 CFR 1006.6(b)(1)(i)"]
    assert answer.sources == ["https://example.gov/calls"]
    system = model.requests[0][0]["content"]
    assert "[cfpb-calls:1] cite: 12 CFR 1006.6(b)(1)(i) | Debt collectors" in system
