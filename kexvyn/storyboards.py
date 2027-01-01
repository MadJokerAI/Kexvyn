"""Storyboards: how they are kept, read and written. The page is storyboards_page.py.

A storyboard plans a video: scenes in order, each with images to choose from, what should happen in it, and the finished clip
once there is one. It is kept as a note is (notes.py does the work): a numbered folder with a small file. Its images and clips
are copies in that folder, or the user's own files, "linked". Which of the two is chosen when it is made. The user's files are never changed or deleted.

    Kexvyn Storyboards/
        categories.json          the names of the categories and subcategories, so an empty one is remembered too
        0001/
            storyboard.json      name, notes, category, subcategory, subsubcategory, its dates, "copies" (true or false),
                                 its scenes in order, and the names of its copies in "files"
            storyboard.json.bak  a copy of it, so a deleted or damaged storyboard.json loses nothing
            fox.png              the copies (none in a storyboard with linked images)
            .thumbs/fox.png.jpg  a small picture of each image, also of the linked ones
"""
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from . import notes
from .gallery import AUDIO_FILE, PROJECT_FILE, PROMPT_FILE, STORYBOARD_FILE, Filed, free_path, in_a_storyboard, is_video, read_place

STORYBOARDS_FOLDER = "Storyboards"  # their own folder inside a folder that holds something else of Kexvyn's
DOCUMENTS_FOLDER = "Kexvyn Storyboards"  # the one suggested the first time, in Documents
SECONDS = 5.0  # how long a new scene is
# how far a scene is: its name in the file -> what Kexvyn calls it. A new one, and one from before 0.17.0, is planned
PLANNED, GENERATED, DONE = "planned", "generated", "done"
STATUSES = {PLANNED: "Planned", GENERATED: "Generated", DONE: "Done"}


@dataclass
class Picture:
    """One of a scene's images, or its clip."""
    file: str  # the copy's name in the storyboard's folder, or the whole path of a linked file
    thumb: str  # the name of its small picture in .thumbs


@dataclass
class Scene:
    description: str = ""
    prompt: str = ""  # for making the clip
    notes: str = ""
    seconds: float = SECONDS
    pictures: list = field(default_factory=list)
    chosen: int = 0  # which of the pictures is the one to use
    status: str = PLANNED  # one of STATUSES
    clip: Picture | None = None  # the finished clip
    image_prompt: str = ""  # for making the image

    def picture(self):
        """The chosen picture, or None when it has none."""
        return self.pictures[self.chosen] if self.pictures else None

    def face(self):
        """What its card shows: the chosen picture, or its clip when it has no pictures. None without either."""
        return self.picture() or self.clip

    def media(self):
        """All its pictures, and its clip."""
        return [*self.pictures, self.clip] if self.clip else list(self.pictures)

    def take(self, index):
        """Take one of its pictures out: (the picture, whether it was the one to use)."""
        used = index == self.chosen
        picture = self.pictures.pop(index)
        if index < self.chosen or self.chosen >= len(self.pictures):
            self.chosen = max(0, self.chosen - 1)
        return picture, used

    def put(self, index, picture, used):
        """Put it back there, as it was before take()."""
        self.pictures.insert(index, picture)
        if used:
            self.chosen = index
        elif index <= self.chosen and len(self.pictures) > 1:
            self.chosen += 1

    def data(self):
        written = lambda picture: {"file": picture.file, "thumb": picture.thumb}  # noqa: E731
        return {"description": self.description, "prompt": self.prompt, "notes": self.notes, "seconds": self.seconds,
                "pictures": [written(picture) for picture in self.pictures], "chosen": self.chosen, "status": self.status,
                "clip": written(self.clip) if self.clip else None, "image_prompt": self.image_prompt}


def read_pictures(found):
    """The pictures in this part of the file. What isn't one is skipped."""
    return [Picture(entry["file"], str(entry.get("thumb") or "")) for entry in (found if isinstance(found, list) else [])
            if isinstance(entry, dict) and isinstance(entry.get("file"), str) and entry["file"]]


def read_scene(data):
    """The scene written in the file. Anything missing or unusable gets its usual value."""
    seconds, chosen, status = (data.get(name) for name in ("seconds", "chosen", "status"))
    pictures, clips = read_pictures(data.get("pictures")), read_pictures([data.get("clip")])
    return Scene(*(str(data.get(name) or "") for name in ("description", "prompt", "notes")),
                 float(seconds) if type(seconds) in (int, float) and 0 < seconds < 86400 else SECONDS,
                 pictures, chosen if type(chosen) is int and 0 <= chosen < len(pictures) else 0,
                 status if isinstance(status, str) and status in STATUSES else PLANNED, clips[0] if clips else None,
                 str(data.get("image_prompt") or ""))


