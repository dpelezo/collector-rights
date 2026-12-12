"""Gaps the rights agent flagged, for the next review (#129). Read-only.

The agent records a gap when no released rule supported an answer, or the question
turned on facts or state law outside the sources (`app.rights`, table `rights_gaps`).
This lists them, most frequent first, for the next review pull request to show.

    uv run python -m knowledge.legal.gaps
"""

from __future__ import annotations

import os
import sys
from typing import Any

import psycopg
from psycopg.rows import TupleRow


class GapsError(Exception):
    """Gaps can't be read: no database is configured."""


def database_url() -> str:
    """Its own connection (ADR 0001: `knowledge/` never imports `app.db`)."""
    url = os.environ.get("KNOWLEDGE_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise GapsError("set KNOWLEDGE_DATABASE_URL or DATABASE_URL")
    return url


def read_gaps(conn: psycopg.Connection[TupleRow]) -> list[dict[str, Any]]:
    exists = conn.execute("SELECT to_regclass('rights_gaps')").fetchone()
    if not exists or exists[0] is None:
        return []
    rows = conn.execute(
        "SELECT key, finding, count, last_seen FROM rights_gaps ORDER BY count DESC, key"
    ).fetchall()
    return [{"key": r[0], "finding": r[1], "count": r[2], "last_seen": r[3]} for r in rows]


def markdown(gaps: list[dict[str, Any]]) -> str:
    if not gaps:
        return "No gaps flagged since the agent started reading releases."
    lines = ["| Gap | Times | Last seen |", "|---|---|---|"]
    lines += [f"| {g['finding']} | {g['count']} | {g['last_seen']:%Y-%m-%d} |" for g in gaps]
    return "\n".join(lines)


def main() -> int:
    try:
        with psycopg.connect(database_url()) as conn:
            print(markdown(read_gaps(conn)))
    except (GapsError, psycopg.OperationalError) as exc:
        print(f"can't read gaps: {str(exc).splitlines()[0]}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
