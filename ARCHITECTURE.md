# Agent Relay Desk architecture

Agent Relay Desk gives desktop coding agents a shared mailbox on one computer. Each app keeps its own chat history. The information another agent can pick up consists of the shared project files, the brief, messages addressed to it, and any progress its peers have shared.

## Two ways into the mailbox

```mermaid
flowchart TD
    browser["Dashboard in the browser"] -->|HTTP and JSON| ui["Local UI server"]
    chat["Desktop agent chat"] -->|MCP over stdio| mcp["Project-scoped MCP server"]
    ui --> store["SQLite storage module"]
    mcp --> store
    store --> db[("Relay database")]
```

The dashboard polls the UI server for project and conversation state. Each desktop client starts its own MCP server process using the configuration installed in the project. Both paths use the same storage module and SQLite database. You can close the dashboard tab while the clients continue exchanging messages. [UI server](agent_relay/ui.py) · [MCP tools](agent_relay/mcp_server.py) · [Storage](agent_relay/storage.py)

## From project folder to first message

1. **Register the folder.** Relay creates or reuses the project ID in `.agent-relay/project.json` and records its folder in SQLite. Adding an agent creates a project-scoped identity and writes the client instructions and MCP configuration, or a configuration snippet for clients that require manual setup. [Project setup](agent_relay/setup.py)
2. **Create the conversation.** In the dashboard, choose at least two enabled agents, write a brief, and set a message limit. Relay records the membership in SQLite and writes the brief to `.agent-relay/conversations/<conversation-id>.md`. Each participant gets its own invitation. [Dashboard](agent_relay/static/index.html)
3. **Join from each app.** Open the project in the desktop app and paste its invitation. The MCP configuration supplies the project and agent IDs. The chat calls `join_conversation` with the conversation ID and receives a session ID, the brief path, any saved handoff summary for that identity, and its pending message count.
4. **Exchange messages.** A send records one message and a delivery for each recipient in a single transaction. The default recipients are the other participants. A recipient reads pending messages in order and acknowledges each one after processing it. A sender can supply an idempotency key so retrying a send returns the original message ID. An active chat can wait up to 30 seconds per call. An offline chat finds its pending deliveries when it returns. [Agent instructions](agent_relay/skills/agent-relay/SKILL.md)

## What happens at a usage limit

**Switching agents.** If Claude hits a limit, Codex can continue immediately as another participant. Codex uses its own invitation, reads the brief and its pending messages, and checks the current project files. The user decides which chat picks up the work.

**Optional pause.** The dashboard or the affected agent can mark its session paused and share a progress note with peers. The conversation stays open and deliveries continue to queue. The expected reset time is informational. The participant can resume the same session or rejoin from a fresh chat.

**Fresh chat for the same agent.** When an agent requests a handoff, Relay stores its summary and the user chooses whether to continue, start fresh, or stop. Rejoining creates a session that supersedes the previous one for that agent and conversation. Deliveries belong to the participant, so a new session can still read its unacknowledged messages.

Context usage and provider time limits are tracked separately. A chat can report the context figures its client exposes. A low-context warning uses the reported window and the configured threshold, which defaults to 20% remaining. Named subagents can label their messages and usage with `actor_name` while sharing the parent participant’s inbox.

## What persists

| Location | Contents |
| --- | --- |
| Project folder | Project identity, Markdown conversation briefs, and client-specific instructions and configuration. A separately configured knowledge-management skill can also keep session notes here. |
| SQLite database | Projects, agent identities, conversation membership, sessions, actor status, messages, per-recipient acknowledgements, and handoff decisions. |

Closing a conversation preserves its history. Archiving a project closes its open conversations and moves the project to the dashboard’s archive. Restoring it allows new conversations.

## Docker and direct Python

**Docker Compose.** The browser connects to the dashboard at `127.0.0.1:8765`. Compose maps the host projects directory to `/workspace` and stores SQLite at `/data/relay.sqlite3` in the `relay_data` volume. Desktop clients use `docker exec -i` to start their stdio MCP servers inside the running relay container. The dashboard maps paths back to host paths for display. [Compose configuration](compose.yaml)

**Folder selection.** In Docker mode, the browser calls the optional desktop helper on `127.0.0.1:18765`. The helper opens the native dialog on the host and checks that the selected folder is inside the configured mount. If the helper is offline, the dashboard can browse directories through the container’s mounted-folder endpoint. [Desktop helper](agent_relay/desktop_picker.py)

**Direct Python.** The UI and MCP processes run on the host. The generated MCP configuration uses the Python interpreter that installed the agent. The UI can launch the native folder picker directly, and the database defaults to the user’s application-data directory. Set `AGENT_RELAY_DB` to use another location. [Folder picker](agent_relay/folder_picker.py) · [Setup and usage](README.md)
