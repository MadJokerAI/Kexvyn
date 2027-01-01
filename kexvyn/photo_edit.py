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

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTransform

from . import color, images
from .brushes import Stroke
from .gallery import free_path
from .numbers import np

LUMA = color.LUMA["bt709"]  # pictures on screens use the same colours as HD video
PREVIEW_SIDE = 2048  # pixels: the longest side of the copy that is drawn while you work
AUTO_CLIP = 0.5  # percent of the darkest and brightest pixels that auto fix lets go to black and white
MOST_STRETCH = 64  # auto fix makes a colour's range at most 4 times wider (255 / 64)
# the kinds of file a picture can be saved as, by ending
KINDS = {".png": "PNG", ".jpg": "JPG", ".jpeg": "JPG", ".webp": "WEBP", ".bmp": "BMP", ".tif": "TIFF",
         ".tiff": "TIFF"}
CACHE_SIZE = 12  # screen-sized pictures kept for quick Undo (about 16 MB each at most)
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


def crop_rect(size, box):
    """The box (fractions) in the pixels of a picture of this size."""
    x, y, w, h = box
    rect = QRect(round(x * size.width()), round(y * size.height()),
                 max(1, round(w * size.width())), max(1, round(h * size.height())))
    return rect.intersected(QRect(0, 0, size.width(), size.height()))


def cropped(image, box):
    return image.copy(crop_rect(image.size(), box))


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


def brushed(image, value):
    """A brush stroke: (tool, points as fractions of the picture, radius as a fraction of its longer side,
    strength 0..1, and for Clone how far away it copies from as fractions, else None)."""
    tool, points, radius, strength, offset = value
    w, h = image.width(), image.height()
    array = pixels(image)
    offset = None if offset is None else (offset[0] * w, offset[1] * h)
    stroke = Stroke(tool, radius * max(w, h), strength, offset)
    stroke.add(array, [(x * w, y * h) for x, y in points])
    stroke.end(array)
    return from_pixels(array)


STEPS = {"turn": turned, "flip": flipped, "crop": cropped, "brush": brushed}


def finish(image, state):
    """Levels, then colour: these work on every pixel by itself, so a small piece can be finished alone too."""
    if state.levels:
        image = stretched(image, state.levels)
    if not state.grade.neutral:
        image = color.apply(image, state.grade, LUMA)
    return image


def draw(image, state):
    """The picture with every change in the State: the steps in order (turns, flips, crops and brush strokes),
    then levels and colour."""
    for kind, value in state.steps:
        image = STEPS[kind](image, value)
    return finish(image, state)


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
        # the screen-sized picture after some steps, before levels and colour; a new step or an Undo
        # then starts from the nearest one here instead of from the beginning
        self.cache = {(): self.small}
        self.stroke = None  # while painting: (Stroke, its pixels, the points so far as pixels, the picture shown)
        self.marked = None

    @property
    def state(self):
        return self.history[self.at]

    def unsaved(self):
        return self.state != self.saved

    def preview(self):
        """The screen-sized copy with every change; drawn again only when something changed."""
        if self.drawn[0] != self.state:
            self.drawn = (self.state, finish(self.base(self.state.steps), self.state))
        return self.drawn[1]

    def base(self, steps):
        """The screen-sized picture after these steps, before levels and colour."""
        done = len(steps)
        while steps[:done] not in self.cache:  # the most steps already drawn
            done -= 1
        image = self.cache[steps[:done]]
        for at in range(done, len(steps)):
            kind, value = steps[at]
            image = STEPS[kind](image, value)
            self.remember(steps[:at + 1], image)
        return image

    def remember(self, steps, image):
        self.cache[steps] = image
        while len(self.cache) > CACHE_SIZE:
            del self.cache[next(key for key in self.cache if key)]  # the oldest, but never the start

    def full_size(self):
        """How large the saved picture will be, without drawing it."""
        size = self.original.size()
        for kind, value in self.state.steps:
            if kind == "turn" and value % 2:
                size = size.transposed()
            elif kind == "crop":
                size = crop_rect(size, value).size()
        return size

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
        self.change(replace(self.state, levels=auto_levels(self.base(self.state.steps))))

    # ----- painting with a brush, shown while the mouse moves
    def begin_stroke(self, tool, radius, strength, offset=None):
        """radius and offset (Clone: how far away it copies from) in the screen-sized picture's pixels;
        strength 0..1."""
        work = pixels(self.base(self.state.steps))
        self.stroke = (Stroke(tool, radius, strength, offset), work, [], self.preview().copy())
        self.marked = None  # Spot heal: the area painted so far, shown in see-through red until it is healed
        if tool == "heal":
            h, w = work.shape[:2]
            self.marked = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            self.marked.fill(Qt.GlobalColor.transparent)

    def stroke_to(self, x, y):
        """Paint on to this point (screen-sized picture's pixels). Returns the picture to show."""
        stroke, work, points, shown = self.stroke
        points.append((x, y))
        marked_before = len(stroke.places)
        self.show_piece(stroke.add(work, [(x, y)]))
        if self.marked is not None and len(stroke.places) > marked_before:
            painter = QPainter(self.marked)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ef4444"))
            for cx, cy in stroke.places[marked_before:]:
                painter.drawEllipse(QPointF(cx, cy), stroke.radius, stroke.radius)
            painter.end()
        return shown

    def show_piece(self, changed):
        """Only the changed piece is finished (levels and colour) and put in the picture shown."""
        if changed is None:
            return
        work, shown = self.stroke[1], self.stroke[3]
        x0, y0, x1, y1 = changed
        piece = finish(from_pixels(work[y0:y1, x0:x1]), self.state)
        painter = QPainter(shown)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.drawImage(x0, y0, piece)
        painter.end()

    def end_stroke(self):
        """The stroke becomes one step (one Undo)."""
        if self.stroke is None:
            return
        stroke, work, points, shown = self.stroke
        self.show_piece(stroke.end(work))  # Spot heal heals now
        self.stroke, self.marked = None, None
        if not points:
            return
        h, w = work.shape[:2]
        offset = None if stroke.offset is None else (stroke.offset[0] / w, stroke.offset[1] / h)
        value = (stroke.tool, tuple((x / w, y / h) for x, y in points), stroke.radius / max(w, h), stroke.strength,
                 offset)
        steps = self.state.steps + (("brush", value),)
        self.remember(steps, from_pixels(work))  # already painted: no need to paint it again
        self.change(replace(self.state, steps=steps))
        self.drawn = (self.state, shown)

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
    def save(self, target=None, folder=None):
        """Saves the corrected picture and returns its path. With no target: a new file beside the original
        (name_edit.png, or _edit_2 ...) or in another folder, so the original is never touched. Save as gives a
        target of its own.
        PNGs keep their ComfyUI prompt and workflow."""
        source = Path(self.path)
        if target is None:
            suffix = source.suffix.lower()
            if suffix not in KINDS:
                suffix = ".png"  # a kind Qt can't write: saved as PNG
            target = free_path(folder or source.parent, f"{source.stem}{ENDING}{suffix}")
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
