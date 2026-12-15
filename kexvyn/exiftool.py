"""Every metadata tag of a file, read with ExifTool by Phil Harvey (https://exiftool.org/).

On Windows ExifTool is exiftool.exe with its exiftool_files folder beside it; both are needed.
The installed program has them in exiftool/. Running from source, put them in tools/exiftool/
or anywhere on PATH. Without ExifTool, Kexvyn shows the shorter list FFmpeg can read.
"""
import functools
import os
import subprocess
import sys
from pathlib import Path

from .metadata import describe
from .video import NO_WINDOW, find_tool, read_tags

LONGEST = 2000  # characters of one tag; AI videos can carry a whole workflow in one


def find():
    exe = "exiftool.exe" if sys.platform == "win32" else "exiftool"
    own = os.environ.get("KEXVYN_EXIFTOOL", "")
    if own and Path(own).is_file():
        return own
    folders = []
    if getattr(sys, "frozen", False):
        folders += [Path(getattr(sys, "_MEIPASS", "")) / "exiftool", Path(sys.executable).resolve().parent / "exiftool"]
    folders.append(Path(__file__).resolve().parent.parent / "tools" / "exiftool")
    for folder in folders:
        if (folder / exe).is_file():
            return str(folder / exe)
    return find_tool("exiftool")


EXIFTOOL = find()


def read_all(path, tool=None):
    """ExifTool's full list, as when a file is dropped on exiftool(-k).exe. Raises RuntimeError."""
    tool = tool or EXIFTOOL
    try:
        stat = Path(path).stat()
    except OSError:
        stat = None
    if stat is None:  # let ExifTool say what is wrong
        return _read(str(path), tool)
    return _remembered(str(path), stat.st_mtime_ns, stat.st_size, tool)


@functools.lru_cache(maxsize=32)
def _remembered(path, _changed, _size, tool):
    """The same file, unchanged, is read once (the Keep tab and the Metadata window both show it)."""
    return _read(path, tool)


def _read(path, tool):
    if not tool:
        raise RuntimeError("ExifTool was not found.")
    # the file name goes in through stdin as UTF-8, so names like "å.mp4" work on every system
    try:
        result = subprocess.run([tool, "-charset", "UTF8", "-charset", "filename=UTF8", "-api", "LargeFileSupport=1",
                                 "-@", "-"], input=str(path) + "\n", capture_output=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"ExifTool did not run: {exc}") from exc
    text = result.stdout.strip()
    if result.returncode != 0 and not text:
        raise RuntimeError(result.stderr.strip() or "ExifTool could not read this file.")
    return shorten(text) or "This file has no metadata."


def shorten(text):
    """Cut very long tags, which would make the window slow."""
    return "\n".join(line if len(line) <= LONGEST else f"{line[:LONGEST]} …  ({len(line):,} characters)"
                     for line in text.splitlines())


def full_list(path):
    """(text, where it came from) for showing to the user. Uses FFmpeg's shorter list without ExifTool."""
    if not Path(path).is_file():
        return "That file is no longer there.", ""
    if EXIFTOOL:
        return read_all(path), "Read with ExifTool"
    return describe(read_tags(path)), "ExifTool was not found, so this is FFmpeg's shorter list"
