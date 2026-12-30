"""Notes & Ideas: where notes are kept and how they are read and written. The page is notes_page.py.

Each note is a folder inside the notes folder. The user chooses that folder on the page; by default it is
"Notes" inside the first gallery folder. A gallery folder is never used as it is: its notes get their own
"Notes" folder inside it, so they don't mix with the gallery's items.

    Notes/
        0001/
            note.json        title, text, when it was made and changed, and its files in order
            note.json.bak    a copy of it, so a deleted or damaged note.json loses nothing
            clip.mp4         copies of the clips and pictures added to the note
            .thumbs/clip.mp4.jpg   a small picture of each, made when it is added

Files are copied, so a note keeps working when the original is moved or deleted.

A note whose note.json is gone or damaged is read from note.json.bak. With neither, a numbered note folder
that still holds clips or pictures comes back as a "Recovered note" with them. load() never writes; the page
saves a recovered note again, and a damaged note.json is then kept as note-damaged.json. Nothing is deleted.

The Prompts page keeps its prompts in the same way: prompts.py has a Prompt, which is a Note with other names for its
files. load(), load_all() and new_note() take it as "kind".
"""
import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader

from .gallery import (AUDIO_FILE, PROMPT_FILE, STORYBOARD_FILE, THUMB_WIDTH, free_path, grab_frame, is_image, is_video,
                      seconds_of)

NOTE_FILE = "note.json"
NOTES_FOLDER = "Notes"  # the name of the notes' own folder inside a gallery folder
THUMBS = ".thumbs"


@dataclass
class Note:
    folder: Path
    title: str = ""
    text: str = ""
    made: float = 0.0  # seconds since 1970, as time.time() gives them
    changed: float = 0.0
    files: list = field(default_factory=list)  # names of the copies in the folder, in the order shown
    recovered: bool = False  # read from the backup or from its files, as its note.json was gone or damaged

    FILE: ClassVar = NOTE_FILE
    DAMAGED: ClassVar = "note-damaged.json"
    RECOVERED: ClassVar = "Recovered note"  # its title when nothing but its files was left
    TEXT: ClassVar = "text"  # what the text is called in the file

    def data(self):
        """What is written in the file."""
        return {"title": self.title, self.TEXT: self.text, "made": self.made, "changed": self.changed,
                "files": self.files}

    def take(self, data):
        """Read what only this kind has. A note has nothing more."""

    def path(self, name):
        return self.folder / name

    def thumb(self, name):
        return self.folder / THUMBS / f"{name}.jpg"

    def save(self):
        """Write note.json. Written to a new file first and then swapped in, so a crash can't leave half a file."""
        temporary = self.folder / (self.FILE + ".new")
        temporary.write_text(json.dumps(self.data(), ensure_ascii=False, indent=1), encoding="utf-8")
        target = self.folder / self.FILE
        if target.exists() and read(target) is None:  # damaged: kept, never written over
            target.replace(free_path(self.folder, self.DAMAGED))
        temporary.replace(target)
        try:  # a second copy, so a deleted or damaged note.json loses nothing
            shutil.copyfile(target, self.folder / (self.FILE + ".bak"))
        except OSError:
            pass  # the backup is a help, never a reason not to save
        self.recovered = False

    def matches(self, words):
        """True when every word is in the title, the text or a file name (case doesn't matter)."""
        found = " ".join([self.title, self.text, *self.files]).lower()
        return all(word in found for word in words.lower().split())

    def add_file(self, source):
        """Copy a clip or picture into the note and make its small picture. Returns the copy's name."""
        source = Path(source)
        copy = free_path(self.folder, source.name)  # never overwrites: a second "a.png" becomes "a_2.png"
        shutil.copy2(source, copy)
        self.list_file(copy.name)
        return copy.name

    def list_file(self, name):
        """Put a file that is in the note's folder on its list, and make its small picture."""
        make_thumb(self.path(name), self.thumb(name))
        self.files.append(name)
        self.changed = time.time()
        self.save()


