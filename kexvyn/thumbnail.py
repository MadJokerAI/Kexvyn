"""A thumbnail picture to share together with a clip or picture: the window that makes it, and saving it.

The window opens from the Gallery's Share menu when "With a thumbnail" is ticked (share.py). For a clip, a slider chooses
the frame. Text can be put on it, with the settings of text_controls.py. The thumbnail has the same width and height as the clip or picture, and never holds a prompt or workflow.
"""
import os
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QTimer
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QDialog

from . import images, video
from .color import LUMA
from .gallery import default_times, is_video
from .gallery_page import Task, clock
from .text import render
from .text_controls import TextControls
from .widgets import load_ui

KINDS = {"PNG": ".png", "JPEG": ".jpg"}
LAST = 0.1  # seconds: the slider stops this long before the end, where there may be no frame


def frame_of(path, at, facts, folder):
    """The clip's frame at this many seconds, in the clip's full size. A null QImage when there is none.
    facts: what video.probe() says about the clip."""
    dest = Path(folder) / f"{at:.1f}.png"
    # a clip that doesn't say which colours it has is taken as HD or SD by its size, as players do
    matrix = "bt709" if facts["luma"] == LUMA["bt709"] else "bt2020" if facts["luma"] == LUMA["bt2020nc"] else "bt601"
    subprocess.run([video.FFMPEG, "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:V:0", "-frames:v", "1",
                    "-vf", f"scale={facts['width']}:{facts['height']}:in_color_matrix={matrix},setsar=1", "-update", "1", str(dest)],
                   stdin=subprocess.DEVNULL, capture_output=True, creationflags=video.NO_WINDOW)
    image = QImage(str(dest))
    dest.unlink(missing_ok=True)
    return image


def without_notes(image):
    """The same picture drawn on an empty one. A PNG that was read carries its text along, such as ComfyUI's workflow,
    and it would be saved again with it."""
    if image.isNull():
        return image
    image = image.convertToFormat(QImage.Format.Format_ARGB32 if image.hasAlphaChannel() else QImage.Format.Format_RGB32)
    clean = QImage(image.size(), image.format())
    clean.setColorSpace(image.colorSpace())
    painter = QPainter(clean)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(0, 0, image)
    painter.end()
    return clean


def with_text(image, settings):
    """The picture with the text drawn on it, where the preview shows it."""
    if image.isNull() or not video.has_text(settings):
        return image
    image = image.copy()
    size = image.width(), image.height()
    layer = video.text_layer(settings, *size)
    x, y, wide, tall = layer.box()  # the space the turned text box takes
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(x + wide / 2, y + tall / 2)
    painter.rotate(layer.motion.angle)
    painter.drawImage(QPointF(-layer.w / 2, -layer.h / 2), render(settings.text, *size))
    painter.end()
    return image


def save(image, path, kind):
    """Save the thumbnail as PNG or JPEG. Raises OSError."""
    if kind == "JPEG" and image.hasAlphaChannel():  # a JPEG can't be see-through: white behind it
        flat = QImage(image.size(), QImage.Format.Format_RGB32)
        flat.fill("white")
        flat.setColorSpace(image.colorSpace())
        painter = QPainter(flat)
        painter.drawImage(0, 0, image)
        painter.end()
        image = flat
    part = path.with_name(f"{path.stem}.kexvyn-part{path.suffix}")  # gets its real name when it is finished
    try:
        if not image.save(str(part), kind, 95 if kind == "JPEG" else -1):
            raise OSError("the thumbnail could not be saved.")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


class ThumbnailWindow(QObject):
    """ask() shows the window and gives (picture, "PNG" or "JPEG", the text settings to remember), or None when it is
    cancelled."""

    def __init__(self, parent, path, kind="PNG", text=None):
        super().__init__()
        self.ui = ui = load_ui("thumbnail.ui", parent)
        self.path, self.clip = str(path), is_video(path)
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        self.image = QImage()
        self.task = None  # the frame being taken: one at a time
        self.open = True
        self.timer = QTimer(self, singleShot=True, interval=150)  # wait until the slider rests
        self.timer.timeout.connect(self.take_frame)
        ui.kindCombo.addItems(list(KINDS))
        ui.kindCombo.setCurrentText(kind)
        ui.framePicker.setVisible(self.clip)
        self.text = TextControls(ui, self)
        self.text.changed.connect(lambda: ui.preview.set_settings(self.text.settings(), QImage()))
        self.text.restore(text or {})
        ui.preview.set_active("text")
        ui.preview.placeDragged.connect(lambda _layer, _place, where: self.text.set_position(where))
        ui.continueButton.clicked.connect(ui.accept)
        ui.cancelButton.clicked.connect(ui.reject)
        ui.continueButton.setEnabled(False)  # until there is a picture
        if self.clip:
            try:
                self.facts = video.probe(self.path)
            except Exception:  # noqa: BLE001  a clip that can't be read: said in the window
                self.show_picture(QImage())
                return
            size, seconds = (self.facts["width"], self.facts["height"]), self.facts["duration"]
            ui.preview.set_video(size, "Loading")
            ui.sizeLabel.setText(f"{size[0]} × {size[1]}, the same as the clip")
            ui.frameSlider.setRange(0, int(max(0.0, seconds - LAST) * 10))  # tenths of a second
            ui.frameSlider.setValue(round(default_times(seconds)[1] * 10))
            ui.frameSlider.valueChanged.connect(self.moved)
            self.show_time()
            self.take_frame()
        else:
            self.show_picture(without_notes(images.read(self.path)))
            if not self.image.isNull():
                ui.sizeLabel.setText(f"{self.image.width()} × {self.image.height()}, the same as the picture")

    def show_time(self):
        self.ui.frameClock.setText(clock(self.ui.frameSlider.value() / 10))

    def moved(self):
        self.show_time()
        self.ui.continueButton.setEnabled(False)  # not the frame the slider is at
        self.timer.start()

    def take_frame(self):
        if self.task is not None:
            return  # frame_taken() takes the next one
        at = self.ui.frameSlider.value()
        self.task = Task(lambda: (at, without_notes(frame_of(self.path, at / 10, self.facts, self.temp.name))), self)
        self.task.done.connect(self.frame_taken)
        self.task.start()

    def frame_taken(self, task):
        if not self.open:
            return
        task.wait()
        self.task = None
        at, image = task.result or (self.ui.frameSlider.value(), QImage())
        if at != self.ui.frameSlider.value():  # moved again meanwhile
            if not self.timer.isActive():
                self.take_frame()
            return
        self.show_picture(image)

    def show_picture(self, image):
        self.image = image
        size = (image.width(), image.height()) if not image.isNull() else self.ui.preview.video_size
        self.ui.preview.set_video(size, "No picture could be read here")
        self.ui.preview.set_frame(image)
        self.ui.continueButton.setEnabled(not image.isNull())

    def ask(self):
        accepted = self.ui.exec() == QDialog.DialogCode.Accepted
        answer = (with_text(self.image, self.text.settings()), self.ui.kindCombo.currentText(), self.text.save())
        self.open = False
        self.timer.stop()
        if self.task is not None:
            self.task.wait()
        self.temp.cleanup()
        self.ui.deleteLater()
        return answer if accepted and not self.image.isNull() else None
