"""Projects: how the work in Merge / Edit is kept and read back. The buttons and windows are in project_bar.py.

Each project is a folder inside the projects folder, which the user chooses the first time:

    Projects/
        0001/
            project.json        its name, the clips and their parts, the cuts, and the settings of the tabs
            project.json.bak    a copy of it, so a deleted or damaged project.json loses nothing
            picture.jpg         a small picture of the first clip
            files/              only when the user chose copies: the clips, the music and the logo

The user chooses for each project whether it only remembers where its files are, or keeps copies of them.
In project.json a copy is written as files/name, so the folder can be moved; any other file by its full path.
The user's own files are only read, never moved or changed.

"content" below is what the Video page gives and takes (MainWindow.project_data and use_project):
    rows      [{"file", "piece", "start", "end", "ticked"}, ...] in the order of the list
    cuts      [[row, row, transition, seconds, frames], ...] the rows by their number, from 0
    fills     [[file, how it is fitted in], ...]
    logo, music   a file, or ""
    settings  the tabs, as in the settings file
"""
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .gallery import PROJECT_FILE, free_path
from .notes import make_thumb, read

VERSION = 1  # of project.json
PROJECTS_FOLDER = "Projects"  # the name of the projects' own folder inside a gallery folder
BACKUP_FILE = PROJECT_FILE + ".bak"
COPIES = "files"
PICTURE = "picture.jpg"
PART = 4 * 1024 * 1024  # bytes copied at a time, so a long copy can be followed and stopped


class Stopped(Exception):
    """Kexvyn is closing while the files are being copied."""


@dataclass
class Project:
    folder: Path
    name: str
    made: float  # seconds since 1970, as time.time() gives them
    changed: float
    copies: bool  # it keeps copies of its files
    content: dict  # with the files by their full path
    copied: dict = field(default_factory=dict)  # the user's file -> its copy, as files/name


def map_files(content, change):
    """The same content with every file name changed by change(name)."""
    def new(path):
        return change(path) if path else ""
    return content | {"rows": [row | {"file": new(row["file"])} for row in content["rows"]],
                      "fills": [[new(path), fill] for path, fill in content["fills"]],
                      "logo": new(content["logo"]), "music": new(content["music"])}


def files_of(content):
    """Every file the project uses, each once."""
    files = [row["file"] for row in content["rows"]] + [content["music"], content["logo"]]
    return list(dict.fromkeys(path for path in files if path))


def size_of(content):
    """How many bytes copies of its files take."""
    return sum(Path(path).stat().st_size for path in files_of(content) if Path(path).is_file())


def tidy(data):
    """The content from a project.json. Anything unusable is left out."""
    def number(value):
        return float(value) if type(value) in (int, float) and value >= 0 else None

    def items(name):
        return data[name] if isinstance(data.get(name), list) else []

    rows = [{"file": row["file"], "piece": row["piece"] if type(row.get("piece")) is int else 0,
             "start": number(row.get("start")), "end": number(row.get("end")), "ticked": row.get("ticked") is not False}
            for row in items("rows") if isinstance(row, dict) and isinstance(row.get("file"), str) and row["file"]]
    cuts = [cut for cut in items("cuts") if isinstance(cut, list) and len(cut) == 5
            and all(type(row) is int and 0 <= row < len(rows) for row in cut[:2])]
    if len(rows) != len(items("rows")):
        cuts = []  # a row was unusable, so the numbers no longer fit
    return {"rows": rows, "cuts": cuts,
            "fills": [fill for fill in items("fills") if isinstance(fill, list) and len(fill) == 2
                      and all(isinstance(text, str) for text in fill)],
            "logo": data["logo"] if isinstance(data.get("logo"), str) else "",
            "music": data["music"] if isinstance(data.get("music"), str) else "",
            "settings": data["settings"] if isinstance(data.get("settings"), dict) else {}}


def load(folder):
    """The project in this folder, or None when it isn't one. Never writes."""
    folder = Path(folder)
    data = read(folder / PROJECT_FILE) or read(folder / BACKUP_FILE)
    if data is None:
        return None

    def full(path):
        return path if Path(path).is_absolute() else str(folder / path)

    def seconds(name):
        return float(data[name]) if type(data.get(name)) in (int, float) else 0.0
    copied = data.get("copied") if isinstance(data.get("copied"), dict) else {}
    return Project(folder, str(data.get("name") or "Untitled"), seconds("made"), seconds("changed"),
                   data.get("copies") is True, map_files(tidy(data), full),
                   {own: copy for own, copy in copied.items() if isinstance(copy, str)})


