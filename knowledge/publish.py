"""Load the current release from Git into Postgres, where the agent reads it (#128).

Git is the release: `knowledge/published/` and the append-only `knowledge/releases.jsonl`.
Postgres holds a copy of every release loaded, keyed by (release, rule), and a pointer to
the current one. This module has its own connection (KNOWLEDGE_DATABASE_URL, falling
back to DATABASE_URL), never `app.db` (ADR 0001).

- Loading the same release again changes nothing.
- The same release id with different content is refused.
- Reading the release back must give the hash on its release line.
- A rollback line moves the pointer to a release already loaded; nothing is deleted.

    uv run python -m knowledge.publish load
    uv run python -m knowledge.publish status
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from knowledge.blocks import (
    PUBLISHED,
    RELEASES,
    Block,
    Release,
    current,
    load_releases,
    read_blocks,
    release_hash,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_releases (
    id          text PRIMARY KEY,
    hash        text NOT NULL,
    rules       integer NOT NULL,
    supersedes  text REFERENCES knowledge_releases (id),
    pr          integer NOT NULL,
    released_on date NOT NULL,
    loaded_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS knowledge_rules (
    release_id  text NOT NULL REFERENCES knowledge_releases (id),
    rule_id     text NOT NULL,
    kind        text NOT NULL,
    citation    text,
    topics      text[] NOT NULL,
    statement   text NOT NULL,
    block       jsonb NOT NULL,
    PRIMARY KEY (release_id, rule_id)
);
CREATE TABLE IF NOT EXISTS knowledge_current (
    one         boolean PRIMARY KEY DEFAULT true CHECK (one),
    release_id  text NOT NULL REFERENCES knowledge_releases (id),
    set_at      timestamptz NOT NULL DEFAULT now()
);
"""


class PublishError(Exception):
    """A release that can't be loaded as it stands."""


def database_url() -> str:
    url = os.environ.get("KNOWLEDGE_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        raise PublishError("set KNOWLEDGE_DATABASE_URL or DATABASE_URL")
    return url


def read_back(conn: psycopg.Connection[TupleRow], release_id: str) -> list[Block]:
    rows = conn.execute(
        "SELECT block FROM knowledge_rules WHERE release_id = %s ORDER BY rule_id",
        (release_id,),
    ).fetchall()
    return [Block.model_validate(row[0]) for row in rows]


def _insert(conn: psycopg.Connection[TupleRow], line: Release, blocks: list[Block]) -> None:
    conn.execute(
        "INSERT INTO knowledge_releases (id, hash, rules, supersedes, pr, released_on)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (line.id, line.hash, line.rules, line.supersedes, line.pr, line.on),
    )
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO knowledge_rules"
            " (release_id, rule_id, kind, citation, topics, statement, block)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                (
                    line.id,
                    b.id,
                    b.kind.value,
                    b.citation,
                    b.topics,
                    b.statement,
                    Jsonb(b.model_dump(mode="json")),
                )
                for b in blocks
            ],
        )


def load(url: str, releases: list[Release], published: list[Block]) -> tuple[str, str]:
    """Load the current release and point at it. Returns (release id, what happened)."""
    target = current(releases)
    if target is None:
        raise PublishError("no release yet: knowledge/releases.jsonl is empty")
    by_id = {r.id: r for r in releases}
    with psycopg.connect(url) as conn, conn.transaction():
        conn.execute(SCHEMA)
        conn.execute("LOCK TABLE knowledge_releases IN EXCLUSIVE MODE")
        loaded = conn.execute(
            "SELECT hash FROM knowledge_releases WHERE id = %s", (target,)
        ).fetchone()
        line = by_id[target]
        if loaded is not None:
            if loaded[0] != line.hash:
                raise PublishError(f"{target} is already loaded with different content")
            happened = "already loaded"
        elif releases[-1].rollback_to:
            raise PublishError(f"rollback to {target}, which was never loaded")
        else:
            if release_hash(published) != line.hash:
                raise PublishError(f"{target}: the published blocks don't match its hash")
            if line.supersedes:
                supersedes = conn.execute(
                    "SELECT 1 FROM knowledge_releases WHERE id = %s", (line.supersedes,)
                ).fetchone()
                if supersedes is None:
                    raise PublishError(f"{target} supersedes {line.supersedes}, never loaded")
            _insert(conn, line, published)
            happened = "loaded"
        if release_hash(read_back(conn, target)) != line.hash:
            raise PublishError(f"{target}: reading back gives a different hash")
        conn.execute(
            "INSERT INTO knowledge_current (one, release_id) VALUES (true, %s)"
            " ON CONFLICT (one) DO UPDATE SET release_id = EXCLUDED.release_id, set_at = now()",
            (target,),
        )
    return target, happened


def status(url: str) -> dict[str, Any]:
    with psycopg.connect(url) as conn:
        conn.execute(SCHEMA)
        row = conn.execute(
            "SELECT c.release_id, r.rules, r.hash FROM knowledge_current c"
            " JOIN knowledge_releases r ON r.id = c.release_id"
        ).fetchone()
        count = conn.execute("SELECT count(*) AS n FROM knowledge_releases").fetchone()
    now = {"release_id": row[0], "rules": row[1], "hash": row[2]} if row else None
    return {"current": now, "releases": count[0] if count else 0}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m knowledge.publish")
    parser.add_argument("command", choices=["load", "status"])
    parser.add_argument("--releases", type=Path, default=RELEASES)
    parser.add_argument("--published", type=Path, default=PUBLISHED)
    args = parser.parse_args(argv)
    try:
        url = database_url()
        if args.command == "status":
            print(json.dumps(status(url), default=str))
            return 0
        target, happened = load(url, load_releases(args.releases), read_blocks(args.published))
    except PublishError as exc:
        print(f"not published: {exc}")
        return 1
    except psycopg.OperationalError as exc:
        print(f"not published: can't reach the database ({str(exc).splitlines()[0]})")
        return 1
    print(f"{target}: {happened}; current release is {target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
