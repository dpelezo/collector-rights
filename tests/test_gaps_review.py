"""Gaps the agent flagged, read back for review (knowledge.legal.gaps). Needs DATABASE_URL."""

from __future__ import annotations

import os

import psycopg
import pytest

from app.rights import PostgresGaps
from knowledge.legal import gaps as kg

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="needs DATABASE_URL"),
    pytest.mark.anyio,
]


async def test_recorded_gaps_are_listed_most_frequent_first() -> None:
    url = os.environ["DATABASE_URL"]
    with psycopg.connect(url) as conn:
        conn.execute("DROP TABLE IF EXISTS rights_gaps")
        assert kg.read_gaps(conn) == []
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as aconn:
        gaps = PostgresGaps(aconn)
        await gaps.record("State law on wage garnishment")
        await gaps.record("Statute of limitations in Texas")
        await gaps.record("statute of limitations in Texas!")
    with psycopg.connect(url) as conn:
        found = kg.read_gaps(conn)
    assert [(g["finding"], g["count"]) for g in found] == [
        ("Statute of limitations in Texas", 2),
        ("State law on wage garnishment", 1),
    ]
    table = kg.markdown(found)
    assert "| Statute of limitations in Texas | 2 |" in table
    assert kg.markdown([]).startswith("No gaps")
    assert kg.main() == 0
