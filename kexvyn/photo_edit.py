"""Corrections for one picture in the viewer: colour, auto fix, turning, flipping and cropping.

How it works:
- The original picture is never changed. What you do is kept as a State: a list of steps
  (turn, flip, crop), the auto fix levels and the colour sliders.
- Every change adds a new State to a history, so Undo and Redo just move back and forth in it.
- While you work, the States are drawn on a screen-sized copy (quick, so the sliders follow the mouse).
  Saving draws the same State once more on the full-size picture.
- A crop is kept as fractions (0..1) of the picture at that point, so it fits both sizes.
"""
import os
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QTransform

from . import color, images
from .gallery import free_path

LUMA = color.LUMA["bt709"]  # pictures on screens use the same colours as HD video
PREVIEW_SIDE = 2048  # pixels: the longest side of the copy that is drawn while you work
AUTO_CLIP = 0.5  # percent of the darkest and brightest pixels that auto fix lets go to black and white
MOST_STRETCH = 64  # auto fix makes a colour's range at most 4 times wider (255 / 64)
# the kinds of file a picture can be saved as, by ending
KINDS = {".png": "PNG", ".jpg": "JPG", ".jpeg": "JPG", ".webp": "WEBP", ".bmp": "BMP", ".tif": "TIFF",
         ".tiff": "TIFF"}
ENDING = "_edit"  # the saved copy is called name_edit.png (or name_edit_2.png when that is taken)


@dataclass(frozen=True)
class State:
    steps: tuple = ()  # ("turn", +1 right / -1 left), ("flip", "h" or "v"), ("crop", (x, y, w, h) as fractions)
    levels: tuple = None  # auto fix: ((low, high) for blue, green, red), 0..255
    grade: color.Grade = color.Grade()

    @property
    def plain(self):
        return self == State()


# ----- the sums, on any size of picture
def turned(image, by):
    return image.transformed(QTransform().rotate(90 * by))


def flipped(image, way):
    return image.flipped(Qt.Orientation.Horizontal if way == "h" else Qt.Orientation.Vertical)


def cropped(image, box):
    x, y, w, h = box
    rect = QRect(round(x * image.width()), round(y * image.height()),
                 max(1, round(w * image.width())), max(1, round(h * image.height())))
    return image.copy(rect.intersected(image.rect()))


def pixels(image):
    """The picture's pixels as a numpy array (height, width, 4: blue, green, red, alpha), sharing nothing."""
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = image.width(), image.height()
    return np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine() // 4, 4)[:, :w, :].copy()


