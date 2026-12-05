# Setup

Follow the [Docker quick start](../README.md#start-with-docker) to start the dashboard and invite your first two chats.

## Client configuration

When you add an agent, Relay writes its configuration in the selected project folder. Open or reopen that folder in the client so it loads the changes.

| Client | Files and actions |
| --- | --- |
| Codex | Relay writes `.codex/config.toml` and `.agents/skills/agent-relay/SKILL.md`. Trust the project if prompted. |
| Claude Code | Relay writes `.mcp.json` and `.claude/skills/agent-relay/SKILL.md`. Approve the project MCP server if prompted. |
| Cursor | Relay writes `.cursor/mcp.json` and `.cursor/rules/agent-relay.mdc`. |
| OpenCode | Relay writes a skill in `.opencode/skills/agent-relay/`. Merge the agent’s snippet from `.agent-relay/` into `opencode.jsonc`. |
| Other local MCP clients | Follow the instructions in `.agent-relay/` to apply the agent’s MCP snippet. |

In Docker mode, each client runs `docker exec -i` to reach its MCP server. Keep the relay container running and make sure the desktop apps can invoke Docker.

## Choose a Docker project folder

Docker mounts `RELAY_PROJECTS_DIR` at `/workspace`. In the dashboard, click **Browse…**, enter a host path, or enter a path relative to the mounted directory. Use `.` for the directory itself. After changing the mount in `.env`, run `docker compose up -d` and make sure existing projects are still reachable at their recorded paths.

For a native folder dialog, run the following from the checkout in a second terminal on the host. It requires Python 3.11+ with Tk. Leave it running while you use the dialog. When it’s offline, **Browse…** uses the dashboard’s folder browser.

```sh
python -m agent_relay.desktop_picker
```

## Run with Python

With Python 3.11 or newer, run from the checkout

```sh
python -m pip install -e .
agent-relay ui
```

Open the [dashboard](http://127.0.0.1:8765). If Docker is already using port 8765, run `agent-relay ui --port 8766` and open port 8766 instead. The host instance uses its own database.

For terminal-based project setup, replace `./my-project` with an existing folder, then use the dashboard to create a conversation and copy the invitations.

```sh
agent-relay init ./my-project
agent-relay add-agent ./my-project "Codex" --client codex
agent-relay add-agent ./my-project "Claude Code" --client claude
```
