"""
Audit log for agentmemory-mcp.

Every memory read/write and every permission check gets recorded here,
timestamped. This is what makes the system debuggable and trustworthy -
you can always answer "what did this agent do, and under what rules"
after the fact.

Also exposes a coverage manifest: a summary of which actions have been
governed by an explicit policy rule vs. fell through to a default, so a
developer can see at a glance where their policy has gaps.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class AuditEntry:
    id: int
    agent_id: str
    op_type: str      # "remember" | "recall" | "forget" | "permission_check"
    detail: dict[str, Any]
    allowed: bool | None  # only meaningful for permission_check entries
    timestamp: float


class AuditLog:
    """
    Takes a `get_conn` callable rather than a fixed connection, so it works
    correctly with MemoryStore's thread-local connections (each thread gets
    its own sqlite3.Connection to the same file).
    """

    def __init__(self, get_conn: Callable[[], sqlite3.Connection], owner: Any = None):
        self._get_conn = get_conn
        self._init_schema()

    def _init_schema(self) -> None:
        conn = self._get_conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id   TEXT NOT NULL,
                op_type    TEXT NOT NULL,
                detail     TEXT NOT NULL,
                allowed    INTEGER,
                timestamp  REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_audit_agent_time
                ON audit_log(agent_id, timestamp);
            """
        )
        conn.commit()

    def log(self, agent_id: str, op_type: str, detail: dict[str, Any], allowed: bool | None = None) -> None:
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO audit_log (agent_id, op_type, detail, allowed, timestamp) VALUES (?, ?, ?, ?, ?)",
            (agent_id, op_type, json.dumps(detail), allowed, time.time()),
        )
        conn.commit()

    def recent(self, agent_id: str, limit: int = 50) -> list[AuditEntry]:
        rows = self._get_conn().execute(
            "SELECT * FROM audit_log WHERE agent_id = ? ORDER BY timestamp DESC LIMIT ?",
            (agent_id, limit),
        ).fetchall()
        return [
            AuditEntry(
                id=r["id"], agent_id=r["agent_id"], op_type=r["op_type"],
                detail=json.loads(r["detail"]), allowed=bool(r["allowed"]) if r["allowed"] is not None else None,
                timestamp=r["timestamp"],
            )
            for r in rows
        ]

    def coverage_manifest(self, agent_id: str) -> dict[str, Any]:
        """
        Summarize what's actually been exercised for this agent: which
        actions have been checked at least once, and the allow/deny split.
        This is deliberately about what HAS happened, not a claim about
        overall safety - see project discussion on avoiding misleading
        eval/coverage claims.
        """
        rows = self._get_conn().execute(
            """
            SELECT detail, allowed FROM audit_log
            WHERE agent_id = ? AND op_type = 'permission_check'
            """,
            (agent_id,),
        ).fetchall()

        by_action: dict[str, dict[str, int]] = {}
        for r in rows:
            action = json.loads(r["detail"]).get("action", "unknown")
            bucket = by_action.setdefault(action, {"allowed": 0, "denied": 0})
            bucket["allowed" if r["allowed"] else "denied"] += 1

        return {
            "agent_id": agent_id,
            "actions_checked": list(by_action.keys()),
            "counts_by_action": by_action,
            "total_permission_checks": len(rows),
            "note": "This reflects only actions actually attempted and checked - "
                    "it is not a claim that all possible actions are governed.",
        }
