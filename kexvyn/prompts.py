"""Prompts: where saved prompts are kept and how they are read and written. The page is prompts_page.py.

A prompt is kept as a note is (notes.py does the work): a numbered folder with a small file and copies of its pictures
and clips. It is linked to nothing, so it stays whole when the originals are moved or deleted.

    Kexvyn Prompts/
        categories.json      the names of the categories and subcategories, so one without prompts is remembered too
        0001/
            prompt.json      title, positive, negative, category, subcategory, settings (model, seed and so on), when it
                             was made and changed, and its files
            prompt.json.bak  a copy of it, so a deleted or damaged prompt.json loses nothing
            picture.png      copies of the pictures and clips added to it
            .thumbs/picture.png.jpg   a small picture of each

Each prompt knows its own category and subcategory, so a lost categories.json only loses the categories without prompts.

A prompt.json that is gone or damaged is handled as for notes: read from the backup, or from the files in the folder.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from . import notes
from .gallery import NO_CATEGORY, PROJECT_FILE, PROMPT_FILE, free_path, same

PROMPTS_FOLDER = "Prompts"  # their own folder inside a folder that holds something else of Kexvyn's
DOCUMENTS_FOLDER = "Kexvyn Prompts"  # the one suggested the first time, in Documents
CATEGORIES_FILE = "categories.json"
NO_SUBCATEGORY = "No subcategory"


@dataclass
class Prompt(notes.Note):
    """A note whose text is the positive prompt, with a negative one, a category and a subcategory beside it."""
    negative: str = ""
    category: str = ""
    subcategory: str = ""  # inside its category; without one it has no subcategory either
    settings: list = field(default_factory=list)  # [name, value] rows, as in the Gallery's info.json

    FILE: ClassVar = PROMPT_FILE
    DAMAGED: ClassVar = "prompt-damaged.json"
    RECOVERED: ClassVar = "Recovered prompt"
    TEXT: ClassVar = "positive"

    def data(self):
        data = super().data() | {"negative": self.negative, "category": self.category,
                                 "subcategory": self.subcategory}
        return data | {"settings": self.settings} if self.settings else data  # only written when there are some

    def take(self, data):
        self.negative, self.category = str(data.get("negative") or ""), str(data.get("category") or "").strip()
        self.subcategory = str(data.get("subcategory") or "").strip() if self.category else ""
        rows = data.get("settings")
        self.settings = [[str(name), str(value)] for name, value in
                         (row for row in (rows if isinstance(rows, list) else ()) if isinstance(row, list) and len(row) == 2)]

    def matches(self, words):
        """True when every word is in its title, prompts, category, subcategory, settings or a file name (case doesn't
        matter)."""
        found = " ".join([self.title, self.text, self.negative, self.category, self.subcategory, *self.files,
                          *(text for row in self.settings for text in row)]).lower()
        return all(word in found for word in words.lower().split())

    def name(self):
        """What it is called on the page: its title, or else how its prompt starts."""
        return self.title.strip() or " ".join(self.text.split())[:60] or "Untitled"


def rows_from(found):
    """The settings comfy.read() found in a file, as rows for a prompt. Several models come in one value, one a line:
    here each gets a row of its own."""
    return [[str(name), line.strip()] for name, value in found for line in str(value).splitlines() if line.strip()]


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


# ----- categories, each with its subcategories. A prompt without one has "" there.
def known(names, name):
    """This name in the spelling it has in names, or "" when it isn't there."""
    return next((other for other in names if same(other, name)), "")


def categories(root, found):
    """{category: [its subcategories]}, all A to Z: those in categories.json and those the prompts (found) have.
    Never writes."""
    data = notes.read(Path(root) / CATEGORIES_FILE) or {}
    listed, inside = data.get("categories"), data.get("subcategories")
    names = {}

    def add(category, sub=""):
        category, sub = (text.strip() if isinstance(text, str) else "" for text in (category, sub))
        if category:
            subs = names.setdefault(known(names, category) or category, [])
            if sub and not known(subs, sub):
                subs.append(sub)
    for name in listed if isinstance(listed, list) else ():
        add(name)
    for name, subs in inside.items() if isinstance(inside, dict) else ():
        for sub in subs if isinstance(subs, list) else ():
            add(name, sub)
    for prompt in found:
        add(prompt.category, prompt.subcategory)
    return {name: sorted(names[name], key=str.casefold) for name in sorted(names, key=str.casefold)}


def save_categories(root, names):
    """Written to a new file first and then swapped in. A damaged list is kept, never written over."""
    target = Path(root) / CATEGORIES_FILE
    data = notes.read(target)
    temporary = target.with_name(CATEGORIES_FILE + ".new")
    new = {"categories": list(names), "subcategories": {name: subs for name, subs in names.items() if subs}}
    temporary.write_text(json.dumps((data or {}) | new, ensure_ascii=False, indent=1), encoding="utf-8")
    if data is None and target.exists():
        target.replace(free_path(root, "categories-damaged.json"))
    temporary.replace(target)


def check_free(name, taken):
    if known(taken, name):
        raise ValueError(f"“{name}” already exists.")


def add_category(root, found, name, parent=""):
    """A new category, or with a parent a new subcategory in it."""
    names = categories(root, found)
    check_free(name, [NO_SUBCATEGORY, *names[parent]] if parent else [NO_CATEGORY, *names])
    if parent:
        names[parent].append(name)
    else:
        names[name] = []
    save_categories(root, names)


def rename_category(root, found, category, sub, new):
    """Rename a category, or with sub that subcategory of it, in the list and in its prompts. With new as "", it is
    deleted and its prompts stay: those of a subcategory in the category, those of a category without any."""
    names = categories(root, found)
    if sub:
        names[category] = [name for name in names[category] if not same(name, sub)]
        check_free(new, [NO_SUBCATEGORY, *names[category]])
        names[category] += [new] if new else []
    else:
        subs = names.pop(category)
        check_free(new, [NO_CATEGORY, *names])
        if new:
            names[new] = subs
    for prompt in found:  # first, so the old name is still listed if the disk stops us halfway
        if same(prompt.category, category) and (not sub or same(prompt.subcategory, sub)):
            if sub:
                prompt.subcategory = new
            else:
                prompt.category, prompt.subcategory = new, prompt.subcategory if new else ""
            prompt.save()
    save_categories(root, names)
