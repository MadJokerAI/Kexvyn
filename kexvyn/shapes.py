"""The shapes of pictures and clips: how wide they are compared with how high (1.5 is 3:2).

The Feed needs them to lay out its files before their thumbnails are made, so nothing moves afterwards.
- quick() reads only the few bytes of a file that hold its size: under a millisecond for a picture and a few
  for an MP4.
- slow() asks FFprobe, for the kinds of clip quick() doesn't know.
- Shapes remembers them in a small file beside Kexvyn's settings, so each file is read only once.
"""
import json
import os
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QImageIOHandler, QImageReader

from . import video
from .gallery import is_video

TURNED = QImageIOHandler.Transformation.TransformationRotate90.value  # also part of "turned 270 degrees"


def quick(path):
    """The shape from the start of the file, or None when that doesn't say."""
    try:
        size = mp4_size(path) if is_video(path) else picture_size(path)
    except (OSError, ValueError):
        return None
    return size.width() / size.height() if size and not size.isEmpty() else None


def slow(path):
    try:
        info = video.probe(path)
        return info["width"] / info["height"]
    except Exception:  # noqa: BLE001  still being written, or not a clip after all
        return None


def facts(path):
    """A file's resolution, and a clip's length, to show: "1280 × 720   ·   5 s". "" when it can't be read."""
    try:
        return _facts(str(path), os.path.getmtime(path))
    except Exception:  # noqa: BLE001  gone, still being written, or not a picture or clip after all
        return ""


@lru_cache(maxsize=2000)
def _facts(path, _changed):  # _changed: a file that was saved again is read again
    if not is_video(path):
        size = picture_size(path)
        return "" if size.isEmpty() else f"{size.width()} × {size.height()}"
    info = video.probe(path)
    try:  # the exact size: probe() makes it even, as saving needs
        size = mp4_size(path)
    except (OSError, ValueError):
        size = None
    width, height = (size.width(), size.height()) if size else (info["width"], info["height"])
    seconds = info["duration"]
    whole = int(seconds)  # rounded down, as Windows Explorer shows it: 15.08 is 15 s
    length = "" if seconds <= 0 else f"{whole} s" if whole < 60 else f"{whole // 60}:{whole % 60:02d}"
    return "   ·   ".join(part for part in (f"{width} × {height}", length) if part)


def picture_size(path):
    reader = QImageReader(str(path))
    size = reader.size()
    return size.transposed() if reader.transformation().value & TURNED else size  # as the camera meant


# ----- MP4 and MOV files are made of boxes: 4 bytes length, 4 bytes name, then what is in it (often more boxes).
# The size of the picture is in moov > trak > tkhd, one trak for the picture and one for the sound.
def boxes(file, start, end, name):
    """The boxes with this name between start and end, as (where what is in it starts, where it ends)."""
    while start + 8 <= end:
        file.seek(start)
        head = file.read(16)
        length, inside = int.from_bytes(head[:4], "big"), start + 8
        if length == 1:  # a very large box has its length after the name
            length, inside = int.from_bytes(head[8:16], "big"), start + 16
        elif length == 0:  # up to the end
            length = end - start
        if length < 8:
            return  # not an MP4 after all
        if head[4:8] == name:
            yield inside, min(start + length, end)
        start += length


def mp4_size(path):
    with open(path, "rb") as file:
        for moov in boxes(file, 0, os.path.getsize(path), b"moov"):
            for trak in boxes(file, *moov, b"trak"):
                for start, end in boxes(file, *trak, b"tkhd"):
                    file.seek(start)
                    data = file.read(min(end - start, 200))
                    # at its end: nine numbers that say how it is turned, then width and height, 4 bytes each
                    numbers = [int.from_bytes(data[at:at + 4], "big", signed=True) for at in range(len(data) - 44, len(data), 4)]
                    size = QSize(numbers[9] >> 16, numbers[10] >> 16)
                    if not size.isEmpty():  # the sound has none
                        turned = numbers[0] == 0 and numbers[4] == 0
                        return size.transposed() if turned else size
    return None


class Shapes:
    """The shapes known so far: file key -> (time changed, shape)."""
    def __init__(self):
        self.known = {}
        self.file = None  # where they are remembered; None: only while Kexvyn runs
        self.unsaved = False

    def get(self, key, changed):
        """None when it isn't known, or the file has changed since."""
        found = self.known.get(key)
        return found[1] if found and found[0] == changed else None

    def put(self, key, changed, shape):
        self.known[key] = (changed, shape)
        self.unsaved = True

    def load(self, file):
        self.file = Path(file)
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self.known = {key: (float(changed), float(shape)) for key, (changed, shape) in data.items() if shape > 0}
        except (OSError, ValueError, TypeError, AttributeError):
            self.known = {}  # not there yet, or damaged: they are read again

    def save(self, keys=None):
        """keys: the files that still exist; the others are forgotten."""
        if self.file is None or not self.unsaved:
            return
        if keys is not None:
            self.known = {key: found for key, found in self.known.items() if key in keys}
        part = Path(f"{self.file}.part")
        try:
            part.write_text(json.dumps(self.known, ensure_ascii=False), encoding="utf-8")
            os.replace(part, self.file)
            self.unsaved = False
        except OSError:
            pass  # they are read again next time
