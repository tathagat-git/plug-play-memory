# Dependency compatibility notes

## Why `mcp` is pinned to `>=1.20.0,<2.0.0` instead of the newest `2.0.0`

`mcp==2.0.0` pulls in `sse-starlette>=3.0.0`, which itself requires a much newer `starlette`
(observed: `1.3.1`). If you already have FastAPI installed in the same environment - which pins
`starlette<0.39.0` - installing `mcp==2.0.0` will silently upgrade `starlette` and break FastAPI,
along with anything else in the environment pinned to an older `starlette`/`pydantic` (LangChain,
LangGraph, etc. have shown the same symptom).

`mcp` 1.x has a much looser requirement (`sse-starlette>=1.6.1`), but **pip still resolves to the
newest sse-starlette available** unless something pins it - so the mcp version alone doesn't fully
fix this.

## The actual fix: pin `sse-starlette` explicitly

```toml
dependencies = [
    "mcp>=1.20.0,<2.0.0",
    "sse-starlette<3.0.0",
    ...
]
```

Verified (see project history / tests): with this pin, installing `agentmemory-mcp` into an
environment that already has `fastapi==0.115.0` (which needs `starlette<0.39.0`) leaves
`starlette` untouched at its existing version - `pip check` reports no broken requirements, and
the full test suite still passes.

## If you hit a similar conflict later

1. Run `pip check` after installing - it will name the exact conflicting packages.
2. Look at *why* a package upgraded - it's often a transitive dependency (like `sse-starlette`
   here) rather than `mcp` itself. `pip show <package>` shows what requires it.
3. Prefer a **fresh virtual environment per project** over trying to make one shared environment
   host every project's dependencies - this whole class of problem goes away if projects don't
   share a Python environment. See the main README quickstart for the `python -m venv` command.

## If you're on Python 3.10

`mcp` (both 1.x and 2.x) requires Python `>=3.10`, and nothing in this project's own code uses
3.11+-only syntax, so `requires-python = ">=3.10"` in `pyproject.toml` is intentional, not a
placeholder - this project is meant to run on 3.10 through current versions.
