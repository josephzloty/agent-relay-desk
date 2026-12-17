import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from agent_relay.desktop_picker import choose_mounted_folder
from agent_relay.setup import init_project, install_agent
from agent_relay.storage import RelayError, Store
from agent_relay.ui import host_project_path, list_mounted_folders, mounted_project_path


class RelayStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / "relay.sqlite3")
        (self.root / "project").mkdir()
        self.project = init_project(self.store, self.root / "project")
        self.agents = [self.store.add_agent(self.project["id"], name, client)
                       for name, client in (("Codex", "codex"), ("Claude", "claude"), ("Cursor", "cursor"))]
        self.conversation = self.store.create_conversation(
            self.project["id"], "Coordinate a design", [a["id"] for a in self.agents], 100
        )
        self.sessions = [self.store.join(self.project["id"], self.conversation["id"], a["id"])["session_id"]
                         for a in self.agents]

    def send(self, agent_index, body, recipients=None, key=None):
        return self.store.send(self.project["id"], self.conversation["id"],
                               self.agents[agent_index]["id"], self.sessions[agent_index],
                               body, recipients=recipients, idempotency_key=key)

    def read(self, agent_index):
        return self.store.read(self.project["id"], self.conversation["id"],
                               self.agents[agent_index]["id"], self.sessions[agent_index])

    def test_group_routing_acknowledgement_and_retry(self):
        first = self.send(0, "Please review this", key="first")
        retry = self.send(0, "Please review this", key="first")
        self.assertEqual(first["message_id"], retry["message_id"])
        self.assertTrue(retry["duplicate"])
        self.assertEqual(self.read(0), [])
        self.assertEqual([m["id"] for m in self.read(1)], [first["message_id"]])
        self.assertEqual([m["id"] for m in self.read(2)], [first["message_id"]])
        self.store.ack(self.project["id"], self.conversation["id"], self.agents[1]["id"],
                       self.sessions[1], first["message_id"])
        self.assertEqual(self.read(1), [])
        self.assertEqual(len(self.read(2)), 1)

        with self.assertRaises(RelayError):
            self.store.ack(self.project["id"], self.conversation["id"], self.agents[0]["id"],
                           self.sessions[0], first["message_id"])
        target = self.send(1, "Only for Cursor", recipients=[self.agents[2]["id"]])
        self.assertEqual(self.read(0), [])
        self.assertEqual([m["id"] for m in self.read(2)], [first["message_id"], target["message_id"]])

    def test_shared_brief_written_only_when_started_from_desk(self):
        folder = Path(self.project["path"]) / ".agent-relay/conversations"
        self.assertFalse(folder.exists())
        ids = [a["id"] for a in self.agents[:2]]
        context = "Compare both designs.\n\nGive the user a recommendation."
        start = self.store.create_conversation(self.project["id"], "Design", ids, context=context)
        brief = Path(self.project["path"]) / start["brief_path"]
        original = brief.read_bytes()
        self.assertIn(context, brief.read_text(encoding="utf-8"))
        for agent_id in ids:
            session = self.store.join(self.project["id"], start["id"], agent_id)
            self.assertEqual(session["brief_path"], start["brief_path"])
            self.store.send(self.project["id"], start["id"], agent_id, session["session_id"], "Reviewing")
        self.store.join(self.project["id"], start["id"], ids[0])
        self.assertEqual(list(folder.iterdir()), [brief])
        self.assertEqual(brief.read_bytes(), original)
        self.assertTrue(all(p["joined"] for p in self.store.snapshot()["participants"]
                            if p["conversation_id"] == start["id"]))

    def test_context_limit_handoff_and_fresh_chat(self):
        self.store.update_agent(self.agents[0]["id"], 500_000, 20)
        status = self.store.update_status(self.project["id"], self.conversation["id"],
                                          self.agents[0]["id"], self.sessions[0], 420_000, None,
                                          "client_reported", context_window_tokens=500_000)
        self.assertEqual(status["remaining_tokens"], 80_000)
        self.assertTrue(status["handoff_recommended"])
        handoff = self.store.request_handoff(self.project["id"], self.conversation["id"],
                                             self.agents[0]["id"], self.sessions[0], "Design chosen; tests remain")
        self.assertEqual(self.read(1)[0]["kind"], "handoff_request")
        self.assertIsNone(self.store.get_handoff(self.project["id"], self.agents[0]["id"],
                                                  self.sessions[0], handoff["handoff_id"])["decision"])
        self.store.decide_handoff(handoff["handoff_id"], "fresh")
        self.assertEqual(self.store.get_handoff(self.project["id"], self.agents[0]["id"],
                                                 self.sessions[0], handoff["handoff_id"])["decision"], "fresh")
        fresh = self.store.join(self.project["id"], self.conversation["id"], self.agents[0]["id"])
        self.assertEqual(fresh["handoff_summary"], "Design chosen; tests remain")
        with self.assertRaises(RelayError):
            self.store.send(self.project["id"], self.conversation["id"], self.agents[0]["id"],
                            self.sessions[0], "stale session")

    def test_replacing_chat_resolves_pending_handoff(self):
        identity = (self.project["id"], self.conversation["id"], self.agents[0]["id"])
        old_session = self.sessions[0]
        handoff = self.store.request_handoff(*identity, old_session, "Pending review")
        fresh = self.store.join(*identity)
        self.assertEqual(fresh["handoff_summary"], "Pending review")
        with self.assertRaises(RelayError):
            self.store.decide_handoff(handoff["handoff_id"], "continue")
        with self.assertRaises(RelayError):
            self.store.send(*identity, old_session, "stale reply")

    def test_simultaneous_writers_and_project_setup(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda i: self.send(i % 3, f"message {i}", key=f"key-{i}"), range(24)))
        self.assertEqual(len({r["message_id"] for r in results}), 24)
        self.assertEqual(len(self.read(0)), 16)
        self.assertEqual(len(self.read(1)), 16)
        self.assertEqual(len(self.read(2)), 16)
        for agent in self.agents:
            install_agent(self.store, agent)
        project_path = Path(self.project["path"])
        self.assertIn("agent-relay", (project_path / ".agents/skills/agent-relay/SKILL.md").read_text())
        self.assertIn("agent_relay_", (project_path / ".codex/config.toml").read_text())
        self.assertIn("mcpServers", json.loads((project_path / ".mcp.json").read_text()))
        self.assertIn("mcpServers", json.loads((project_path / ".cursor/mcp.json").read_text()))

    def test_docker_setup_uses_stdin_mcp_exec(self):
        with patch.dict(os.environ, {"AGENT_RELAY_CONTAINER_NAME": "relay-test"}):
            install_agent(self.store, self.agents[0])
            install_agent(self.store, self.agents[1])
        root = Path(self.project["path"])
        codex = (root / ".codex/config.toml").read_text(encoding="utf-8")
        self.assertIn('command = "docker"', codex)
        self.assertIn('"exec", "-i"', codex)
        self.assertIn('"relay-test", "python", "-m", "agent_relay", "serve"', codex)
        claude = next(iter(json.loads((root / ".mcp.json").read_text())["mcpServers"].values()))
        self.assertEqual(claude["command"], "docker")
        self.assertEqual(claude["args"][:2], ["exec", "-i"])
        self.assertIn("AGENT_RELAY_DB=", " ".join(claude["args"]))

    def test_named_subagent_context_is_delivered_to_peer(self):
        actor = "codex-qa-agent"
        status = self.store.update_status(self.project["id"], self.conversation["id"],
                                          self.agents[0]["id"], self.sessions[0],
                                          450_000, None, "client_reported", actor_name=actor,
                                          context_window_tokens=500_000)
        self.assertTrue(status["handoff_recommended"])
        sent = self.store.send(self.project["id"], self.conversation["id"],
                               self.agents[0]["id"], self.sessions[0], "QA found a race",
                               actor_name=actor)
        received = self.read(1)[0]
        self.assertEqual(received["id"], sent["message_id"])
        self.assertEqual(received["actor_name"], actor)
        self.assertEqual(received["remaining_tokens"], 50_000)
        self.store.update_actor_limit(self.sessions[0], actor, 600_000)
        self.assertEqual(self.store.snapshot()["actors"][0]["context_limit"], 600_000)

    def test_unknown_context_window_does_not_use_default_or_other_agent(self):
        identity = (self.project["id"], self.conversation["id"], self.agents[0]["id"], self.sessions[0])
        status = self.store.update_status(*identity, 14_995_049, None, "client_reported")
        self.assertIsNone(status["remaining_tokens"])
        self.assertFalse(status["handoff_recommended"])
        self.send(0, "Usage source is unclear")
        self.assertIsNone(self.read(1)[0]["remaining_tokens"])
        with self.assertRaisesRegex(RelayError, "current-chat context"):
            self.store.update_status(*identity, 14_995_049, None, "client_reported",
                                     context_window_tokens=500_000)
        self.assertIsNone(next(s for s in self.store.snapshot()["participant_sessions"]
                               if s["agent_id"] == self.agents[1]["id"])["context_window_tokens"])

    def test_existing_database_adds_pause_and_reported_window_columns(self):
        with self.store.connect() as db:
            db.execute("ALTER TABLE projects DROP COLUMN archived_at")
            for column in ("context_window_tokens", "pause_reason", "resume_at"):
                db.execute(f"ALTER TABLE sessions DROP COLUMN {column}")
            db.execute("ALTER TABLE session_actors DROP COLUMN context_window_tokens")
        reopened = Store(self.store.path)
        status = reopened.update_status(self.project["id"], self.conversation["id"],
                                        self.agents[0]["id"], self.sessions[0], 80, None,
                                        "client_reported", context_window_tokens=100)
        self.assertEqual(status["remaining_tokens"], 20)
        self.assertIn("pause_reason", reopened.snapshot()["participant_sessions"][0])
        self.assertIn("archived_at", reopened.snapshot()["projects"][0])

    def test_pause_keeps_conversation_open_and_queues_messages(self):
        identity = (self.project["id"], self.conversation["id"], self.agents[0]["id"], self.sessions[0])
        paused = self.store.pause_session(*identity, "Design reviewed; implementation remains",
                                          resume_at="2026-12-05T18:00:00+05:30")
        self.assertEqual(paused["state"], "paused")
        self.assertEqual(self.read(1)[0]["kind"], "pause_notice")
        with self.assertRaises(RelayError):
            self.send(0, "Cannot send while paused")
        peer_message = self.send(1, "Implementation complete")
        self.assertEqual(self.store.snapshot()["conversations"][0]["state"], "open")
        resumed = self.store.resume_session(*identity)
        self.assertEqual(resumed["pending_messages"], 1)
        self.assertEqual(self.read(0)[0]["id"], peer_message["message_id"])
        self.assertEqual(self.read(1)[1]["kind"], "resume_notice")
        self.store.pause_participant(self.conversation["id"], self.agents[0]["id"],
                                     "Need another break")
        fresh = self.store.join(self.project["id"], self.conversation["id"], self.agents[0]["id"])
        self.assertEqual(fresh["handoff_summary"], "Need another break")

    def test_archive_project_closes_conversations_and_restores_history(self):
        sent = self.send(0, "Keep this decision")
        archived = self.store.archive_project(self.project["id"])
        self.assertEqual(archived["closed_conversations"], 1)
        snapshot = self.store.snapshot()
        self.assertIsNotNone(snapshot["projects"][0]["archived_at"])
        self.assertEqual(snapshot["conversations"][0]["state"], "closed")
        self.assertEqual(snapshot["messages"][0]["id"], sent["message_id"])
        with self.assertRaises(RelayError):
            self.send(0, "Blocked after archive")
        with self.assertRaises(RelayError):
            self.store.create_conversation(self.project["id"], "New", [a["id"] for a in self.agents[:2]])
        self.store.restore_project(self.project["id"])
        self.assertIsNone(self.store.snapshot()["projects"][0]["archived_at"])
        self.assertEqual(self.store.snapshot()["conversations"][0]["state"], "closed")
        new = self.store.create_conversation(self.project["id"], "New", [a["id"] for a in self.agents[:2]])
        self.assertEqual(new["topic"], "New")

    def test_unlimited_messages_and_removing_limit(self):
        ids = [a["id"] for a in self.agents[:2]]
        unlimited = self.store.create_conversation(self.project["id"], "Long run", ids, context="Keep going")
        self.assertIsNone(unlimited["max_messages"])
        brief_text = (Path(self.project["path"]) / unlimited["brief_path"]).read_text(encoding="utf-8")
        self.assertIn("Message limit: Unlimited", brief_text)
        sessions = [self.store.join(self.project["id"], unlimited["id"], aid)["session_id"] for aid in ids]
        for i in range(210):
            self.store.send(self.project["id"], unlimited["id"], ids[i % 2], sessions[i % 2], f"turn {i}")
        snap = self.store.snapshot()
        convo = next(c for c in snap["conversations"] if c["id"] == unlimited["id"])
        self.assertEqual(convo["message_count"], 210)
        self.assertEqual(sum(1 for m in snap["messages"] if m["conversation_id"] == unlimited["id"]), 210)

        capped = self.store.create_conversation(self.project["id"], "Capped", ids, max_messages=1)
        capped_sessions = [self.store.join(self.project["id"], capped["id"], aid)["session_id"] for aid in ids]
        self.store.send(self.project["id"], capped["id"], ids[0], capped_sessions[0], "one")
        with self.assertRaisesRegex(RelayError, "limit reached"):
            self.store.send(self.project["id"], capped["id"], ids[1], capped_sessions[1], "two")
        self.store.set_conversation_limit(capped["id"], None)
        second = self.store.send(self.project["id"], capped["id"], ids[1], capped_sessions[1], "two")
        self.assertGreater(second["message_id"], 0)

    def test_existing_database_migrates_conversations_for_unlimited_messages(self):
        import sqlite3
        legacy_path = self.root / "legacy.sqlite3"
        db = sqlite3.connect(legacy_path)
        try:
            db.executescript("""
                CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL, path TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE agents (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    name TEXT NOT NULL, client TEXT NOT NULL, context_limit INTEGER NOT NULL DEFAULT 500000,
                    warn_percent INTEGER NOT NULL DEFAULT 20, created_at TEXT NOT NULL);
                CREATE TABLE conversations (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
                    topic TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open',
                    max_messages INTEGER NOT NULL DEFAULT 20 CHECK(max_messages > 0),
                    created_at TEXT NOT NULL);
                CREATE TABLE participants (conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    agent_id TEXT NOT NULL REFERENCES agents(id), PRIMARY KEY(conversation_id, agent_id));
                CREATE TABLE sessions (id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, agent_id TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'active', started_at TEXT NOT NULL, last_seen TEXT NOT NULL,
                    used_tokens INTEGER, remaining_tokens INTEGER, usage_source TEXT, handoff_summary TEXT,
                    FOREIGN KEY(conversation_id, agent_id) REFERENCES participants(conversation_id, agent_id));
                CREATE TABLE session_actors (session_id TEXT NOT NULL REFERENCES sessions(id), actor_name TEXT NOT NULL,
                    context_limit INTEGER NOT NULL, used_tokens INTEGER, remaining_tokens INTEGER,
                    usage_source TEXT, last_seen TEXT NOT NULL, PRIMARY KEY(session_id, actor_name));
                CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    sender_agent_id TEXT NOT NULL REFERENCES agents(id), kind TEXT NOT NULL DEFAULT 'message',
                    body TEXT NOT NULL, reply_to INTEGER REFERENCES messages(id), idempotency_key TEXT, created_at TEXT NOT NULL);
                CREATE TABLE deliveries (message_id INTEGER NOT NULL REFERENCES messages(id),
                    recipient_agent_id TEXT NOT NULL REFERENCES agents(id), ack_at TEXT, PRIMARY KEY(message_id, recipient_agent_id));
                CREATE TABLE handoffs (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    agent_id TEXT NOT NULL REFERENCES agents(id), session_id TEXT NOT NULL REFERENCES sessions(id),
                    summary TEXT NOT NULL, decision TEXT, created_at TEXT NOT NULL, decided_at TEXT);
                INSERT INTO projects VALUES ('p1', 'Proj', 'E:/tmp', '2026-01-01T00:00:00+00:00');
                INSERT INTO agents VALUES ('a1', 'p1', 'Codex', 'codex', 500000, 20, '2026-01-01T00:00:00+00:00');
                INSERT INTO agents VALUES ('a2', 'p1', 'Claude', 'claude', 500000, 20, '2026-01-01T00:00:00+00:00');
                INSERT INTO conversations VALUES ('c1', 'p1', 'Old chat', 'open', 20, '2026-01-01T00:00:00+00:00');
                INSERT INTO participants VALUES ('c1', 'a1'), ('c1', 'a2');
            """)
        finally:
            db.close()
        migrated = Store(legacy_path)
        self.assertEqual(migrated.snapshot()["conversations"][0]["max_messages"], 20)
        migrated.set_conversation_limit("c1", None)
        self.assertIsNone(migrated.snapshot()["conversations"][0]["max_messages"])
        created = migrated.create_conversation("p1", "Unlimited new", ["a1", "a2"])
        self.assertIsNone(created["max_messages"])