def make_thumb(media, dest):
    """A small picture of a clip (a frame from its middle) or of a picture. False if none could be made."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if is_video(media):
        seconds = seconds_of(media) or 0
        return grab_frame(media, dest, seconds / 2) or grab_frame(media, dest, 0)
    reader = QImageReader(str(media))
    reader.setAutoTransform(True)  # phones store pictures sideways with a note to turn them
    image = reader.read()
    if image.isNull():
        return False
    if image.width() > THUMB_WIDTH:
        image = image.scaled(QSize(THUMB_WIDTH, THUMB_WIDTH * 4), Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image.save(str(dest), "JPG", 88)


def place_for(chosen, name=NOTES_FOLDER):
    """Where notes go when the user chooses this folder: the folder itself, or, for a gallery folder
    (or any folder inside one), a separate Notes folder in that gallery. Projects use it too, with their own name."""
    chosen = Path(chosen)
    gallery = next((place for place in (chosen, *chosen.parents) if (place / "gallery.json").is_file()), None)
    return gallery / name if gallery else chosen


def usable(path):
    """Clips and pictures can be added to a note; other files can't."""
    return Path(path).is_file() and (is_video(path) or is_image(path))


def read(path):
    """What a note.json (or its backup) holds, or None when it is missing or can't be used."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def media_in(folder):
    """The clips and pictures in a note folder, oldest first."""
    found = [path for path in folder.iterdir() if path.is_file() and not path.name.startswith(".")
             and (is_video(path) or is_image(path))]
    return sorted(found, key=lambda path: (path.stat().st_mtime, path.name))


def load(folder, kind=Note):
    """The note in this folder, or None when it isn't one. Never writes."""
    folder = Path(folder)
    data, recovered = read(folder / kind.FILE), False
    if data is None:
        data, recovered = read(folder / (kind.FILE + ".bak")), True
    if data is None:
        others = [name for name in (NOTE_FILE, PROMPT_FILE, AUDIO_FILE, STORYBOARD_FILE) if name != kind.FILE]
        if any((folder / name).exists() for other in others for name in (other, other + ".bak")):
            return None  # a prompt, sound or storyboard among the notes, or a note among those: left alone
        # nothing to read: a numbered folder that was made as a note still shows, with its files
        made_by_us = re.fullmatch(r"\d{4,}", folder.name) and any(
            (folder / name).exists() for name in (kind.FILE, THUMBS, kind.DAMAGED))
        found = media_in(folder) if made_by_us else []
        if not found:
            return None
        newest = max(path.stat().st_mtime for path in found)
        return kind(folder, kind.RECOVERED, "", found[0].stat().st_mtime, newest, [path.name for path in found], True)

    def number(name):
        value = data.get(name)
        return float(value) if type(value) in (int, float) else 0.0

    files = data.get("files")
    files = [name for name in files if isinstance(name, str) and name] if isinstance(files, list) else []
    if recovered:  # the backup may be from before the last file was added
        files += [path.name for path in media_in(folder) if path.name not in files]
    note = kind(folder, str(data.get("title") or ""), str(data.get(kind.TEXT) or ""), number("made"), number("changed"),
                files, recovered)
    note.take(data)
    return note


def load_all(root, kind=Note):
    """Every note in the notes folder, the most recently changed first."""
    root = Path(root)
    if not root.is_dir():
        return []
    notes = [note for note in (load(folder, kind) for folder in root.iterdir() if folder.is_dir()) if note]
    # two changed at the very same time: the one with the higher number, which is the newer, goes first
    return sorted(notes, key=lambda note: (note.changed, note.folder.name), reverse=True)


def new_note(root, kind=Note):
    """A new, empty note in the next free numbered folder (0001, 0002...)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    taken = {folder.name for folder in root.iterdir()}
    number = 1
    while f"{number:04d}" in taken:
        number += 1
    folder = root / f"{number:04d}"
    folder.mkdir()
    now = time.time()
    note = kind(folder, made=now, changed=now)
    note.save()
    return note
