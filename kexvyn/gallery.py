"""The gallery on disk. The same format as the old Kexvyn, so both can open the same folder:

    gallery.json          categories and the list of items
    gallery.json.bak      a copy of the list, to rebuild from if the list is lost or damaged
    0001/info.json        prompts, settings, and where the file came from
    0001/info-damaged.json  an info.json that could not be read, kept by Rebuild when it wrote a new one
    0001/<the file>       a copy of the video or picture
    0001/thumb*.jpg       one small picture, or three for a video
    Trash/                removed items, where the system has no trash (network and removable drives)

Removed items normally go to the system's trash (the Recycle Bin on Windows), from where Undo can take them back.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QFile, QSize, Qt
from PySide6.QtGui import QImageReader

from . import comfy, video

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
THUMBS = ("thumb.jpg", "thumb_mid.jpg", "thumb_end.jpg")
COVER = "cover"  # inside an item: the same pictures, of the version or added file chosen as its thumbnail
PROJECT_FILE = "project.json"  # what makes a folder a project of Merge / Edit (projects.py)
PROMPT_FILE = "prompt.json"  # what makes a folder a saved prompt (prompts.py)
AUDIO_FILE = "audio.json"  # what makes a folder a saved sound (audio_library.py)
STORYBOARD_FILE = "storyboard.json"  # what makes a folder a storyboard (storyboards.py)
VERSIONS = "versions"  # inside an item's folder: the edited versions saved there
DAMAGED_INFO = "info-damaged.json"  # an unreadable info.json, kept as it was when Rebuild writes a new one
_FROM_FILE = {}  # prompts read again from an item's own file, by its path and time: see Gallery.details
THUMB_WIDTH = 480
NO_CATEGORY = "Uncategorized"
TRASH = "Trash"
LIST = "gallery.json"
BACKUP = "gallery.json.bak"  # a copy of the list, written after it; only read to rebuild it
BEFORE_REBUILD = "gallery.json.before-rebuild"  # the list as it was when Rebuild was used, so it can be undone
NOT_IN_NAMES = '\\ / : * ? " < > |'
RESERVED_NAMES = {"con", "prn", "aux", "nul", *(f"{kind}{n}" for kind in ("com", "lpt") for n in range(1, 10))}


def is_video(name):
    return str(name).lower().endswith(video.VIDEO_EXTS)


def is_image(name):
    return str(name).lower().endswith(IMAGE_EXTS)


def in_a_storyboard(path):
    """True for a storyboard's own copy: a file in its folder. New files are never saved there."""
    folder = Path(path).parent
    return any((folder / name).is_file() for name in (STORYBOARD_FILE, STORYBOARD_FILE + ".bak"))


def in_a_gallery(path):
    """True for a file kept in a gallery folder (0001/the file, beside its info.json and the gallery.json)."""
    folder = Path(path).parent
    return (folder / "info.json").is_file() and (folder.parent / "gallery.json").is_file()


def inside_a_gallery(folder):
    """True for a gallery folder, or any folder inside one."""
    folder = Path(folder)
    return any((place / "gallery.json").is_file() for place in (folder, *folder.parents))


def default_times(seconds):
    return [round(t, 3) for t in (min(0.5, seconds / 2), seconds / 2, max(0.0, seconds - 0.2))]


def usable_times(times):
    """Three moments, as the sliders for a clip's thumbnails give them."""
    return isinstance(times, list) and len(times) == 3 and all(type(t) in (int, float) for t in times)


def grab_frame(media, dest, at, width=THUMB_WIDTH):
    """Save one frame as a small picture. False if there is none at that time."""
    subprocess.run([video.FFMPEG, "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", str(media), "-frames:v", "1",
                    "-vf", f"scale='min({width},iw)':-2", "-update", "1", str(dest)],
                   stdin=subprocess.DEVNULL, capture_output=True, creationflags=video.NO_WINDOW)
    return dest.is_file() and dest.stat().st_size > 0


def seconds_of(media):
    try:
        return round(video.probe(media)["duration"], 1)
    except Exception:  # noqa: BLE001  not knowing the length is fine
        return None


