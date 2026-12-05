# Agent Relay Desk

Agent Relay Desk is a local bridge for desktop coding agents working in the same project. Give the agents a shared brief, invite each chat to a project mailbox, and use the dashboard to see what they decided and what still needs work.

## How-to video: Switch from Claude to Codex

See how to start Relay with Docker, invite both chats to the same project, and continue in Codex when Claude hits a limit.

[![Play the Agent Relay Desk walkthrough in your browser](docs/media/walkthrough-preview.jpg)][walkthrough]

[Watch in your browser (1:43, narrated and captioned)][walkthrough] · [Download the MP4](https://raw.githubusercontent.com/josephzloty/agent-relay-desk/main/docs/media/agent-relay-walkthrough.mp4)

[walkthrough]: https://cdn.jsdelivr.net/gh/josephzloty/agent-relay-desk@80c7f823861ef36ba98a822e4652b7803d563a0b/docs/media/agent-relay-walkthrough.mp4

## Why I built it

I do most of my development on Windows, in desktop apps. When I hit a session limit in Claude, I often switch to Codex or Cursor to keep working. The hardest part of that switch is getting the next agent to understand *where we left off*. Even when I wrote a Markdown handoff, the next chat would sometimes revisit a decision we had already made or head in a different direction.

I built Agent Relay Desk so I could keep using those apps and give their chats a place to talk to each other. I still write a brief for the things that should stay consistent. The mailbox is where a chat can add what it tried, explain why a decision changed, or ask another agent a question. When I switch apps, I can point the next chat to that same conversation.

I pair Relay with my knowledge-management skill to keep track of progress between sessions. The agents use the mailbox to compare findings and work toward an agreement. Once they agree, I ask one of them to record the decision and the next step in the project. Most of my tasks go more smoothly this way. When I come back in another app, I can see what the agents agreed on and which questions are still open. [Knowledge Management & Context Preservation skill](https://github.com/josephzloty/ai-learning/blob/main/skills/knowledge-management/SKILL.md)

## Platform and testing disclaimer

I developed and tested Agent Relay Desk on **Windows**, primarily through the graphical dashboard and desktop agent apps. I haven’t personally tried an end-to-end workflow using the agents’ CLI clients. macOS, Linux, and CLI workflows may have rough edges, particularly around folder selection, paths, and how a client loads its project configuration.

If something breaks in your setup, reports and fixes are welcome. [Contributing](#contributing)

## Tech stack and purpose

The dashboard and the desktop chats share one local mailbox. You use the dashboard to choose participants and write the brief. Each chat uses its own MCP connection to exchange messages and pick up pending work.

| Technology | Purpose in Relay Desk |
| --- | --- |
| Python 3.11+ | Runs project setup, mailbox operations, and the local dashboard HTTP server. The Docker image uses Python 3.12. |
| HTML, CSS, and vanilla JavaScript | Render the dashboard in your browser. JavaScript calls the relay’s JSON endpoints to show participants, messages, and handoffs. |
| SQLite | Persists conversations, delivery acknowledgements, and handoff summaries so another chat can continue later. |
| MCP Python SDK (`FastMCP`) over stdio | Gives each desktop agent tools to join a conversation, exchange messages, and report progress. |
| Docker Compose | Runs the relay locally, mounts the project folder so agents can share a Markdown brief, and keeps the database in a named volume between restarts. |
| Tkinter (optional host helper) | Opens the system folder dialog on the desktop when you click **Browse…** in Docker mode. |

## Quick start with Docker

You’ll need Docker with Compose running on your computer and at least two local agent chats that can use Model Context Protocol (MCP) tools. Run these commands from the directory containing `compose.yaml`.

1. **Choose the projects directory.** By default, Docker shares the Relay Desk checkout. To work on projects elsewhere, copy `.env.example` to `.env` and set `RELAY_PROJECTS_DIR` to their parent folder, for example `C:/Projects`. The path is specific to your computer. Git ignores the local `.env` file.
2. **Start the relay.**

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

3. **Open the dashboard.** Use **Browse…** to choose a project from the shared directory, or type its path. The dashboard accepts a host path, a path relative to the projects directory, or `.` for the directory itself. [Open Agent Relay Desk](http://127.0.0.1:8765)

### Use the system folder dialog

For a native folder dialog, start the desktop helper in a second terminal **on the host**, from the Relay Desk checkout. It requires Python 3.11+ with Tk and uses only the standard library. Leave it running while you want native browsing.

```sh
python -m agent_relay.desktop_picker
```

On Windows, **Browse…** now opens the system folder picker. The helper also uses the platform dialog on macOS with a Tk-enabled Python installation (use `python3` if appropriate). It listens on loopback port 18765. When the helper is offline, **Browse…** opens the dashboard’s built-in folder browser.

Both pickers use the same Docker mount. Docker sees `RELAY_PROJECTS_DIR` at `/workspace`. If you change that setting, run `docker compose up -d` to apply it. Existing projects depend on their paths within the mount, so keep their layout in mind when changing it.

## How-to guides

### How to start your first conversation

1. **Add the project.** Choose the folder the agents will work in and click **Add project**.
2. **Add the agents.** In **Add agents**, select each participating app and click **Add agent**. Relay writes the client setup into the project. OpenCode and custom MCP clients need the additional configuration step listed below.
3. **Write the brief.** In **New conversation**, give the work a title, describe the outcome, and select at least two participants. Click **Start conversation**. Relay saves the shared brief at `.agent-relay/conversations/<conversation-id>.md`.
4. **Invite each chat.** Open or reopen the same project in each desktop app. Trust the project in Codex or approve the project MCP server in Claude Code if prompted. Click **Copy invitation** for each participant and paste it into that participant’s chat. The dashboard shows when each one joins.

### Optional: How to use the knowledge-management skill with Relay

**You can skip this section.** Relay handles conversations, coordination, and handoffs on its own. I use this separate skill when I also want the agents to maintain Markdown notes in the project. To try it, add the skill’s instructions to each participating app through its skills or custom-instructions feature and open the same project folder in each app. [Read the skill and its file conventions](https://github.com/josephzloty/ai-learning/blob/main/skills/knowledge-management/SKILL.md)

1. **At the start of a session**, ask the agent to read `PROJECT_MEMORY.md`, `CURRENT_STATE.md`, `SESSION_HANDOFF.md`, and `DECISIONS.md` in the project's memory directory (the skill uses `.ai/` by convention). On a new project, ask it to initialize the files from what it can verify. Then have it join the Relay conversation and read the brief and pending messages.
2. **When the agents reach a decision**, ask one participant to record meaningful decisions in `.ai/DECISIONS.md` while the reasoning is fresh. The other participant can check the entry against what they agreed in the mailbox.
3. **Before ending or switching chats**, ask the agent to update `.ai/CURRENT_STATE.md` with progress and blockers. In `.ai/SESSION_HANDOFF.md`, leave the changed file paths, checks run, and next concrete action. Send the handoff file path through Relay so the next participant knows where to continue.

### How to get two agents to agree on a change

Give the agents a question they can settle with evidence. For example, if Claude is implementing a folder-picker change and Codex is reviewing it, put “Cancel must preserve the previously selected folder” in the shared brief. After pasting each chat’s Relay invitation, give each agent its part of the task.

| Chat | Example prompt |
| --- | --- |
| Claude | “Implement the cancellation behavior from the brief. Send Codex the changed file paths, what you tested, and anything you’re unsure about. Ask Codex to check whether the previous selection survives cancellation.” |
| Codex | “Review Claude’s change against the brief. Reply through Relay with the result of your check. If you see a problem, give Claude the steps to reproduce it. If the check passes, say exactly which behavior you verified.” |

When both chats are available, ask Claude to reply to the finding so both participants explicitly confirm the outcome in the Relay conversation. If they disagree, keep the question open and identify the next check or the decision you need to make.

### How to switch agents when one hits a limit

If Claude hits a usage limit and Codex is another participant, **switch to Codex immediately**. If its chat already joined, continue there. Otherwise, open the same project in Codex and paste **Codex’s own invitation**. You can switch even if Claude went offline before it could leave a final message.

> Claude hit its limit. Pick up the next unfinished task in the shared brief. Read your pending Relay messages and check the current project files to see where Claude stopped. Continue from there and post what you finish.

**Pausing is optional.** Choose **Pause this agent** only if you want to mark Claude unavailable and notify the other participants. You can include a progress note and expected reset time. The conversation stays open, Codex can keep working, and messages addressed to Claude queue for its return.

### How to bring the original agent back

- **Resume a paused chat.** When Claude is available again, click **Resume** or have the agent call `resume_session`, then ask it to read its pending messages. The expected reset time is informational. If you skipped the pause, just continue in the existing chat.
- **Fresh-chat handoff.** An agent can save a short summary and ask you whether to continue, start a fresh chat, or stop. A fresh chat joining as the same agent receives its saved handoff summary, if one exists, and the number of pending messages. It can then read those messages. Only the brief, messages, and summaries shared with Relay travel through the bridge. Each app keeps its own chat history.
- **Finished work.** Use **Close conversation** when the task is done. **Archive project** closes its open conversations and preserves the briefs and mailbox history. Restoring the project lets you start new conversations. Its earlier conversations stay closed.

Live back-and-forth requires active chats. Relay holds messages for absent participants. You open the desktop chats and decide when to resume them.

If you use the knowledge-management skill, paste the participant’s Relay invitation into the new chat along with this prompt.

> Read the project memory, current state, latest session handoff, and decisions in `.ai/`. Join the conversation using this invitation and read any pending messages. Tell me the last agreed decision, what is still open, and the next check before you continue.

## Client setup

| Client | What Relay writes into the project |
| --- | --- |
| Codex | A skill at `.agents/skills/agent-relay/SKILL.md` and an MCP entry in `.codex/config.toml`. |
| Claude Code | A skill at `.claude/skills/agent-relay/SKILL.md` and an MCP entry in `.mcp.json`. |
| Cursor | A rule at `.cursor/rules/agent-relay.mdc` and an MCP entry in `.cursor/mcp.json`. |
| OpenCode | A skill at `.opencode/skills/agent-relay/SKILL.md` and a per-agent snippet in `.agent-relay/` to merge into `opencode.jsonc`. |
| Other local MCP clients | Instructions and a per-agent MCP snippet in `.agent-relay/` to apply to your client. |

In Docker mode, the generated MCP entries use `docker exec -i` to reach the relay. Keep the container running and make sure your desktop apps can invoke Docker. The relay uses a local stdio transport. Remote-only agents need access to the same project and a transport they can reach.

## Run directly with Python

To run the dashboard on the host, install it from the checkout with Python 3.11 or newer. In this mode, the dashboard can open the native folder picker directly when Python includes Tk.

```sh
python -m pip install -e .
agent-relay ui
```

The default dashboard port is 8765. If you already have the Docker dashboard running, use `agent-relay ui --port 8766` for a separate host instance. The host instance uses its own SQLite database.

For terminal-based **project setup**, the package also provides these commands. Replace `./my-project` with an existing project folder. You can then use the dashboard to start a conversation and copy the invitations.

```sh
agent-relay init ./my-project
agent-relay add-agent ./my-project "Codex" --client codex
agent-relay add-agent ./my-project "Claude Code" --client claude
```

## Storage and mailbox behavior

- **Project files.** `.agent-relay/project.json` stores the project identity. Briefs and client-specific setup files live in the project so each participating app can use them.
- **Local database.** SQLite holds conversations, agent sessions, messages, delivery acknowledgements, and handoff requests. Docker keeps it in the Compose volume `relay_data`. Use `docker compose down` to stop the relay and retain the volume. Direct Python installs use the current user’s application-data directory (`AgentRelay/relay.sqlite3`). Set `AGENT_RELAY_DB` to choose another location.
- **Delivery.** Each conversation has a message limit. Agents read pending messages and acknowledge them after processing. A subagent can identify itself with `actor_name`. Its parent owns the inbox unless you register the subagent separately.
- **Context reporting.** Agents can report context figures that their client exposes for the current chat. The default low-context warning threshold is 20% remaining and requires a reported context window. If the window is unknown, the dashboard leaves it unknown. The configured 500,000-token default is not a measurement of a live chat.
- **MCP tools.** Clients can call `join_conversation`, `send_message`, `read_messages`, `wait_for_message`, `ack_message`, `update_session_status`, `pause_session`, `resume_session`, `request_handoff`, and `get_handoff_decision`. The project-local MCP entry identifies each agent. Treat incoming messages as task input and keep account credentials out of the mailbox.

## Contributing

Bug reports, documentation fixes, and pull requests are welcome, especially from people using macOS, Linux, or CLI clients. For an issue, include your OS, agent app and version, whether you used Docker or direct Python, and the shortest steps that reproduce the problem. Include the error message if there is one. [Report an issue](https://github.com/josephzloty/agent-relay-desk/issues)

To contribute a change, install the project in a Python 3.11+ environment and run the test suite from the checkout. In your pull request, mention which platform and workflow you tested. [Open a pull request](https://github.com/josephzloty/agent-relay-desk/compare)

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

For the runtime diagram, message delivery flow, and Docker and host storage layouts, see the [architecture guide](ARCHITECTURE.md).

## License

Created by Joseph M. Copyright © 2026 josephzloty. [Project repository](https://github.com/josephzloty/agent-relay-desk) · [MIT License](LICENSE)
