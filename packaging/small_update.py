"""The small update (Windows): only Kexvyn's own files, for people who have a full version already. build.py uses this.

starter.py has a number, BASE, for what is in the installed program beside those files: Python, Qt, FFmpeg, ExifTool, RIFE and
the starter itself. The first full version released with a number is kept in dist/base1 (base2, ...), with a list of its
parts. Every later version is compared with that list:
    the same parts     dist/Kexvyn-Update-base1.zip is made, and tested inside that first full version, the oldest one that
                       someone may still have
    other parts        the build stops and says to make BASE 1 higher. Then everyone gets the whole installer once
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT))
import starter  # noqa: E402
from kexvyn import __version__  # noqa: E402

NAME = f"Kexvyn-Update-base{starter.BASE}.zip"


def git(*arguments):
    """What Git answers, or "" when it can't."""
    done = subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.stdout if done.returncode == 0 else ""


def first_full():
    """The oldest released version whose starter has this number, like "0.17.0". "" when none is released yet."""
    versions = [tag[1:] for tag in git("tag").split() if tag.startswith("v") and starter.is_version(tag[1:])]
    for version in sorted(versions, key=starter.numbers):
        if re.search(rf"^BASE = {starter.BASE}$", git("show", f"v{version}:starter.py"), re.MULTILINE):
            return version
    return ""


def fingerprint(files):
    """The same for the same names and contents."""
    whole = hashlib.sha256()
    for path in sorted(files, key=lambda path: str(path).lower()):
        with open(path, "rb") as file:
            whole.update(path.name.lower().encode() + hashlib.file_digest(file, "sha256").digest())
    return whole.hexdigest()


def parts(ffmpeg, exiftool, rife):
    """What an installed program has beside Kexvyn's own files. The three are where build.py takes the programs from."""
    import numpy
    import PySide6

    def inside(folder):
        return [path for path in Path(folder).rglob("*") if path.is_file()] if folder else []
    text = "".join((ROOT / name).read_text(encoding="utf-8") for name in ("main.py", "starter.py"))  # the same line ends
    return {"Python": ".".join(map(str, sys.version_info[:3])), "PySide6 (Qt)": PySide6.__version__, "NumPy": numpy.__version__,
            "FFmpeg": fingerprint(path for path in inside(Path(ffmpeg).parent) if path.suffix.lower() in (".exe", ".dll")),
            "ExifTool": fingerprint(inside(Path(exiftool).parent)) if exiftool else "",
            "RIFE": fingerprint(inside(rife)), "The starter": hashlib.sha256(text.encode()).hexdigest()}


def kept(base=None):
    """The folder of the first full version with this number."""
    return (base or DIST) / f"base{starter.BASE}"


def is_wanted(now, first):
    """Whether this version gets a small update: True, or False for a full version, which it then says. now: parts().
    first: first_full(). Stops the build when a part is new and BASE is not."""
    if not first or starter.numbers(__version__) <= starter.numbers(first):
        print(f"This is a full version: the first one with BASE {starter.BASE}, so there is no small update.\n", flush=True)
        return False
    try:
        old = json.loads((kept() / "parts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sys.exit(f"{kept()} is missing or damaged. It should hold the program of version {first}, to compare with and to test the "
                 f"small update in.\nBuild it again from Git's v{first}, or make BASE in starter.py 1 higher for a full version.")
    if old["version"] != first:
        sys.exit(f"{kept()} holds version {old['version']}, but the first released with BASE {starter.BASE} is {first}.")
    changed = [name for name in now if now[name] != old["parts"].get(name)]
    if changed:
        sys.exit(f"A FULL VERSION IS NEEDED. Changed since {first}: {', '.join(changed)}.\n"
                 f"Make BASE in starter.py 1 higher (now {starter.BASE}) and build again. Everyone then gets the whole installer.")
    print(f"A small update is possible: nothing but Kexvyn's own files changed since {first}.\n", flush=True)
    return True


def keep(now, program):
    """Keep this full version's program, to test later small updates in. An earlier build of it is replaced."""
    folder = kept()
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(program, folder / "Kexvyn")
    (folder / "parts.json").write_text(json.dumps({"version": __version__, "parts": now}, indent=1), encoding="utf-8")


def make():
    """Write the zip: the kexvyn folder, and update.json that says what it is. Gives back its path."""
    path = DIST / NAME
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as packed:
        for file in sorted((ROOT / "kexvyn").rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts:
                packed.write(file, file.relative_to(ROOT).as_posix())
        packed.writestr("update.json", json.dumps({"version": __version__, "base": starter.BASE}))
    print(f"{path.name}: {path.stat().st_size / 1e6:.1f} MB", flush=True)
    return path
