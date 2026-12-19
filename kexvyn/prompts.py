"""Prompts: where saved prompts are kept and how they are read and written. The page is prompts_page.py.

A prompt is kept as a note is (notes.py does the work): a numbered folder with a small file and copies of its pictures
and clips. It is linked to nothing, so it stays whole when the originals are moved or deleted.

    Kexvyn Prompts/
        0001/
            prompt.json      title, positive, negative, category, when it was made and changed, and its files in order
            prompt.json.bak  a copy of it, so a deleted or damaged prompt.json loses nothing
            picture.png      copies of the pictures and clips added to it
            .thumbs/picture.png.jpg   a small picture of each

A prompt.json that is gone or damaged is handled as for notes: read from the backup, or from the files in the folder.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from . import notes
from .gallery import PROJECT_FILE, PROMPT_FILE

PROMPTS_FOLDER = "Prompts"  # their own folder inside a folder that holds something else of Kexvyn's
DOCUMENTS_FOLDER = "Kexvyn Prompts"  # the one suggested the first time, in Documents


@dataclass
class Prompt(notes.Note):
    """A note whose text is the positive prompt, with a negative one and a category beside it."""
    negative: str = ""
    category: str = ""

    FILE: ClassVar = PROMPT_FILE
    DAMAGED: ClassVar = "prompt-damaged.json"
    RECOVERED: ClassVar = "Recovered prompt"
    TEXT: ClassVar = "positive"

    def data(self):
        return super().data() | {"negative": self.negative, "category": self.category}

    def take(self, data):
        self.negative, self.category = str(data.get("negative") or ""), str(data.get("category") or "")

    def name(self):
        """What it is called on the page: its title, or else how its prompt starts."""
        return self.title.strip() or " ".join(self.text.split())[:60] or "Untitled"


def place_for(chosen):
    """Where prompts go when the user chooses this folder: the folder itself, or a Prompts folder of their own inside
    a gallery folder, the notes folder or the projects folder, so they never mix."""
    place = notes.place_for(chosen, PROMPTS_FOLDER)
    others = (notes.NOTE_FILE, notes.NOTE_FILE + ".bak", PROJECT_FILE)
    folders = [folder for folder in place.iterdir() if folder.is_dir()] if place.is_dir() else []
    if any((folder / name).is_file() for folder in folders for name in others):
        return place / PROMPTS_FOLDER
    return place


def load(folder):
    return notes.load(folder, Prompt)


def load_all(root):
    """Every prompt in the prompts folder, the most recently changed first."""
    return notes.load_all(root, Prompt)


def new_prompt(root):
    """A new, empty prompt in the next free numbered folder (0001, 0002...)."""
    return notes.new_note(root, Prompt)
