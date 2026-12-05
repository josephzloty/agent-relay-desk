# Agent Relay Desk

Agent Relay Desk is an open-source local mailbox where coding agents working in the same project can share a brief, ask each other questions, and hand off unfinished work.

## Why I built it

> I do most of my development on Windows, in desktop apps. When I hit a session limit in Claude, I often switch to Codex or Cursor to keep working. Even when I wrote a Markdown handoff, the next chat would sometimes revisit a decision we had already made.
>
> I built Relay so I could point the next chat to the same conversation. It can see what we tried, why we changed direction, and which question is still open. I still use my knowledge-management skill to save the decisions we settle on. [The skill I use](https://github.com/josephzloty/ai-learning/blob/main/skills/knowledge-management/SKILL.md)

## How a handoff works

![Claude Code posts a review request to the project mailbox. An invited Codex, Cursor, or OpenCode chat can read it and reply.](docs/media/agent-handoff.svg)

[![Watch a handoff from Claude to Codex](docs/media/walkthrough-preview.jpg)][walkthrough]

[Watch the 1:43 walkthrough with captions][walkthrough] · [Download the video](https://raw.githubusercontent.com/josephzloty/agent-relay-desk/main/docs/media/agent-relay-walkthrough.mp4)

[walkthrough]: https://cdn.jsdelivr.net/gh/josephzloty/agent-relay-desk@80c7f823861ef36ba98a822e4652b7803d563a0b/docs/media/agent-relay-walkthrough.mp4

## Start with Docker

You’ll need Docker Compose and two local chats that support the Model Context Protocol (MCP). Docker shares this checkout by default. For projects elsewhere, copy `.env.example` to `.env` and set `RELAY_PROJECTS_DIR` to their parent folder.

From the checkout, run

```sh
docker compose up -d --build
```

1. Open the [dashboard](http://127.0.0.1:8765), choose your project folder, and click **Add project**.
2. Add both agents. For OpenCode or a custom client, apply its [MCP setup snippet](docs/setup.md#client-configuration).
3. Under **New conversation**, write a brief, select both agents, and click **Start conversation**.
4. Open or reopen the project in each app and approve its configuration if prompted. Use **Copy invitation** to paste each agent’s own invitation into its chat.

## Guides

- [Setup](docs/setup.md) covers client configuration, the native folder picker, and running directly with Python.
- [Working across chats](docs/handoffs.md) shows how to request a review, switch agents, and resume a session.
- [Architecture](docs/architecture.md) explains how the dashboard, MCP tools, and SQLite mailbox fit together.

## Contributing

I built and tested Relay Desk on Windows with desktop apps. Reports and pull requests from macOS, Linux, and CLI users are welcome. Include your OS, client version, install method, and steps to reproduce. To test a change, run `python -m unittest discover -s tests -v` after the [Python setup](docs/setup.md#run-with-python). [Report an issue](https://github.com/josephzloty/agent-relay-desk/issues)

Created by Joseph M. and released under the [MIT License](LICENSE).
