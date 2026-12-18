"""Notes & Ideas: where notes are kept and how they are read and written. The page is notes_page.py.

Each note is a folder inside the notes folder. The user chooses that folder on the page; by default it is
"Notes" inside the first gallery folder. A gallery folder is never used as it is: its notes get their own
"Notes" folder inside it, so they don't mix with the gallery's items.

    Notes/
        0001/
            note.json        title, text, when it was made and changed, and its files in order
            clip.mp4         copies of the clips and pictures added to the note
            .thumbs/clip.mp4.jpg   a small picture of each, made when it is added

Files are copied, so a note keeps working when the original is moved or deleted.
"""
import json
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader

from .gallery import THUMB_WIDTH, free_path, grab_frame, is_image, is_video, seconds_of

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

    def path(self, name):
        return self.folder / name

    def thumb(self, name):
        return self.folder / THUMBS / f"{name}.jpg"

    def save(self):
        """Write note.json. Written to a new file first and then swapped in, so a crash can't leave half a file."""
        data = {"title": self.title, "text": self.text, "made": self.made, "changed": self.changed,
                "files": self.files}
        temporary = self.folder / (NOTE_FILE + ".new")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.folder / NOTE_FILE)

    def matches(self, words):
        """True when every word is in the title, the text or a file name (case doesn't matter)."""
        found = " ".join([self.title, self.text, *self.files]).lower()
        return all(word in found for word in words.lower().split())

    def add_file(self, source):
        """Copy a clip or picture into the note and make its small picture. Returns the copy's name."""
        source = Path(source)
        copy = free_path(self.folder, source.name)  # never overwrites: a second "a.png" becomes "a_2.png"
        shutil.copy2(source, copy)
        make_thumb(copy, self.thumb(copy.name))
        self.files.append(copy.name)
        self.changed = time.time()
        self.save()
        return copy.name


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


def place_for(chosen):
    """Where notes go when the user chooses this folder: the folder itself, or, for a gallery folder
    (or any folder inside one), a separate Notes folder in that gallery."""
    chosen = Path(chosen)
    gallery = next((place for place in (chosen, *chosen.parents) if (place / "gallery.json").is_file()), None)
    return gallery / NOTES_FOLDER if gallery else chosen


def usable(path):
    """Clips and pictures can be added to a note; other files can't."""
    return Path(path).is_file() and (is_video(path) or is_image(path))


def load(folder):
    """The note in this folder, or None when it has no readable note.json."""
    folder = Path(folder)
    try:
        data = json.loads((folder / NOTE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    def number(name):
        value = data.get(name)
        return float(value) if type(value) in (int, float) else 0.0

    files = data.get("files")
    files = [name for name in files if isinstance(name, str) and name] if isinstance(files, list) else []
    return Note(folder, str(data.get("title") or ""), str(data.get("text") or ""), number("made"), number("changed"),
                files)


def load_all(root):
    """Every note in the notes folder, the most recently changed first."""
    root = Path(root)
    if not root.is_dir():
        return []
    notes = [note for note in (load(folder) for folder in root.iterdir() if folder.is_dir()) if note]
    return sorted(notes, key=lambda note: note.changed, reverse=True)


def new_note(root):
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
    note = Note(folder, made=now, changed=now)
    note.save()
    return note
