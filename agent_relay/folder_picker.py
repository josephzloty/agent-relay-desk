"""Show the desktop's folder chooser on its own GUI thread."""

import json
import subprocess
import sys
from pathlib import Path


def run_picker(initial: str) -> str:
    """Run the dialog on a fresh GUI main thread, including on macOS."""
    picker = subprocess.run(
        [sys.executable, "-m", "agent_relay.folder_picker", initial],
        capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if picker.returncode:
        raise OSError("Could not open the system folder dialog. Check that desktop Python includes Tk.")
    return json.loads(picker.stdout)


def choose_folder(initial: str) -> str:
    from tkinter import Tk, filedialog

    folder = Path(initial).expanduser() if initial else Path.cwd()
    root = Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        return filedialog.askdirectory(
            parent=root, title="Choose a project folder", mustexist=True,
            initialdir=str(folder if folder.is_dir() else Path.cwd()),
        )
    finally:
        root.destroy()


if __name__ == "__main__":
    print(json.dumps(choose_folder(sys.argv[1])))
