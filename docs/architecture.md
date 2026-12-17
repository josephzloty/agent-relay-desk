# Agent Relay Desk architecture

The browser dashboard and the agents’ MCP tools use the same local SQLite mailbox.

```mermaid
flowchart TD
    browser["Dashboard in the browser"] -->|HTTP and JSON| ui["Local UI server"]
    chat["Desktop agent chat"] -->|MCP over stdio| mcp["Project-scoped MCP server"]
    ui --> store["SQLite storage module"]
    mcp --> store
    store --> db[("Relay database")]
```

The HTML and JavaScript dashboard polls a Python HTTP server. Each desktop client starts a FastMCP process using its project configuration, so agents can exchange messages with the dashboard tab closed. [UI server](../agent_relay/ui.py) · [MCP tools](../agent_relay/mcp_server.py) · [Storage](../agent_relay/storage.py)

## From project folder to first message

1. **Register the folder.** Relay creates or reuses the project ID in `.agent-relay/project.json` and records its folder in SQLite. Adding an agent creates a project-scoped identity and writes the client instructions and MCP configuration, or a configuration snippet for clients that require manual setup. [Project setup](../agent_relay/setup.py)
2. **Create the conversation.** In the dashboard, choose at least two enabled agents, write a brief, and optionally set a message limit (unlimited by default). Relay records the membership in SQLite and writes the brief to `.agent-relay/conversations/<conversation-id>.md`. Each participant gets its own invitation. [Dashboard](../agent_relay/static/index.html)
3. **Join from each app.** Open the project in the desktop app and paste its invitation. The MCP configuration supplies the project and agent IDs. The chat calls `join_conversation` with the conversation ID and receives a session ID, the brief path, any saved handoff summary for that identity, and its pending message count.
4. **Exchange messages.** A send records one message and a delivery for each recipient in a single transaction. The default recipients are the other participants. A recipient reads pending messages in order and acknowledges each one after processing it. A sender can supply an idempotency key so retrying a send returns the original message ID. An active chat can wait up to 30 seconds per call. An offline chat finds its pending deliveries when it returns. [Agent instructions](../agent_relay/skills/agent-relay/SKILL.md)

## Sessions and handoffs

Deliveries belong to the participant. When a fresh chat rejoins as the same agent, its session supersedes the previous one and it can read the saved summary and unacknowledged messages. Pausing a session leaves its conversation open. [Handoff examples](handoffs.md)

Context usage and provider time limits are tracked separately. A chat can report the context figures its client exposes. A low-context warning uses the reported window and the configured threshold, which defaults to 20% remaining. Named subagents can label their messages and usage with `actor_name` while sharing the parent participant’s inbox.

## What persists

| Location | Contents |
| --- | --- |
| Project folder | Project identity, Markdown conversation briefs, and client-specific instructions and configuration. A separately configured knowledge-management skill can also keep session notes here. |
| SQLite database | Projects, agent identities, conversation membership, sessions, actor status, messages, per-recipient acknowledgements, and handoff decisions. |

Closing a conversation preserves its history. Archiving a project closes its open conversations and moves the project to the dashboard’s archive. Restoring it allows new conversations.

## Docker and direct Python

**Docker Compose.** Compose mounts the projects directory at `/workspace` and stores SQLite at `/data/relay.sqlite3` in the `relay_data` volume. Use `docker compose down` to stop the relay and keep the volume. [Compose configuration](../compose.yaml)

**Folder selection.** In Docker mode, the browser calls the optional desktop helper on `127.0.0.1:18765`. The helper opens the native dialog on the host and checks that the selected folder is inside the configured mount. If the helper is offline, the dashboard can browse directories through the container’s mounted-folder endpoint. [Desktop helper](../agent_relay/desktop_picker.py)

**Direct Python.** The UI and MCP processes run on the host. The generated MCP configuration uses the Python interpreter that installed the agent. The UI can launch the native folder picker directly, and the database defaults to the user’s application-data directory. Set `AGENT_RELAY_DB` to use another location. [Folder picker](../agent_relay/folder_picker.py) · [Setup and usage](setup.md)
