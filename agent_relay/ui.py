"""Local management UI and JSON endpoints."""

from __future__ import annotations

import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlparse

from .folder_picker import run_picker
from .setup import init_project, install_agent
from .storage import RelayError, Store, DEFAULT_CONTEXT_LIMIT


def mounted_project_path(raw: str, host_root: str, container_root: Path) -> Path:
    """Map a browser-entered host project path into the mounted container tree."""
    root = container_root.resolve()
    host = host_root.rstrip("/\\").replace("\\", "/")
    value = raw.strip().replace("\\", "/")
    if value.casefold() == host.casefold():
        candidate = root
    elif value.casefold().startswith(host.casefold() + "/"):
        relative = value[len(host) + 1:]
        candidate = root.joinpath(*relative.split("/"))
    else:
        if len(value) > 1 and value[1] == ":":
            raise RelayError("Project folder must be inside the mounted projects directory")
        supplied = Path(value)
        candidate = supplied if supplied.is_absolute() else root / supplied
    candidate = candidate.resolve()
    if not candidate.is_relative_to(root):
        raise RelayError("Project folder must be inside the mounted projects directory")
    return candidate


def host_project_path(path: str, host_root: str, container_root: Path) -> str:
    try:
        relative = Path(path).resolve().relative_to(container_root.resolve())
    except ValueError:
        return path
    suffix = relative.as_posix()
    return host_root if suffix == "." else host_root.rstrip("/\\") + "/" + suffix


def list_mounted_folders(raw: str, host_root: str, container_root: Path) -> dict:
    root = container_root.resolve()
    current = mounted_project_path(raw, host_root, root)
    if not current.is_dir():
        raise RelayError("Folder not found. Browse from the projects directory or edit the path.")
    folders = []
    for entry in current.iterdir():
        try:
            if entry.is_dir() and entry.resolve().is_relative_to(root):
                folders.append(entry.name)
        except (OSError, RuntimeError):
            continue
    return {
        "path": host_project_path(str(current), host_root, root),
        "parent": host_project_path(str(current.parent), host_root, root) if current != root else None,
        "folders": sorted(folders, key=str.casefold),
    }


