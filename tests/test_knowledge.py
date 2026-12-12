"""The agent's side of knowledge: reading a release, checking it, and searching it (ADR 0009)."""

import ast
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer

from app import knowledge
from app.agent import Route, StoreAgent
from app.knowledge import FileSource, Index, KnowledgeRecipe, McpSource, ReleaseError
from app.runtime import Runtime
from app.store import load_store
from knowledge import blocks
from knowledge.blocks import Block, Source
from tests.fakes import ScriptedModel, calls, tool_call

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def fact(block_id: str, statement: str, topic: str = "care", **extra: object) -> Block:
    fields: dict[str, object] = {
        "id": block_id,
        "topics": [topic],
        "sources": [Source(source="help/care", evidence=[statement])],
        "statement": statement,
    }
    return Block.model_validate(fields | extra)


FACTS = [
    fact("wax-jackets", "Waxed jackets should be re-waxed once a year to stay waterproof."),
    fact("boot-care", "Leather boots last longer when cleaned and dried away from heat."),
    fact(
        "tent-seams", "Tent seams are sealed at the factory and need no treatment.", cite="Care 3"
    ),
]


def released(root: Path, items: list[Block] = FACTS) -> Path:
    blocks.write_blocks(items, root / "draft")
    for topic in sorted({b.topic for b in items}):
        blocks.approve(topic, pr=7, date="2026-12-10", root=root)
    return root


# ---- reading a release ----------------------------------------------------------------


async def test_no_release_yet_reads_as_none(tmp_path: Path) -> None:
    assert await FileSource(tmp_path).load() is None


async def test_a_file_release_loads_with_its_facts(tmp_path: Path) -> None:
    release = await FileSource(released(tmp_path)).load()
    assert release is not None
    assert release.id == "r0001"
    assert [f.id for f in release.facts] == ["boot-care", "tent-seams", "wax-jackets"]
    assert release.facts[1].cite == "Care 3"
    assert release.facts[0].cite == "boot-care"  # no cite: the id


async def test_a_fact_carries_its_sources_in_order(tmp_path: Path) -> None:
    two = fact("two-sources", "Re-wax waxed jackets once a year.").model_copy(
        update={
            "sources": [
                Source(source="help/care#2", evidence=["once a year"]),
                Source(source="https://example.com/wax", evidence=["re-wax"]),
            ]
        }
    )
    release = await FileSource(released(tmp_path, [two])).load()
    assert release is not None
    assert release.facts[0].sources == ("help/care#2", "https://example.com/wax")


async def test_both_sides_compute_the_same_hash(tmp_path: Path) -> None:
    released(tmp_path)
    rows = [knowledge.read_block(p.read_text()) for p in (tmp_path / "published").rglob("*.md")]
    published = blocks.read_blocks(tmp_path / "published")
    assert knowledge.release_hash(rows) == blocks.release_hash([b.data() for b in published])


async def test_project_fields_reach_the_agent_and_are_hash_checked(tmp_path: Path) -> None:
    tagged = fact(
        "wax-yearly", "Re-wax waxed jackets once a year.", fields={"kind": "rule", "explains": []}
    )
    released(tmp_path, [tagged, FACTS[1]])
    release = await FileSource(tmp_path).load()
    assert release is not None
    by_id = {f.id: f for f in release.facts}
    assert by_id["wax-yearly"].fields == {"kind": "rule", "explains": []}
    assert by_id["boot-care"].fields == {}
    path = tmp_path / "published" / "care" / "wax-yearly.md"
    path.write_text(path.read_text().replace("kind: rule", "kind: guidance"))
    with pytest.raises(ReleaseError, match="don't match its hash"):
        await FileSource(tmp_path).load()


async def test_fields_come_over_mcp_too(tmp_path: Path) -> None:
    tagged = fact("wax-yearly", "Re-wax waxed jackets once a year.", fields={"kind": "rule"})
    release = await McpSource(mcp_server(payload_of(released(tmp_path, [tagged])))).load()
    assert release is not None
    assert release.facts[0].fields == {"kind": "rule"}


async def test_an_edited_release_is_refused(tmp_path: Path) -> None:
    released(tmp_path)
    path = tmp_path / "published" / "care" / "tent-seams.md"
    path.write_text(path.read_text().replace("need no treatment", "need resealing yearly"))
    with pytest.raises(ReleaseError, match="don't match its hash"):
        await FileSource(tmp_path).load()


async def test_a_rolled_back_release_is_read_under_its_target_id(tmp_path: Path) -> None:
    released(tmp_path, FACTS[:1])
    blocks.write_blocks([FACTS[1]], tmp_path / "draft")
    blocks.approve("care", 8, "2026-12-11", root=tmp_path)
    blocks.rollback("r0001", 9, "2026-12-12", root=tmp_path)
    (tmp_path / "published" / "care" / "boot-care.md").unlink()
    release = await FileSource(tmp_path).load()
    assert release is not None
    assert (release.id, [f.id for f in release.facts]) == ("r0001", ["wax-jackets"])


async def test_a_file_that_isnt_a_block_is_refused(tmp_path: Path) -> None:
    released(tmp_path)
    (tmp_path / "published" / "care" / "notes.md").write_text("no frontmatter")
    with pytest.raises(ReleaseError, match="frontmatter"):
        await FileSource(tmp_path).load()


