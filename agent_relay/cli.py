"""Command-line entry points for setup, MCP, and the local dashboard."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .setup import PROJECT_FILE, init_project, install_agent
from .storage import DEFAULT_CONTEXT_LIMIT, RelayError, Store


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-relay", description="Local mailbox for coding agents")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("init", help="Register a project folder")
    setup.add_argument("folder", type=Path, nargs="?", default=Path.cwd())
    setup.add_argument("--name")
    add = commands.add_parser("add-agent", help="Register an agent and install its project setup")
    add.add_argument("folder", type=Path)
    add.add_argument("name")
    add.add_argument("--client", choices=("codex", "claude", "cursor", "opencode", "custom"), required=True)
    add.add_argument("--context-limit", type=int, default=DEFAULT_CONTEXT_LIMIT)
    ui = commands.add_parser("ui", help="Open the local management dashboard")
    ui.add_argument("--port", type=int, default=8765)
    commands.add_parser("serve", help="Run a project-scoped stdio MCP server")
    args = parser.parse_args(argv)

    try:
        if args.command == "serve":
            from .mcp_server import run
            run()
            return 0
        store = Store()
        if args.command == "init":
            result = init_project(store, args.folder, args.name)
            print(json.dumps(result, indent=2))
        elif args.command == "add-agent":
            folder = args.folder.expanduser().resolve()
            config = folder / PROJECT_FILE
            if not config.exists():
                raise RelayError(f"Run 'agent-relay init {folder}' first")
            project_id = json.loads(config.read_text(encoding="utf-8"))["project_id"]
            store.add_project(project_id, folder.name, str(folder))
            agent = store.add_agent(project_id, args.name, args.client, args.context_limit)
            print(json.dumps({"agent": agent, "setup": install_agent(store, agent)}, indent=2))
        elif args.command == "ui":
            if not 1 <= args.port <= 65535:
                raise RelayError("Port must be 1-65535")
            from .ui import serve_ui
            serve_ui(store, args.port)
        return 0
    except (RelayError, OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Agent Relay: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