def from_pixels(array):
    h, w = array.shape[:2]
    array = np.ascontiguousarray(array)
    return QImage(array.data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()


def auto_levels(image):
    """For auto fix: per colour, the values below which and above which AUTO_CLIP percent of pixels lie."""
    colours = pixels(image)[..., :3].reshape(-1, 3)
    if len(colours) > 400_000:  # every few pixels is enough to measure, and much quicker
        colours = colours[:: len(colours) // 400_000]
    low = np.percentile(colours, AUTO_CLIP, axis=0)
    high = np.percentile(colours, 100 - AUTO_CLIP, axis=0)
    levels = []
    for lo, hi in zip(low, high):
        if hi - lo < MOST_STRETCH:  # an almost flat colour: stretched at most 4 times, and its middle stays put
            middle = (lo + hi) / 2
            lo = middle * (1 - MOST_STRETCH / 255)
            hi = lo + MOST_STRETCH
        levels.append((float(lo), float(hi)))
    return tuple(levels)


def stretched(image, levels):
    """Each colour stretched so its low value becomes black and its high value white."""
    array = pixels(image)
    for channel, (low, high) in enumerate(levels):
        table = np.clip((np.arange(256) - low) * 255 / (high - low) + 0.5, 0, 255).astype(np.uint8)
        array[..., channel] = table[array[..., channel]]  # a lookup table: one sum per value, not per pixel
    return from_pixels(array)


def draw(image, state):
    """The picture with every change in the State, in order: turns, flips and crops, then levels, then colour."""
    for kind, value in state.steps:
        image = {"turn": turned, "flip": flipped, "crop": cropped}[kind](image, value)
    if state.levels:
        image = stretched(image, state.levels)
    if not state.grade.neutral:
        image = color.apply(image, state.grade, LUMA)
    return image


# ----- one picture being corrected
class PhotoEdit:
    def __init__(self, path, image):
        self.path, self.original = str(path), image
        self.small = image if max(image.width(), image.height()) <= PREVIEW_SIDE else image.scaled(
            PREVIEW_SIDE, PREVIEW_SIDE, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.history, self.at = [State()], 0
        self.saved = State()
        self.last_kind = None  # moving one slider again replaces its last change, so Undo undoes a whole drag
        self.drawn = (None, None)

    @property
    def state(self):
        return self.history[self.at]

    def unsaved(self):
        return self.state != self.saved

    def preview(self):
        """The screen-sized copy with every change; drawn again only when something changed."""
        if self.drawn[0] != self.state:
            self.drawn = (self.state, draw(self.small, self.state))
        return self.drawn[1]

    def full(self):
        return draw(self.original, self.state)

    # ----- changes
    def change(self, state, kind=None):
        if state == self.state:
            return
        if kind is not None and kind == self.last_kind and self.at == len(self.history) - 1 and self.at > 0:
            self.history[self.at] = state  # the same slider again: one step in the history
        else:
            del self.history[self.at + 1:]  # a new change drops what Redo could bring back
            self.history.append(state)
            self.at += 1
        self.last_kind = kind

    def set_grade(self, grade, slider):
        self.change(replace(self.state, grade=grade), kind=slider)

    def turn(self, by):
        self.change(replace(self.state, steps=self.state.steps + (("turn", by),)))

    def flip(self, way):
        self.change(replace(self.state, steps=self.state.steps + (("flip", way),)))

    def crop(self, box):
        """box: (x, y, w, h) as fractions of the picture as it is now."""
        x, y, w, h = (max(0.0, min(1.0, value)) for value in box)
        if w > 0 and h > 0:
            self.change(replace(self.state, steps=self.state.steps + (("crop", (x, y, w, h)),)))

    def auto_fix(self):
        """Measured on the picture as it is now, turned and cropped, before any levels or colour."""
        geometry = draw(self.small, State(steps=self.state.steps))
        self.change(replace(self.state, levels=auto_levels(geometry)))

    def reset(self):
        self.change(State())  # can be undone too

    def undo(self):
        if self.at > 0:
            self.at -= 1
            self.last_kind = None

    def redo(self):
        if self.at < len(self.history) - 1:
            self.at += 1
            self.last_kind = None

    def can_undo(self):
        return self.at > 0

    def can_redo(self):
        return self.at < len(self.history) - 1

    # ----- saving
    def save(self, target=None):
        """Saves the corrected picture and returns its path. With no target: a new file beside the original
        (name_edit.png, or _edit_2 ...), so the original is never touched. Save as gives a target of its own.
        PNGs keep their ComfyUI prompt and workflow."""
        source = Path(self.path)
        if target is None:
            suffix = source.suffix.lower()
            if suffix not in KINDS:
                suffix = ".png"  # a kind Qt can't write: saved as PNG
            target = free_path(source.parent, f"{source.stem}{ENDING}{suffix}")
        target = Path(target)
        if target.suffix.lower() not in KINDS:
            target = target.with_name(target.name + ".png")
        kind = KINDS[target.suffix.lower()]
        # written to a temporary file first, then put in place: this also works when Save as picks the original
        # itself, whose ComfyUI text must be read before it is replaced
        temporary = target.with_name(target.name + ".saving")
        quality = 95 if kind in ("JPG", "WEBP") else -1
        if not self.full().save(str(temporary), kind, quality):
            temporary.unlink(missing_ok=True)
            raise OSError(f"Couldn't save {target.name}")
        if kind == "PNG":
            images.copy_png_text(source, temporary)
        os.replace(temporary, target)
        self.saved = self.state
        return target
