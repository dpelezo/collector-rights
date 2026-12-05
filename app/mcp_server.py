"""The store's tools over MCP, for any MCP client (Claude Desktop, other agents).

Both tools are read-only and say so in their annotations, so a client can call them
without asking. They read the same store, with the same ownership check, as the agent.

    uv run python -m app.mcp_server            # stdio
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from app.store import load_store

READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

server = MCPServer(
    name="brightpath-store",
    instructions="Read-only tools for Brightpath Outfitters orders and store policies.",
)


@server.tool(annotations=READ_ONLY)
def lookup_order(order_id: str, email: str) -> dict[str, Any]:
    """Look up an order. Returns it only if `email` placed it; otherwise found=false."""
    today = datetime.now(UTC).date()
    facts = load_store().lookup_order(order_id, email, today)
    return facts if facts is not None else {"found": False, "order_id": order_id}


@server.tool(annotations=READ_ONLY)
def list_policies() -> list[dict[str, str]]:
    """Every store policy section, with the id to cite it by."""
    return [{"id": p.id, "title": p.title, "text": p.text} for p in load_store().policies]


if __name__ == "__main__":
    server.run()