@dataclass
class Storyboard(notes.Note, Filed):
    """A note whose title is the storyboard's name and whose text is the notes about it."""
    copies: bool = True  # its images are copies in its folder; False: the user's own files
    scenes: list = field(default_factory=list)
    steps: list = field(default_factory=list, repr=False, compare=False)  # what Undo can take back. Not in the file
    category: str = ""
    subcategory: str = ""
    subsubcategory: str = ""

    FILE: ClassVar = STORYBOARD_FILE
    DAMAGED: ClassVar = "storyboard-damaged.json"
    RECOVERED: ClassVar = "Recovered storyboard"
    TEXT: ClassVar = "notes"

    def data(self):
        return super().data() | {"copies": self.copies, "category": self.category, "subcategory": self.subcategory,
                                 "subsubcategory": self.subsubcategory, "scenes": [scene.data() for scene in self.scenes]}

    def take(self, data):
        self.copies = data.get("copies") is not False
        found = data.get("scenes")
        self.scenes = [read_scene(scene) for scene in (found if isinstance(found, list) else []) if isinstance(scene, dict)]
        self.place = read_place(data)

    def name(self):
        return self.title.strip() or "Untitled"

    def seconds(self):
        """How long all the scenes are together."""
        return sum(scene.seconds for scene in self.scenes)

    def file(self, picture):
        """Where this image is. A linked one has its whole path, which stays as it is here."""
        return self.folder / picture.file

    def small(self, picture):
        """Its small picture, or the image itself when that is gone."""
        small = self.folder / notes.THUMBS / picture.thumb
        return small if picture.thumb and small.is_file() else self.file(picture)

    def cover(self):
        """The small picture for its card: of the first scene that has an image, or else a clip. None when there isn't one."""
        picture = next((scene.picture() for scene in self.scenes if scene.pictures),
                       next((scene.clip for scene in self.scenes if scene.clip), None))
        return self.small(picture) if picture else None

    def clips(self):
        """The finished clips in the order of the scenes, those that are there now."""
        return [str(self.file(scene.clip)) for scene in self.scenes if scene.clip and self.file(scene.clip).is_file()]

    def size(self):
        """How many bytes its images and clips have, each counted once."""
        total = 0
        for path in {self.file(picture) for scene in self.scenes for picture in scene.media()}:
            try:
                total += path.stat().st_size
            except OSError:
                pass  # a linked file that is gone
        return total

    def matches(self, words):
        """True when every word is in its name, notes, categories or scenes (case doesn't matter)."""
        parts = [self.name(), self.text, *self.place]
        for scene in self.scenes:
            parts += [scene.description, scene.image_prompt, scene.prompt, scene.notes, *(Path(picture.file).name for picture in scene.media())]
        found = " ".join(parts).lower()
        return all(word in found for word in words.lower().split())

    def add_picture(self, scene, source, copies=None):
        """Add an image to this scene. See bring_in()."""
        scene.pictures.append(self.bring_in(source, copies))

    def bring_in(self, source, copies=None):
        """A new Picture of this image or clip, as a copy or linked, for a scene. save() is still to be called. copies: when
        not the storyboard's usual way."""
        source = Path(source).resolve()
        copies = self.copies if copies is None else copies
        copies = copies or in_a_storyboard(source)  # another one's own copy goes when it is deleted there: never linked
        thumbs = self.folder / notes.THUMBS
        thumbs.mkdir(exist_ok=True)
        if copies:
            copy = free_path(self.folder, source.name)  # never overwrites: a second "a.png" becomes "a_2.png"
            shutil.copy2(source, copy)
            self.files.append(copy.name)
        small = free_path(thumbs, f"{copy.name if copies else source.name}.jpg")
        notes.make_thumb(source, small)
        self.changed = time.time()
        return Picture(copy.name if copies else str(source), small.name)

    def add_saved(self, scene, name):
        """Add an image that was saved in the storyboard's folder already: an edited copy from the viewer."""
        self.list_file(name)
        scene.pictures.append(Picture(name, self.thumb(name).name))
        self.changed = time.time()

    def copy_picture(self, scene, source, picture):
        """Copy an image of another storyboard (source), or of this one, to this scene. Raises OSError when it is gone."""
        scene.pictures.append(self.copied(source, picture))

    def copied(self, source, picture):
        """A new Picture for an image or clip of another storyboard (source), or of this one."""
        path = source.file(picture)
        if picture.file in source.files:  # the other one's own copy goes when it is deleted there: always copied
            return self.bring_in(path, copies=True)
        if path.is_file() or self.copies:
            return self.bring_in(path)
        # linked, and gone for now: still linked here too, with its small picture
        thumbs = self.folder / notes.THUMBS
        thumbs.mkdir(exist_ok=True)
        small = free_path(thumbs, f"{path.name}.jpg")
        old = source.folder / notes.THUMBS / picture.thumb
        if picture.thumb and old.is_file():
            shutil.copy2(old, small)
        self.changed = time.time()
        return Picture(picture.file, small.name)

    def copy_scene(self, source, scene, row, only=None):
        """Put a copy of another storyboard's scene (or of one of its own) at this place in the order. only: a new, empty
        scene with just this image. Gives back the new scene, and the names of images and clips that could not be copied."""
        new, failed = Scene(), []
        if only is None:
            new = Scene(scene.description, scene.prompt, scene.notes, scene.seconds, status=scene.status,
                        image_prompt=scene.image_prompt)
        for picture in scene.pictures if only is None else [only]:
            try:
                self.copy_picture(new, source, picture)
                if picture is scene.picture():
                    new.chosen = len(new.pictures) - 1
            except OSError:
                failed.append(source.file(picture).name)
        if only is None and scene.clip:
            try:
                new.clip = self.copied(source, scene.clip)
            except OSError:
                failed.append(source.file(scene.clip).name)
        self.scenes.insert(row, new)
        self.changed = time.time()
        return new, failed

    def missing(self):
        """The linked files that are no longer where they were, each once."""
        files = dict.fromkeys(picture.file for scene in self.scenes for picture in scene.media()
                              if picture.file not in self.files)
        return [file for file in files if not Path(file).is_file()]

    def relink(self, found):
        """Point to where linked files are now. found: {where it was: where it is}, from projects.find_moved."""
        for scene in self.scenes:
            for picture in scene.media():
                if picture.file in found:
                    picture.file = str(Path(found[picture.file]))
        self.changed = time.time()

    def row_of(self, scene):
        """Where this very scene is in the order, or None. (Two scenes can have the same words, so not with ==.)"""
        return next((row for row, own in enumerate(self.scenes) if own is scene), None)

    def move_scene(self, start, end):
        """Take the scene at one place in the order and put it at another."""
        self.scenes.insert(end, self.scenes.pop(start))
        self.changed = time.time()

    def unlist(self, pictures):
        """These were taken out: the names of the storyboard's own copies that nothing in it uses any more, off its list.
        They are still in the folder: storyboard_window.py moves them to the Recycle Bin. Linked files are never among them."""
        used = {picture.file for scene in self.scenes for picture in scene.media()}
        own = [name for name in self.files if name in {picture.file for picture in pictures} - used]
        self.files = [name for name in self.files if name not in own]
        self.changed = time.time()
        return own

    def remove_scene(self, row):
        """Take a scene out. Gives back the scene, and the names of the storyboard's own copies that only it used."""
        scene = self.scenes.pop(row)
        return scene, self.unlist(scene.media())


