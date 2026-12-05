"""Host-side folder dialog for the loopback Docker dashboard."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .folder_picker import run_picker


PICKER_PORT = 18765
DASHBOARD_ORIGINS = {"http://127.0.0.1:8765", "http://localhost:8765"}


def choose_mounted_folder(host_root: str, initial: str, compose_dir: Path) -> str:
    root = (compose_dir / host_root).resolve()
    if not root.is_dir():
        raise ValueError("The projects directory is unavailable on this computer.")
    # Display paths can include a relative Compose mount prefix, e.g. ./projects/app.
    typed = Path(initial)
    if typed.is_relative_to(Path(host_root)):
        typed = typed.relative_to(Path(host_root))
    start = (root / typed).resolve()
    if not start.is_relative_to(root) or not start.is_dir():
        start = root
    choice = run_picker(str(start))
    if not choice:
        return ""
    selected = Path(choice).resolve()
    if not selected.is_relative_to(root):
        raise ValueError(f"Docker can access folders inside {root}. To use this folder, change "
                         "RELAY_PROJECTS_DIR and recreate the relay container.")
    relative = selected.relative_to(root)
    return (Path(host_root) / relative).as_posix()


class PickerHandler(BaseHTTPRequestHandler):
    def reply(self, status, payload=None):
        body = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        if self.headers.get("Origin") in DASHBOARD_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Relay-Picker")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        return (self.path == "/choose" and
                self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}" and
                self.headers.get("Origin") in DASHBOARD_ORIGINS)

    def do_OPTIONS(self):
        self.reply(204 if self.allowed() else 403)

    def do_POST(self):
        if not self.allowed() or self.headers.get("X-Relay-Picker") != "1":
            self.reply(403, {"error": "Local relay dashboard only."})
            return
        if not self.server.picker_lock.acquire(blocking=False):
            self.reply(409, {"error": "A system folder dialog is already open."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 65536:
                raise ValueError("Invalid folder request.")
            data = json.loads(self.rfile.read(size))
            path = choose_mounted_folder(data["root"], data["path"], self.server.compose_dir)
            self.reply(200, {"path": path})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.reply(400, {"error": str(exc)})
        finally:
            self.server.picker_lock.release()


def main():
    compose_dir = Path.cwd()
    if not (compose_dir / "compose.yaml").is_file():
        raise SystemExit("Start the desktop picker from the Relay Desk checkout containing compose.yaml.")
    with ThreadingHTTPServer(("127.0.0.1", PICKER_PORT), PickerHandler) as server:
        server.compose_dir = compose_dir
        server.picker_lock = threading.Lock()
        print("System folder picker ready for the Docker dashboard. Press Ctrl+C to stop.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
