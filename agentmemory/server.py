"""
MCP server for agentmemory-mcp.

Exposes the whole system - memory tiers, policy engine, audit log - as a
small set of MCP tools any agent (regardless of underlying model) can call:

    remember(agent_id, value, tier, key, importance, ttl_seconds)
    recall(agent_id, query, tier, limit)
    check_permission(agent_id, action, context)
    forget(agent_id, fact_id)

This is the "USB port" from the design discussion: the interface stays the
same no matter which model is plugged into the agent on the other side.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

try:
    # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _MCPServerClass
except ImportError:
    # mcp 1.x - same API, different name/location
    from mcp.server.fastmcp import FastMCP as _MCPServerClass

from agentmemory.storage import MemoryStore
from agentmemory.policy import PolicyEngine


def build_server(db_path: str, policy_dir: str) -> _MCPServerClass:
    store = MemoryStore(db_path)
    policy = PolicyEngine(policy_dir)
    try:
        server = _MCPServerClass("agentmemory-mcp", version="0.1.0")
    except TypeError:
        server = _MCPServerClass("agentmemory-mcp")

    @server.tool(description=(
        "Store a fact for an agent. Use tier='core' for small always-visible facts, "
        "'archival' for long-term facts to be searched later, 'recall' for raw conversation turns."
    ))
    def remember(
        agent_id: str,
        value: str,
        tier: str = "archival",
        key: str | None = None,
        importance: str = "normal",
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        fact = store.remember(
            agent_id=agent_id, value=value, tier=tier, key=key,
            importance=importance, ttl_seconds=ttl_seconds,
        )
        return {"stored": True, "fact_id": fact.id}

    @server.tool(description=(
        "Retrieve relevant memory for an agent. Returns core memory plus either recent "
        "conversation turns or a semantic search over archival facts, depending on tier."
    ))
    def recall(
        agent_id: str,
        query: str = "",
        tier: str = "archival",
        limit: int = 5,
    ) -> dict[str, Any]:
        core = [f.value for f in store.get_core(agent_id)]
        if tier == "recall":
            results = [f.value for f in store.recall_recent(agent_id, limit=limit)]
        elif tier == "archival":
            results = [f.value for f in store.recall_semantic(agent_id, query, k=limit)]
        else:
            results = core
        store.audit.log(agent_id, "recall", {"tier": tier, "query": query})
        return {"core": core, "results": results}

    @server.tool(description=(
        "Check whether an action is allowed for an agent, before executing it. "
        "This is a hard enforcement gate, not a suggestion - always call this before "
        "any action with a real-world side effect."
    ))
    def check_permission(
        agent_id: str,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context = context or {}
        decision = policy.check(agent_id, action, context)
        store.audit.log(
            agent_id, "permission_check",
            {"action": action, "context": context, "backend": decision.backend, "reason": decision.reason},
            allowed=decision.allowed,
        )
        return {"allowed": decision.allowed, "reason": decision.reason, "backend": decision.backend}

    @server.tool(description="Permanently delete a specific stored fact by id.")
    def forget(agent_id: str, fact_id: str) -> dict[str, Any]:
        removed = store.forget(agent_id, fact_id)
        return {"removed": removed}

    return server


async def run() -> None:
    parser = argparse.ArgumentParser(description="Run the agentmemory MCP server (stdio transport).")
    parser.add_argument("--db", default="memory.db", help="Path to the SQLite memory file.")
    parser.add_argument("--policies", default="policies", help="Path to the policy directory.")
    args = parser.parse_args()

    Path(args.policies).mkdir(parents=True, exist_ok=True)
    server = build_server(args.db, args.policies)
    await server.run_stdio_async()


def main() -> None:
    import asyncio
    asyncio.run(run())


if __name__ == "__main__":
    main()
