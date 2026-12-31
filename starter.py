"""Starts the newest Kexvyn there is: the installed one, or a small update of it. It stays the installed one's, also when an
update runs, so it is kept small and must not import anything from kexvyn before it has chosen.

A small update is only Kexvyn's own part (the kexvyn folder). It uses Python, Qt, FFmpeg and the rest of the installed
program, which itself is never changed:

    %LOCALAPPDATA%/Kexvyn Qt/updates/
        0.17.1/
            kexvyn/          the program's own files
            update.json      {"version": "0.17.1", "base": 1}, written last, so half an update is never used
        state.json           {"tries": {"0.17.1": 1}, "failed": ["0.17.1"], "tell": "0.17.1"}

An update that can't open Kexvyn's window is not used again: the version before it starts instead. An error is noticed at
once. When the program just stops, that is seen at the next start, and after two of those the update has failed.

Run from source, and on a Mac and Linux for now, there are no small updates.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Which Python, Qt, FFmpeg, ExifTool and RIFE the installed program has, as a number: 1 more when any of them changes in
# a way an update needs. An update for another number is not used.
BASE = 1
TRIES = 2  # so many times an update may stop at the start before it has failed
KEEP = 2  # so many updates are kept: the newest, and the one before it to go back to
SKIP = "KEXVYN_SKIP_UPDATES"  # versions that just failed, told to the Kexvyn that starts instead

built_in = "0"  # the installed version, known when Kexvyn has started
running = None  # the update in use, or None for the installed version
is_ready = False
again = False  # Kexvyn is to start once more when it has closed: a new update was unpacked


def is_version(text):
    return bool(re.fullmatch(r"\d+(\.\d+){1,3}", text))


def folder():
    """Where the updates are, or None when there can't be any here."""
    local = os.environ.get("LOCALAPPDATA")
    if sys.platform != "win32" or not getattr(sys, "frozen", False) or not local:
        return None
    return Path(local) / "Kexvyn Qt" / "updates"


def numbers(version):
    """ "0.17.1" -> (0, 17, 1)"""
    return tuple(int(part) for part in version.split("."))


def installed():
    """The version of the installed program. Its package is forgotten again, so that of an update can take its place."""
    from kexvyn import __version__

    del sys.modules["kexvyn"]
    return __version__


def read_state(place):
    try:
        data = json.loads((place / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    tries, failed, tell = data.get("tries"), data.get("failed"), data.get("tell")
    return {"tries": {name: count for name, count in tries.items() if type(count) is int} if isinstance(tries, dict) else {},
            "failed": [name for name in failed if isinstance(name, str)] if isinstance(failed, list) else [],
            "tell": tell if isinstance(tell, str) else ""}


def write_state(place, state):
    """Written to a new file first and then swapped in, so a crash can't leave half a file."""
    try:
        temporary = place / "state.json.new"
        temporary.write_text(json.dumps(state), encoding="utf-8")
        temporary.replace(place / "state.json")
    except OSError:
        pass  # not being able to count is no reason not to start


def updates(place, all_of_them=False):
    """The whole updates that fit this program (or all of them), the newest first: [(version, folder)]."""
    found = []
    try:
        inside = list(place.iterdir())
    except OSError:
        return []
    for one in inside:
        if not is_version(one.name) or not (one / "kexvyn" / "app.py").is_file():
            continue
        try:
            about = json.loads((one / "update.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(about, dict) and about.get("version") == one.name and (all_of_them or about.get("base") == BASE):
            found.append((one.name, one))
    return sorted(found, key=lambda update: numbers(update[0]), reverse=True)


def choose(place, version):
    """The update to start, as (version, folder), or None for the installed version."""
    state = read_state(place)
    skip = os.environ.get(SKIP, "").split()
    stopped = [name for name, count in state["tries"].items() if count >= TRIES]
    if stopped:
        state["failed"] += [name for name in stopped if name not in state["failed"]]
        state["tries"] = {name: count for name, count in state["tries"].items() if name not in stopped}
        state["tell"] = stopped[-1]
        write_state(place, state)
    return next((update for update in updates(place) if numbers(update[0]) > numbers(version)
                 and update[0] not in state["failed"] and update[0] not in skip), None)


def failed(place, version):
    """This update gave an error before its window was there: don't use it again."""
    state = read_state(place)
    state["tries"].pop(version, None)
    state["failed"] = [name for name in state["failed"] if name != version] + [version]
    state["tell"] = version
    write_state(place, state)


def start_again(version=""):
    """Kexvyn once more, without this update when one is given. What is loaded can't be taken back, so it is a new program."""
    skip = " ".join([*os.environ.get(SKIP, "").split(), version]).strip()
    arguments = sys.argv[1:]
    if not version:  # after an update: not the file that was opened with it, only its settings
        arguments = arguments[:2] if arguments[:1] == ["--settings"] else []
    subprocess.Popen([sys.executable, *arguments], close_fds=True,
                     env=os.environ | {SKIP: skip, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def forget_try():
    place = folder()
    if place and running:
        state = read_state(place)
        if state["tries"].pop(running, None) is not None:
            write_state(place, state)


def ready():
    """Kexvyn's window is there, so this version works. Gives back the version that failed before this one started, to tell
    the user once, or "". Older updates go."""
    global is_ready
    is_ready = True
    forget_try()
    place = folder()
    if not place or not place.is_dir():
        return ""
    state = read_state(place)
    tell, state["tell"] = state["tell"], ""
    if tell:
        write_state(place, state)
    clean_up(place, state)
    return tell


def clean_up(place, state):
    """Remove the updates that won't be used again: those that failed, that the installed program has overtaken or doesn't
    fit, and all but the newest ones. Only whole updates are looked at, and the one in use always stays."""
    good = [version for version, _folder in updates(place)
            if version not in state["failed"] and numbers(version) > numbers(built_in)][:KEEP]
    for version, old in updates(place, all_of_them=True):
        if version not in good and version != running:
            (old / "update.json").unlink(missing_ok=True)  # first, so it isn't used when only a part can be removed
            shutil.rmtree(old, ignore_errors=True)


def run():
    """Start the newest version that works."""
    global running, built_in
    place = folder()
    built_in = installed()
    update = choose(place, built_in) if place and place.is_dir() else None
    if update:
        running, where = update
        state = read_state(place)
        state["tries"][running] = state["tries"].get(running, 0) + 1
        write_state(place, state)
        sys.path.insert(0, str(where))
        sys.dont_write_bytecode = False  # Python keeps what it prepares from the files, so the next start is faster
    try:
        from kexvyn.app import main

        ended = main()
    except Exception:
        if not update or is_ready or "--self-test" in sys.argv:
            raise
        failed(place, running)
        start_again(running)
        return 1
    forget_try()  # it ended as it should, perhaps without a window: Kexvyn was open already
    if again:
        start_again()
    return ended
