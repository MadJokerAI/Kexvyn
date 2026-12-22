"""Projects: how the work in Merge / Edit is kept and read back. The buttons and windows are in project_bar.py
and projects_page.py.

Each project is a folder inside the projects folder, which the user chooses the first time:

    Projects/
        0001/
            project.json        its name, notes and category, the clips and their parts, the cuts, and the settings of
                                the tabs
            project.json.bak    a copy of it, so a deleted or damaged project.json loses nothing
            picture.jpg         a small picture of the first clip
            files/              only when the user chose copies: the clips, the music and the logo

The names of the categories are in Projects/categories.json (category_list.py).

The user chooses for each project whether it only remembers where its files are, or keeps copies of them.
In project.json a copy is written as files/name, so the folder can be moved; any other file by its full path.
The user's own files are only read, never moved or changed.

"content" below is what the Video page gives and takes (MainWindow.project_data and use_project):
    rows      [{"file", "piece", "start", "end", "ticked"}, ...] in the order of the list; also "sound" when its
              sound was changed: [[seconds in the file, percent], ...]
    cuts      [[row, row, transition, seconds, frames], ...] the rows by their number, from 0
    fills     [[file, how it is fitted in], ...]
    audio     your audio on the timeline (audio_track.to_data), only when there is some
    logo, music   a file, or ""
    settings  the tabs, as in the settings file
"""
import json
import os
import shutil
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop

from .audio_track import tidy as tidy_audio
from .gallery import PROJECT_FILE, free_path
from .notes import make_thumb, read
from .sound_line import tidy as tidy_sound

VERSION = 1  # of project.json
PROJECTS_FOLDER = "Projects"  # their own folder when the user chooses a gallery folder
DOCUMENTS_FOLDER = "Kexvyn Projects"  # the one suggested the first time, in Documents
BACKUP_FILE = PROJECT_FILE + ".bak"
COPIES = "files"
PICTURE = "picture.jpg"
LOOK_SECONDS = 5  # how long to look through the subfolders for moved files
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
    notes: str = ""  # the user's own, written on the Projects page
    category: str = ""  # chosen on the Projects page too
    subcategory: str = ""  # inside its category; without one it has no subcategory either

    def matches(self, words):
        """True when every word is in its name, notes, category, subcategory or the name of a clip (case doesn't
        matter)."""
        found = " ".join([self.name, self.notes, self.category, self.subcategory,
                          *(Path(row["file"]).name for row in self.content["rows"])]).lower()
        return all(word in found for word in words.lower().split())

    def save(self):
        """Write its category in project.json. Nothing else in it changes."""
        data = read_data(self)
        data.pop("category", None)
        data.pop("subcategory", None)
        write(self.folder, data | category_data(self.category, self.subcategory))


def category_data(category, subcategory):
    """How they are written in project.json: only when there are some."""
    data = {"category": category} if category else {}
    return data | {"subcategory": subcategory} if category and subcategory else data


def map_files(content, change):
    """The same content with every file name changed by change(name)."""
    def new(path):
        return change(path) if path else ""
    if content.get("audio"):
        content = content | {"audio": [block | {"file": new(block["file"])} for block in content["audio"]]}
    return content | {"rows": [row | {"file": new(row["file"])} for row in content["rows"]],
                      "fills": [[new(path), fill] for path, fill in content["fills"]],
                      "logo": new(content["logo"]), "music": new(content["music"])}


def files_of(content):
    """Every file the project uses, each once."""
    files = [row["file"] for row in content["rows"]] + [content["music"], content["logo"]]
    files += [block["file"] for block in content.get("audio", ())]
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
    for row, saved in zip(rows, (r for r in items("rows") if isinstance(r, dict) and isinstance(r.get("file"), str) and r["file"])):
        sound = tidy_sound(saved.get("sound"))
        if sound:
            row["sound"] = [list(point) for point in sound]
    cuts = [cut for cut in items("cuts") if isinstance(cut, list) and len(cut) == 5
            and all(type(row) is int and 0 <= row < len(rows) for row in cut[:2])]
    if len(rows) != len(items("rows")):
        cuts = []  # a row was unusable, so the numbers no longer fit
    content = {"rows": rows, "cuts": cuts,
            "fills": [fill for fill in items("fills") if isinstance(fill, list) and len(fill) == 2
                      and all(isinstance(text, str) for text in fill)],
            "logo": data["logo"] if isinstance(data.get("logo"), str) else "",
            "music": data["music"] if isinstance(data.get("music"), str) else "",
            "settings": data["settings"] if isinstance(data.get("settings"), dict) else {}}
    audio = tidy_audio(data.get("audio"))
    return content | {"audio": audio} if audio else content