def serve_ui(store: Store | None = None, port: int = 8765):
    store = store or Store()
    host_root = os.environ.get("AGENT_RELAY_HOST_PROJECT_ROOT")
    mounted_root = Path(os.environ.get("AGENT_RELAY_CONTAINER_PROJECT_ROOT", "/workspace")) if host_root else None
    csrf_token = secrets.token_urlsafe(32)
    picker_lock = threading.Lock()
    page = files("agent_relay").joinpath("static/index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def _trusted_host(self) -> bool:
            host = self.headers.get("Host", "")
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _send(self, status: int, content: bytes, content_type: str):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            connections = "'self' http://127.0.0.1:18765" if mounted_root else "'self'"
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline' 'self'; script-src 'unsafe-inline' 'self'; connect-src " + connections)
            self.end_headers()
            self.wfile.write(content)

        def _json(self, status: int, value):
            self._send(status, json.dumps(value).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._trusted_host():
                self._json(403, {"error": "Local host only"})
                return
            path = urlparse(self.path).path
            if path == "/":
                self._send(200, page, "text/html; charset=utf-8")
            elif path == "/api/state":
                data = store.snapshot()
                if mounted_root:
                    for project in data["projects"]:
                        project["display_path"] = host_project_path(project["path"], host_root, mounted_root)
                data["folder_picker_available"] = True
                data["host_project_root"] = host_root
                data["csrf_token"] = csrf_token
                data["default_context_limit"] = DEFAULT_CONTEXT_LIMIT
                self._json(200, data)
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            if not self._trusted_host() or self.headers.get("X-Relay-Token") != csrf_token:
                self._json(403, {"error": "Forbidden"})
                return
            origin = self.headers.get("Origin")
            if origin and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                self._json(403, {"error": "Forbidden origin"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if size < 1 or size > 1_000_000:
                    raise RelayError("Invalid request size")
                data = json.loads(self.rfile.read(size))
                path = urlparse(self.path).path
                if path == "/api/folders/list" and mounted_root:
                    result = list_mounted_folders(data.get("path", ""), host_root, mounted_root)
                elif path == "/api/folders/choose":
                    if mounted_root:
                        raise RelayError("Use the mounted folder browser.")
                    if not picker_lock.acquire(blocking=False):
                        raise RelayError("A folder chooser is already open on your desktop.")
                    try:
                        result = {"path": run_picker(data.get("path", ""))}
                    finally:
                        picker_lock.release()
                elif path == "/api/projects":
                    folder = (mounted_project_path(data["path"], host_root, mounted_root)
                              if mounted_root else Path(data["path"]))
                    result = init_project(store, folder, data.get("name"))
                elif path == "/api/projects/archive":
                    result = store.archive_project(data["project_id"])
                elif path == "/api/projects/restore":
                    result = store.restore_project(data["project_id"])
                elif path == "/api/agents":
                    agent = store.add_agent(data["project_id"], data["name"], data["client"],
                                            int(data.get("context_limit", DEFAULT_CONTEXT_LIMIT)))
                    result = {"agent": agent, "setup": install_agent(store, agent)}
                elif path == "/api/agent-settings":
                    store.update_agent(data["agent_id"], int(data["context_limit"]),
                                       int(data["warn_percent"]))
                    result = {"updated": True}
                elif path == "/api/agents/enabled":
                    if not isinstance(data["enabled"], bool):
                        raise RelayError("enabled must be true or false")
                    store.set_agent_enabled(data["agent_id"], data["enabled"])
                    result = {"enabled": data["enabled"]}
                elif path == "/api/actors/settings":
                    store.update_actor_limit(data["session_id"], data["actor_name"],
                                             int(data["context_limit"]))
                    result = {"updated": True}
                elif path == "/api/agents/install":
                    with store.connect() as db:
                        agent = db.execute("SELECT * FROM agents WHERE id=?", (data["agent_id"],)).fetchone()
                    if not agent:
                        raise RelayError("Unknown agent")
                    result = {"setup": install_agent(store, dict(agent))}
                elif path == "/api/conversations":
                    raw_limit = data.get("max_messages")
                    max_messages = int(raw_limit) if raw_limit not in (None, "") else None
                    result = store.create_conversation(data["project_id"], data["topic"],
                                                       data["agent_ids"], max_messages,
                                                       context=data.get("context"))
                elif path == "/api/conversations/limit":
                    raw_limit = data.get("max_messages")
                    max_messages = int(raw_limit) if raw_limit not in (None, "") else None
                    result = store.set_conversation_limit(data["conversation_id"], max_messages)
                elif path == "/api/conversations/close":
                    store.close_conversation(data["conversation_id"])
                    result = {"closed": True}
                elif path == "/api/handoffs/decide":
                    result = store.decide_handoff(int(data["handoff_id"]), data["decision"])
                elif path == "/api/participants/pause":
                    result = store.pause_participant(data["conversation_id"], data["agent_id"],
                        data.get("summary", ""), data.get("reason", "rate_limit"), data.get("resume_at"))
                elif path == "/api/participants/resume":
                    result = store.resume_participant(data["conversation_id"], data["agent_id"])
                else:
                    self._json(404, {"error": "Not found"})
                    return
                self._json(200, result)
            except (OSError, RelayError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})

        def log_message(self, fmt, *args):
            # Keep the terminal usable while the dashboard polls.
            if not self.path.startswith("/api/state"):
                super().log_message(fmt, *args)

    server = ThreadingHTTPServer((os.environ.get("AGENT_RELAY_BIND_HOST", "127.0.0.1"), port), Handler)
    print(f"Agent Relay UI: http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
