"""
Storage layer for agentmemory-mcp.

Implements three memory tiers on a single portable SQLite file:

  - core:     small, always-relevant facts (persona, active task, live preferences)
  - recall:   raw conversation turns, kept for a limited window, searchable
  - archival: long-term facts, embedded and searched via sqlite-vec (semantic recall)

Design choices (see project discussion for the reasoning):
  - One file, self-hosted. No external DB server required.
  - Structured facts and vectors live together so a dev can back up / move
    one file and get both.
  - Every write also appends to the audit_log table (see audit.py), so
    nothing happens invisibly.
  - Facts are updated-not-appended when a new fact supersedes an old one on
    the same (agent_id, key), to avoid contradictory recall results over time.
  - Connections are thread-local: MCP tool handlers can run in a worker
    thread pool, and a single sqlite3.Connection isn't safe to share across
    threads. Each thread gets its own connection to the same file instead.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import sqlite_vec

from agentmemory.audit import AuditLog

EMBEDDING_DIM = 256  # dimension of the default local embedder; override if you plug in a real model


# ---------------------------------------------------------------------------
# Embeddings: pluggable, defaults to a network-free local hashing embedder.
# ---------------------------------------------------------------------------

def default_embedder(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """
    A deterministic, dependency-free embedding using the hashing trick.

    This is NOT a semantic embedding model - it's a placeholder so the
    project runs fully offline out of the box. For real semantic recall,
    swap in a real embedder (OpenAI, a local sentence-transformers model,
    etc.) by passing `embed_fn=` to MemoryStore.
    """
    vec = [0.0] * dim
    for token in text.lower().split():
        h = hash(token)
        vec[h % dim] += 1.0
    norm = sum(v * v for v in vec) ** 0.5 or 1.0
    return [v / norm for v in vec]


EmbedFn = Callable[[str], list[float]]


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Fact:
    id: str
    agent_id: str
    tier: str            # "core" | "recall" | "archival"
    key: str | None      # e.g. "contact_preference" - used for update-not-append
    value: str
    importance: str      # "low" | "normal" | "high"
    ttl_seconds: int | None
    created_at: float
    updated_at: float
    superseded: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


class MemoryStore:
    """
    Owns one SQLite file (facts + embeddings + audit log) for one server
    instance. Multi-tenant: every operation is scoped by agent_id.
    """

    def __init__(self, db_path: str | Path, embed_fn: EmbedFn | None = None, embedding_dim: int = EMBEDDING_DIM):
        self.db_path = str(db_path)
        self.embed_fn = embed_fn or default_embedder
        self.embedding_dim = embedding_dim
        self._local = threading.local()
        self._init_schema()
        self.audit = AuditLog(self._get_conn_for_thread, self)

    # -- connection management -----------------------------------------------

    def _new_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.row_factory = sqlite3.Row
        return conn

    def _get_conn_for_thread(self) -> sqlite3.Connection:
        """Returns this thread's own connection, opening one on first use."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._new_connection()
            self._local.conn = conn
        return conn

    @property
    def _conn(self) -> sqlite3.Connection:
        return self._get_conn_for_thread()

    def _init_schema(self) -> None:
        conn = self._get_conn_for_thread()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS facts (
                id           TEXT PRIMARY KEY,
                agent_id     TEXT NOT NULL,
                tier         TEXT NOT NULL,
                key          TEXT,
                value        TEXT NOT NULL,
                importance   TEXT NOT NULL DEFAULT 'normal',
                ttl_seconds  INTEGER,
                created_at   REAL NOT NULL,
                updated_at   REAL NOT NULL,
                superseded   INTEGER NOT NULL DEFAULT 0,
                metadata     TEXT NOT NULL DEFAULT '{}'
            );

            CREATE INDEX IF NOT EXISTS idx_facts_agent_tier
                ON facts(agent_id, tier, superseded);

            CREATE INDEX IF NOT EXISTS idx_facts_agent_key
                ON facts(agent_id, key, superseded);
            """
        )
        # Vector table for archival semantic search (separate, since vec0
        # virtual tables have restrictions on mixed column types).
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE IF NOT EXISTS fact_embeddings USING vec0(
                fact_id TEXT PRIMARY KEY,
                embedding FLOAT[{self.embedding_dim}]
            );
            """
        )
        conn.commit()

    # -- writes ------------------------------------------------------------

    def remember(
        self,
        agent_id: str,
        value: str,
        tier: str = "archival",
        key: str | None = None,
        importance: str = "normal",
        ttl_seconds: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Fact:
        """
        Store a fact. If `key` is given and an active (non-superseded) fact
        with the same (agent_id, key) exists, it is marked superseded
        instead of leaving two contradictory facts active - this is the
        update-not-append rule from the design discussion.
        """
        conn = self._conn
        now = time.time()
        if key:
            conn.execute(
                "UPDATE facts SET superseded = 1 WHERE agent_id = ? AND key = ? AND superseded = 0",
                (agent_id, key),
            )

        fact = Fact(
            id=str(uuid.uuid4()),
            agent_id=agent_id,
            tier=tier,
            key=key,
            value=value,
            importance=importance,
            ttl_seconds=ttl_seconds,
            created_at=now,
            updated_at=now,
            metadata=metadata or {},
        )
        conn.execute(
            """
            INSERT INTO facts (id, agent_id, tier, key, value, importance, ttl_seconds,
                                created_at, updated_at, superseded, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                fact.id, fact.agent_id, fact.tier, fact.key, fact.value,
                fact.importance, fact.ttl_seconds, fact.created_at, fact.updated_at,
                json.dumps(fact.metadata),
            ),
        )

        if tier == "archival":
            embedding = self.embed_fn(value)
            conn.execute(
                "INSERT INTO fact_embeddings (fact_id, embedding) VALUES (?, ?)",
                (fact.id, sqlite_vec.serialize_float32(embedding)),
            )

        conn.commit()
        self.audit.log(agent_id, "remember", {"fact_id": fact.id, "tier": tier, "key": key})
        return fact

    def forget(self, agent_id: str, fact_id: str) -> bool:
        """Hard-delete a fact and its embedding. Returns True if a row was removed."""
        conn = self._conn
        cur = conn.execute(
            "DELETE FROM facts WHERE agent_id = ? AND id = ?", (agent_id, fact_id)
        )
        conn.execute("DELETE FROM fact_embeddings WHERE fact_id = ?", (fact_id,))
        conn.commit()
        removed = cur.rowcount > 0
        self.audit.log(agent_id, "forget", {"fact_id": fact_id, "removed": removed})
        return removed

    # -- reads ---------------------------------------------------------------

    def get_core(self, agent_id: str) -> list[Fact]:
        """Core memory: small, always-relevant, returned in full (no search)."""
        return self._active_facts(agent_id, tier="core")

    def recall_recent(self, agent_id: str, limit: int = 20) -> list[Fact]:
        """Recall tier: most recent raw entries, newest first."""
        rows = self._conn.execute(
            """
            SELECT * FROM facts
            WHERE agent_id = ? AND tier = 'recall' AND superseded = 0
            ORDER BY created_at DESC LIMIT ?
            """,
            (agent_id, limit),
        ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def recall_semantic(self, agent_id: str, query: str, k: int = 5) -> list[Fact]:
        """Archival tier: semantic similarity search over long-term facts."""
        query_embedding = self.embed_fn(query)
        rows = self._conn.execute(
            """
            SELECT f.* FROM fact_embeddings e
            JOIN facts f ON f.id = e.fact_id
            WHERE e.embedding MATCH ? AND k = ?
              AND f.agent_id = ? AND f.superseded = 0
            ORDER BY distance
            """,
            (sqlite_vec.serialize_float32(query_embedding), k, agent_id),
        ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    def _active_facts(self, agent_id: str, tier: str) -> list[Fact]:
        rows = self._conn.execute(
            "SELECT * FROM facts WHERE agent_id = ? AND tier = ? AND superseded = 0 ORDER BY updated_at DESC",
            (agent_id, tier),
        ).fetchall()
        return [self._row_to_fact(r) for r in rows]

    @staticmethod
    def _row_to_fact(row: sqlite3.Row) -> Fact:
        return Fact(
            id=row["id"], agent_id=row["agent_id"], tier=row["tier"], key=row["key"],
            value=row["value"], importance=row["importance"], ttl_seconds=row["ttl_seconds"],
            created_at=row["created_at"], updated_at=row["updated_at"],
            superseded=bool(row["superseded"]), metadata=json.loads(row["metadata"]),
        )

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
