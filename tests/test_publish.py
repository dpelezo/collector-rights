"""Publishing releases into Postgres (#128). Skipped unless DATABASE_URL is set."""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

from knowledge import blocks as kb
from knowledge import publish as pub
from knowledge.extract import Kind

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs DATABASE_URL"),
]


def url() -> str:
    return os.environ["DATABASE_URL"]


@pytest.fixture(autouse=True)
def empty() -> None:
    with psycopg.connect(url()) as conn:
        conn.execute("DROP TABLE IF EXISTS knowledge_current, knowledge_rules, knowledge_releases")


def block(n: int, statement: str = "A collector must not call before 8 a.m.") -> kb.Block:
    return kb.Block(
        id=f"12cfr1006.6(b)(1)(i):00000{n}",
        cite="12 CFR 1006.6(b)(1)(i)",
        topics=["communications"],
        sources=[kb.Source(source="reg-f:1006.6", evidence=["a quote long enough to count"])],
        fields={"kind": Kind.RULE.value},
        statement=f"{statement} ({n})",
        approved=kb.Approval(by="owner", pr=1, date="2026-12-06"),
    )


def release(blocks: list[kb.Block], prior: list[kb.Release]) -> kb.Release:
    return kb.next_release(prior, blocks, pr=len(prior) + 1, date="2026-12-06")


def test_load_is_idempotent_reads_back_and_points_current() -> None:
    first = [block(1), block(2)]
    lines = [release(first, [])]
    assert pub.load(url(), lines, first) == ("r0001", "loaded")
    assert pub.load(url(), lines, first) == ("r0001", "already loaded")
    with psycopg.connect(url()) as conn:
        assert kb.release_hash(pub.read_back(conn, "r0001")) == lines[0].hash
    assert pub.status(url())["current"]["release_id"] == "r0001"


def test_a_new_release_supersedes_and_a_rollback_moves_the_pointer() -> None:
    first = [block(1)]
    lines = [release(first, [])]
    pub.load(url(), lines, first)
    second = [block(1), block(2)]
    lines.append(release(second, lines))
    assert pub.load(url(), lines, second) == ("r0002", "loaded")
    back = kb.Release(
        id="r0003",
        hash=lines[0].hash,
        blocks=1,
        supersedes="r0002",
        pr=3,
        date="2026-12-07",
        rollback_to="r0001",
    )
    assert pub.load(url(), [*lines, back], second) == ("r0001", "already loaded")
    assert pub.status(url()) == {
        "current": {"release_id": "r0001", "rules": 1, "hash": lines[0].hash},
        "releases": 2,
    }


def test_the_same_id_with_different_content_is_refused() -> None:
    first = [block(1)]
    pub.load(url(), [release(first, [])], first)
    changed = [block(1, "A collector must not call before 9 a.m.")]
    with pytest.raises(pub.PublishError, match="different content"):
        pub.load(url(), [release(changed, [])], changed)


def test_blocks_that_dont_match_the_release_line_are_refused() -> None:
    lines = [release([block(1)], [])]
    with pytest.raises(pub.PublishError, match="don't match its hash"):
        pub.load(url(), lines, [block(2)])


def test_rolling_back_to_a_release_never_loaded_is_refused() -> None:
    first = [block(1)]
    lines = [release(first, [])]
    back = kb.Release(
        id="r0002",
        hash="x",
        blocks=1,
        supersedes="r0001",
        pr=2,
        date="2026-12-07",
        rollback_to="r0001",
    )
    with pytest.raises(pub.PublishError, match="never loaded"):
        pub.load(url(), [*lines, back], first)


def test_the_cli_reports_and_needs_a_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert pub.main(["load", "--releases", str(tmp_path / "releases.jsonl")]) == 1
    assert "no release yet" in capsys.readouterr().out
    assert pub.main(["status"]) == 0
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.delenv("KNOWLEDGE_DATABASE_URL", raising=False)
    assert pub.main(["status"]) == 1


def test_an_unreachable_database_is_reported_not_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("KNOWLEDGE_DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    assert pub.main(["status"]) == 1
    assert "not published: can't reach the database" in capsys.readouterr().out


def test_a_new_database_starts_at_the_current_release() -> None:
    first = [block(1)]
    lines = [release(first, [])]
    second = [block(1), block(2)]
    lines.append(release(second, lines))
    # r0001 was never loaded here: r0002 holds every rule, so it loads on its own.
    assert pub.load(url(), lines, second) == ("r0002", "loaded")
    assert pub.status(url())["current"]["rules"] == 2


def test_a_block_with_links_loads_and_reads_back() -> None:
    law = block(1)
    guidance = block(2).model_copy(
        update={"cite": None, "fields": {"kind": Kind.ACTION.value, "explains": [law.id]}}
    )
    lines = [release([law, guidance], [])]
    assert pub.load(url(), lines, [law, guidance]) == ("r0001", "loaded")
    with psycopg.connect(url()) as conn:
        back = pub.read_back(conn, "r0001")
    assert next(b for b in back if b.id == guidance.id).explains == [law.id]
