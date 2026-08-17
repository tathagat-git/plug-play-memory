"""
CLI for agentmemory-mcp.

Implements the quickstart flow from the design discussion:

    agentmemory init my-agent     # scaffold a project directory
    agentmemory serve             # run the MCP server (stdio transport)
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

TEMPLATE_CONFIG = """\
# agentmemory-mcp config
db_path: memory.db
policy_dir: policies
"""


def cmd_init(args: argparse.Namespace) -> None:
    project_dir = Path(args.name)
    project_dir.mkdir(parents=True, exist_ok=True)
    (project_dir / "policies").mkdir(exist_ok=True)

    config_path = project_dir / "config.yaml"
    if not config_path.exists():
        config_path.write_text(TEMPLATE_CONFIG)

    # Copy the default policy pair (rego + yaml fallback) into the new project.
    package_policies = Path(__file__).parent.parent / "policies"
    for fname in ("default.rego", "default.yaml"):
        src = package_policies / fname
        dst = project_dir / "policies" / fname
        if src.exists() and not dst.exists():
            shutil.copy(src, dst)

    print(f"Initialized agentmemory project in ./{project_dir}/")
    print(f"  {project_dir}/config.yaml")
    print(f"  {project_dir}/policies/default.rego  (used if OPA is installed)")
    print(f"  {project_dir}/policies/default.yaml  (used otherwise)")
    print()
    print(f"Next: cd {project_dir} && agentmemory serve")


def cmd_serve(args: argparse.Namespace) -> None:
    import asyncio
    from agentmemory.server import run as server_run

    sys.argv = ["agentmemory-server", "--db", args.db, "--policies", args.policies]
    asyncio.run(server_run())


def main() -> None:
    parser = argparse.ArgumentParser(prog="agentmemory")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Scaffold a new agentmemory project.")
    p_init.add_argument("name", help="Project directory name.")
    p_init.set_defaults(func=cmd_init)

    p_serve = sub.add_parser("serve", help="Run the MCP server (stdio transport).")
    p_serve.add_argument("--db", default="memory.db")
    p_serve.add_argument("--policies", default="policies")
    p_serve.set_defaults(func=cmd_serve)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
