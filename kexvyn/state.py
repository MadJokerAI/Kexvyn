"""Remembers settings between sessions in a small JSON file."""
import json
import os
from pathlib import Path

# separate from .kexvyn.json, which belongs to the Tkinter version
STATE_FILE = Path.home() / ".kexvyn-qt.json"


def load(path):
    """Saved settings, or nothing when the file is missing or damaged."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(path, data):
    """Write a new file, then swap it in, so a crash can't leave half a file."""
    part = Path(f"{path}.part")
    try:
        part.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)
    except OSError:
        pass  # not being able to remember settings must never stop the app