def place_for(chosen):
    """Where storyboards go when the user chooses this folder: the folder itself, or a Storyboards folder of their own
    inside a folder that holds the gallery, notes, prompts, projects or sounds, so they never mix."""
    place = notes.place_for(chosen, STORYBOARDS_FOLDER)
    others = [name + end for name in (notes.NOTE_FILE, PROMPT_FILE, PROJECT_FILE, AUDIO_FILE) for end in ("", ".bak")]
    folders = [folder for folder in place.iterdir() if folder.is_dir()] if place.is_dir() else []
    if any((folder / name).is_file() for folder in folders for name in others):
        return place / STORYBOARDS_FOLDER
    return place


def load_all(root):
    """Every storyboard in the folder, the most recently changed first."""
    found = notes.load_all(root, Storyboard)
    for board in found:
        if board.recovered:
            find_lost(board)
    return found


def find_lost(board):
    """Its file was gone or damaged: copies in its folder that no scene has get a scene of their own, so none is lost. Images
    together in one, and each clip in its own."""
    used = {picture.file for scene in board.scenes for picture in scene.media()}
    lost = [Picture(name, f"{name}.jpg" if board.thumb(name).is_file() else "") for name in board.files if name not in used]
    pictures = [picture for picture in lost if not is_video(picture.file)]
    if pictures:
        board.scenes.append(Scene("Recovered images", pictures=pictures))
    board.scenes += [Scene("Recovered clip", status=GENERATED, clip=picture) for picture in lost if is_video(picture.file)]


def duplicate(board, root, name):
    """Another storyboard like this one, with copies of its own copies. Linked images stay linked to the same files."""
    new = new_storyboard(root, name, board.copies, board.place)
    try:
        new.text = board.text
        new.scenes = [read_scene(scene.data()) for scene in board.scenes]  # its own, so a change in one isn't in both
        for file in board.files:
            if board.path(file).is_file():
                shutil.copy2(board.path(file), new.path(file))
                new.files.append(file)
        (new.folder / notes.THUMBS).mkdir(exist_ok=True)
        for small in {picture.thumb for scene in board.scenes for picture in scene.media() if picture.thumb}:
            if (board.folder / notes.THUMBS / small).is_file():
                shutil.copy2(board.folder / notes.THUMBS / small, new.folder / notes.THUMBS / small)
        new.save()
    except BaseException:
        shutil.rmtree(new.folder, ignore_errors=True)  # made a moment ago, with only our own copies in it
        raise
    return new


def new_storyboard(root, name, copies, place=("", "", "")):
    """A new storyboard without scenes, in the next free numbered folder."""
    board = notes.new_note(root, Storyboard)
    board.title, board.copies, board.place = name, copies, place
    try:
        board.save()
    except OSError:
        shutil.rmtree(board.folder, ignore_errors=True)  # the folder just made, with nothing of the user's in it
        raise
    return board
