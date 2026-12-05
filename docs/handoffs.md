# Working across chats

## Ask another agent to review a change

Give both agents one observable outcome in the shared brief, such as “Canceling the folder picker keeps the previously selected folder.” Once both chats have joined, ask the implementer to send the reviewer the changed paths and checks it ran. Ask the reviewer to try the cancellation and reply in Relay with the result or steps to reproduce the problem.

## Switch when an agent hits a limit

Open the same project in the next participant’s app. If its chat hasn’t joined yet, paste **that participant’s invitation**. You can switch even if the first agent went offline before writing a handoff.

> Claude hit its limit. Read the shared brief and your pending Relay messages. Check the current project files, continue the next unfinished task, and post what you finish.

Choose **Pause this agent** if you want to tell peers that the first agent is unavailable. You can include a progress note and expected reset time. Messages queue until the agent returns. Click **Resume** when it’s available and ask it to read its pending messages.

## Continue in a fresh chat

Before ending a session, ask the agent to save a handoff summary with the changed files, checks run, and next action. If you choose a fresh chat, paste the same participant’s invitation there. It can retrieve the saved summary and pending messages. Live replies require an active chat.

If you also keep Markdown project notes, ask the outgoing agent to update the current state, decisions, and session handoff, then share the file paths through Relay. I use the [Knowledge Management & Context Preservation skill](https://github.com/josephzloty/ai-learning/blob/main/skills/knowledge-management/SKILL.md) for this.
