"""Extraction (#126): passages, the evidence and citation checks, caching and the budget.

Every model reply here is scripted; nothing calls a live model.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app.llm import BudgetExceededError, LLMError, Reply
from knowledge.legal import extract as x
from knowledge.legal.passages import passages
from tests.fakes import ScriptedModel, text

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

CALL_TIMES = "after 8 o'clock antemeridian and before 9 o'clock postmeridian"
EMPLOYER = "employer prohibits the consumer from receiving such communication"
STOP = "You have the right to tell a debt collector to stop contacting you."

NO_CACHE = x.Settings("m", cache=None)
TOPIC = x.Topic("communications", "Contacting a consumer", ("fdcpa:1692c", "cfpb-stop"))


def item(
    statement: str = "A debt collector may call only between 8am and 9pm, local time.",
    citation: str | None = "15 U.S.C. 1692c(a)(1)",
    evidence: list[str] | None = None,
    kind: str = "rule",
) -> dict[str, Any]:
    return {
        "kind": kind,
        "statement": statement,
        "citation": citation,
        "evidence": evidence or [CALL_TIMES],
    }


def reply(*items: dict[str, Any], fenced: bool = False) -> Reply:
    body = json.dumps({"items": list(items)})
    return text(f"```json\n{body}\n```" if fenced else body)


def cut_off() -> Reply:
    return Reply(message={"role": "assistant", "content": '{"items": ['}, finish_reason="length")


async def one(model: ScriptedModel, passage: str = "fdcpa:1692c", cache: Path | None = None):
    return await x.extract_one(model, x.Settings("m", cache=cache), TOPIC, passages()[passage])


# ---- passages and topics --------------------------------------------------------------


def test_passages_split_rule_text_commentary_statute_and_guidance() -> None:
    found = passages()
    assert found["reg-f:1006.6"].text.lstrip("\u00a7\u2009 ").startswith("1006.6")
    assert found["reg-f:comment-1006.6"].text.startswith("Section 1006.6\u2014")
    assert "Supplement I" not in found["reg-f:1006.108"].text  # the rule text stops at Appendix A
    assert found["fdcpa:1692c"].section == "1692c"
    assert CALL_TIMES in found["fdcpa:1692c"].text
    assert found["cfpb-stop"].section is None
    assert not found["cfpb-stop"].is_law


def test_every_topic_names_real_passages_and_ids_are_unique() -> None:
    topics = x.load_topics()
    assert len(topics) >= 10
    assert all(t.passages for t in topics)


def test_a_topic_naming_an_unknown_passage_is_refused(tmp_path: Path) -> None:
    bad = tmp_path / "topics.toml"
    bad.write_text('[[topic]]\nid = "x"\ntitle = "x"\npassages = ["reg-f:9999"]\n')
    with pytest.raises(ValueError, match="unknown passages"):
        x.load_topics(bad)


# ---- what code keeps and drops --------------------------------------------------------


async def test_items_with_found_evidence_and_the_right_citation_are_kept() -> None:
    model = ScriptedModel(
        reply(
            item(),
            item("Not at work if the employer forbids it.", "15 U.S.C. 1692c(a)(3)", [EMPLOYER]),
        )
    )
    items, report = await one(model)
    assert [i.citation for i in items] == ["15 U.S.C. 1692c(a)(1)", "15 U.S.C. 1692c(a)(3)"]
    assert items[0].topic == "communications"
    assert items[0].source == "fdcpa"
    assert items[0].id == x.item_id("communications", "fdcpa:1692c", items[0].statement)
    assert (report.status, report.kept, report.dropped) == ("ok", 2, [])


async def test_a_quote_that_isnt_in_the_passage_drops_the_item() -> None:
    invented = "a debt collector may never call on a Sunday under any circumstances"
    items, report = await one(ScriptedModel(reply(item(evidence=[invented]))))
    assert items == []
    assert "quote not in passage" in report.dropped[0]["reasons"][0]


async def test_quotes_match_despite_case_spacing_and_curly_quotes() -> None:
    loose = "AFTER 8 o\u2019clock   antemeridian and\nbefore 9 o'clock postmeridian"
    items, _ = await one(ScriptedModel(reply(item(evidence=[loose]))))
    assert len(items) == 1


async def test_a_short_quote_proves_nothing() -> None:
    _, report = await one(ScriptedModel(reply(item(evidence=["debt collector"]))))
    assert "quote too short" in report.dropped[0]["reasons"][0]


async def test_one_bad_quote_among_good_ones_drops_the_item() -> None:
    _, report = await one(
        ScriptedModel(reply(item(evidence=[CALL_TIMES, "made up words here, quite long"])))
    )
    assert report.kept == 0


@pytest.mark.parametrize(
    ("citation", "reason"),
    [
        (None, "citation missing"),
        ("the FDCPA", "citation missing or unreadable"),
        ("15 U.S.C. 1692d(5)", "outside 1692c"),
        ("12 CFR 1006.6(b)(1)", "outside 1692c"),
    ],
)
async def test_a_law_item_must_cite_its_own_section(citation: str | None, reason: str) -> None:
    _, report = await one(ScriptedModel(reply(item(citation=citation))))
    assert reason in report.dropped[0]["reasons"][0]


async def test_commentary_may_cite_its_rule_or_its_comments() -> None:
    p = passages()["reg-f:comment-1006.6"]
    quote = "an electronic communication occurs when the debt collector sends it"
    assert quote in p.text
    replies = reply(
        item("Email time is when sent.", "comment 6(b)(1)-1", [quote]),
        item("Email time is when sent, per the rule.", "12 CFR 1006.6(b)(1)(i)", [quote]),
        item("Wrong section.", "comment 14(b)-1", [quote]),
    )
    items, report = await x.extract_one(ScriptedModel(replies), NO_CACHE, TOPIC, p)
    assert len(items) == 2
    assert "outside 1006.6" in report.dropped[0]["reasons"][0]


async def test_guidance_items_lose_any_citation_and_say_so() -> None:
    model = ScriptedModel(
        reply(item("You can tell a collector to stop.", "15 U.S.C. 1692c(c)", [STOP], "action"))
    )
    items, report = await one(model, "cfpb-stop")
    assert items[0].citation is None
    assert "removed citation" in report.notes[0]


async def test_invalid_items_are_dropped_and_the_rest_kept() -> None:
    bad_kind = item(kind="opinion")
    no_evidence: dict[str, Any] = {**item(), "evidence": []}
    items, report = await one(ScriptedModel(reply(bad_kind, no_evidence, item())))
    assert len(items) == 1
    assert [d["reasons"][0][:8] for d in report.dropped] == ["invalid:", "invalid:"]


async def test_a_repeated_statement_is_kept_once() -> None:
    items, report = await one(ScriptedModel(reply(item(), item())))
    assert len(items) == 1
    assert "repeat" in report.notes[0]


async def test_a_fenced_reply_is_read() -> None:
    items, _ = await one(ScriptedModel(reply(item(), fenced=True)))
    assert len(items) == 1


@pytest.mark.parametrize("content", ["not json", '["a list"]', '{"facts": []}'])
async def test_a_reply_of_the_wrong_shape_is_unparseable(content: str) -> None:
    items, report = await one(ScriptedModel(text(content)))
    assert (items, report.status) == ([], "unparseable")


# ---- truncation, cache and budget -----------------------------------------------------


async def test_a_cut_off_reply_is_retried_once_with_twice_the_limit() -> None:
    model = ScriptedModel(cut_off(), reply(item()))
    items, report = await one(model)
    assert len(items) == 1
    assert report.status == "ok"
    assert len(model.requests) == 2


async def test_a_reply_cut_off_twice_is_reported_not_guessed() -> None:
    items, report = await one(ScriptedModel(cut_off(), cut_off()))
    assert (items, report.status) == ([], "truncated")


async def test_a_cached_reply_is_reused_without_a_call(tmp_path: Path) -> None:
    first, _ = await one(ScriptedModel(reply(item())), cache=tmp_path)
    again = ScriptedModel()
    second, report = await one(again, cache=tmp_path)
    assert again.requests == []
    assert report.status == "cached"
    assert second == first


async def test_cut_off_replies_are_not_cached(tmp_path: Path) -> None:
    await one(ScriptedModel(cut_off(), cut_off()), cache=tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_the_cache_key_changes_with_model_text_and_limit() -> None:
    msgs = x.messages(TOPIC, passages()["fdcpa:1692c"])
    other = x.messages(TOPIC, passages()["cfpb-stop"])
    keys = {
        x.cache_key("m", msgs, 100),
        x.cache_key("n", msgs, 100),
        x.cache_key("m", other, 100),
        x.cache_key("m", msgs, 200),
    }
    assert len(keys) == 4


class Spent(ScriptedModel):
    async def complete(self, messages: list[dict[str, Any]], *args: Any, **kwargs: Any) -> Reply:
        if self.requests:
            raise BudgetExceededError("budget spent")
        return await super().complete(messages, *args, **kwargs)


async def test_a_spent_budget_stops_the_run_and_reports_what_didnt_run() -> None:
    topics = [TOPIC, x.Topic("harassment", "Harassment", ("fdcpa:1692d",))]
    run = await x.extract(Spent(reply(item())), NO_CACHE, topics)
    assert [c.status for c in run.calls] == ["ok", "not run", "not run"]
    assert run.report()["calls"] == {"ok": 1, "not run": 2}
    assert "token budget spent" in run.calls[1].notes[0]


class Broken(ScriptedModel):
    async def complete(self, messages: list[dict[str, Any]], *args: Any, **kwargs: Any) -> Reply:
        del messages, args, kwargs
        raise LLMError("upstream 500")


async def test_a_failed_call_is_reported_and_the_run_goes_on() -> None:
    run = await x.extract(Broken(), NO_CACHE, [TOPIC])
    assert [c.status for c in run.calls] == ["error", "error"]


# ---- saved items ----------------------------------------------------------------------


async def test_saved_items_pass_check_and_an_edited_one_fails(tmp_path: Path) -> None:
    run = await x.extract(ScriptedModel(reply(item()), reply()), NO_CACHE, [TOPIC])
    x.save(run, tmp_path)
    assert x.check_saved(tmp_path) == []
    report = json.loads((tmp_path / "report.json").read_text())
    assert (report["kept"], report["calls"]) == (1, {"ok": 2})

    saved = json.loads((tmp_path / "items.jsonl").read_text())
    saved["evidence"] = ["a quote someone typed in by hand later"]
    saved["statement"] = "Edited after extraction."
    (tmp_path / "items.jsonl").write_text(json.dumps(saved) + "\n")
    found = x.check_saved(tmp_path)
    assert any("id doesn't match" in f for f in found)
    assert any("quote not in passage" in f for f in found)


def test_check_cli_reports_problems(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert x.main(["check", "--out", str(tmp_path)]) == 0
    assert "0 items, 0 problems." in capsys.readouterr().out
    (tmp_path / "items.jsonl").write_text(
        json.dumps({**item(), "id": "x", "topic": "t", "passage": "nope", "source": "s"}) + "\n"
    )
    assert x.main(["check", "--out", str(tmp_path)]) == 1


def test_run_cli_needs_a_model(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_MODEL", "LLM_API_KEY", "OPENROUTER_API_KEY", "LLM_RECORDING"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(LLMError):
        x.main(["run", "--topic", "remedies"])


# ---- quotes joined from a list, and single-string evidence ----------------------------

LEAD_IN = "A debt collector must not falsely represent or imply that:"
ITEM_III = "(iii) Any individual is an attorney or that any communication is from an attorney."
FALSE_REPS = x.Topic("false-representations", "False statements", ("reg-f:1006.18",))


async def test_a_quote_joining_a_lead_in_to_a_list_item_is_kept_and_noted() -> None:
    joined = item(
        "A collector must not pretend to be a lawyer.",
        "12 CFR 1006.18(b)(1)(iii)",
        [f"{LEAD_IN} {ITEM_III}"],
    )
    p = passages()["reg-f:1006.18"]
    items, report = await x.extract_one(ScriptedModel(reply(joined)), NO_CACHE, FALSE_REPS, p)
    assert len(items) == 1
    assert "joined from 2 parts" in report.notes[0]


def test_a_join_cant_drop_words_from_inside_a_sentence() -> None:
    text = x.norm(passages()["reg-f:1006.6"].text)
    dropped_not = "a debt collector must communicate or attempt to communicate with a consumer"
    assert x.locate(x.norm(dropped_not), text) is None


def test_a_join_needs_every_part_to_be_long_and_close() -> None:
    text = "the first part of the list: (a) apples are red. " + "x" * 700 + " (b) pears are green."
    assert x.locate("the first part of the list: (a) apples are red.", text) is not None
    assert x.locate("the first part of the list: (b) pears are green.", text) is None  # too far
    assert x.locate("the first part of the list: (b) pears", text) is None  # part too short


def test_spaces_inside_brackets_are_ignored() -> None:
    assert x.norm("a message ( e.g., a text )") == x.norm("a message (e.g., a text)")


async def test_a_single_quote_given_as_a_string_is_read_as_a_list() -> None:
    entry: dict[str, Any] = {**item(), "evidence": CALL_TIMES}
    items, report = await one(ScriptedModel(reply(entry)))
    assert items[0].evidence == [CALL_TIMES]
    assert "as a list of one" in report.notes[0]
