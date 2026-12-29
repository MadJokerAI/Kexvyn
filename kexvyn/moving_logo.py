"""Logos that move: an animated WebP or GIF file.

The preview shows the pictures of a Film, held in memory. For a finished video the exporter (video.py) writes them to a
small film file, which FFmpeg plays over and over for as long as the video lasts.
"""
import bisect
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader

ROOM = 120e6  # bytes the preview's pictures may take together: longer or larger animations are shown a bit smaller
QUICKEST = 60  # pictures a second in a film file


def moves(path):
    """Whether the file has more than one picture."""
    reader = QImageReader(str(path))
    return reader.supportsAnimation() and reader.imageCount() > 1


def pictures(path):
    """Each picture with the milliseconds it is shown, one at a time."""
    reader = QImageReader(str(path))
    for _ in range(reader.imageCount()):
        image = reader.read()
        if image.isNull():  # the rest of the file is damaged
            return
        wait = reader.nextImageDelay()
        yield image, wait if wait > 10 else 100  # none given: 100, as web browsers do


class Film:
    """All pictures, ready to be drawn. stopped() is asked now and then: True when nobody wants it any more."""

    def __init__(self, path, stopped=lambda: False):
        self.images, self.ends = [], []  # ends: when each picture is over, in milliseconds
        count = max(1, QImageReader(str(path)).imageCount())
        for image, wait in pictures(path):
            if stopped():
                return
            smaller = math.sqrt(ROOM / (image.width() * image.height() * 4 * count))
            if smaller < 1:
                image = image.scaled(max(1, round(image.width() * smaller)), max(1, round(image.height() * smaller)),
                                     mode=Qt.TransformationMode.SmoothTransformation)
            self.images.append(image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
            self.ends.append((self.ends[-1] if self.ends else 0) + wait)

    def at(self, seconds):
        """The picture shown at this moment. After the last one it starts again."""
        return self.images[bisect.bisect_right(self.ends, seconds * 1000 % self.ends[-1])]


def rate_of(path):
    """Pictures a second for a film file: enough for the ones that are shown the shortest."""
    return min(QUICKEST, 1000 / min(wait for _image, wait in pictures(path)))


def frames(path, rate, seconds):
    """The bytes (BGRA) of each frame of one round of the animation, or of its first seconds."""
    shown, number = 0.0, 0  # seconds of the animation so far, frames given so far
    for image, wait in pictures(path):
        shown += wait / 1000
        data = None
        while (number + 0.5) / rate < min(shown, seconds):  # one that is shown long takes several frames
            if data is None:
                data = bytes(image.convertToFormat(QImage.Format.Format_ARGB32).constBits())
            yield data
            number += 1
