"""
Policy engine for agentmemory-mcp.

This is the hard enforcement gate discussed in the design: permission
checks happen HERE, outside the LLM, as code - not as a prompt instruction
the model can be talked out of.

Two backends:

  1. OPA (preferred, production): if the `opa` binary is on PATH, policies
     are real Rego files evaluated by the actual Open Policy Agent engine.
  2. Fallback (pure Python): a small, documented subset evaluator so the
     project runs with zero extra binaries for local dev / quick starts.
     It intentionally supports only simple `allow { ... }` rules - anything
     more complex should push you toward installing real OPA.

Every check - allowed or denied - is expected to be logged by the caller
(see audit.py). This module only decides; it does not log.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class PolicyDecision:
    allowed: bool
    reason: str
    backend: str  # "opa" | "fallback"


class PolicyEngine:
    def __init__(self, policy_dir: str | Path):
        self.policy_dir = Path(policy_dir)
        self._opa_path = shutil.which("opa")

    @property
    def backend(self) -> str:
        return "opa" if self._opa_path else "fallback"

    def check(self, agent_id: str, action: str, context: dict[str, Any] | None = None) -> PolicyDecision:
        context = context or {}
        policy_file = self._resolve_policy_file(agent_id)
        input_doc = {"agent_id": agent_id, "action": action, **context}

        if self._opa_path and policy_file.suffix == ".rego":
            return self._check_with_opa(policy_file, input_doc)
        return self._check_with_fallback(policy_file, input_doc)

    def _resolve_policy_file(self, agent_id: str) -> Path:
        """Per-agent policy file if one exists, otherwise the default policy."""
        per_agent = self.policy_dir / f"{agent_id}.rego"
        if per_agent.exists():
            return per_agent
        return self.policy_dir / "default.rego"

    # -- OPA backend ---------------------------------------------------------

    def _check_with_opa(self, policy_file: Path, input_doc: dict[str, Any]) -> PolicyDecision:
        try:
            result = subprocess.run(
                [
                    self._opa_path, "eval",
                    "--data", str(policy_file),
                    "--input", "/dev/stdin",
                    "--format", "json",
                    "data.agent.permissions.allow",
                ],
                input=json.dumps(input_doc),
                capture_output=True,
                text=True,
                timeout=5,
            )
            parsed = json.loads(result.stdout)
            allowed = bool(parsed["result"][0]["expressions"][0]["value"])
            return PolicyDecision(allowed=allowed, reason="opa rego evaluation", backend="opa")
        except Exception as e:  # noqa: BLE001 - fail closed on any engine error
            return PolicyDecision(allowed=False, reason=f"opa evaluation error: {e}", backend="opa")

    # -- Fallback backend ------------------------------------------------------

    def _check_with_fallback(self, policy_file: Path, input_doc: dict[str, Any]) -> PolicyDecision:
        """
        Supports a tiny YAML rule format instead of Rego, so v1 works with
        zero extra binaries. Rule file looks like:

            default: deny
            rules:
              - action: read_calendar
                allow: true
              - action: send_email
                allow: true
                requires: [approved_by_user]

        `requires` lists context keys that must be truthy in the input for
        the rule to grant allow.
        """
        yaml_file = policy_file.with_suffix(".yaml")
        if not yaml_file.exists():
            return PolicyDecision(allowed=False, reason="no policy file found; failing closed", backend="fallback")

        import yaml
        spec = yaml.safe_load(yaml_file.read_text())
        default_allow = spec.get("default", "deny") == "allow"

        for rule in spec.get("rules", []):
            if rule.get("action") != input_doc.get("action"):
                continue
            requires = rule.get("requires", [])
            if all(input_doc.get(field_) for field_ in requires):
                allowed = bool(rule.get("allow", False))
                return PolicyDecision(allowed=allowed, reason=f"matched rule for action={rule['action']}", backend="fallback")
            else:
                missing = [f for f in requires if not input_doc.get(f)]
                return PolicyDecision(allowed=False, reason=f"missing required context: {missing}", backend="fallback")

        return PolicyDecision(allowed=default_allow, reason="no matching rule; used default", backend="fallback")
