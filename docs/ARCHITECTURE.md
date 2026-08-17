# Architecture

## The problem

Agent memory and permissions are usually coupled to whichever model/provider the agent currently runs on.
Switch providers (GPT-4 → Claude → a local Llama) and continuity breaks:

- **Context windows** differ in size between models, so raw chat history gets truncated or reinterpreted.
- **Embeddings are model-specific** — vectors created by one embedding model usually aren't meaningfully
  searchable by another, so long-term memory silently degrades even though nothing was technically deleted.
- **Permission rules** expressed only as system-prompt instructions are *requests*, not *enforcement* — a
  weaker or differently-tuned model may follow them less reliably, and nothing catches that until something
  goes wrong.

A system prompt can carry a *little* memory. It can't carry *reliable, enforced, scalable* memory and rules.

## The fix: a layer outside the model

```
Agent (any model, via MCP)
        |
        v
Memory + permission server   <- this project
        |
        v
  memory tiers | policy engine | audit log
```

The model becomes swappable. The memory and the rules live in a separate process the agent talks to over
MCP, and stay put regardless of which model is currently plugged in.

## Memory design

Three tiers, borrowed from the vocabulary established by Letta/MemGPT since it's become fairly standard in
this space:

- **Core** — small, always-injected facts. Cheap to keep in full; no search needed.
- **Recall** — recent raw conversation turns, kept for a limited window, retrieved by recency.
- **Archival** — the long-term store. Facts are embedded and searched semantically via `sqlite-vec`.

All three live in **one SQLite file** rather than a separate vector database server, for two reasons:

1. **Self-hosting simplicity.** A developer running this shouldn't need to stand up Postgres/Docker/a
   dedicated vector DB just to try it. `sqlite-vec` gives real semantic search as an embedded extension.
2. **Security.** Data never leaves the user's machine/disk unless they explicitly configure otherwise. No
   extra network-exposed service to secure.

**Update-not-append**: writing a fact with a `key` that matches an existing active fact marks the old one
`superseded` rather than leaving both active. Without this, `recall()` eventually returns contradictory
results as memory grows (e.g. two different stated tone preferences, both "current").

**What decides what gets remembered**: v1 uses **explicit-only** capture (the agent/developer calls
`remember()` deliberately) rather than automatic LLM-judged filtering. This was a deliberate scope decision:
automatic filtering is a real feature (see "Planned: passive memory filtering" below) but introduces both
cost (an extra model call per turn) and a new prompt-injection surface — the filtering judge itself becomes
attackable. Ship the predictable version first.

## Permission design

A **policy engine**, not a prompt instruction. `check_permission(agent_id, action, context)` is meant to be
called before any action with a real side effect, and is evaluated by code outside the LLM entirely.

Two backends, selected automatically:

- **OPA** (preferred): real Rego policies, evaluated by the actual Open Policy Agent binary if it's on
  `PATH`. Full expressiveness (numeric conditions, nested logic, etc.)
- **Fallback**: a small pure-Python evaluator reading an equivalent YAML rule format, so the project works
  with zero extra binaries for local dev / quick starts. Intentionally limited to simple `action` + `requires`
  matching — anything more complex should push a developer toward installing real OPA.

**Default-deny, fails closed**: an action with no matching rule is denied, not allowed. An engine error
(e.g. OPA subprocess failure) also denies rather than allows. Silent-open is the failure mode that actually
hurts people; silent-closed just means an action doesn't happen until someone notices and adds a rule.

## Audit and coverage manifest

Every operation — `remember`, `recall`, `forget`, `permission_check` — is logged with a timestamp. Two
reasons this is structural rather than optional:

1. **Debuggability.** "What did this agent actually do, and under what rules" should always be answerable.
2. **Avoiding misleading claims.** Early in design we discussed the risk of a scoped-down eval/test giving
   false confidence — a "94% safe" number that only reflects the ten things you happened to test. The
   `coverage_manifest()` method is the mitigation: it reports what was *actually checked* for an agent, not
   a claim about overall safety. Any dashboard built on top of this should surface that distinction, not
   collapse it into a single score.

## Multi-tenancy

One running server instance can host many agents. Every table is scoped by `agent_id`; policies can be
overridden per-agent by dropping a `<agent_id>.rego` / `<agent_id>.yaml` file into the policy directory. This
was a deliberate v1 decision (over "one server instance per project") since the project is meant to be
self-hosted by other developers, potentially running several agents against one instance.

## Thread safety

MCP tool handlers may run in a worker thread pool rather than the thread that opened the database
connection. `MemoryStore` uses **thread-local connections** (each thread gets its own `sqlite3.Connection`
to the same file) rather than a single shared connection guarded by a lock, since SQLite connections aren't
safe to share across threads and per-thread connections avoid serializing every call through one lock.

## Where this differs from existing projects

| | Letta/MemGPT | Mem0 | This project |
|---|---|---|---|
| Tiered memory | Yes, deep focus | Partial | Yes (same vocabulary) |
| Framework-agnostic | No — you run inside their runtime | Yes | Yes, via MCP |
| Hard-enforced permissions | Not a focus | Not a focus | **Yes — OPA gate** |
| Audit + coverage transparency | Not a focus | Not a focus | **Yes** |
| Self-hosted, zero external infra | No (Postgres + Docker) | Depends | **Yes — one SQLite file** |

The differentiation isn't "better memory" — Letta's memory tiering is more mature. It's **memory and
permissions treated as one governed system**, which neither existing project does.

## Known placeholders / planned work

- **Default embedder is a hashing placeholder**, not a real semantic embedding model, so the project has
  zero network dependencies out of the box. Swap in a real embedder via `MemoryStore(embed_fn=...)`.
- **Passive memory filtering** (rule-based, then optionally LLM-judged) is designed but not yet
  implemented — v1 requires explicit `remember()` calls.
- **TTL expiry** is stored per-fact (`ttl_seconds`) but not yet actively swept/enforced by a background job.
- **Dashboard** (web UI over the audit log and coverage manifest) is not yet built — this scaffold is the
  SDK/server layer only.
