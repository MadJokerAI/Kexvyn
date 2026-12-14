"""The gallery on disk. The same format as the old Kexvyn, so both can open the same folder:

    gallery.json          categories and the list of items
    0001/info.json        prompts, settings, and where the file came from
    0001/<the file>       a copy of the video or picture
    0001/thumb*.jpg       one small picture, or three for a video
    Trash/                removed items
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader

from . import comfy, video

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
THUMBS = ("thumb.jpg", "thumb_mid.jpg", "thumb_end.jpg")
THUMB_WIDTH = 480
NO_CATEGORY = "Uncategorized"
TRASH = "Trash"


def is_video(name):
    return str(name).lower().endswith(video.VIDEO_EXTS)


def is_image(name):
    return str(name).lower().endswith(IMAGE_EXTS)


def default_times(seconds):
    return [round(t, 3) for t in (min(0.5, seconds / 2), seconds / 2, max(0.0, seconds - 0.2))]


def grab_frame(media, dest, at):
    """Save one frame as a small picture. False if there is none at that time."""
    subprocess.run([video.FFMPEG, "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", str(media), "-frames:v", "1",
                    "-vf", f"scale='min({THUMB_WIDTH},iw)':-2", "-update", "1", str(dest)],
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


def same(a, b):
    return a.casefold() == b.casefold()


class Gallery:
    """Every change reads the list from disk first, so nothing done by another window is lost."""

    def __init__(self, root):
        self.root = Path(root)
        self._lock = threading.RLock()

    # ----- the list
    def load(self):
        """Never writes. Raises ValueError if the list is there but can't be used."""
        path = self.root / "gallery.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ValueError(f"The gallery's list is damaged, so it was left alone:\n{path}")
        data["categories"] = [c for c in data.get("categories") or [] if isinstance(c, str) and c.strip()]
        if not any(same(c, NO_CATEGORY) for c in data["categories"]):
            data["categories"].append(NO_CATEGORY)
        subs = data.get("subcategories")
        subs = subs if isinstance(subs, dict) else {}
        data["subcategories"] = {c: [s for s in subs.get(c) or [] if isinstance(s, str) and s.strip()]
                                 for c in data["categories"]}
        # an id is also a folder name, and folders get moved: accept nothing that points elsewhere
        data["items"] = [item for item in data.get("items") or [] if isinstance(item, dict)
                         and re.fullmatch(r"\w[\w -]*", str(item.get("id") or "")) and not same(str(item["id"]), TRASH)]
        for item in data["items"]:
            item["id"] = str(item["id"])
            item["category"] = str(item.get("category") or NO_CATEGORY)
            item["subcategory"] = str(item.get("subcategory") or "")
        return data

    def _save(self, data):
        """Written next to the old list and then swapped in, so a crash can't leave half a list."""
        part = self.root / "gallery.json.part"
        part.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(part, self.root / "gallery.json")

    def info(self, item_id):
        try:
            info = json.loads((self.root / item_id / "info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return info if isinstance(info, dict) else {}

    def _update_info(self, item_id, **changes):
        info = self.info(item_id)
        if info:  # an unreadable one is left as it is
            (self.root / item_id / "info.json").write_text(json.dumps(info | changes, indent=2), encoding="utf-8")

    def media(self, item):
        return self.root / item["id"] / Path(str(item.get("file") or "")).name

    def _new_folder(self, data):
        used = [p.name for p in self.root.iterdir() if p.is_dir()] + [item["id"] for item in data["items"]]
        number = max([int(name) for name in used if name.isascii() and name.isdigit()], default=0) + 1
        folder = self.root / f"{number:04d}"
        folder.mkdir()
        return folder

    # ----- items
    def add(self, source, category="", subcategory="", times=None):
        """Copy a file in, with its prompts. Returns its id. The original is not touched."""
        source = Path(source)
        positive, negative, rows = comfy.read(source)
        seconds = seconds_of(source) if is_video(source) else None
        with self._lock:
            folder = self._new_folder(self.load())
        try:
            media = folder / source.name
            shutil.copy2(source, media)
            make_thumbs(media, folder, times)
            entry = {"id": folder.name, "file": source.name, "category": category, "subcategory": subcategory,
                     "saved": time.strftime("%Y-%m-%d %H:%M")}
            if seconds is not None:
                entry["seconds"] = seconds
            with self._lock:
                data = self.load()
                entry["category"] = self._ensure(data["categories"], category or NO_CATEGORY)
                subs = data["subcategories"].setdefault(entry["category"], [])
                entry["subcategory"] = self._ensure(subs, subcategory) if subcategory else ""
                info = entry | {"source": str(source), "positive": positive, "negative": negative,
                                "settings": [list(row) for row in rows]}
                if times:
                    info["thumb_at"] = times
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

    def complete(self, item):
        """Make what older versions left out. True if something changed."""
        media, folder = self.media(item), self.root / item["id"]
        if not media.is_file():
            return False
        names = THUMBS if is_video(media) else THUMBS[:1]
        before = sum((folder / name).is_file() for name in names)
        make_thumbs(media, folder)
        changed = sum((folder / name).is_file() for name in names) > before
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

    def remove(self, item_id):
        """Move an item to the gallery's own trash. Returns what restore() needs."""
        with self._lock:
            data = self.load()
            index = next(i for i, item in enumerate(data["items"]) if item["id"] == item_id)
            entry = data["items"].pop(index)
            folder, name = self.root / item_id, None
            if folder.is_dir():
                (self.root / TRASH).mkdir(exist_ok=True)
                name, number = item_id, 1
                while (self.root / TRASH / name).exists():
                    number += 1
                    name = f"{item_id}-{number}"
                folder.rename(self.root / TRASH / name)
            try:
                self._save(data)
            except OSError:
                if name:
                    (self.root / TRASH / name).rename(folder)
                raise
            return entry, index, name

    def restore(self, removed):
        """Put back an item that remove() took away. Returns its id, which is new if the old one was reused."""
        entry, index, name = removed
        with self._lock:
            data = self.load()
            entry = dict(entry)
            if name:
                source = self.root / TRASH / name
                if not source.is_dir():
                    raise ValueError("It is no longer in the gallery's Trash folder.")
                target = self.root / entry["id"]
                if target.exists():
                    target = self._new_folder(data)
                    target.rmdir()
                source.rename(target)
                entry["id"] = target.name
                self._update_info(target.name, id=target.name)
            entry["category"] = self._ensure(data["categories"], entry["category"])
            if entry["subcategory"]:
                subs = data["subcategories"].setdefault(entry["category"], [])
                entry["subcategory"] = self._ensure(subs, entry["subcategory"])
            data["items"].insert(index, entry)
            self._save(data)
            return entry["id"]

    # ----- categories. An empty subcategory means the category itself.
    def add_category(self, name, parent=""):
        with self._lock:
            data = self.load()
            names = data["subcategories"].setdefault(parent, []) if parent else data["categories"]
            if any(same(existing, name) for existing in names):
                raise ValueError(f"“{name}” already exists.")
            names.append(name)
            self._save(data)

    def rename_category(self, category, subcategory, name):
        with self._lock:
            data = self.load()
            old = subcategory or category
            names = data["subcategories"][category] if subcategory else data["categories"]
            if any(same(existing, name) and existing != old for existing in names):
                raise ValueError(f"“{name}” already exists.")
            names[names.index(old)] = name
            if not subcategory:
                data["subcategories"][name] = data["subcategories"].pop(category)
            self._change_items(data, category, subcategory, {"subcategory" if subcategory else "category": name})

    def delete_category(self, category, subcategory=""):
        """The items stay, without the category."""
        with self._lock:
            data = self.load()
            if subcategory:
                data["subcategories"][category].remove(subcategory)
                changes = {"subcategory": ""}
            else:
                data["categories"].remove(category)
                data["subcategories"].pop(category)
                changes = {"category": NO_CATEGORY, "subcategory": ""}
            self._change_items(data, category, subcategory, changes)

    def _change_items(self, data, category, subcategory, changes):
        changed = [item for item in data["items"]
                   if item["category"] == category and (not subcategory or item["subcategory"] == subcategory)]
        for item in changed:
            item.update(changes)
        self._save(data)
        for item in changed:
            self._update_info(item["id"], **changes)
