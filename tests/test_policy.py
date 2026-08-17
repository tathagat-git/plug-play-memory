import os
import tempfile

import pytest

from agentmemory.policy import PolicyEngine
from agentmemory.storage import MemoryStore

POLICY_DIR = os.path.join(os.path.dirname(__file__), "..", "policies")


@pytest.fixture
def policy():
    return PolicyEngine(POLICY_DIR)


@pytest.fixture
def store():
    path = tempfile.mktemp(suffix=".db")
    s = MemoryStore(path)
    yield s
    s.close()
    if os.path.exists(path):
        os.remove(path)


def test_read_only_action_allowed(policy):
    decision = policy.check("agent-1", "read_calendar")
    assert decision.allowed is True


def test_side_effect_action_denied_without_approval(policy):
    decision = policy.check("agent-1", "send_email")
    assert decision.allowed is False


def test_side_effect_action_allowed_with_approval(policy):
    decision = policy.check("agent-1", "send_email", {"approved_by_user": True})
    assert decision.allowed is True


def test_unknown_action_fails_closed(policy):
    decision = policy.check("agent-1", "delete_production_database")
    assert decision.allowed is False, "unrecognized actions must default-deny, not default-allow"


def test_coverage_manifest_reflects_checked_actions(store, policy):
    for action, ctx in [("read_calendar", {}), ("send_email", {}), ("send_email", {"approved_by_user": True})]:
        decision = policy.check("agent-1", action, ctx)
        store.audit.log("agent-1", "permission_check", {"action": action, "context": ctx}, allowed=decision.allowed)

    manifest = store.audit.coverage_manifest("agent-1")
    assert manifest["total_permission_checks"] == 3
    assert set(manifest["actions_checked"]) == {"read_calendar", "send_email"}
    assert manifest["counts_by_action"]["send_email"] == {"allowed": 1, "denied": 1}