def make_thumbs(media, folder, times=None):
    """Make the thumbnails that are missing."""
    if not is_video(media):
        if not (folder / THUMBS[0]).is_file():
            reader = QImageReader(str(media))
            reader.setAutoTransform(True)
            image = reader.read()
            if not image.isNull():
                if image.width() > THUMB_WIDTH:
                    image = image.scaled(QSize(THUMB_WIDTH, THUMB_WIDTH * 4), Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
                image.save(str(folder / THUMBS[0]), "JPG", 88)
        return
    missing = [i for i, name in enumerate(THUMBS) if not (folder / name).is_file()]
    if missing:
        times = times or default_times(seconds_of(media) or 0)
        for i in missing:
            grab_frame(media, folder / THUMBS[i], times[i]) or grab_frame(media, folder / THUMBS[i], 0)


TRASH_NAME = "Recycle Bin" if sys.platform == "win32" else "Trash"


def system_trash_usable(path):
    """False where the system has no trash. On Windows that is network and removable drives, where
    "move to the Recycle Bin" would delete for good. Elsewhere Qt reports it, and the gallery's own Trash is used."""
    if sys.platform != "win32":
        return True
    import ctypes
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if not drive or drive.startswith(("\\\\", "//")):  # \\server\share
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 3  # a fixed drive


def to_system_trash(folder):
    """Where the folder went in the system's trash, or None if it could not go there."""
    moving = QFile(str(folder))
    return moving.fileName() if moving.moveToTrash() else None


def from_system_trash(where, target):
    """Move something back out of the system's trash, and remove the trash's own note about it."""
    where = Path(where)
    if not where.exists():
        raise ValueError(f"It is no longer in the {TRASH_NAME}.")
    shutil.move(str(where), str(target))
    if where.name.startswith("$R"):  # Windows keeps the original name and date in $I...
        where.with_name("$I" + where.name[2:]).unlink(missing_ok=True)
    elif where.parent.name == "files":  # Linux: Trash/info/NAME.trashinfo
        (where.parent.parent / "info" / f"{where.name}.trashinfo").unlink(missing_ok=True)


def kept_in(path):
    """"a gallery", "a note", "a prompt", "a saved sound", "a storyboard" or "a project" when the file is one of theirs, so nothing else may delete it; otherwise ""."""
    for folder in list(Path(path).parents)[:2]:  # the file's folder, and the one above: versions/ and .thumbs/
        if (folder / "note.json").is_file() or (folder / "note.json.bak").is_file():
            return "a note"
        if (folder / PROMPT_FILE).is_file() or (folder / (PROMPT_FILE + ".bak")).is_file():
            return "a prompt"
        if (folder / AUDIO_FILE).is_file() or (folder / (AUDIO_FILE + ".bak")).is_file():
            return "a saved sound"
        if (folder / STORYBOARD_FILE).is_file() or (folder / (STORYBOARD_FILE + ".bak")).is_file():
            return "a storyboard"
        if (folder / PROJECT_FILE).is_file():
            return "a project"
        if (folder.parent / LIST).is_file() and (folder.name.isdigit() or (folder / "info.json").is_file()):
            return "a gallery"
    return ""


def trash_file(path):
    """Move one file to the system's trash, and return where it went. Raises OSError when it can't go there:
    the file is then still where it was. It is never deleted for good."""
    if not system_trash_usable(path):
        raise OSError(f"its drive has no {TRASH_NAME}")
    for _attempt in range(20):  # a clip just opened by the player is held a moment longer
        where = to_system_trash(path)
        if where is not None:
            return where
        # let the player finish closing it, but take no clicks or keys meanwhile
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        time.sleep(0.05)
    raise OSError(f"it could not be moved to the {TRASH_NAME}. Another program may have it open")


def untrash_file(where, path):
    """Put a file from trash_file back, and return its path: another name if its own is taken by now."""
    if not where:
        raise ValueError(f"It could not be found in the {TRASH_NAME}.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    target = free_path(path.parent, path.name)
    from_system_trash(where, target)
    return str(target)


def free_path(folder, name):
    """folder/name, or name_2, name_3... when that is taken: an export never overwrites anything."""
    first = Path(folder) / name
    stem, suffix = (first.stem, first.suffix) if first.suffix else (first.name, "")
    path, number = first, 2
    while path.exists():
        path = Path(folder) / f"{stem}_{number}{suffix}"
        number += 1
    return path


def export_name(name, ending=""):
    """A typed name for an export, checked: without its ending, or a ValueError saying what is wrong."""
    name = name.strip()
    if ending and name.lower().endswith(ending.lower()):
        name = name[:-len(ending)]  # typed with its ending
    name = name.rstrip(". ")  # Windows drops these from the end of a name
    if not name:
        raise ValueError("Type a name.")
    if any(char in name for char in NOT_IN_NAMES.split()) or any(ord(char) < 32 for char in name):
        raise ValueError(f"A name can't contain any of these:  {NOT_IN_NAMES}")
    if name.split(".")[0].strip().lower() in RESERVED_NAMES:
        raise ValueError(f"Windows doesn't allow “{name}” as a name.")
    return name


def export_file(path, folder, name=""):
    """Copy one file to folder, as name (without its ending; empty keeps its own). Never overwrites."""
    path = Path(path)
    target = free_path(folder, (name or path.stem) + path.suffix)
    shutil.copy2(path, target)
    return target


def same(a, b):
    return a.casefold() == b.casefold()


# Where an item is filed, level by level. The third is only written for an item that has one.
LEVELS = "category", "subcategory", "subsubcategory"


def place_of(item):
    """An item's (category, subcategory, sub-subcategory), with "" for a level it has none in."""
    return tuple(str(item.get(level) or "") for level in LEVELS)


def in_place(item, place):
    """True when the item is in this place or somewhere inside it. "" in the place means any."""
    return all(not wanted or own == wanted for own, wanted in zip(place_of(item), place))


class Filed:
    """For a prompt, project, sound or storyboard: its category, subcategory and subsubcategory as one place."""

    @property
    def place(self):
        return self.category, self.subcategory, self.subsubcategory

    @place.setter
    def place(self, place):
        self.category, self.subcategory, self.subsubcategory = place


def read_place(data):
    """The place written in an item's file. Without a category it has no subcategory either, and so on."""
    place = [str(data.get(level) or "").strip() for level in LEVELS]
    filled = place.index("") if "" in place else len(place)
    return tuple(place[:filled] + [""] * (len(place) - filled))


class Gallery:
    """Every change reads the list from disk first, so nothing done by another window is lost."""

    def __init__(self, root):
        self.root = Path(root)
        self._lock = threading.RLock()

    # ----- the list
    def load(self):
        """Never writes. Raises ValueError if the list is there but can't be used."""
        data = self._read(LIST)
        if data is None:
            raise ValueError(f"The gallery's list is damaged, so it was left alone:\n{self.root / LIST}\n\n"
                             "Pick “Rebuild” in the folder list to make it again from the item folders.")
        return data

    def _read(self, name):
        """The list in this file, tidied. An empty one when there is no such file, None when it can't be used."""
        try:
            data = json.loads((self.root / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except ValueError:
            data = None
        return self._tidy(data) if isinstance(data, dict) else None

    @staticmethod
    def _tidy(data):
        """The list with anything unusable left out, so the rest of the code can trust it."""
        data["categories"] = [c for c in data.get("categories") or [] if isinstance(c, str) and c.strip()]
        if not any(same(c, NO_CATEGORY) for c in data["categories"]):
            data["categories"].append(NO_CATEGORY)
        subs = data.get("subcategories")
        subs = subs if isinstance(subs, dict) else {}
        data["subcategories"] = {c: [s for s in subs.get(c) or [] if isinstance(s, str) and s.strip()]
                                 for c in data["categories"]}
        thirds = data.get("subsubcategories")  # {category: {subcategory: [names]}}, only those that have any
        thirds = thirds if isinstance(thirds, dict) else {}
        data["subsubcategories"] = {}
        for category, subs in data["subcategories"].items():
            inside = thirds.get(category)
            for sub in subs if isinstance(inside, dict) else ():
                names = inside.get(sub)
                names = [n for n in names if isinstance(n, str) and n.strip()] if isinstance(names, list) else []
                if names:
                    Gallery._names(data, category, sub).extend(names)
        # an id is also a folder name, and folders get moved: accept nothing that points elsewhere
        data["items"] = [item for item in data.get("items") or [] if isinstance(item, dict)
                         and re.fullmatch(r"\w[\w -]*", str(item.get("id") or "")) and not same(str(item["id"]), TRASH)]
        for item in data["items"]:
            item["id"] = str(item["id"])
            item["category"] = str(item.get("category") or NO_CATEGORY)
            item["subcategory"] = str(item.get("subcategory") or "")
            category, sub, third = place_of(item)
            if third and sub:  # listed too, also after an older Kexvyn renamed the category or moved the item
                item["subsubcategory"] = Gallery._ensure(Gallery._names(data, category, sub), third)
            else:
                item.pop("subsubcategory", None)
        return data

    def _save(self, data):
        """Written next to the old list and then swapped in, so a crash can't leave half a list."""
        part = self.root / "gallery.json.part"
        part.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(part, self.root / LIST)
        try:  # a second copy, so a lost or damaged list can be rebuilt with everything in it
            shutil.copyfile(self.root / LIST, self.root / BACKUP)
        except OSError:
            pass  # the backup is a help, never a reason not to save

    def info(self, item_id):
        try:
            info = json.loads((self.root / item_id / "info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def details(self, item):
        """What the Gallery page shows about an item: its info.json. When that is missing or damaged, the
        prompts and settings are read from the item's own file instead (and "made from" from the list).
        Nothing is written; Rebuild writes a new info.json."""
        info = self.info(item["id"])
        if info:
            if not (info.get("positive") or info.get("negative") or info.get("settings")):
                info |= self._read_quickly(self.media(item))
            return info
        found = self._read_file(self.media(item))
        if found is None:
            return {}
        found["from_file"] = True  # so the Gallery page can say its info file needs repair
        if isinstance(item.get("made_from"), list):
            found["made_from"] = item["made_from"]
        return found

    def version_details(self, item, path):
        """What to show for an edited version: (the prompts and settings, True when they are the original's).
        Its own file is read; one without any, as after saving with the metadata removed, shows the item's. A file
        that was added to the item is another picture or clip, so it only ever shows its own."""
        own = self._read_file(path)
        if self.is_added(item, path):
            return own or {}, False
        if own and (own["positive"] or own["negative"] or own["settings"]):
            return own, False
        info = self.details(item)
        return info, bool(info.get("positive") or info.get("negative") or info.get("settings"))

    def _read_file(self, path):
        """The prompts and settings stored in a picture or clip, or None when it can't be read."""
        try:
            key = (os.path.normcase(str(path)), Path(path).stat().st_mtime)
            if key not in _FROM_FILE:  # reading a file again is slow, so once
                positive, negative, rows = comfy.read(path)
                _FROM_FILE[key] = {"positive": positive, "negative": negative, "settings": [list(row) for row in rows]}
        except Exception:  # noqa: BLE001  not there, or not readable
            return None
        return dict(_FROM_FILE[key])

    def _read_quickly(self, path):
        """The prompts of a picture from Automatic1111, Forge or Civitai that was added before Kexvyn could read those
        (0.14.0 and older), so its info.json has none. {} when the picture has none either."""
        try:
            key = ("quick", os.path.normcase(str(path)), Path(path).stat().st_mtime)
            if key not in _FROM_FILE:
                found = comfy.read_quickly(path) if is_image(path) else None
                _FROM_FILE[key] = {"positive": found[0], "negative": found[1],
                                   "settings": [list(row) for row in found[2]]} if found else {}
        except Exception:  # noqa: BLE001  not there, or not readable
            return {}
        return dict(_FROM_FILE[key])

    def _update_info(self, item_id, **changes):
        info = self.info(item_id)
        if info:  # an unreadable one is left as it is
            (self.root / item_id / "info.json").write_text(json.dumps(info | changes, indent=2), encoding="utf-8")

    def set_text(self, item_id, title, comments):
        """An item's title and comments. The clip or picture itself is not touched."""
        self._set_texts(item_id, {"title": title, "comments": comments})

    def set_mark(self, item_id, mark):
        """The colour an item is marked with, one of marks.MARKS, or "" for none."""
        self._set_texts(item_id, {"mark": mark})

    def _set_texts(self, item_id, texts):
        """Kept in the list (so its backup has them) and in info.json (so Rebuild finds them). An empty one is left out."""
        with self._lock:
            data = self.load()
            item = next((item for item in data["items"] if item["id"] == item_id), None)
            if item is None:
                raise ValueError("That item is no longer in the gallery.")
            info = self.info(item_id)  # an unreadable one is left as it is
            for entry in (item, info):
                for name, text in texts.items():
                    if text.strip():
                        entry[name] = text
                    else:
                        entry.pop(name, None)
            self._save(data)
            if len(info) > sum(name in info for name in texts):  # there was a readable one
                (self.root / item_id / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")

    def add_edit(self, item_id, path):
        """Remember an edited version of an item: a file saved from the gallery's copy. Kept in the list
        (gallery.json), so the badges and the Edited filter need no extra reading. One in the item's own
        versions folder is written as versions/name, so it still works when the gallery folder moves."""
        inside = self.root / item_id / VERSIONS
        if Path(path).parent == inside:
            path = f"{VERSIONS}/{Path(path).name}"
        with self._lock:
            data = self.load()
            for item in data["items"]:
                if item["id"] == item_id:
                    edits = [edit for edit in item.get("edits") or []
                             if isinstance(edit, dict) and not same(str(edit.get("path")), str(path))]
                    edits.append({"path": str(path), "saved": time.strftime("%Y-%m-%d %H:%M")})
                    item["edits"] = edits
                    self._save(data)
                    return True
            return False

    def add_files(self, item_id, paths):
        """Copy other clips or pictures into an item's versions folder. They are listed with its edited versions, marked
        "added", so viewing, Rename, Export and Delete work on them too. Returns (the copies' paths, what failed)."""
        inside = self.root / item_id / VERSIONS
        copies, failed = [], []
        if not any(item["id"] == item_id for item in self.load()["items"]):
            raise ValueError("That item is no longer in the gallery.")
        inside.mkdir(exist_ok=True)
        for source in map(Path, paths):
            target = free_path(inside, source.name)  # never overwrites
            try:
                shutil.copy2(source, target)
                copies.append(target)
            except OSError as exc:
                target.unlink(missing_ok=True)  # half a copy
                failed.append(f"{source.name}: {exc}")
        with self._lock:
            data = self.load()
            item = next((item for item in data["items"] if item["id"] == item_id), None)
            if item is None:
                raise ValueError("That item is no longer in the gallery.")
            edits = item.get("edits") if isinstance(item.get("edits"), list) else []
            when = time.strftime("%Y-%m-%d %H:%M")
            edits += [{"path": f"{VERSIONS}/{copy.name}", "saved": when, "added": True} for copy in copies]
            if edits:
                item["edits"] = edits
                self._save(data)
        return copies, failed

    def is_added(self, item, path):
        """True for a file that was added to the item, False for an edited version of it."""
        where = os.path.normcase(str(path))
        return any(isinstance(edit, dict) and edit.get("added") is True and isinstance(edit.get("path"), str)
                   and os.path.normcase(str(self.edit_path(item, edit))) == where for edit in item.get("edits") or [])

    def _find_edit(self, data, item_id, path):
        """The list entry of an item, and the place in its edits of the version at path."""
        item = next((item for item in data["items"] if item["id"] == item_id), None)
        if item is None:
            raise ValueError("That item is no longer in the gallery.")
        edits = item.get("edits") if isinstance(item.get("edits"), list) else []
        for index, edit in enumerate(edits):
            if isinstance(edit, dict) and isinstance(edit.get("path"), str) and \
                    same(os.path.normcase(str(self.edit_path(item, edit))), os.path.normcase(str(path))):
                return item, index
        raise ValueError("That version is no longer on the list.")

    def remove_edit(self, item_id, path):
        """Take a version off the item's list. One in the item's versions folder goes to the system's trash
        (or the gallery's Trash folder); one elsewhere is the user's own file and stays where it is.
        Returns what restore_edit() needs."""
        with self._lock:
            data = self.load()
            item, index = self._find_edit(data, item_id, path)
            edit = item["edits"].pop(index)
            if not item["edits"]:
                del item["edits"]
            self._save(data)
            how, where = "", None
            path = Path(path)
            if not Path(edit["path"]).is_absolute() and path.is_file():  # inside the item
                try:
                    where = to_system_trash(path) if self.uses_system_trash() else None
                    how = "system" if where else "gallery"
                    if not where:
                        (self.root / TRASH).mkdir(exist_ok=True)
                        where = free_path(self.root / TRASH, f"{item_id}-{path.name}").name
                        path.rename(self.root / TRASH / where)
                except OSError:
                    item.setdefault("edits", []).insert(index, edit)
                    self._save(data)
                    raise
            return "version", item_id, edit, index, how, where

    def restore_edit(self, removed):
        """Put back a version that remove_edit() took away."""
        _kind, item_id, edit, index, how, where = removed
        with self._lock:
            data = self.load()
            item = next((item for item in data["items"] if item["id"] == item_id), None)
            if item is None:
                raise ValueError("Its item is no longer in the gallery.")
            if where:
                source = Path(where) if how == "system" else self.root / TRASH / where
                target = self.edit_path(item, edit)
                if target.exists():
                    raise ValueError(f"A file called {target.name} is there again.")
                target.parent.mkdir(parents=True, exist_ok=True)
                if how == "system":
                    from_system_trash(source, target)
                elif source.is_file():
                    source.rename(target)
                else:
                    raise ValueError("It is no longer in the gallery's Trash folder.")
            edits = item.get("edits") if isinstance(item.get("edits"), list) else []
            if self.chosen(item) or not (self.root / item_id / COVER / THUMBS[0]).is_file():
                edit.pop("thumbnail", None)  # another file was chosen meanwhile
            edits.insert(min(index, len(edits)), edit)
            item["edits"] = edits
            self._save(data)
            return item_id

    # ----- the thumbnail: of the item's own file, or of the version or added file marked "thumbnail" in the list
    def chosen(self, item):
        """The entry in the item's edits that is chosen as its thumbnail, or None for the item's own file. A chosen file that
        was deleted or moved doesn't count, so the item's own file is shown again."""
        edits = item.get("edits") if isinstance(item.get("edits"), list) else []
        return next((edit for edit in edits if isinstance(edit, dict) and edit.get("thumbnail") is True
                     and isinstance(edit.get("path"), str) and self.edit_path(item, edit).is_file()), None)

    def shown(self, item):
        """The file the item's thumbnail is made of."""
        edit = self.chosen(item)
        return self.edit_path(item, edit) if edit else self.media(item)

    def thumbs(self, item):
        """The pictures shown for an item: three for a clip, one for a picture."""
        folder, edit = self.root / item["id"], self.chosen(item)
        for place, file in ((folder / COVER, self.edit_path(item, edit)),) if edit else ():
            found = [place / name for name in (THUMBS if is_video(file) else THUMBS[:1])]
            if found[0].is_file():
                return found
        return [folder / name for name in (THUMBS if is_video(str(item.get("file") or "")) else THUMBS[:1])]

    def set_thumbnail(self, item_id, path=None):
        """Show this version or added file as the item's thumbnail, or with None the item's own file. The pictures are
        copies in the item's cover folder: no clip or picture of the user's is touched, nor the item's first thumbnails."""
        folder = self.root / item_id
        with tempfile.TemporaryDirectory(prefix="new-thumbs-", dir=folder) as temp:
            made = []
            if path is not None:
                item, index = self._find_edit(self.load(), item_id, path)
                times = item["edits"][index].get("thumb_at")
                made = [Path(temp) / name for name in (THUMBS if is_video(path) else THUMBS[:1])]
                make_thumbs(Path(path), Path(temp), times if usable_times(times) else None)
                if not all(picture.is_file() for picture in made):
                    raise ValueError(f"No picture could be taken from {Path(path).name}. The thumbnail is as it was.")
            with self._lock:
                data = self.load()
                item = next((item for item in data["items"] if item["id"] == item_id), None)
                if item is None:
                    raise ValueError("That item is no longer in the gallery.")
                index = self._find_edit(data, item_id, path)[1] if path is not None else -1
                for place, edit in enumerate(item.get("edits") or []):
                    if isinstance(edit, dict):
                        edit.pop("thumbnail", None)
                        if place == index:
                            edit["thumbnail"] = True
                cover = folder / COVER
                for name in THUMBS:
                    (cover / name).unlink(missing_ok=True)
                if made:
                    cover.mkdir(exist_ok=True)
                    for picture in made:
                        os.replace(picture, cover / picture.name)
                elif cover.is_dir() and not any(cover.iterdir()):
                    cover.rmdir()
                self._save(data)

    def rename_edit(self, item_id, path, name):
        """Give a version's file a new name in the same folder; its extension stays. Returns the new name."""
        path = Path(path)
        name = export_name(name, path.suffix)
        with self._lock:
            data = self.load()
            item, index = self._find_edit(data, item_id, path)
            new = path.with_name(name + path.suffix)
            if new == path:
                return new.name
            if new.exists() and not same(str(new), str(path)):
                raise ValueError(f"There is already a file called {new.name} there.")
            path.rename(new)
            edit = item["edits"][index]
            edit["path"] = f"{VERSIONS}/{new.name}" if not Path(edit["path"]).is_absolute() else str(new)
            self._save(data)
            return new.name

    def edit_path(self, item, edit):
        """Where an edited version is: versions/name is inside the item's folder."""
        path = Path(edit["path"])
        return path if path.is_absolute() else self.root / item["id"] / path

    def rename_file(self, item_id, name):
        """Give the gallery's copy a new name; its extension stays. The file it was added from is not touched.
        Returns the new file name."""
        with self._lock:
            data = self.load()
            item = next((entry for entry in data["items"] if entry["id"] == item_id), None)
            if item is None:
                raise ValueError("That file is no longer in the gallery.")
            media = self.media(item)
            name = name.strip()
            if media.suffix and name.lower().endswith(media.suffix.lower()):
                name = name[:-len(media.suffix)]  # typed with its extension
            name = name.rstrip(". ")  # Windows drops these from the end of a name
            if not name:
                raise ValueError("Type a name.")
            if any(char in name for char in NOT_IN_NAMES.split()) or any(ord(char) < 32 for char in name):
                raise ValueError(f"A file name can't contain any of these:  {NOT_IN_NAMES}")
            if name.split(".")[0].strip().lower() in RESERVED_NAMES:
                raise ValueError(f"Windows doesn't allow “{name}” as a file name.")
            new = name + media.suffix
            if new.lower() in (*THUMBS, "info.json"):
                raise ValueError(f"“{new}” is used by the gallery itself. Choose another name.")
            if not media.is_file():
                raise ValueError("That file is no longer there.")
            target = media.with_name(new)
            if target.exists() and not same(new, media.name):  # only a change of capitals is the same file
                raise ValueError(f"Its folder already has a file called “{new}”.")
            try:
                os.rename(media, target)
            except PermissionError:
                raise OSError(f"Could not rename {media.name}. It may be open in another program.") from None
            try:
                item["file"] = new
                self._save(data)
                self._update_info(item_id, file=new)
            except BaseException:
                os.rename(target, media)  # the list and the file must agree
                raise
            return new

    def media(self, item):
        return self.root / item["id"] / Path(str(item.get("file") or "")).name

    def export(self, item, folder, how, name="", versions=()):
        """Copy an item somewhere else and return where it went. how: "file" only the file, "all" the file and
        its thumbnails in a folder of their own, "zip" those in one zip file. name: what to call the copy
        (without its ending); empty keeps the file's own name. info.json is never included: it holds the full
        path the file came from. versions: edited versions to add, in a versions folder (not for "file").
        Nothing is overwritten: a taken name gets _2."""
        media = self.media(item)
        if not media.is_file():
            raise ValueError(f"{media.name} is missing from the gallery folder.")
        stem = name or media.stem
        thumbs = [media.parent / thumb for thumb in THUMBS if (media.parent / thumb).is_file()]
        files = [(media, stem + media.suffix)] + [(thumb, thumb.name) for thumb in thumbs]  # (from, called)
        called = set()
        for version in versions if how != "file" else ():
            version = Path(version)
            inside, number = f"{VERSIONS}/{version.name}", 2
            while inside.lower() in called:  # two versions with one name, from different folders
                inside = f"{VERSIONS}/{version.stem}_{number}{version.suffix}"
                number += 1
            called.add(inside.lower())
            files.append((version, inside))
        if how != "file" and (stem + media.suffix).lower() in THUMBS:
            raise ValueError(f"“{stem + media.suffix}” is the name of a thumbnail. Choose another name.")
        if how == "file":
            target = free_path(folder, stem + media.suffix)
            shutil.copy2(media, target)
        elif how == "all":
            target = free_path(folder, stem)
            target.mkdir(parents=True)
            try:
                for file, called in files:
                    (target / called).parent.mkdir(exist_ok=True)
                    shutil.copy2(file, target / called)
            except OSError:
                shutil.rmtree(target, ignore_errors=True)  # no half-copied folder left behind
                raise
        elif how == "zip":
            target = free_path(folder, f"{stem}.zip")
            part = target.with_name(target.name + ".part")  # renamed when done, so a failure leaves no broken zip
            try:
                # stored, not compressed: videos and pictures are compressed already, so this is quicker
                with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as archive:
                    for file, called in files:
                        archive.write(file, called)
                os.replace(part, target)
            except OSError:
                part.unlink(missing_ok=True)
                raise
        else:
            raise ValueError(f"Unknown export: {how}")
        return target

    def _new_folder(self, data):
        used = [p.name for p in self.root.iterdir() if p.is_dir()] + [item["id"] for item in data["items"]]
        number = max([int(name) for name in used if name.isascii() and name.isdigit()], default=0) + 1
        folder = self.root / f"{number:04d}"
        folder.mkdir()
        return folder

    # ----- items
    def add(self, source, category="", subcategory="", subsubcategory="", times=None, made_from=None):
        """Copy a file in, with its prompts. Returns its id. The original is not touched.
        made_from: for a merged clip, the clips it was made of, in order: [{"file": name, "path": ...,
        and when it came from a gallery "gallery": folder, "id": item}, ...]."""
        source = Path(source)
        positive, negative, rows = comfy.read(source)
        seconds = seconds_of(source) if is_video(source) else None
        with self._lock:
            folder = self._new_folder(self.load())
        try:
            media = folder / source.name
            shutil.copy2(source, media)
            make_thumbs(media, folder, times)
            entry = {"id": folder.name, "file": source.name, "category": "", "subcategory": "",
                     "saved": time.strftime("%Y-%m-%d %H:%M")}
            if seconds is not None:
                entry["seconds"] = seconds
            if made_from:
                entry["merged"] = True  # kept in gallery.json too, so the Merged filter needn't open every info.json
                entry["made_from"] = made_from  # and here too, so Rebuild can bring it back if info.json is lost
            with self._lock:
                data = self.load()
                self._put(entry, self._file_in(data, (category, subcategory, subsubcategory)))
                info = entry | {"source": str(source), "positive": positive, "negative": negative,
                                "settings": [list(row) for row in rows]}
                if times:
                    info["thumb_at"] = times
                if made_from:
                    info["made_from"] = made_from
                (folder / "info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
                data["items"].append(entry)
                self._save(data)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)  # made above, and holds only the copy
            raise
        return folder.name

    @staticmethod
    def _ensure(names, name):
        for existing in names:
            if same(existing, name):
                return existing
        names.append(name)
        return name

    @staticmethod
    def _names(data, category="", sub=""):
        """The list of names in this place, to read or change: the categories, those in a category, or in a subcategory."""
        if not category:
            return data["categories"]
        if not sub:
            return data["subcategories"].setdefault(category, [])
        return data["subsubcategories"].setdefault(category, {}).setdefault(sub, [])

    def _file_in(self, data, place):
        """The place as it is spelled in the list. Names that aren't there yet are added."""
        category, sub, third = place
        category = self._ensure(self._names(data), category or NO_CATEGORY)
        sub = self._ensure(self._names(data, category), sub) if sub else ""
        third = self._ensure(self._names(data, category, sub), third) if sub and third else ""
        return category, sub, third

    @staticmethod
    def _put(item, place):
        item["category"], item["subcategory"], third = place
        if third:
            item["subsubcategory"] = third
        else:
            item.pop("subsubcategory", None)

    def complete(self, item):
        """Make what older versions left out. True if something changed."""
        media, folder = self.media(item), self.root / item["id"]
        if not media.is_file():
            return False
        names = THUMBS if is_video(media) else THUMBS[:1]
        before = sum((folder / name).is_file() for name in names)
        make_thumbs(media, folder)
        changed = sum((folder / name).is_file() for name in names) > before
        if self.chosen(item) and self.thumbs(item)[0].parent == folder:  # the chosen one's pictures are gone
            (folder / COVER).mkdir(exist_ok=True)
            make_thumbs(self.shown(item), folder / COVER)
            changed = True
        if is_video(media) and not isinstance(item.get("seconds"), (int, float)):
            seconds = seconds_of(media)
            if seconds is not None:
                with self._lock:
                    data = self.load()
                    for other in data["items"]:
                        if other["id"] == item["id"]:
                            other["seconds"] = seconds
                            self._save(data)
                            self._update_info(item["id"], seconds=seconds)
                            changed = True
        return changed

    def refile(self, item_id, place, times=None):
        """Move an item to another (category, subcategory, sub-subcategory), and with times make a clip's thumbnails again from those moments
        (of the version or added clip that is chosen as its thumbnail, if there is one).
        The file itself is not touched. Returns the place as it is spelled in the list."""
        folder = self.root / item_id
        if times:
            item = next((item for item in self.load()["items"] if item["id"] == item_id), None)
            if item is None:
                raise ValueError("That item is no longer in the gallery.")
            cover = self.chosen(item) is not None
            self._new_thumbs(self.shown(item), folder / COVER if cover else folder, times)
        with self._lock:
            data = self.load()
            item = next((item for item in data["items"] if item["id"] == item_id), None)
            if item is None:
                raise ValueError("That item is no longer in the gallery.")
            place, before = self._file_in(data, place), place_of(item)
            changes = {}
            if place != before:
                changes = dict(zip(LEVELS if place[2] or before[2] else LEVELS[:2], place))
                self._put(item, place)
                self._save(data)
            if times and cover:
                edit = self.chosen(item)
                if edit:
                    edit["thumb_at"] = times
                    self._save(data)
            elif times:
                changes["thumb_at"] = times
            if changes:
                self._update_info(item_id, **changes)
        return place

    @staticmethod
    def _new_thumbs(media, folder, times):
        """All three are made first and only then swapped in, so a failure leaves the old ones."""
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="new-thumbs-", dir=folder) as temp:
            made = [Path(temp) / name for name in THUMBS]
            for dest, at in zip(made, times):
                if not (grab_frame(media, dest, at) or grab_frame(media, dest, 0)):
                    raise ValueError(f"No picture could be taken from {media.name}. Its thumbnails are as they were.")
            for dest in made:
                os.replace(dest, folder / dest.name)

    def uses_system_trash(self):
        return system_trash_usable(self.root)

    def remove(self, item_id):
        """Move an item to the system's trash, or the gallery's own Trash folder where there is none.
        Returns what restore() needs: (entry, place in the list, "system" or "gallery", where it went)."""
        with self._lock:
            data = self.load()
            index = next(i for i, item in enumerate(data["items"]) if item["id"] == item_id)
            entry = data["items"].pop(index)
            self._save(data)  # first, so a folder can never be gone while the list still shows it
            folder, how, where = self.root / item_id, "", None
            try:
                if folder.is_dir():
                    where = to_system_trash(folder) if self.uses_system_trash() else None
                    how = "system" if where else "gallery"
                    if not where:
                        (self.root / TRASH).mkdir(exist_ok=True)
                        where, number = item_id, 1
                        while (self.root / TRASH / where).exists():
                            number += 1
                            where = f"{item_id}-{number}"
                        folder.rename(self.root / TRASH / where)
            except OSError:
                data["items"].insert(index, entry)
                self._save(data)
                raise
            return entry, index, how, where

    def restore(self, removed):
        """Put back an item that remove() took away. Returns its id, which is new if the old one was reused."""
        entry, index, how, where = removed
        with self._lock:
            data = self.load()
            entry = dict(entry)
            if where:
                source = Path(where) if how == "system" else self.root / TRASH / where
                if how == "gallery" and not source.is_dir():
                    raise ValueError("It is no longer in the gallery's Trash folder.")
                target = self.root / entry["id"]
                if target.exists():
                    target = self._new_folder(data)
                    target.rmdir()
                if how == "system":
                    from_system_trash(source, target)
                else:
                    source.rename(target)
                entry["id"] = target.name
                self._update_info(target.name, id=target.name)
            self._put(entry, self._file_in(data, place_of(entry)))
            data["items"].insert(index, entry)
            self._save(data)
            return entry["id"]

    def adopt(self):
        """Put back on the list item folders that are there but not listed, such as one restored by
        hand from the Recycle Bin. When the list itself is gone, its backup is used first: it still has
        the edited versions and the order of the categories. Returns the ids put back."""
        with self._lock:
            data = self.load()
            found = self._from_backup(data) if not (self.root / LIST).exists() else []
            found += self._add_unlisted(data, without_info=False)
            if found:
                self._sort(data)
                self._save(data)
        return found

    def rebuild(self):
        """Make the list again from what is in the gallery folder, for when it was lost or damaged.
        Starts from the list (or, when that can't be read, an empty one), adds what its backup still has,
        then every item folder that isn't listed, and the edited versions in each versions folder.
        Nothing is deleted: the list as it was is first kept as gallery.json.before-rebuild.
        An item whose info.json is missing or damaged gets a new one, from the list and its own file;
        a damaged one is kept as info-damaged.json.
        Returns how many items came from the backup, from the item folders, how many versions were found,
        and how many info files were repaired."""
        with self._lock:
            current = self.root / LIST
            if current.is_file():
                keep, number = self.root / BEFORE_REBUILD, 1
                while keep.exists():
                    number += 1
                    keep = self.root / f"{BEFORE_REBUILD}-{number}"
                shutil.copyfile(current, keep)
            data = self._read(LIST) or self._tidy({})
            from_backup = self._from_backup(data)
            found = self._add_unlisted(data, without_info=True)
            versions = sum(self._find_versions(item) for item in data["items"])
            repaired = sum(self._repair_info(item) for item in data["items"])
            self._sort(data)
            self._save(data)
            return {"backup": len(from_backup), "folders": len(found), "versions": versions,
                    "repaired": repaired, "items": len(data["items"])}

    def _repair_info(self, item):
        """Write a new info.json for an item whose own is missing or damaged. True if one was written."""
        folder, media = self.root / item["id"], self.media(item)
        if self.info(item["id"]) or not media.is_file():
            return False
        old = folder / "info.json"
        if old.exists():
            old.replace(free_path(folder, DAMAGED_INFO))  # kept, never deleted
        positive, negative, rows = comfy.read(media)
        info = {key: value for key, value in item.items() if key not in ("edits", "root")}
        info |= {"source": "", "positive": positive, "negative": negative, "settings": [list(row) for row in rows]}
        old.write_text(json.dumps(info, indent=2), encoding="utf-8")
        return True

    def _from_backup(self, data):
        """Add to the list what the backup has and the list doesn't: categories, and items whose folders
        are still here. Returns their ids."""
        backup = self._read(BACKUP)
        if not backup:
            return []
        if not data["items"]:  # the list is gone: the backup's order of the categories is the user's
            for names in ("categories", "subcategories", "subsubcategories"):
                data[names] = backup[names]
        else:
            for category in backup["categories"]:
                self._file_in(data, (category, "", ""))
                for sub in self._names(backup, category):
                    self._file_in(data, (category, sub, ""))
                    for third in self._names(backup, category, sub):
                        self._file_in(data, (category, sub, third))
        listed = {item["id"] for item in data["items"]}
        found = []
        for item in backup["items"]:
            if item["id"] not in listed and (self.root / item["id"]).is_dir():
                self._put(item, self._file_in(data, place_of(item)))
                data["items"].append(item)
                found.append(item["id"])
        return found

    def _add_unlisted(self, data, without_info):
        """Add item folders that aren't on the list, from their info.json. With without_info, also a folder
        that has no usable info.json but holds one clip or picture. Returns their ids."""
        listed = {item["id"] for item in data["items"]}
        found = []
        for folder in sorted(self.root.iterdir()) if self.root.is_dir() else ():
            if not (folder.is_dir() and re.fullmatch(r"\d{4,}", folder.name) and folder.name not in listed):
                continue
            entry = self._entry_from_info(folder) or (self._entry_from_file(folder) if without_info else None)
            if not entry:
                continue  # not one of ours, or still being added
            self._put(entry, self._file_in(data, place_of(entry)))
            self._find_versions(entry)
            data["items"].append(entry)
            found.append(folder.name)
        return found

    def _entry_from_info(self, folder):
        """The list entry for an item folder, from its info.json. None if it has none or its file is missing."""
        info = self.info(folder.name)
        name = Path(str(info.get("file") or "")).name
        if not name or not (folder / name).is_file():
            return None
        entry = {"id": folder.name, "file": name, "category": str(info.get("category") or ""),
                 "subcategory": str(info.get("subcategory") or ""), "saved": str(info.get("saved") or "")}
        if info.get("subsubcategory"):
            entry["subsubcategory"] = str(info["subsubcategory"])
        if isinstance(info.get("seconds"), (int, float)):
            entry["seconds"] = info["seconds"]
        if info.get("made_from"):
            entry["merged"] = True
            entry["made_from"] = info["made_from"]
        for name in ("title", "comments", "mark"):
            if isinstance(info.get(name), str) and info[name].strip():
                entry[name] = info[name]
        return entry

    def _entry_from_file(self, folder):
        """The list entry for an item folder without a usable info.json: its one clip or picture, under
        Uncategorized. Rebuild then writes its info.json (see _repair_info)."""
        files = [path for path in folder.iterdir() if path.is_file() and path.name.lower() not in THUMBS
                 and (is_video(path) or is_image(path))]
        if len(files) != 1:
            return None  # none, or no way to tell which one is the item
        media = files[0]
        saved = time.strftime("%Y-%m-%d %H:%M", time.localtime(media.stat().st_mtime))
        entry = {"id": folder.name, "file": media.name, "category": NO_CATEGORY, "subcategory": "", "saved": saved}
        if is_video(media):
            seconds = seconds_of(media)
            if seconds is not None:
                entry["seconds"] = seconds
        return entry

    def _find_versions(self, item):
        """Add to an item's edits the files in its versions folder that it doesn't list. Returns how many."""
        inside = self.root / item["id"] / VERSIONS
        if not inside.is_dir():
            return 0
        edits = [edit for edit in item.get("edits") or [] if isinstance(edit, dict)] \
            if isinstance(item.get("edits"), list) else []
        known = {os.path.normcase(str(self.edit_path(item, edit))) for edit in edits if isinstance(edit.get("path"), str)}
        added = 0
        for path in sorted(inside.iterdir()):
            if path.is_file() and (is_video(path) or is_image(path)) and os.path.normcase(str(path)) not in known:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(path.stat().st_mtime))
                edits.append({"path": f"{VERSIONS}/{path.name}", "saved": when})
                added += 1
        if added:
            item["edits"] = edits
        return added

    @staticmethod
    def _sort(data):
        data["items"].sort(key=lambda item: (not item["id"].isdigit(), int(item["id"]) if item["id"].isdigit() else 0))

    # ----- categories. A place is (category, subcategory, sub-subcategory); "" from some level on means the one above it.
    def add_category(self, name, parent="", sub=""):
        """A new category, or a new one inside this parent, or inside this subcategory of it."""
        self.add_in_places(name, [(parent, sub)])

    def add_in_places(self, name, places):
        """The same new name in each of these places, (category, subcategory) or (category,). A place that has the name
        already is left as it is; when all have it, it is an error. Gives back the places that got it."""
        with self._lock:
            data = self.load()
            free = [place for place in places if not any(same(existing, name) for existing in self._names(data, *place))]
            if not free:
                raise ValueError(f"“{name}” already exists.")
            for place in free:
                self._names(data, *place).append(name)
            self._save(data)
            return free

    def take_back(self, name, places):
        """Undo add_in_places(): the name goes away again, but not where something is in it by now. Gives back the places
        that are gone, and how many are kept."""
        with self._lock:
            data, gone, kept = self.load(), [], 0
            for above in places:
                above = tuple(filter(None, above))
                place = (*above, name, "", "")[:3]
                names = self._names(data, *above)
                if name not in names:
                    continue
                if any(in_place(item, place) for item in data["items"]) or len(above) < 2 and self._names(data, *above, name):
                    kept += 1
                else:
                    names.remove(name)
                    gone.append(place)
            if gone:
                self._save(data)
            return gone, kept

    def rename_category(self, place, name):
        with self._lock:
            data = self.load()
            category, sub, third = place
            old = third or sub or category
            names = self._names(data, category if sub else "", sub if third else "")
            if any(same(existing, name) and existing != old for existing in names):
                raise ValueError(f"“{name}” already exists.")
            names[names.index(old)] = name
            thirds = data["subsubcategories"]
            if not sub:  # what is inside it goes along
                data["subcategories"][name] = data["subcategories"].pop(category)
                if category in thirds:
                    thirds[name] = thirds.pop(category)
            elif not third and sub in thirds.get(category, {}):
                thirds[category][name] = thirds[category].pop(sub)
            self._change_items(data, place, {LEVELS[2 if third else 1 if sub else 0]: name})

    def delete_category(self, place):
        """The items stay, one level up: those of a category without any."""
        with self._lock:
            data = self.load()
            category, sub, third = place
            self._names(data, category if sub else "", sub if third else "").remove(third or sub or category)
            if third:
                changes = {"subsubcategory": ""}
            elif sub:
                data["subsubcategories"].get(category, {}).pop(sub, None)
                changes = {"subcategory": "", "subsubcategory": ""}
            else:
                data["subcategories"].pop(category)
                data["subsubcategories"].pop(category, None)
                changes = {"category": NO_CATEGORY, "subcategory": "", "subsubcategory": ""}
            self._change_items(data, place, changes)

    def _change_items(self, data, place, changes):
        changed = [item for item in data["items"] if in_place(item, place)]
        for item in changed:
            self._put(item, place_of(item | changes))
        self._save(data)
        for item in changed:
            self._update_info(item["id"], **changes)
