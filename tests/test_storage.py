import os
import tempfile

import pytest

from agentmemory.storage import MemoryStore


@pytest.fixture
def store():
    path = tempfile.mktemp(suffix=".db")
    s = MemoryStore(path)
    yield s
    s.close()
    if os.path.exists(path):
        os.remove(path)


def test_core_memory_roundtrip(store):
    store.remember("agent-1", "User prefers formal tone", tier="core", key="tone")
    core = store.get_core("agent-1")
    assert len(core) == 1
    assert core[0].value == "User prefers formal tone"


def test_update_not_append_on_same_key(store):
    store.remember("agent-1", "User prefers formal tone", tier="core", key="tone")
    store.remember("agent-1", "User prefers casual tone", tier="core", key="tone")
    core = store.get_core("agent-1")
    assert len(core) == 1, "same key should supersede, not accumulate"
    assert core[0].value == "User prefers casual tone"


def test_recall_recent_orders_newest_first(store):
    store.remember("agent-1", "first turn", tier="recall")
    store.remember("agent-1", "second turn", tier="recall")
    recent = store.recall_recent("agent-1", limit=10)
    assert recent[0].value == "second turn"
    assert recent[1].value == "first turn"


def test_archival_semantic_recall_returns_results(store):
    store.remember("agent-1", "User works on the website redesign project", tier="archival")
    store.remember("agent-1", "User mentioned they like hiking on weekends", tier="archival")
    results = store.recall_semantic("agent-1", "what project is the user working on", k=2)
    assert len(results) == 2


def test_forget_removes_fact(store):
    fact = store.remember("agent-1", "temporary note", tier="archival")
    assert store.forget("agent-1", fact.id) is True
    assert store.recall_semantic("agent-1", "temporary note", k=5) == []


def test_forget_missing_fact_returns_false(store):
    assert store.forget("agent-1", "does-not-exist") is False


def test_multi_tenant_isolation(store):
    store.remember("agent-1", "agent 1's secret", tier="core", key="secret")
    store.remember("agent-2", "agent 2's secret", tier="core", key="secret")
    assert [f.value for f in store.get_core("agent-1")] == ["agent 1's secret"]
    assert [f.value for f in store.get_core("agent-2")] == ["agent 2's secret"]


def test_remember_writes_audit_entry(store):
    store.remember("agent-1", "some fact", tier="archival")
    entries = store.audit.recent("agent-1", limit=10)
    assert any(e.op_type == "remember" for e in entries)
