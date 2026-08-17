# agentmemory-mcp

A self-hosted, model-agnostic **memory and permission server** for AI agents, speaking [MCP](https://modelcontextprotocol.io).

Plug it into any agent — GPT-4, Claude, Llama, whatever you're running today or switch to tomorrow — and it gets:

- **Persistent memory** that survives a model swap (core / recall / archival tiers)
- **Hard-enforced permissions**, checked outside the model, not just requested in a prompt
- **A full audit trail** of every memory operation and every permission decision
- **One portable SQLite file** — no external database server to run

## Why this exists

Most agent frameworks bake memory and permissions into the model call itself — a system prompt that says
"remember X" and "don't do Y without asking." That's fragile: it doesn't scale as memory grows, it's not
actually enforced (the model can be argued out of it), and it doesn't survive switching from one model
provider to another.

`agentmemory-mcp` moves memory and permissions into a separate layer your agent talks to over MCP. The model
becomes swappable. The memory and the rules don't move.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design rationale.

## Quickstart

```bash
pip install -e .          # from a clone of this repo, for now
agentmemory init my-agent
cd my-agent
agentmemory serve --db memory.db --policies policies
```

This starts the MCP server on stdio. Point any MCP-compatible agent at it:

```json
{
  "mcpServers": {
    "agentmemory": {
      "command": "agentmemory",
      "args": ["serve", "--db", "my-agent/memory.db", "--policies", "my-agent/policies"]
    }
  }
}
```

Your agent now has four tools available, regardless of which model is powering it:

```python
remember(agent_id="support-bot", value="User prefers email over chat", tier="core", key="contact_pref")
recall(agent_id="support-bot", query="how does this user like to be contacted", tier="archival")
check_permission(agent_id="support-bot", action="send_email", context={"approved_by_user": True})
forget(agent_id="support-bot", fact_id="...")
```

## Memory tiers

| Tier | Purpose | Storage |
|---|---|---|
| `core` | Small, always-relevant facts (persona, active task, live preferences) | Structured rows, returned in full |
| `recall` | Raw conversation turns, recent window | Structured rows, ordered by recency |
| `archival` | Long-term facts worth keeping indefinitely | Structured rows + vector embeddings (`sqlite-vec`), searched semantically |

Writing to the same `key` twice **supersedes** the old fact instead of appending a duplicate — this avoids
contradictory results the longer an agent runs.

## Permissions

Every action with a real-world side effect should go through `check_permission` before it executes. This is
a hard gate, not a suggestion:

- If the [OPA](https://www.openpolicyagent.org/) binary is on `PATH`, real Rego policies in `policies/*.rego`
  are evaluated.
- Otherwise, a small built-in fallback engine evaluates an equivalent YAML rule format
  (`policies/*.yaml`) — zero extra binaries required to get started.
- **Unrecognized actions default-deny.** The system fails closed, not open.

Per-agent policy overrides: drop a `<agent_id>.rego` / `<agent_id>.yaml` file in the policy directory.

## Audit log and coverage manifest

Every `remember`, `recall`, `forget`, and `check_permission` call is logged with a timestamp. Call
`store.audit.coverage_manifest(agent_id)` to see exactly which actions have actually been exercised and
their allow/deny split — this is deliberately a record of *what happened*, not a claim that everything
is safe. See the honesty note embedded in the manifest itself.

## Project status

Early scaffold — the core loop (storage, policy, audit, MCP server) is implemented and tested. Known
placeholders to swap out before relying on this in production:

- **Embeddings**: the default embedder is a dependency-free hashing placeholder so the project runs fully
  offline out of the box. Pass a real `embed_fn` to `MemoryStore` for genuine semantic recall.
- **Passive/automatic memory filtering**: not yet implemented — currently every `remember()` call is
  explicit. A rule-based filter for passive capture is a planned addition (see `docs/ARCHITECTURE.md`).

## Development

```bash
pip install -e ".[dev]"
pytest tests/ -v
```

## License

Apache-2.0