def full_path(folder, path):
    """A file named in project.json by its full path: a copy is written there as files/name."""
    return path if Path(path).is_absolute() else str(folder / path)


def load(folder):
    """The project in this folder, or None when it isn't one. Never writes."""
    folder = Path(folder)
    data = read(folder / PROJECT_FILE) or read(folder / BACKUP_FILE)
    if data is None:
        return None

    def seconds(name):
        return float(data[name]) if type(data.get(name)) in (int, float) else 0.0
    copied = data.get("copied") if isinstance(data.get("copied"), dict) else {}
    def text(name):
        return str(data.get(name) or "").strip()
    return Project(folder, str(data.get("name") or "Untitled"), seconds("made"), seconds("changed"),
                   data.get("copies") is True, map_files(tidy(data), lambda path: full_path(folder, path)),
                   {own: copy for own, copy in copied.items() if isinstance(copy, str)},
                   data["notes"] if isinstance(data.get("notes"), str) else "",
                   text("category"), text("subcategory") if text("category") else "")


def load_all(root):
    """Every project in the projects folder, the most recently saved first."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = [project for project in (load(folder) for folder in root.iterdir() if folder.is_dir()) if project]
    return sorted(found, key=lambda project: project.changed, reverse=True)


def size_text(size):
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6))} MB"


def copies_of(project):
    """The files the project uses that are its own copies."""
    return [Path(path) for path in files_of(project.content) if Path(path).parent == project.folder / COPIES and Path(path).is_file()]


def size_of_copies(project):
    return sum(path.stat().st_size for path in copies_of(project))


def copy_name(name, taken):
    """A name for a duplicate: "Trip copy", then "Trip copy 2"..."""
    wanted, number = f"{name} copy", 2
    while wanted in taken:
        wanted, number = f"{name} copy {number}", number + 1
    return wanted


def write(folder, data):
    """Write project.json and its .bak. The new file is swapped in whole, so a crash can't leave half a file."""
    new = folder / (PROJECT_FILE + ".new")
    new.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(new, folder / PROJECT_FILE)
    try:
        shutil.copyfile(folder / PROJECT_FILE, folder / BACKUP_FILE)
    except OSError:
        pass  # it helps, but is never a reason not to save


def read_data(project):
    """What is in its project.json now, to write it again with something changed."""
    data = read(project.folder / PROJECT_FILE) or read(project.folder / BACKUP_FILE)
    if data is None:
        raise OSError(f"The project's folder is no longer there:\n{project.folder}")
    return data


def rename(project, name):
    write(project.folder, read_data(project) | {"name": name})


def write_notes(project, text):
    write(project.folder, read_data(project) | {"notes": text})


def duplicate(project, root, name, on_progress=lambda fraction: None, stopped=lambda: False):
    """Another project like this one, with copies of its own copies. Returns its folder."""
    data, files = read_data(project), copies_of(project)
    total, done = max(1, size_of_copies(project)), 0

    def count(size):
        nonlocal done
        done += size
        on_progress(min(1.0, done / total))
    folder = new_folder(root)
    try:
        if files:
            (folder / COPIES).mkdir()
        for file in files:
            copy_file(file, folder / COPIES / file.name, count, stopped)
        if (project.folder / PICTURE).is_file():
            shutil.copyfile(project.folder / PICTURE, folder / PICTURE)
        now = time.time()
        write(folder, data | {"name": name, "made": now, "changed": now})
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # made a moment ago, with only our own copies in it
        raise
    return folder


