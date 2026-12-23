"""The text at the bottom of the thumbnails: a file's resolution, and in the Feed a clip's length.

A picture's size is read from the start of its file, which takes under a millisecond. A clip needs FFprobe,
about a tenth of a second each, so clips are read one after another in the background: the list never waits,
and draws the text when it arrives.
"""
import os

from PySide6.QtCore import QObject, QRect, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap

from . import shapes
from .gallery import is_video

DEFAULT = {"on": True, "colour": "#ffffff", "size": 12}  # until changed in Settings; size in pixels
SIZES = (10, 12, 15)
APART = "   ·   "  # what shapes.facts() puts between the resolution and the length


def draw(painter, picture, text, look):
    """The text at the bottom of the picture, on a dark patch only as large as the text, readable on any colour. On a narrow picture,
    such as an upright clip, the length goes on a line of its own, and then the two sides of the resolution; what
    still doesn't fit is cut."""
    if not text or picture.width() < 30:
        return
    font = QFont(painter.font())
    font.setPixelSize(look["size"])
    metrics = QFontMetrics(font)
    room = picture.width() - 6
    one_line = text.replace(APART, " · ")
    if metrics.horizontalAdvance(text) <= room:
        lines = [text]
    elif metrics.horizontalAdvance(one_line) <= room:
        lines = [one_line]
    else:
        lines = []
        for part in text.split(APART):
            if metrics.horizontalAdvance(part) > room:  # "720 × 1280" goes on two lines
                lines += part.replace(" × ", " ×\n").split("\n")
            else:
                lines.append(part)
        lines = [metrics.elidedText(line, Qt.TextElideMode.ElideRight, room) for line in lines]
    height = metrics.height() * len(lines) + 2
    width = min(picture.width(), max(metrics.horizontalAdvance(line) for line in lines) + 10)
    patch = QRect(picture.left() + (picture.width() - width) // 2, picture.top() + picture.height() - height - 3,
                  width, height)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 150))
    painter.drawRoundedRect(patch, 5, 5)
    painter.setFont(font)
    painter.setPen(QColor(look["colour"]))
    painter.drawText(patch, Qt.AlignmentFlag.AlignCenter, "\n".join(lines))
    painter.restore()


def preview(look, ratio=2):
    """A small sample for the Settings window: a grey picture with the text on it."""
    picture = QPixmap(round(150 * ratio), round(44 * ratio))
    picture.setDevicePixelRatio(ratio)
    picture.fill(QColor("#5b6474"))
    painter = QPainter(picture)
    draw(painter, QRect(0, 0, 150, 44), f"1280 × 720{APART}5 s" if look["on"] else "", look)
    painter.end()
    return picture


class Reader(QThread):
    """Reads the clips that are waiting, one after another, and then ends."""
    found = Signal(str, float, str)  # path, time changed, the text

    def __init__(self, waiting, parent):
        super().__init__(parent)
        self.waiting, self.stopping = waiting, False

    def run(self):
        while self.waiting and not self.stopping:
            try:
                path, changed = self.waiting.popitem()  # the one asked for last: it is on screen now
            except KeyError:
                break
            self.found.emit(path, changed, shapes.facts(path))


class Overlay(QObject):
    """One for Kexvyn: how the text looks, and what is known about each file. Both lists ask it."""
    changed = Signal()  # something to draw again

    def __init__(self, parent=None):
        super().__init__(parent)
        self.look = dict(DEFAULT)
        self.known = {}  # path -> (time changed, text)
        self.waiting = {}  # clips still to be read: path -> time changed
        self.reader = None

    def text(self, path, changed=None):
        """What to write on this file's thumbnail; "" while it isn't read yet."""
        path = str(path)
        if changed is None:
            try:
                changed = os.path.getmtime(path)
            except OSError:
                return ""
        found = self.known.get(path)
        if found and found[0] == changed:
            return found[1]
        if not is_video(path):
            self.known[path] = changed, shapes.facts(path)
            return self.known[path][1]
        self.waiting[path] = changed
        self.start_reading()
        return found[1] if found else ""

    def start_reading(self):
        if self.waiting and self.reader is None:
            self.reader = Reader(self.waiting, self)
            self.reader.found.connect(self.keep)
            self.reader.finished.connect(self.read_done)
            self.reader.start()

    def keep(self, path, changed, text):
        self.known[path] = changed, text
        self.changed.emit()

    def read_done(self):
        self.reader.deleteLater()
        self.reader = None
        self.start_reading()  # one may have been asked for just as it ended

    def set_look(self, **look):
        self.look |= look
        self.changed.emit()

    def restore(self, saved):
        """From the settings file; anything missing or unusable keeps its value."""
        if not isinstance(saved, dict):
            return
        if isinstance(saved.get("on"), bool):
            self.look["on"] = saved["on"]
        if isinstance(saved.get("colour"), str) and QColor(saved["colour"]).isValid():
            self.look["colour"] = saved["colour"]
        if saved.get("size") in SIZES:
            self.look["size"] = int(saved["size"])

    def shut_down(self):
        self.waiting.clear()
        if self.reader is not None:
            self.reader.stopping = True
            self.reader.wait()
