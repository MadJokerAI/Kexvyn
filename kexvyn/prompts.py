"""Prompts: where saved prompts are kept and how they are read and written. The page is prompts_page.py.

A prompt is kept as a note is (notes.py does the work): a numbered folder with a small file and copies of its pictures
and clips. It is linked to nothing, so it stays whole when the originals are moved or deleted.

    Kexvyn Prompts/
        categories.json      the names of the categories, so one without prompts is remembered too
        0001/
            prompt.json      title, positive, negative, category, when it was made and changed, and its files in order
            prompt.json.bak  a copy of it, so a deleted or damaged prompt.json loses nothing
            picture.png      copies of the pictures and clips added to it
            .thumbs/picture.png.jpg   a small picture of each

Each prompt knows its own category, so a lost categories.json only loses the categories without prompts.

A prompt.json that is gone or damaged is handled as for notes: read from the backup, or from the files in the folder.
"""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from . import notes
from .gallery import NO_CATEGORY, PROJECT_FILE, PROMPT_FILE, free_path, same

PROMPTS_FOLDER = "Prompts"  # their own folder inside a folder that holds something else of Kexvyn's
DOCUMENTS_FOLDER = "Kexvyn Prompts"  # the one suggested the first time, in Documents
CATEGORIES_FILE = "categories.json"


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
        self.negative, self.category = str(data.get("negative") or ""), str(data.get("category") or "").strip()

    def matches(self, words):
        """True when every word is in its title, prompts, category or a file name (case doesn't matter)."""
        found = " ".join([self.title, self.text, self.negative, self.category, *self.files]).lower()
        return all(word in found for word in words.lower().split())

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


# ----- categories. A prompt without one has "" as its category.
def categories(root, found):
    """The names of the categories, A to Z: those in categories.json and those the prompts (found) have. Never writes."""
    listed = (notes.read(Path(root) / CATEGORIES_FILE) or {}).get("categories")
    listed = [name.strip() for name in listed if isinstance(name, str)] if isinstance(listed, list) else []
    names = []
    for name in listed + [prompt.category for prompt in found]:
        if name and not any(same(name, other) for other in names):
            names.append(name)
    return sorted(names, key=str.casefold)


def save_categories(root, names):
    """Written to a new file first and then swapped in. A damaged list is kept, never written over."""
    target = Path(root) / CATEGORIES_FILE
    data = notes.read(target)
    temporary = target.with_name(CATEGORIES_FILE + ".new")
    temporary.write_text(json.dumps((data or {}) | {"categories": names}, ensure_ascii=False, indent=1), encoding="utf-8")
    if data is None and target.exists():
        target.replace(free_path(root, "categories-damaged.json"))
    temporary.replace(target)


def add_category(root, found, name):
    names = categories(root, found)
    if any(same(name, other) for other in (NO_CATEGORY, *names)):
        raise ValueError(f"“{name}” already exists.")
    save_categories(root, [*names, name])


def rename_category(root, found, old, new):
    """Rename it, in the list and in its prompts. With new as "", it is deleted and its prompts stay, without it."""
    names = [name for name in categories(root, found) if not same(name, old)]
    if any(same(new, other) for other in (NO_CATEGORY, *names)):
        raise ValueError(f"“{new}” already exists.")
    for prompt in found:  # first, so the old name is still listed if the disk stops us halfway
        if same(prompt.category, old):
            prompt.category = new
            prompt.save()
    save_categories(root, names + ([new] if new else []))