def load_all(root):
    """Every project in the projects folder, the most recently saved first."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = [project for project in (load(folder) for folder in root.iterdir() if folder.is_dir()) if project]
    return sorted(found, key=lambda project: project.changed, reverse=True)


def new_folder(root):
    """The next free numbered folder (0001, 0002...)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    number = 1
    while (root / f"{number:04d}").exists():
        number += 1
    folder = root / f"{number:04d}"
    folder.mkdir()
    return folder


def unchanged(own, copy):
    """Whether the copy is still the same as the user's file: copying keeps the time it was changed."""
    a, b = own.stat(), copy.stat()
    return a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) < 2


def copy_file(source, target, on_bytes, stopped):
    """Copy in parts, under another name until it is whole."""
    half = target.with_name(target.name + ".part")
    try:
        with open(source, "rb") as reading, open(half, "wb") as writing:
            while part := reading.read(PART):
                if stopped():
                    raise Stopped
                writing.write(part)
                on_bytes(len(part))
        shutil.copystat(source, half)
        os.replace(half, target)
    finally:
        half.unlink(missing_ok=True)


def save(where, name, content, copies, old=None, on_progress=lambda fraction: None, stopped=lambda: False):
    """Write a project and return its folder. where: the projects folder, for a new one; old: the project to
    replace. When something goes wrong nothing is changed: an old project stays as it was, and a new one's
    folder is taken away again."""
    folder = old.folder if old else new_folder(where)
    made = []  # the copies made now
    try:
        if not folder.is_dir():
            raise OSError(f"The project's folder is no longer there:\n{folder}")
        names, copied = {}, dict(old.copied) if old else {}
        if copies:
            (folder / COPIES).mkdir(exist_ok=True)
            total, done = max(1, size_of(content)), 0

            def count(size):
                nonlocal done
                done += size
                on_progress(min(1.0, done / total))
            for path in files_of(content):
                own = Path(path)
                if own.parent == folder / COPIES:  # this project was opened, so it is its own copy
                    names[path] = f"{COPIES}/{own.name}"
                    continue
                if not own.is_file():
                    raise OSError(f"This file is no longer there:\n{path}")
                copy = folder / copied[path] if path in copied else None
                if copy is None or not copy.is_file() or not unchanged(own, copy):
                    copy = free_path(folder / COPIES, own.name)
                    copy_file(own, copy, count, stopped)
                    made.append(copy)
                names[path] = copied[path] = f"{COPIES}/{copy.name}"
        if stopped():
            raise Stopped
        now = time.time()
        data = {"version": VERSION, "name": name, "made": old.made if old else now, "changed": now, "copies": copies,
                "copied": copied} | map_files(content, lambda path: names.get(path, path))
        new = folder / (PROJECT_FILE + ".new")
        new.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(new, folder / PROJECT_FILE)  # swapped in whole, so a crash can't leave half a file
    except BaseException:
        if old:
            for copy in made:
                copy.unlink(missing_ok=True)
        else:
            shutil.rmtree(folder, ignore_errors=True)  # made a moment ago, with only our own copies in it
        raise
    try:  # these two help, but are never a reason not to save
        shutil.copyfile(folder / PROJECT_FILE, folder / BACKUP_FILE)
        first = next((row["file"] for row in content["rows"] if row["ticked"]), content["rows"][0]["file"])
        make_thumb(first, folder / PICTURE)
    except (OSError, IndexError):
        pass
    return folder


def for_opening(project):
    """(the content without the files that are gone, those files)."""
    content, kept = project.content, {}
    missing = [path for path in files_of(content) if not Path(path).is_file()]
    if not missing:
        return content, []
    for number, row in enumerate(content["rows"]):
        if row["file"] not in missing:
            kept[number] = len(kept)  # its old number -> its new one, for the cuts
    return content | {
        "rows": [content["rows"][number] for number in kept],
        "cuts": [[kept[cut[0]], kept[cut[1]], *cut[2:]] for cut in content["cuts"] if cut[0] in kept and cut[1] in kept],
        "logo": "" if content["logo"] in missing else content["logo"],
        "music": "" if content["music"] in missing else content["music"]}, missing
