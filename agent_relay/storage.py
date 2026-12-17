"""SQLite state for Agent Relay. Every operation opens its own connection."""

from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_CONTEXT_LIMIT = 500_000


def default_db_path() -> Path:
    override = os.environ.get("AGENT_RELAY_DB")
    if override:
        return Path(override).expanduser().resolve()
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    base = Path(root) if root else Path.home() / ".local" / "share"
    return base / "AgentRelay" / "relay.sqlite3"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RelayError(ValueError):
    pass


class Store:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or default_db_path()).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 10000")
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL,
                    created_at TEXT NOT NULL, archived_at TEXT
                );
                CREATE TABLE IF NOT EXISTS agents (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    name TEXT NOT NULL, client TEXT NOT NULL,
                    context_limit INTEGER NOT NULL DEFAULT 500000 CHECK(context_limit > 0),
                    warn_percent INTEGER NOT NULL DEFAULT 20 CHECK(warn_percent BETWEEN 1 AND 99),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    topic TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open',
                    max_messages INTEGER CHECK(max_messages IS NULL OR max_messages > 0),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS participants (
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    agent_id TEXT NOT NULL REFERENCES agents(id),
                    PRIMARY KEY(conversation_id, agent_id)
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'active',
                    started_at TEXT NOT NULL, last_seen TEXT NOT NULL,
                    used_tokens INTEGER, remaining_tokens INTEGER,
                    usage_source TEXT, context_window_tokens INTEGER,
                    pause_reason TEXT, resume_at TEXT, handoff_summary TEXT,
                    FOREIGN KEY(conversation_id, agent_id)
                        REFERENCES participants(conversation_id, agent_id)
                );
                CREATE INDEX IF NOT EXISTS sessions_lookup
                    ON sessions(conversation_id, agent_id, started_at);
                CREATE TABLE IF NOT EXISTS session_actors (
                    session_id TEXT NOT NULL REFERENCES sessions(id),
                    actor_name TEXT NOT NULL,
                    context_limit INTEGER NOT NULL CHECK(context_limit > 0),
                    used_tokens INTEGER, remaining_tokens INTEGER,
                    usage_source TEXT, context_window_tokens INTEGER,
                    last_seen TEXT NOT NULL,
                    PRIMARY KEY(session_id, actor_name)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    sender_agent_id TEXT NOT NULL REFERENCES agents(id),
                    kind TEXT NOT NULL DEFAULT 'message',
                    body TEXT NOT NULL, reply_to INTEGER REFERENCES messages(id),
                    idempotency_key TEXT, created_at TEXT NOT NULL,
                    sender_session_id TEXT, context_limit INTEGER,
                    used_tokens INTEGER, remaining_tokens INTEGER, usage_source TEXT,
                    actor_name TEXT,
                    UNIQUE(conversation_id, sender_agent_id, idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    message_id INTEGER NOT NULL REFERENCES messages(id),
                    recipient_agent_id TEXT NOT NULL REFERENCES agents(id),
                    ack_at TEXT, PRIMARY KEY(message_id, recipient_agent_id)
                );
                CREATE INDEX IF NOT EXISTS deliveries_pending
                    ON deliveries(recipient_agent_id, ack_at, message_id);
                CREATE TABLE IF NOT EXISTS handoffs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    agent_id TEXT NOT NULL REFERENCES agents(id),
                    session_id TEXT NOT NULL REFERENCES sessions(id),
                    summary TEXT NOT NULL, decision TEXT, actor_name TEXT,
                    created_at TEXT NOT NULL, decided_at TEXT
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            for table, columns in {
                "projects": {"archived_at": "TEXT"},
                "conversations": {"brief_path": "TEXT", "context": "TEXT"},
                "agents": {"enabled": "INTEGER NOT NULL DEFAULT 1"},
                "sessions": {"context_window_tokens": "INTEGER", "pause_reason": "TEXT",
                             "resume_at": "TEXT"},
                "session_actors": {"context_window_tokens": "INTEGER"},
                "messages": {"sender_session_id": "TEXT", "context_limit": "INTEGER",
                             "used_tokens": "INTEGER", "remaining_tokens": "INTEGER", "usage_source": "TEXT",
                             "actor_name": "TEXT"},
                "handoffs": {"actor_name": "TEXT"},
            }.items():
                existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                for name, definition in columns.items():
                    if name not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            db.commit()
            convo_sql = db.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='conversations'"
            ).fetchone()[0]
            convo_cols = {row["name"]: row for row in db.execute("PRAGMA table_info(conversations)")}
            if convo_cols["max_messages"]["notnull"] or "CHECK(max_messages > 0)" in convo_sql:
                db.execute("PRAGMA foreign_keys = OFF")
                try:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute("""
                        CREATE TABLE conversations_new (
                            id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                            topic TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open',
                            max_messages INTEGER CHECK(max_messages IS NULL OR max_messages > 0),
                            created_at TEXT NOT NULL, brief_path TEXT, context TEXT
                        )
                    """)
                    db.execute("""
                        INSERT INTO conversations_new (id, project_id, topic, state, max_messages, created_at, brief_path, context)
                        SELECT id, project_id, topic, state, max_messages, created_at, brief_path, context FROM conversations
                    """)
                    db.execute("DROP TABLE conversations")
                    db.execute("ALTER TABLE conversations_new RENAME TO conversations")
                    db.commit()
                finally:
                    db.execute("PRAGMA foreign_keys = ON")

    def add_project(self, project_id: str, name: str, path: str):
        if not name.strip():
            raise RelayError("Project name is required")
        with self.connect() as db:
            db.execute(
                "INSERT INTO projects(id,name,path,created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET name=excluded.name,path=excluded.path,archived_at=NULL",
                (project_id, name.strip(), str(Path(path).resolve()), utc_now()),
            )

    def archive_project(self, project_id: str) -> dict:
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            project = db.execute("SELECT archived_at FROM projects WHERE id=?", (project_id,)).fetchone()
            if not project:
                raise RelayError("Unknown project")
            if project["archived_at"] is not None:
                raise RelayError("Project is already archived")
            closed = db.execute("UPDATE conversations SET state='closed' "
                                "WHERE project_id=? AND state='open'", (project_id,)).rowcount
            db.execute("UPDATE handoffs SET decision='stop',decided_at=? "
                       "WHERE decision IS NULL AND conversation_id IN "
                       "(SELECT id FROM conversations WHERE project_id=?)", (now, project_id))
            db.execute("UPDATE sessions SET state='stopped' WHERE state IN "
                       "('active','paused','handoff_pending','awaiting_fresh') AND conversation_id IN "
                       "(SELECT id FROM conversations WHERE project_id=?)", (project_id,))
            db.execute("UPDATE projects SET archived_at=? WHERE id=?", (now, project_id))
        return {"archived": True, "closed_conversations": closed}

    def restore_project(self, project_id: str) -> dict:
        with self.connect() as db:
            project = db.execute("SELECT archived_at FROM projects WHERE id=?", (project_id,)).fetchone()
            if not project:
                raise RelayError("Unknown project")
            if project["archived_at"] is None:
                raise RelayError("Project is not archived")
            db.execute("UPDATE projects SET archived_at=NULL WHERE id=?", (project_id,))
        return {"restored": True}

    def add_agent(self, project_id: str, name: str, client: str, context_limit: int = DEFAULT_CONTEXT_LIMIT) -> dict:
        if not name.strip() or not client.strip() or context_limit < 1:
            raise RelayError("Agent name, client, and positive context limit are required")
        agent_id = uuid.uuid4().hex
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM projects WHERE id=? AND archived_at IS NULL",
                              (project_id,)).fetchone():
                raise RelayError("Unknown or archived project")
            db.execute(
                "INSERT INTO agents(id,project_id,name,client,context_limit,created_at) VALUES(?,?,?,?,?,?)",
                (agent_id, project_id, name.strip(), client.strip().lower(), context_limit, utc_now()),
            )
        return {"id": agent_id, "project_id": project_id, "name": name.strip(), "client": client.strip().lower(), "context_limit": context_limit}

    def update_agent(self, agent_id: str, context_limit: int, warn_percent: int):
        if context_limit < 1 or not 1 <= warn_percent <= 99:
            raise RelayError("Context limit must be positive; warning percent must be 1-99")
        with self.connect() as db:
            cur = db.execute(
                "UPDATE agents SET context_limit=?,warn_percent=? WHERE id=?",
                (context_limit, warn_percent, agent_id),
            )
            if not cur.rowcount:
                raise RelayError("Unknown agent")

    def set_agent_enabled(self, agent_id: str, enabled: bool):
        with self.connect() as db:
            if not db.execute("UPDATE agents SET enabled=? WHERE id=?", (int(enabled), agent_id)).rowcount:
                raise RelayError("Unknown agent")

    def create_conversation(self, project_id: str, topic: str, agent_ids: list[str], max_messages: int | None = None,
                            context: str | None = None) -> dict:
        if not topic.strip() or len(set(agent_ids)) < 2 or (max_messages is not None and max_messages < 1):
            raise RelayError("A conversation needs a topic, two agents, and a positive or unlimited message limit")
        conversation_id = uuid.uuid4().hex
        if context is not None and (not isinstance(context, str) or not context.strip()):
            raise RelayError("Describe what the agents should discuss in the conversation brief.")
        relative = Path(".agent-relay", "conversations", f"{conversation_id}.md")
        brief_path = relative.as_posix() if context is not None else None
        with ExitStack() as cleanup, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM projects WHERE id=? AND archived_at IS NULL",
                              (project_id,)).fetchone():
                raise RelayError("Unknown or archived project")
            rows = db.execute(
                f"SELECT id,name,client FROM agents WHERE project_id=? AND enabled=1 AND id IN ({','.join('?' for _ in agent_ids)}) ORDER BY name",
                (project_id, *agent_ids),
            ).fetchall()
            if len(rows) != len(set(agent_ids)):
                raise RelayError("Every agent must belong to this project")
            db.execute(
                "INSERT INTO conversations(id,project_id,topic,max_messages,created_at,context,brief_path) VALUES(?,?,?,?,?,?,?)",
                (conversation_id, project_id, topic.strip(), max_messages, utc_now(), context, brief_path),
            )
            db.executemany(
                "INSERT INTO participants(conversation_id,agent_id) VALUES(?,?)",
                [(conversation_id, agent_id) for agent_id in dict.fromkeys(agent_ids)],
            )
            if brief_path:
                root = Path(db.execute("SELECT path FROM projects WHERE id=?", (project_id,)).fetchone()[0])
                brief = root / relative
                if not root.is_dir() or not brief.resolve().is_relative_to(root.resolve()):
                    raise RelayError("The project folder must be available to save its conversation brief.")
                brief.parent.mkdir(parents=True, exist_ok=True)
                members = "\n".join(f"- {row['name']} ({row['client']})" for row in rows)
                with brief.open("x", encoding="utf-8") as output:
                    cleanup.callback(brief.unlink, missing_ok=True)
                    limit_label = str(max_messages) if max_messages is not None else "Unlimited"
                    output.write(f"# {topic.strip()}\n\n{context or ''}\n\n## Participants\n\n{members}\n\n"
                                 f"Conversation ID: `{conversation_id}`\n\nMessage limit: {limit_label}\n")
            db.commit()
            cleanup.pop_all()
        return {"id": conversation_id, "project_id": project_id, "topic": topic.strip(),
                "max_messages": max_messages, "context": context, "brief_path": brief_path}

    def set_conversation_limit(self, conversation_id: str, max_messages: int | None = None) -> dict:
        if max_messages is not None and max_messages < 1:
            raise RelayError("Message limit must be positive or unlimited")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if not row:
                raise RelayError("Unknown conversation")
            if row["state"] != "open":
                raise RelayError("Conversation is closed")
            db.execute("UPDATE conversations SET max_messages=? WHERE id=?", (max_messages, conversation_id))
        return {"id": conversation_id, "max_messages": max_messages}

    def close_conversation(self, conversation_id: str):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("UPDATE conversations SET state='closed' WHERE id=?", (conversation_id,)).rowcount:
                raise RelayError("Unknown conversation")
            db.execute("UPDATE handoffs SET decision='stop',decided_at=? "
                       "WHERE conversation_id=? AND decision IS NULL", (utc_now(), conversation_id))
            db.execute("UPDATE sessions SET state='stopped' WHERE conversation_id=? "
                       "AND state IN ('active','paused','handoff_pending','awaiting_fresh')",
                       (conversation_id,))

    def _check_participant(self, db, project_id: str, conversation_id: str, agent_id: str):
        row = db.execute(
            "SELECT c.* FROM conversations c JOIN projects pr ON pr.id=c.project_id "
            "JOIN participants p ON p.conversation_id=c.id "
            "JOIN agents a ON a.id=p.agent_id WHERE c.id=? AND c.project_id=? "
            "AND p.agent_id=? AND a.project_id=? AND a.enabled=1 AND pr.archived_at IS NULL",
            (conversation_id, project_id, agent_id, project_id),
        ).fetchone()
        if not row:
            raise RelayError("Agent is not a participant in this project conversation")
        return row

    def _check_session(self, db, project_id: str, conversation_id: str, agent_id: str, session_id: str):
        self._check_participant(db, project_id, conversation_id, agent_id)
        row = db.execute(
            "SELECT * FROM sessions WHERE id=? AND conversation_id=? AND agent_id=?",
            (session_id, conversation_id, agent_id),
        ).fetchone()
        if not row or row["state"] == "superseded":
            raise RelayError("Unknown or superseded chat session; join again")
        db.execute("UPDATE sessions SET last_seen=? WHERE id=?", (utc_now(), session_id))
        return row

    def join(self, project_id: str, conversation_id: str, agent_id: str) -> dict:
        session_id = uuid.uuid4().hex
        now = utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = self._check_participant(db, project_id, conversation_id, agent_id)
            if conversation["state"] != "open":
                raise RelayError("Conversation is closed")
            previous = db.execute(
                "SELECT handoff_summary FROM sessions WHERE conversation_id=? AND agent_id=? "
                "AND handoff_summary IS NOT NULL ORDER BY rowid DESC LIMIT 1",
                (conversation_id, agent_id),
            ).fetchone()
            db.execute(
                "UPDATE handoffs SET decision='fresh',decided_at=? WHERE conversation_id=? AND agent_id=? AND decision IS NULL",
                (now, conversation_id, agent_id),
            )
            db.execute(
                "UPDATE sessions SET state='superseded' WHERE conversation_id=? AND agent_id=? AND state!='superseded'",
                (conversation_id, agent_id),
            )
            db.execute(
                "INSERT INTO sessions(id,conversation_id,agent_id,started_at,last_seen) VALUES(?,?,?,?,?)",
                (session_id, conversation_id, agent_id, now, now),
            )
            pending = db.execute(
                "SELECT COUNT(*) FROM deliveries d JOIN messages m ON m.id=d.message_id "
                "WHERE m.conversation_id=? AND d.recipient_agent_id=? AND d.ack_at IS NULL",
                (conversation_id, agent_id),
            ).fetchone()[0]
        return {"session_id": session_id, "conversation_id": conversation_id, "topic": conversation["topic"],
                "brief_path": conversation["brief_path"],
                "handoff_summary": previous[0] if previous else None, "pending_messages": pending}

    def update_status(self, project_id: str, conversation_id: str, agent_id: str, session_id: str,
                      used_tokens: int | None, remaining_tokens: int | None, source: str | None,
                      actor_name: str | None = None,
                      context_window_tokens: int | None = None) -> dict:
        if used_tokens is not None and used_tokens < 0 or remaining_tokens is not None and remaining_tokens < 0:
            raise RelayError("Token counts cannot be negative")
        if source not in (None, "client_reported", "estimate"):
            raise RelayError("Usage source must be client_reported or estimate")
        if context_window_tokens is not None and context_window_tokens < 1:
            raise RelayError("Reported context window must be positive")
        if context_window_tokens is not None and (
            (used_tokens is not None and used_tokens > context_window_tokens) or
            (remaining_tokens is not None and remaining_tokens > context_window_tokens)
        ):
            raise RelayError("Usage exceeds the reported context window; report current-chat context only")
        if actor_name is not None:
            self._validate_actor_name(actor_name)
        with self.connect() as db:
            session = self._check_session(db, project_id, conversation_id, agent_id, session_id)
            if session["state"] not in ("active", "handoff_pending"):
                raise RelayError("Session is not active")
            agent = db.execute("SELECT context_limit,warn_percent FROM agents WHERE id=?", (agent_id,)).fetchone()
            if actor_name:
                db.execute(
                    "INSERT INTO session_actors(session_id,actor_name,context_limit,used_tokens,remaining_tokens,usage_source,last_seen,context_window_tokens) "
                    "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(session_id,actor_name) DO UPDATE SET "
                    "used_tokens=excluded.used_tokens,remaining_tokens=excluded.remaining_tokens,"
                    "usage_source=excluded.usage_source,last_seen=excluded.last_seen,"
                    "context_window_tokens=excluded.context_window_tokens",
                    (session_id, actor_name, agent["context_limit"], used_tokens,
                     remaining_tokens, source, utc_now(), context_window_tokens),
                )
            else:
                db.execute(
                    "UPDATE sessions SET used_tokens=?,remaining_tokens=?,usage_source=?,context_window_tokens=? WHERE id=?",
                    (used_tokens, remaining_tokens, source, context_window_tokens, session_id),
                )
        inferred_remaining = remaining_tokens
        if inferred_remaining is None and used_tokens is not None and context_window_tokens is not None:
            inferred_remaining = context_window_tokens - used_tokens
        return {"actor_name": actor_name, "context_window_tokens": context_window_tokens,
                "warn_percent": agent["warn_percent"],
                "remaining_tokens": inferred_remaining,
                "handoff_recommended": inferred_remaining is not None and context_window_tokens is not None
                and inferred_remaining * 100 <= context_window_tokens * agent["warn_percent"]}

    @staticmethod
    def _validate_actor_name(actor_name: str):
        if not actor_name.strip() or len(actor_name) > 80 or any(ord(c) < 32 for c in actor_name):
            raise RelayError("Actor name must contain 1-80 printable characters")

    def update_actor_limit(self, session_id: str, actor_name: str, context_limit: int):
        if context_limit < 1:
            raise RelayError("Context limit must be positive")
        self._validate_actor_name(actor_name)
        with self.connect() as db:
            if not db.execute(
                "UPDATE session_actors SET context_limit=? WHERE session_id=? AND actor_name=?",
                (context_limit, session_id, actor_name),
            ).rowcount:
                raise RelayError("Unknown subagent actor")

    def send(self, project_id: str, conversation_id: str, agent_id: str, session_id: str,
             body: str, recipients: list[str] | None = None, reply_to: int | None = None,
             idempotency_key: str | None = None, kind: str = "message",
             actor_name: str | None = None) -> dict:
        if not body.strip() or len(body) > 20_000:
            raise RelayError("Message must contain 1-20,000 characters")
        if kind not in ("message", "handoff_request"):
            raise RelayError("Unsupported message kind")
        if actor_name is not None:
            self._validate_actor_name(actor_name)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = self._check_participant(db, project_id, conversation_id, agent_id)
            session = self._check_session(db, project_id, conversation_id, agent_id, session_id)
            if conversation["state"] != "open" or session["state"] != "active":
                raise RelayError("Conversation or session is not active")
            if idempotency_key:
                existing = db.execute(
                    "SELECT id FROM messages WHERE conversation_id=? AND sender_agent_id=? AND idempotency_key=?",
                    (conversation_id, agent_id, idempotency_key),
                ).fetchone()
                if existing:
                    return {"message_id": existing[0], "duplicate": True}
            if (
                conversation["max_messages"] is not None
                and db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND kind='message'", (conversation_id,)).fetchone()[0] >= conversation["max_messages"]
            ):
                raise RelayError("Conversation message limit reached")
            members = {row[0] for row in db.execute(
                "SELECT agent_id FROM participants WHERE conversation_id=?", (conversation_id,)
            )}
            recipient_ids = set(recipients) if recipients is not None else members - {agent_id}
            if not recipient_ids or agent_id in recipient_ids or not recipient_ids <= members:
                raise RelayError("Recipients must be other participants in the conversation")
            if reply_to is not None and not db.execute(
                "SELECT 1 FROM messages WHERE id=? AND conversation_id=?", (reply_to, conversation_id)
            ).fetchone():
                raise RelayError("Reply-to message is not in this conversation")
            agent = db.execute("SELECT name,context_limit FROM agents WHERE id=?", (agent_id,)).fetchone()
            context_limit = session["context_window_tokens"]
            used = session["used_tokens"]
            remaining = session["remaining_tokens"]
            source = session["usage_source"]
            if actor_name:
                actor = db.execute(
                    "SELECT * FROM session_actors WHERE session_id=? AND actor_name=?",
                    (session_id, actor_name),
                ).fetchone()
                if not actor:
                    db.execute(
                        "INSERT INTO session_actors(session_id,actor_name,context_limit,last_seen) VALUES(?,?,?,?)",
                        (session_id, actor_name, agent["context_limit"], utc_now()),
                    )
                    used = remaining = source = None
                    context_limit = None
                else:
                    context_limit, used, remaining, source = (
                        actor["context_window_tokens"], actor["used_tokens"],
                        actor["remaining_tokens"], actor["usage_source"])
                    db.execute("UPDATE session_actors SET last_seen=? WHERE session_id=? AND actor_name=?",
                               (utc_now(), session_id, actor_name))
            if remaining is None and used is not None and context_limit is not None:
                remaining = context_limit - used
            cur = db.execute(
                "INSERT INTO messages(conversation_id,sender_agent_id,kind,body,reply_to,idempotency_key,created_at,"
                "sender_session_id,context_limit,used_tokens,remaining_tokens,usage_source,actor_name) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (conversation_id, agent_id, kind, body.strip(), reply_to, idempotency_key, utc_now(),
                 session_id, context_limit, used, remaining, source, actor_name or agent["name"]),
            )
            db.executemany(
                "INSERT INTO deliveries(message_id,recipient_agent_id) VALUES(?,?)",
                [(cur.lastrowid, recipient) for recipient in sorted(recipient_ids)],
            )
        return {"message_id": cur.lastrowid, "recipients": sorted(recipient_ids), "duplicate": False}

    def read(self, project_id: str, conversation_id: str, agent_id: str, session_id: str, limit: int = 20) -> list[dict]:
        if not 1 <= limit <= 100:
            raise RelayError("Read limit must be 1-100")
        with self.connect() as db:
            self._check_session(db, project_id, conversation_id, agent_id, session_id)
            rows = db.execute(
                "SELECT m.id,m.sender_agent_id,a.name AS sender_name,m.kind,m.body,m.reply_to,m.created_at,"
                "m.sender_session_id,m.context_limit,m.used_tokens,m.remaining_tokens,m.usage_source,m.actor_name "
                "FROM deliveries d JOIN messages m ON m.id=d.message_id "
                "JOIN agents a ON a.id=m.sender_agent_id "
                "WHERE m.conversation_id=? AND d.recipient_agent_id=? AND d.ack_at IS NULL "
                "ORDER BY m.id LIMIT ?", (conversation_id, agent_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def ack(self, project_id: str, conversation_id: str, agent_id: str, session_id: str, message_id: int):
        with self.connect() as db:
            self._check_session(db, project_id, conversation_id, agent_id, session_id)
            cur = db.execute(
                "UPDATE deliveries SET ack_at=COALESCE(ack_at,?) WHERE message_id=? AND recipient_agent_id=? "
                "AND EXISTS (SELECT 1 FROM messages WHERE id=? AND conversation_id=?)",
                (utc_now(), message_id, agent_id, message_id, conversation_id),
            )
            if not cur.rowcount:
                raise RelayError("Message is not addressed to this agent")
        return {"message_id": message_id, "acknowledged": True}

    def wait(self, project_id: str, conversation_id: str, agent_id: str, session_id: str,
             timeout_seconds: int = 15) -> list[dict]:
        if not 1 <= timeout_seconds <= 30:
            raise RelayError("Wait timeout must be 1-30 seconds")
        deadline = time.monotonic() + timeout_seconds
        while True:
            items = self.read(project_id, conversation_id, agent_id, session_id)
            if items or time.monotonic() >= deadline:
                return items
            time.sleep(min(0.5, deadline - time.monotonic()))

    def _latest_session_id(self, conversation_id: str, agent_id: str) -> str:
        with self.connect() as db:
            row = db.execute(
                "SELECT id FROM sessions WHERE conversation_id=? AND agent_id=? "
                "ORDER BY rowid DESC LIMIT 1", (conversation_id, agent_id)
            ).fetchone()
        if not row:
            raise RelayError("This agent has not joined the conversation")
        return row["id"]

    def pause_participant(self, conversation_id: str, agent_id: str, summary: str = "",
                          reason: str = "rate_limit", resume_at: str | None = None) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT c.project_id FROM conversations c JOIN participants p "
                             "ON p.conversation_id=c.id WHERE c.id=? AND p.agent_id=?",
                             (conversation_id, agent_id)).fetchone()
        if not row:
            raise RelayError("Unknown conversation participant")
        return self.pause_session(row["project_id"], conversation_id, agent_id,
                                  self._latest_session_id(conversation_id, agent_id),
                                  summary.strip() or "Progress unavailable; ask this agent to read pending messages when it returns.",
                                  reason, resume_at)

    def pause_session(self, project_id: str, conversation_id: str, agent_id: str,
                      session_id: str, summary: str, reason: str = "rate_limit",
                      resume_at: str | None = None) -> dict:
        if reason not in ("rate_limit", "unavailable"):
            raise RelayError("Pause reason must be rate_limit or unavailable")
        if not summary.strip() or len(summary) > 10_000:
            raise RelayError("Pause summary must contain 1-10,000 characters")
        if resume_at is not None:
            try:
                parsed = datetime.fromisoformat(resume_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise RelayError("Reset time must be an ISO 8601 timestamp") from exc
            if parsed.tzinfo is None:
                raise RelayError("Reset time must include a timezone")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = self._check_participant(db, project_id, conversation_id, agent_id)
            session = self._check_session(db, project_id, conversation_id, agent_id, session_id)
            if conversation["state"] != "open" or session["state"] not in ("active", "paused"):
                raise RelayError("Conversation or chat session is not active")
            if session["state"] == "paused":
                return {"state": "paused", "already_paused": True}
            db.execute("UPDATE sessions SET state='paused',pause_reason=?,resume_at=?,handoff_summary=? WHERE id=?",
                       (reason, resume_at, summary.strip(), session_id))
            self._availability_notice(db, conversation_id, agent_id, session_id, "pause_notice",
                f"Paused ({reason.replace('_', ' ')})."
                + (f" Expected reset: {resume_at}." if resume_at else "")
                + f"\nProgress: {summary.strip()}"
                + "\nContinue independent work if useful; leave a summary and stop waiting for me.")
        return {"state": "paused", "reason": reason, "resume_at": resume_at}

    def resume_participant(self, conversation_id: str, agent_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT c.project_id FROM conversations c JOIN participants p "
                             "ON p.conversation_id=c.id WHERE c.id=? AND p.agent_id=?",
                             (conversation_id, agent_id)).fetchone()
        if not row:
            raise RelayError("Unknown conversation participant")
        return self.resume_session(row["project_id"], conversation_id, agent_id,
                                   self._latest_session_id(conversation_id, agent_id))

    def resume_session(self, project_id: str, conversation_id: str, agent_id: str,
                       session_id: str) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = self._check_participant(db, project_id, conversation_id, agent_id)
            session = self._check_session(db, project_id, conversation_id, agent_id, session_id)
            if conversation["state"] != "open" or session["state"] != "paused":
                raise RelayError("Chat session is not paused in an open conversation")
            db.execute("UPDATE sessions SET state='active',pause_reason=NULL,resume_at=NULL WHERE id=?",
                       (session_id,))
            self._availability_notice(db, conversation_id, agent_id, session_id,
                                      "resume_notice", "Resumed. Reading pending messages now.")
            pending = db.execute("SELECT COUNT(*) FROM deliveries d JOIN messages m ON m.id=d.message_id "
                                 "WHERE m.conversation_id=? AND d.recipient_agent_id=? AND d.ack_at IS NULL",
                                 (conversation_id, agent_id)).fetchone()[0]
        return {"state": "active", "pending_messages": pending}

    @staticmethod
    def _availability_notice(db, conversation_id: str, agent_id: str, session_id: str,
                             kind: str, body: str):
        agent = db.execute("SELECT name FROM agents WHERE id=?", (agent_id,)).fetchone()
        message = db.execute(
            "INSERT INTO messages(conversation_id,sender_agent_id,kind,body,created_at,sender_session_id,actor_name) "
            "VALUES(?,?,?,?,?,?,?)", (conversation_id, agent_id, kind, body,
                                       utc_now(), session_id, agent["name"]))
        peers = db.execute("SELECT agent_id FROM participants WHERE conversation_id=? AND agent_id!=?",
                           (conversation_id, agent_id)).fetchall()
        db.executemany("INSERT INTO deliveries(message_id,recipient_agent_id) VALUES(?,?)",
                       [(message.lastrowid, peer["agent_id"]) for peer in peers])

    def request_handoff(self, project_id: str, conversation_id: str, agent_id: str,
                        session_id: str, summary: str, actor_name: str | None = None) -> dict:
        if not summary.strip() or len(summary) > 10_000:
            raise RelayError("Handoff summary must contain 1-10,000 characters")
        if actor_name is not None:
            self._validate_actor_name(actor_name)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conversation = self._check_participant(db, project_id, conversation_id, agent_id)
            session = self._check_session(db, project_id, conversation_id, agent_id, session_id)
            if conversation["state"] != "open" or session["state"] != "active":
                raise RelayError("Session is not active")
            db.execute("UPDATE sessions SET state='handoff_pending',handoff_summary=? WHERE id=?", (summary.strip(), session_id))
            cur = db.execute(
                "INSERT INTO handoffs(conversation_id,agent_id,session_id,summary,actor_name,created_at) VALUES(?,?,?,?,?,?)",
                (conversation_id, agent_id, session_id, summary.strip(), actor_name, utc_now()),
            )
            message = db.execute(
                "INSERT INTO messages(conversation_id,sender_agent_id,kind,body,created_at,sender_session_id,actor_name) VALUES(?,?,?,?,?,?,?)",
                (conversation_id, agent_id, "handoff_request",
                 f"I may need a fresh chat. Waiting for the user to decide. Handoff summary:\n{summary.strip()}", utc_now(), session_id, actor_name),
            )
            peers = db.execute(
                "SELECT agent_id FROM participants WHERE conversation_id=? AND agent_id!=?",
                (conversation_id, agent_id),
            ).fetchall()
            db.executemany(
                "INSERT INTO deliveries(message_id,recipient_agent_id) VALUES(?,?)",
                [(message.lastrowid, peer[0]) for peer in peers],
            )
        return {"handoff_id": cur.lastrowid, "state": "pending_user_decision"}

    def get_handoff(self, project_id: str, agent_id: str, session_id: str, handoff_id: int) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM handoffs WHERE id=? AND agent_id=? AND session_id=?",
                             (handoff_id, agent_id, session_id)).fetchone()
            if not row:
                raise RelayError("Unknown handoff for this chat session")
            self._check_session(db, project_id, row["conversation_id"], agent_id, session_id)
        return {"handoff_id": handoff_id, "decision": row["decision"],
                "summary": row["summary"]}

    def decide_handoff(self, handoff_id: int, decision: str) -> dict:
        if decision not in ("continue", "fresh", "stop"):
            raise RelayError("Decision must be continue, fresh, or stop")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            if not row or row["decision"] is not None:
                raise RelayError("Unknown or already decided handoff")
            db.execute("UPDATE handoffs SET decision=?,decided_at=? WHERE id=?", (decision, utc_now(), handoff_id))
            new_state = {"continue": "active", "fresh": "awaiting_fresh", "stop": "stopped"}[decision]
            db.execute("UPDATE sessions SET state=? WHERE id=?", (new_state, row["session_id"]))
        return {"handoff_id": handoff_id, "decision": decision}

    def snapshot(self) -> dict:
        with self.connect() as db:
            projects = [dict(row) for row in db.execute("SELECT * FROM projects ORDER BY name")]
            agents = [dict(row) for row in db.execute(
                "SELECT a.*,s.last_seen,s.state AS session_state,s.used_tokens,s.remaining_tokens,s.usage_source,"
                "s.context_window_tokens,s.pause_reason,s.resume_at "
                "FROM agents a LEFT JOIN sessions s ON s.id=(SELECT id FROM sessions "
                "WHERE agent_id=a.id ORDER BY rowid DESC LIMIT 1) ORDER BY a.name"
            )]
            conversations = [dict(row) for row in db.execute(
                "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.kind='message') AS message_count "
                "FROM conversations c ORDER BY c.created_at DESC"
            )]
            participants = [dict(row) for row in db.execute(
                "SELECT p.*, EXISTS(SELECT 1 FROM sessions s WHERE s.conversation_id=p.conversation_id "
                "AND s.agent_id=p.agent_id) AS joined FROM participants p"
            )]
            participant_sessions = [dict(row) for row in db.execute(
                "SELECT s.conversation_id,s.agent_id,s.id AS session_id,s.state,s.last_seen,"
                "s.pause_reason,s.resume_at,s.handoff_summary,s.used_tokens,s.remaining_tokens,"
                "s.usage_source,s.context_window_tokens FROM sessions s WHERE s.id=(SELECT id "
                "FROM sessions latest WHERE latest.conversation_id=s.conversation_id "
                "AND latest.agent_id=s.agent_id ORDER BY rowid DESC LIMIT 1)"
            )]
            messages = [dict(row) for row in db.execute(
                "SELECT m.*,a.name AS sender_name FROM messages m JOIN agents a ON a.id=m.sender_agent_id "
                "ORDER BY m.id DESC"
            )]
            handoffs = [dict(row) for row in db.execute(
                "SELECT h.*,a.name AS agent_name FROM handoffs h JOIN agents a ON a.id=h.agent_id "
                "ORDER BY h.id DESC LIMIT 50"
            )]
            unread = [dict(row) for row in db.execute(
                "SELECT m.conversation_id,d.recipient_agent_id,COUNT(*) AS count FROM deliveries d "
                "JOIN messages m ON m.id=d.message_id WHERE d.ack_at IS NULL "
                "GROUP BY m.conversation_id,d.recipient_agent_id"
            )]
            actors = [dict(row) for row in db.execute(
                "SELECT sa.*,s.agent_id,s.conversation_id FROM session_actors sa "
                "JOIN sessions s ON s.id=sa.session_id ORDER BY sa.last_seen DESC"
            )]
        return {"projects": projects, "agents": agents, "conversations": conversations,
                "participants": participants, "participant_sessions": participant_sessions,
                "messages": messages, "handoffs": handoffs,
                "unread": unread, "actors": actors}