class RelayContainerPathTests(unittest.TestCase):
    @patch("agent_relay.desktop_picker.run_picker")
    def test_system_dialog_round_trip(self, picker):
        with tempfile.TemporaryDirectory() as temp:
            checkout = Path(temp).resolve()
            mount = checkout / "projects"
            project = mount / "My project"
            project.mkdir(parents=True)
            for host, cwd in ((str(mount), checkout), ("projects", checkout), (".", mount)):
                with self.subTest(host=host):
                    picker.return_value = str(project)
                    chosen = choose_mounted_folder(host, "", cwd)
                    picker.assert_called_with(str(mount))
                    self.assertEqual(mounted_project_path(chosen, host, mount), project)
                    picker.return_value = ""
                    self.assertEqual(choose_mounted_folder(host, chosen, cwd), "")
                    picker.assert_called_with(str(project))
            picker.return_value = str(checkout)
            with self.assertRaisesRegex(ValueError, "RELAY_PROJECTS_DIR"):
                choose_mounted_folder(".", "../", mount)
            picker.assert_called_with(str(mount))

    def test_browse_mounted_folders(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "My project" / "nested").mkdir(parents=True)
            (root / "alpha").mkdir()
            (root / "notes.txt").touch()
            for host in ("C:/Work/Projects", ".", "E:/", "/"):
                with self.subTest(host=host):
                    listing = list_mounted_folders("", host, root)
                    self.assertEqual(listing, {"path": host, "parent": None,
                                               "folders": ["alpha", "My project"]})
                    nested = list_mounted_folders("My project\\nested", host, root)
                    self.assertEqual(nested["folders"], [])
                    self.assertEqual(mounted_project_path(nested["path"], host, root),
                                     (root / "My project/nested").resolve())
                    self.assertEqual(list_mounted_folders(nested["parent"], host, root)["parent"], host)
            for invalid in ("missing", "notes.txt", "../outside"):
                with self.subTest(invalid=invalid), self.assertRaises(RelayError):
                    list_mounted_folders(invalid, ".", root)

    def test_browse_omits_links_outside_mount(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "mount"
            root.mkdir()
            try:
                (root / "external").symlink_to(temp, target_is_directory=True)
            except OSError as exc:
                self.skipTest(str(exc))
            self.assertEqual(list_mounted_folders("", ".", root)["folders"], [])
            with self.assertRaises(RelayError):
                list_mounted_folders("external", ".", root)

    def test_host_project_paths_stay_inside_mount(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "project"
            project.mkdir()
            mapped = mounted_project_path("C:\\Projects\\project", "C:/Projects", root)
            self.assertEqual(mapped, project.resolve())
            self.assertEqual(host_project_path(str(mapped), "C:/Projects", root),
                             "C:/Projects/project")
            self.assertEqual(mounted_project_path(".", ".", root), root.resolve())
            self.assertEqual(mounted_project_path("project", ".", root), project.resolve())
            self.assertEqual(host_project_path(str(project), ".", root), "./project")
            self.assertEqual(mounted_project_path("/home/example/projects/project",
                                                  "/home/example/projects", root), project.resolve())
            with self.assertRaises(RelayError):
                mounted_project_path("C:/Projects/../outside", "C:/Projects", root)
            with self.assertRaises(RelayError):
                mounted_project_path("C:/ProjectsElsewhere/project", "C:/Projects", root)
            with self.assertRaises(RelayError):
                mounted_project_path("../outside", ".", root)


class RelayMcpTests(unittest.TestCase):
    def test_stdio_tool_exchange(self):
        from mcp import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client

        async def scenario():
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                project_dir = root / "project"
                project_dir.mkdir()
                store = Store(root / "relay.sqlite3")
                project = init_project(store, project_dir)
                codex = store.add_agent(project["id"], "Codex", "codex")
                claude = store.add_agent(project["id"], "Claude", "claude")
                conversation = store.create_conversation(project["id"], "MCP smoke test", [codex["id"], claude["id"]])

                def params(agent):
                    env = os.environ.copy()
                    env.update({"AGENT_RELAY_DB": str(store.path), "AGENT_RELAY_PROJECT_ID": project["id"],
                                "AGENT_RELAY_AGENT_ID": agent["id"], "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
                    return StdioServerParameters(command=sys.executable, args=["-m", "agent_relay", "serve"], env=env)

                async with stdio_client(params(codex)) as (read_a, write_a):
                    async with ClientSession(read_a, write_a) as a:
                        await a.initialize()
                        names = {tool.name for tool in (await a.list_tools()).tools}
                        self.assertTrue({"join_conversation", "send_message", "read_messages",
                                         "pause_session", "resume_session"} <= names)
                        joined = await a.call_tool("join_conversation", {"conversation_id": conversation["id"]})
                        session_a = json.loads(joined.content[0].text)["session_id"]
                        sent = await a.call_tool("send_message", {"conversation_id": conversation["id"],
                            "session_id": session_a, "body": "Hello from Codex"})
                        self.assertFalse(sent.isError)
                async with stdio_client(params(claude)) as (read_b, write_b):
                    async with ClientSession(read_b, write_b) as b:
                        await b.initialize()
                        joined = await b.call_tool("join_conversation", {"conversation_id": conversation["id"]})
                        session_b = json.loads(joined.content[0].text)["session_id"]
                        received = await b.call_tool("read_messages", {"conversation_id": conversation["id"],
                            "session_id": session_b})
                        self.assertFalse(received.isError)
                        self.assertEqual(json.loads(received.content[0].text)["body"], "Hello from Codex")

        asyncio.run(scenario())


class RelayUiTests(unittest.TestCase):
    def test_dashboard_create_project_agents_and_conversation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project_dir = root / "project"
            project_dir.mkdir()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = os.environ.copy()
            env["AGENT_RELAY_DB"] = str(root / "relay.sqlite3")
            env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
            process = subprocess.Popen([sys.executable, "-m", "agent_relay", "ui", "--port", str(port)],
                                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            self.addCleanup(lambda: process.kill() if process.poll() is None else None)
            base = f"http://127.0.0.1:{port}"

            def get(path):
                with urlopen(base + path, timeout=3) as response:
                    return response.read()

            for _ in range(30):
                try:
                    page = get("/")
                    break
                except (URLError, TimeoutError):
                    time.sleep(0.1)
            else:
                detail = process.stderr.read().decode(errors="replace") if process.poll() is not None else "process still running"
                self.fail(f"UI did not start: {detail}")
            self.assertIn(b"Agent Relay", page)
            self.assertIn(b"Joseph M", page)
            self.assertIn(b"https://www.linkedin.com/in/joseph-madanu", page)
            self.assertIn(b"overflow-anchor:none", page)
            self.assertIn(b"renderThread", page)
            self.assertIn(b'placeholder="Unlimited"', page)
            self.assertIn(b"jump-latest", page)
            self.assertIn(b"data-reply-target", page)
            self.assertIn(b"data-refresh-now", page)
            state = json.loads(get("/api/state"))
            token = state["csrf_token"]

            def post(path, data, csrf=token):
                request = Request(base + path, data=json.dumps(data).encode(), method="POST",
                                  headers={"Content-Type": "application/json", "X-Relay-Token": csrf})
                with urlopen(request, timeout=5) as response:
                    return json.load(response)

            with self.assertRaises(HTTPError) as rejected:
                post("/api/projects", {"path": str(project_dir)}, csrf="wrong")
            self.assertEqual(rejected.exception.code, 403)
            project = post("/api/projects", {"path": str(project_dir), "name": "Test project"})
            codex = post("/api/agents", {"project_id": project["id"], "name": "Codex",
                                          "client": "codex", "context_limit": 500_000})["agent"]
            claude = post("/api/agents", {"project_id": project["id"], "name": "Claude",
                                           "client": "claude", "context_limit": 200_000})["agent"]
            post("/api/agent-settings", {"agent_id": codex["id"], "context_limit": 600_000, "warn_percent": 15})
            conversation = post("/api/conversations", {"project_id": project["id"], "topic": "UI smoke",
                                                       "agent_ids": [codex["id"], claude["id"]]})
            self.assertIsNone(conversation["max_messages"])
            capped = post("/api/conversations", {"project_id": project["id"], "topic": "Capped UI",
                                                 "agent_ids": [codex["id"], claude["id"]], "max_messages": 5})
            self.assertEqual(capped["max_messages"], 5)
            post("/api/conversations/limit", {"conversation_id": capped["id"], "max_messages": None})
            state = json.loads(get("/api/state"))
            self.assertEqual(len(state["projects"]), 1)
            self.assertEqual(len(state["agents"]), 2)
            self.assertEqual(next(c for c in state["conversations"] if c["id"] == capped["id"])["max_messages"], None)
            self.assertEqual(next(a for a in state["agents"] if a["id"] == codex["id"])["context_limit"], 600_000)
            live = Store(root / "relay.sqlite3")
            live.join(project["id"], conversation["id"], claude["id"])
            post("/api/participants/pause", {"conversation_id": conversation["id"],
                 "agent_id": claude["id"]})
            state = json.loads(get("/api/state"))
            paused = next(s for s in state["participant_sessions"]
                          if s["agent_id"] == claude["id"])
            self.assertEqual(paused["state"], "paused")
            self.assertIn("Progress unavailable", paused["handoff_summary"])
            post("/api/participants/resume", {"conversation_id": conversation["id"],
                 "agent_id": claude["id"]})
            post("/api/conversations/close", {"conversation_id": conversation["id"]})
            self.assertEqual(json.loads(get("/api/state"))["conversations"][0]["state"], "closed")
            post("/api/projects/archive", {"project_id": project["id"]})
            self.assertIsNotNone(json.loads(get("/api/state"))["projects"][0]["archived_at"])
            post("/api/projects/restore", {"project_id": project["id"]})
            self.assertIsNone(json.loads(get("/api/state"))["projects"][0]["archived_at"])
            process.terminate()
            process.wait(timeout=5)
            process.stderr.close()


if __name__ == "__main__":
    unittest.main()
