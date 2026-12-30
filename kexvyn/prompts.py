"""Prompts: where saved prompts are kept and how they are read and written. The page is prompts_page.py.

A prompt is kept as a note is (notes.py does the work): a numbered folder with a small file and copies of its pictures
and clips. It is linked to nothing, so it stays whole when the originals are moved or deleted.

    Kexvyn Prompts/
        categories.json      the names of the categories and subcategories, so one without prompts is remembered too
        0001/
            prompt.json      title, positive, negative, category, subcategory, subsubcategory, settings (model, seed and so on), when it
                             was made and changed, and its files
            prompt.json.bak  a copy of it, so a deleted or damaged prompt.json loses nothing
            workflow.json    the ComfyUI workflow as it was drawn, when a file the prompt was made from had one
            workflow_api.json   the same as it ran. ComfyUI opens both. They are files of their own, so versions from
                             before them (up to 0.10.0) leave them alone
            picture.png      copies of the pictures and clips added to it
            .thumbs/picture.png.jpg   a small picture of each

Each prompt knows its own category and subcategory, so a lost categories.json only loses the categories without prompts.

A prompt.json that is gone or damaged is handled as for notes: read from the backup, or from the files in the folder.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from . import civitai, notes
from .category_list import (CATEGORIES_FILE, NO_SUBCATEGORY, add_category, categories, check_free, known,  # noqa: F401
                            rename_category, save_categories)
from .gallery import AUDIO_FILE, PROJECT_FILE, PROMPT_FILE, STORYBOARD_FILE, Filed, free_path, read_place

PROMPTS_FOLDER = "Prompts"  # their own folder inside a folder that holds something else of Kexvyn's
# the two kinds comfy.read_all() gives -> their files, with the names ComfyUI gives them too
WORKFLOW_FILES = {"workflow": "workflow.json", "prompt": "workflow_api.json"}
DOCUMENTS_FOLDER = "Kexvyn Prompts"  # the one suggested the first time, in Documents


@dataclass
class Prompt(notes.Note, Filed):
    """A note whose text is the positive prompt, with a negative one and up to three levels of categories beside it."""
    negative: str = ""
    category: str = ""
    subcategory: str = ""  # inside its category; without one it has no subcategory either
    subsubcategory: str = ""  # inside its subcategory
    settings: list = field(default_factory=list)  # [name, value] rows, as in the Gallery's info.json

    FILE: ClassVar = PROMPT_FILE
    DAMAGED: ClassVar = "prompt-damaged.json"
    RECOVERED: ClassVar = "Recovered prompt"
    TEXT: ClassVar = "positive"

    def data(self):
        data = super().data() | {"negative": self.negative, "category": self.category,
                                 "subcategory": self.subcategory}
        if self.subsubcategory:
            data["subsubcategory"] = self.subsubcategory
        return data | {"settings": self.settings} if self.settings else data  # only written when there are some

    def take(self, data):
        self.negative, self.place = str(data.get("negative") or ""), read_place(data)
        rows = data.get("settings")
        self.settings = [[str(name), str(value)] for name, value in
                         (row for row in (rows if isinstance(rows, list) else ()) if isinstance(row, list) and len(row) == 2)]

    def workflow_files(self):
        """The files its ComfyUI workflow is in: none, one or both."""
        return [path for path in map(self.path, WORKFLOW_FILES.values()) if path.is_file()]

    def can_send(self):
        """Whether the workflow as it ran is there, which is what ComfyUI can be sent."""
        return self.path(WORKFLOW_FILES["prompt"]).is_file()

    def workflow(self):
        """The ComfyUI workflow kept with it, as comfy.read_all() gives it. {} when there is none, or it is damaged."""
        found = {name: notes.read(self.path(file)) for name, file in WORKFLOW_FILES.items()}
        return {name: graph for name, graph in found.items() if graph}

    def save_workflow(self, graphs):
        """Keep this workflow, in place of the one there. Written to new files first, as save() does."""
        graphs, before = plain(graphs), self.workflow()
        for name, graph in graphs.items():
            self.path(WORKFLOW_FILES[name] + ".new").write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
        for name, file in WORKFLOW_FILES.items():
            target = self.path(file)
            if target.exists() and name not in before:  # damaged: kept, never written over
                target.replace(free_path(self.folder, "damaged_" + file))
            if name in graphs:
                self.path(file + ".new").replace(target)
            else:
                target.unlink(missing_ok=True)  # or half of the workflow before it would stay

    def matches(self, words):
        """True when every word is in its title, prompts, categories, settings or a file name (case doesn't matter)."""
        found = " ".join([self.title, self.text, self.negative, *self.place, *self.files,
                          *(civitai.names.named(text) for row in self.settings for text in row)]).lower()
        return all(word in found for word in words.lower().split())

    def name(self):
        """What it is called on the page: its title, or else how its prompt starts."""
        return self.title.strip() or " ".join(self.text.split())[:60] or "Untitled"


def plain(graphs):
    """The same, without the NaN that some ComfyUI nodes leave in it: that isn't JSON, and a browser can't open it."""
    return json.loads(json.dumps(graphs), parse_constant=lambda _name: None)


def rows_from(found):
    """The settings comfy.read() found in a file, as rows for a prompt. Several models come in one value, one a line:
    here each gets a row of its own."""
    return [[str(name), line.strip()] for name, value in found for line in str(value).splitlines() if line.strip()]


def place_for(chosen):
    """Where prompts go when the user chooses this folder: the folder itself, or a Prompts folder of their own inside
    a gallery folder, the notes folder or the projects folder, so they never mix."""
    place = notes.place_for(chosen, PROMPTS_FOLDER)
    others = (notes.NOTE_FILE, notes.NOTE_FILE + ".bak", PROJECT_FILE, AUDIO_FILE, STORYBOARD_FILE)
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
