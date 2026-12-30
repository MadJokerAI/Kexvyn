"""Audio: where the saved sounds of the Audio page are kept and how they are read and written. The page is audio_page.py.

A sound is kept as a note is (notes.py does the work): a numbered folder with a small file. It holds either a copy of
the sound, or only where the user's own file is ("linked"). The user's files are never changed, moved or deleted.

    Kexvyn Audio/
        categories.json      the names of the categories and subcategories, so an empty one is remembered too
        0001/
            audio.json       name, notes, category, subcategory, subsubcategory, length in seconds, its dates, and
                             its copy's name in "files", or the user's own file in "linked"
            audio.json.bak   a copy of it, so a deleted or damaged audio.json loses nothing
            song.mp3         the copy (not there for a linked sound)
            shape.json       how loud it is along the way, for drawing it; made again if it is lost
"""
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from . import audio_track, notes, video
from .gallery import AUDIO_FILE, PROJECT_FILE, PROMPT_FILE, STORYBOARD_FILE, Filed, free_path, read_place

AUDIO_FOLDER = "Audio"  # their own folder inside a folder that holds something else of Kexvyn's
DOCUMENTS_FOLDER = "Kexvyn Audio"  # the one suggested the first time, in Documents
SHAPE_FILE = "shape.json"  # the sound's shape, so it is read from the sound only once
BARS = 90  # how many bars the shape on a card has


@dataclass
class Sound(notes.Note, Filed):
    """A note whose title is the sound's name and whose text is the notes about it."""
    linked: str = ""  # the user's own file, when the sound isn't a copy
    seconds: float = 0.0
    category: str = ""
    subcategory: str = ""
    subsubcategory: str = ""

    FILE: ClassVar = AUDIO_FILE
    DAMAGED: ClassVar = "audio-damaged.json"
    RECOVERED: ClassVar = "Recovered audio"
    TEXT: ClassVar = "notes"

    def data(self):
        data = super().data() | {"linked": self.linked, "seconds": self.seconds, "category": self.category,
                                 "subcategory": self.subcategory}
        return data | {"subsubcategory": self.subsubcategory} if self.subsubcategory else data

    def take(self, data):
        self.linked = str(data.get("linked") or "")
        seconds = data.get("seconds")
        self.seconds = float(seconds) if type(seconds) in (int, float) and seconds > 0 else 0.0
        self.place = read_place(data)

    def sound(self):
        """The sound file itself: the copy, or the user's own."""
        return Path(self.linked) if self.linked else self.folder / (self.files[0] if self.files else "missing")

    def name(self):
        return self.title.strip() or self.sound().stem

    def matches(self, words):
        """True when every word is in its name, notes, categories or file name (case doesn't matter)."""
        found = " ".join([self.name(), self.text, *self.place, self.sound().name]).lower()
        return all(word in found for word in words.lower().split())


def place_for(chosen):
    """Where sounds go when the user chooses this folder: the folder itself, or an Audio folder of their own inside a
    gallery folder, the notes, prompts or projects folder, so they never mix."""
    place = notes.place_for(chosen, AUDIO_FOLDER)
    others = (notes.NOTE_FILE, notes.NOTE_FILE + ".bak", PROMPT_FILE, PROMPT_FILE + ".bak", PROJECT_FILE,
              STORYBOARD_FILE)
    folders = [folder for folder in place.iterdir() if folder.is_dir()] if place.is_dir() else []
    if any((folder / name).is_file() for folder in folders for name in others):
        return place / AUDIO_FOLDER
    return place


def load_all(root):
    """Every sound in the audio folder, the most recently changed first."""
    return notes.load_all(root, Sound)


def add(root, source, linked, place=("", "", "")):
    """A new entry for this sound file, as a copy or linked, in this place. Raises ValueError when it
    has no sound that can be read."""
    source = Path(source).resolve()
    try:
        seconds = video.audio_length(source)
    except Exception:  # noqa: BLE001  FFprobe can't read it
        raise ValueError("No sound could be read from it.") from None
    entry = notes.new_note(root, Sound)
    entry.seconds, entry.place = seconds, place
    try:
        if linked:
            entry.linked = str(source)
        else:
            copy = free_path(entry.folder, source.name)
            shutil.copy2(source, copy)
            entry.files = [copy.name]
        entry.save()
    except OSError:
        shutil.rmtree(entry.folder, ignore_errors=True)  # the folder just made, with half a copy in it
        raise
    return entry


def bars(peaks, count=BARS):
    """These loudness values as count bars, the loudest one 1."""
    if not peaks:
        return []
    found = [max(peaks[i * len(peaks) // count:max((i + 1) * len(peaks) // count, i * len(peaks) // count + 1)])
             for i in range(count)]
    loudest = max(found) or 1.0
    return [round(value / loudest, 3) for value in found]


def kept_shape(entry):
    """The shape read before, or None when there is none for the file as it is now."""
    data = notes.read(entry.folder / SHAPE_FILE)
    try:
        if data and data.get("size") == entry.sound().stat().st_size and isinstance(data.get("bars"), list):
            return [min(1.0, max(0.0, float(value))) for value in data["bars"]]
    except (OSError, TypeError, ValueError):
        pass
    return None


def read_shape(entry):
    """Read the shape from the sound (FFmpeg, a moment for a long one) and keep it. Run in the background."""
    size = entry.sound().stat().st_size
    found = bars(audio_track.peaks(entry.sound()))
    if found and entry.folder.is_dir():  # it may have been deleted meanwhile
        (entry.folder / SHAPE_FILE).write_text(json.dumps({"size": size, "bars": found}), encoding="utf-8")
    return found
