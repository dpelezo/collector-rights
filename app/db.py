"""Postgres: one connection pool for the life of the process.

The rules here come from bugs we hit in helpdesk-copilot (docs/traps.md, traps 3 and 4):

- Connections are checked before use and recycled before a host drops idle ones, so the
  first request after a quiet hour doesn't fail on a dead connection.
- The pool is opened once at startup and closed once at shutdown, by the app's lifespan.
  It is never held in a local `AsyncExitStack` that closes when startup returns (the
  `PoolClosed` bug).
- Connections use autocommit, no prepared statements and dict rows, which is what
  LangGraph's Postgres checkpointer requires.
"""

from __future__ import annotations

import logging
import os

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from app.hooks import Recipe
from app.runtime import Runtime

logger = logging.getLogger(__name__)

# Recycle well before the 5 to 10 minutes after which common hosts drop idle connections.
MAX_IDLE_SECONDS = 240.0
MAX_LIFETIME_SECONDS = 1800.0
OPEN_TIMEOUT_SECONDS = 30.0

type Pool = AsyncConnectionPool[AsyncConnection[DictRow]]


def database_url() -> str | None:
    """The Postgres URL from `DATABASE_URL`, or None when the app runs without a database."""
    return os.environ.get("DATABASE_URL") or None


async def check_connection(conn: AsyncConnection[DictRow]) -> None:
    """Run before a connection is handed out, so the pool replaces a dead one first."""
    await conn.execute("SELECT 1")


def make_pool(url: str, max_size: int = 5) -> Pool:
    """A closed pool; open it with `await pool.open(wait=True)` in the lifespan."""
    return AsyncConnectionPool(
        url,
        connection_class=AsyncConnection[DictRow],
        min_size=1,
        max_size=max_size,
        open=False,
        check=check_connection,
        max_idle=MAX_IDLE_SECONDS,
        max_lifetime=MAX_LIFETIME_SECONDS,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )


class PostgresRecipe(Recipe):
    """Opens the pool and LangGraph's checkpointer when `DATABASE_URL` is set (#3)."""

    name = "postgres"

    async def warm_up(self, runtime: Runtime) -> None:
        url = database_url()
        if url is None:
            logger.warning("DATABASE_URL is not set: running without a checkpointer")
            return
        pool = make_pool(url)
        runtime.pool = pool
        await pool.open(wait=True, timeout=OPEN_TIMEOUT_SECONDS)
        checkpointer = AsyncPostgresSaver(pool)  # pyright: ignore[reportArgumentType]
        await checkpointer.setup()
        runtime.checkpointer = checkpointer

    async def shut_down(self, runtime: Runtime) -> None:
        pool = runtime.pool
        if isinstance(pool, AsyncConnectionPool):
            await pool.close()


RECIPE = PostgresRecipe()
