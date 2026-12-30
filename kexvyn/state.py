"""Remembers settings between sessions in a small JSON file.

Each time Kexvyn has started with a good file, those settings are written to a backup beside it (.bak). When the file is
damaged, by a disk error say, or has values that Kexvyn can't use, the backup is used: the settings as they were when Kexvyn was started the last time. The backup is
not written while Kexvyn runs, so whatever damages the file then can't reach both.
"""
import json
import os
import shutil
import time
from pathlib import Path

from .error_log import log

# separate from .kexvyn.json, which belongs to the Tkinter version
STATE_FILE = Path.home() / ".kexvyn-qt.json"


def read(path):
    """The settings in this file, or None when it is damaged or can't be read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def choices(path):
    """The settings to start with, the best first: the file, its backup, and none (the first settings). Kexvyn takes the
    next ones when it can't use these. Each comes with what to tell the user, "" when nothing is wrong.
    Without a file it is a first start: the backup is left alone then, so deleting the file still is a way to begin again."""
    path = Path(path)
    if not path.exists():
        yield {}, ""
        return
    data = read(path)
    if data is not None:
        yield data, ""
    # the file is damaged, or has values in it that Kexvyn can't use
    copy(path, path.with_suffix(".damaged.json"))  # soon a new file takes its place. Someone may still get something out of this one
    backup = backup_of(path)
    data = read(backup)
    if data is not None:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(backup.stat().st_mtime))
        yield data, told(f"Kexvyn's settings file was damaged, so its backup from {when} is used. "
                         "What you changed in the settings after that is gone.")
    yield {}, told("Kexvyn's settings file was damaged, and there is no backup that can be used. "
                   "So Kexvyn starts with its first settings.")


def told(said):
    log.write(said)
    return f"{said}\n\nYour Gallery, notes, prompts and projects are not in that file: nothing in them has changed."


def backup_of(path):
    return Path(f"{path}.bak")


def copy(path, to):
    """By way of a new file, so a crash can't leave half a copy."""
    part = Path(f"{to}.part")
    try:
        shutil.copyfile(path, part)
        os.replace(part, to)
    except OSError:
        pass  # a help, never a reason not to start


def save(path, data):
    """Write a new file, then swap it in, so a crash can't leave half a file."""
    part = Path(f"{path}.part")
    try:
        part.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)
    except OSError:
        pass  # not being able to remember settings must never stop the app