def mcp_server(payload: dict[str, Any]) -> MCPServer:
    server = MCPServer(name="test-knowledge")

    @server.resource(knowledge.RELEASE_URI, mime_type="application/json")
    def current() -> str:  # pyright: ignore[reportUnusedFunction]
        return json.dumps(payload)

    return server


def payload_of(root: Path) -> dict[str, Any]:
    line = blocks.load_releases(root / "releases.jsonl")[-1]
    rows = [b.data() for b in blocks.read_blocks(root / "published")]
    return {"id": line.id, "hash": line.hash, "blocks": rows}


async def test_a_release_over_mcp_loads_with_the_same_check(tmp_path: Path) -> None:
    payload = payload_of(released(tmp_path))
    release = await McpSource(mcp_server(payload)).load()
    assert release is not None
    assert (release.id, len(release.facts)) == ("r0001", 3)
    payload["blocks"][0]["statement"] = "Changed on the way."
    with pytest.raises(ReleaseError):
        await McpSource(mcp_server(payload)).load()


async def test_a_server_with_no_release_yet_reads_as_none() -> None:
    assert await McpSource(mcp_server({"id": None, "hash": "", "blocks": []})).load() is None


def test_the_environment_picks_the_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KNOWLEDGE_MCP_URL", raising=False)
    assert isinstance(knowledge.source_from_env(), FileSource)
    monkeypatch.setenv("KNOWLEDGE_MCP_URL", "https://kfaas.example.com/mcp")
    monkeypatch.setenv("KNOWLEDGE_MCP_TOKEN", "fake-token-for-tests")
    source = knowledge.source_from_env()
    assert isinstance(source, McpSource)
    assert (source.server, source.token) == (
        "https://kfaas.example.com/mcp",
        "fake-token-for-tests",
    )


def test_a_token_wraps_the_url_in_a_transport_and_no_token_leaves_it() -> None:
    assert McpSource("https://kfaas.example.com/mcp")._target() == "https://kfaas.example.com/mcp"  # pyright: ignore[reportPrivateUsage]
    target = McpSource("https://kfaas.example.com/mcp", "fake-token")._target()  # pyright: ignore[reportPrivateUsage]
    assert not isinstance(target, str)


# ---- search and the tool --------------------------------------------------------------


async def test_search_ranks_by_the_words_that_matter(tmp_path: Path) -> None:
    release = await FileSource(released(tmp_path)).load()
    assert release is not None
    index = Index(release.facts)
    assert [f.id for f in index.search("how do I re-wax my jacket?")] == ["wax-jackets"]
    assert index.search("the and of") == []
    assert len(index.search("care", k=2)) == 2


def test_stemming_matches_word_forms() -> None:
    assert knowledge.tokens("Returned returns RETURNING 30days") == ["return"] * 3 + ["30", "day"]
    assert knowledge.stem("glass") == "glass"


async def test_no_release_means_no_tool(tmp_path: Path) -> None:
    recipe = KnowledgeRecipe(FileSource(tmp_path))
    await recipe.warm_up(Runtime())
    assert recipe.tools() == []
    assert (await recipe.search({"query": "wax"})).content == {"release": None, "facts": []}


async def test_the_tool_returns_facts_the_reply_may_cite(tmp_path: Path) -> None:
    recipe = KnowledgeRecipe(FileSource(released(tmp_path)))
    await recipe.warm_up(Runtime())
    (tool,) = recipe.tools()
    assert tool.name == "search_knowledge"
    result = await tool.run({"query": "tent seams"})
    assert result.content["release"] == "r0001"
    assert result.content["facts"][0] == {
        "id": "tent-seams",
        "cite": "Care 3",
        "statement": FACTS[2].statement,
    }
    assert "tent-seams" in result.citable
    await recipe.shut_down(Runtime())
    assert recipe.tools() == []


async def test_the_agent_answers_from_a_searched_fact(tmp_path: Path) -> None:
    recipe = KnowledgeRecipe(FileSource(released(tmp_path)))
    await recipe.warm_up(Runtime())
    model = ScriptedModel(
        calls(tool_call("search_knowledge", {"query": "re-wax a jacket"})),
        calls(
            tool_call(
                "respond",
                {
                    "route": "policy",
                    "reply": "Re-wax waxed jackets once a year.",
                    "order_id": None,
                    "citations": ["wax-jackets", "boot-care"],
                },
                "r1",
            )
        ),
    )
    agent = StoreAgent(model, load_store(), tools=recipe.tools())  # type: ignore[arg-type]
    reply = await agent.answer("How often should I re-wax my jacket?", None, date(2026, 12, 10))
    assert reply.route == Route.POLICY
    assert reply.citations == ["wax-jackets"]  # boot-care wasn't returned, so it's dropped
    assert knowledge.GUIDANCE in model.requests[0][0]["content"]


# ---- the boundary ---------------------------------------------------------------------


def test_the_agent_never_imports_the_knowledge_factory() -> None:
    """`app/` reads releases; only `knowledge/` writes them (ADR 0009)."""
    offenders: list[str] = []
    for path in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            offenders += [f"{path.name}: {n}" for n in names if n.split(".")[0] == "knowledge"]
    assert offenders == []