def delete_for_good(project):
    """For a drive without a Recycle Bin. Renamed first: that fails while any file in it is open, so a project is
    deleted whole or not at all."""
    going = project.folder.with_name(project.folder.name + ".deleting")
    for attempt in range(20):  # a clip just shown by the player is held a moment longer
        try:
            project.folder.rename(going)
            break
        except PermissionError:
            if attempt == 19:
                raise
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
            time.sleep(0.05)
    shutil.rmtree(going)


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
        was = load(folder) if old else None  # what the Projects page gave it stays
        data = {"version": VERSION, "name": name, "made": old.made if old else now, "changed": now, "copies": copies,
                "copied": copied, "notes": was.notes if was else ""} | map_files(content, lambda path: names.get(path, path))
        write(folder, data | (category_data(was.category, was.subcategory) if was else {}))
    except BaseException:
        if old:
            for copy in made:
                copy.unlink(missing_ok=True)
        else:
            shutil.rmtree(folder, ignore_errors=True)  # made a moment ago, with only our own copies in it
        raise
    try:  # the picture helps, but is never a reason not to save
        first = next((row["file"] for row in content["rows"] if row["ticked"]), content["rows"][0]["file"])
        make_thumb(first, folder / PICTURE)
    except (OSError, IndexError):
        pass
    return folder


def find_moved(missing, folder, used=()):
    """Look for files that are gone in this folder: {where it was: where it is now}. used: the project's other files.
    First in the same subfolders as before (clips/day 1/a.mp4 as folder/day 1/a.mp4), then by name in all its
    subfolders. A name that could be more than one file is left out, so a clip is never swapped for another."""
    folder = Path(folder)
    found, taken = {}, {os.path.normcase(Path(path)) for path in used}
    names = Counter(os.path.normcase(Path(path).name) for path in missing)

    def take(path, new):
        if os.path.normcase(new) not in taken:
            taken.add(os.path.normcase(new))
            found[path] = new.as_posix()

    for path in missing:
        parts = Path(path).parts[1:]  # without the drive
        for start in range(len(parts)):  # as many of its folders as possible first
            new = folder.joinpath(*parts[start:])
            only_name = start == len(parts) - 1
            if new.is_file() and not (only_name and names[os.path.normcase(new.name)] > 1):
                take(path, new)
                break
    wanted = {os.path.normcase(Path(path).name): path for path in missing if path not in found}
    wanted = {name: path for name, path in wanted.items() if names[name] == 1}
    places, until = {name: [] for name in wanted}, time.monotonic() + LOOK_SECONDS
    for place, folders, files in os.walk(folder) if wanted else ():
        if time.monotonic() > until:
            return found  # a very large folder: what is found by name so far may not be the only one
        folders[:] = [name for name in folders if not name.startswith(("$", "."))]  # the Recycle Bin and hidden ones
        for name in files:
            if os.path.normcase(name) in places:
                places[os.path.normcase(name)].append(Path(place) / name)
    for name, path in wanted.items():
        if len(places[name]) == 1:
            take(path, places[name][0])
    return found


def relink(project, found):
    """Write where its moved files are now in project.json. Nothing else in it changes."""
    data = read_data(project)

    def new(path):
        return found.get(full_path(project.folder, path), path)
    write(project.folder, data | map_files(tidy(data), new))


def for_opening(project):
    """(the content without the files that are gone, those files)."""
    content, kept = project.content, {}
    missing = [path for path in files_of(content) if not Path(path).is_file()]
    if not missing:
        return content, []
    for number, row in enumerate(content["rows"]):
        if row["file"] not in missing:
            kept[number] = len(kept)  # its old number -> its new one, for the cuts
    if content.get("audio"):
        content = content | {"audio": [block for block in content["audio"] if block["file"] not in missing]}
    return content | {
        "rows": [content["rows"][number] for number in kept],
        "cuts": [[kept[cut[0]], kept[cut[1]], *cut[2:]] for cut in content["cuts"] if cut[0] in kept and cut[1] in kept],
        "logo": "" if content["logo"] in missing else content["logo"],
        "music": "" if content["music"] in missing else content["music"]}, missing
