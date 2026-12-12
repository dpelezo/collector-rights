"""The one-off conversion to the agent-launchpad recipe's block format (agent-launchpad#142)."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from knowledge.legal import blocks as kb

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "convert_to_recipe_format.py"


def converter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("convert_to_recipe_format", SCRIPT)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


OLD_RULE: dict[str, Any] = {
    "id": "12cfr1006.14(a):413e19",
    "kind": "rule",
    "citation": "12 CFR 1006.14(a)",
    "topics": ["harassment"],
    "sources": [
        {"passage": "reg-f:1006.14", "citation": "12 CFR 1006.14(a)", "evidence": ["quote one"]},
        {"passage": "fdcpa:1692d", "citation": None, "evidence": ["quote two", "quote three"]},
    ],
    "related": ["15usc1692d:61d293"],
    "eval_cases": ["T07"],
    "version": 1,
    "approved": {"by": "owner", "pr": 27, "on": "2026-12-09"},
    "statement": "A collector must not harass you.",
}
OLD_GUIDANCE: dict[str, Any] = {
    "id": "cfpb-calls:abc123",
    "kind": "action",
    "citation": None,
    "topics": ["communications"],
    "sources": [{"passage": "cfpb-calls", "evidence": ["quote four"]}],
    "related": [],
    "explains": ["12cfr1006.14(a):413e19"],
    "eval_cases": [],
    "version": 2,
    "approved": {"by": "owner", "pr": 43, "on": "2026-12-10"},
    "statement": "You can tell them to stop calling.",
}


@pytest.mark.parametrize("old", [OLD_RULE, OLD_GUIDANCE])
def test_conversion_keeps_everything_a_block_says(old: dict[str, Any]) -> None:
    c = converter()
    new = kb.Block.model_validate(c.convert(old))
    assert c.meaning(new.data()) == c.meaning(old)
    assert kb.parse(kb.render(new)) == new


def test_the_rule_lands_where_the_recipe_puts_things() -> None:
    new = kb.Block.model_validate(converter().convert(OLD_RULE))
    assert new.cite == "12 CFR 1006.14(a)"
    assert new.fields == {"kind": "rule", "source_citations": ["12 CFR 1006.14(a)", None]}
    assert [s.source for s in new.sources] == ["reg-f:1006.14", "fdcpa:1692d"]
    assert new.approved == kb.Approval(by="owner", pr=27, date="2026-12-09")
    assert new.filename == "12cfr1006.14-a-413e19.md"


def test_a_guidance_block_keeps_its_links_and_has_no_citation() -> None:
    new = kb.Block.model_validate(converter().convert(OLD_GUIDANCE))
    assert new.cite is None
    assert new.fields == {"kind": "action", "explains": ["12cfr1006.14(a):413e19"]}
    assert "source_citations" not in new.fields


def test_a_changed_block_shows_in_its_meaning() -> None:
    c = converter()
    new = c.convert(OLD_RULE)
    new["sources"][1]["evidence"] = ["quote two"]
    assert c.meaning(new) != c.meaning(OLD_RULE)


def test_an_already_converted_block_is_refused() -> None:
    c = converter()
    with pytest.raises(ValueError, match="not in the old format"):
        c.convert(c.convert(OLD_RULE))
