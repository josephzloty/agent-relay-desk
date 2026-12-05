"""Install project-local instructions and MCP configuration without overwriting existing entries."""

from __future__ import annotations

import json
import os
import sys
import tomllib
import uuid
from importlib.resources import files
from pathlib import Path

from .storage import Store, RelayError

PROJECT_FILE = Path(".agent-relay/project.json")

SKILL = files("agent_relay").joinpath("skills", "agent-relay", "SKILL.md").read_text(encoding="utf-8")

CURSOR_RULE = """---
description: Use Agent Relay when the user explicitly asks local coding agents to coordinate.
alwaysApply: false
---

""" + SKILL.split("# Agent Relay\n", 1)[1]


def init_project(store: Store, folder: Path, name: str | None = None) -> dict:
    folder = folder.expanduser().resolve()
    if not folder.is_dir():
        raise RelayError(f"Project folder does not exist: {folder}")
    config_path = folder / PROJECT_FILE
    if config_path.exists():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        project_id = data["project_id"]
    else:
        project_id = uuid.uuid4().hex
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps({"project_id": project_id}, indent=2) + "\n", encoding="utf-8")
    store.add_project(project_id, name or folder.name, str(folder))
    return {"id": project_id, "name": name or folder.name, "path": str(folder), "config": str(config_path)}


def _write_instruction(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(content, encoding="utf-8")


def _json_mcp(path: Path, entry_name: str, command: str,
              args: list[str], env: dict[str, str]) -> str:
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = {}
    servers = data.setdefault("mcpServers", {})
    if entry_name in servers:
        return f"Existing MCP entry left unchanged: {path}"
    servers[entry_name] = {"command": command, "args": args, "env": env}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return f"Added MCP entry: {path}"


def install_agent(store: Store, agent: dict) -> list[str]:
    with store.connect() as db:
        project = db.execute("SELECT * FROM projects WHERE id=?", (agent["project_id"],)).fetchone()
    if not project:
        raise RelayError("Unknown project")
    root = Path(project["path"])
    if not root.is_dir():
        raise RelayError("Project folder is unavailable")
    client = agent["client"]
    entry_name = f"agent_relay_{agent['id'][:8]}"
    relay_env = {"AGENT_RELAY_PROJECT_ID": agent["project_id"],
                 "AGENT_RELAY_AGENT_ID": agent["id"], "AGENT_RELAY_DB": str(store.path)}
    container = os.environ.get("AGENT_RELAY_CONTAINER_NAME")
    if container:
        command = "docker"
        args = ["exec", "-i"]
        for key, value in relay_env.items():
            args.extend(["-e", f"{key}={value}"])
        args.extend([container, "python", "-m", "agent_relay", "serve"])
        env = {}
    else:
        command = sys.executable
        args = ["-m", "agent_relay", "serve"]
        env = relay_env
    changes = []
    if client == "codex":
        path = root / ".agents/skills/agent-relay/SKILL.md"
        _write_instruction(path, SKILL)
        changes.append(f"Skill: {path}")
        config = root / ".codex/config.toml"
        existing = config.read_text(encoding="utf-8") if config.exists() else ""
        parsed = tomllib.loads(existing) if existing.strip() else {}
        if entry_name in parsed.get("mcp_servers", {}):
            changes.append(f"Existing MCP entry left unchanged: {config}")
        else:
            block = (f"\n[mcp_servers.{entry_name}]\n"
                     f"command = {json.dumps(command)}\n"
                     f"args = {json.dumps(args)}\n")
            if env:
                block += f"[mcp_servers.{entry_name}.env]\n"
                block += "".join(f"{key} = {json.dumps(value)}\n" for key, value in env.items())
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(existing.rstrip() + "\n" + block, encoding="utf-8")
            changes.append(f"Added MCP entry: {config}")
    elif client == "claude":
        path = root / ".claude/skills/agent-relay/SKILL.md"
        _write_instruction(path, SKILL)
        changes.append(f"Skill: {path}")
        changes.append(_json_mcp(root / ".mcp.json", entry_name, command, args, env))
    elif client == "cursor":
        path = root / ".cursor/rules/agent-relay.mdc"
        _write_instruction(path, CURSOR_RULE)
        changes.append(f"Rule: {path}")
        changes.append(_json_mcp(root / ".cursor/mcp.json", entry_name, command, args, env))
    elif client == "opencode":
        path = root / ".opencode/skills/agent-relay/SKILL.md"
        _write_instruction(path, SKILL)
        changes.append(f"Skill: {path}")
        snippet_path = root / f".agent-relay/{entry_name}-opencode.json"
        snippet = {"mcp": {"servers": {entry_name: {"type": "local",
            "command": [command, *args], "environment": env}}}}
        snippet_path.write_text(json.dumps(snippet, indent=2) + "\n", encoding="utf-8")
        changes.append(f"Merge this snippet into opencode.jsonc: {snippet_path}")
    else:
        path = root / ".agent-relay/agent-instructions.md"
        _write_instruction(path, SKILL)
        changes.append(f"Copy instructions for {client}: {path}")
        snippet_path = root / f".agent-relay/{entry_name}-mcp.json"
        snippet_path.write_text(json.dumps({"command": command,
            "args": args, "env": env}, indent=2) + "\n", encoding="utf-8")
        changes.append(f"MCP setup details: {snippet_path}")
    return changes
