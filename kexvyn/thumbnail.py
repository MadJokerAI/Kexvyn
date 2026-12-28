"""A thumbnail picture to share together with a clip or picture: the window that makes it, and saving it.

The window opens from the Gallery's Share menu when "With a thumbnail" is ticked (share.py). For a clip, a slider chooses
the frame, and it can show two frames: half and half, or cut from corner to corner. A logo and text can be put
on it, with the settings of logo_controls.py and text_controls.py. The thumbnail has the same width and height as the clip or picture, and never holds a
prompt or workflow.
"""
import math
import os
import re
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QColorDialog, QDialog

from . import images, video
from .color import LUMA
from .gallery import default_times, is_video
from .gallery_page import Task, clock
from .logo_controls import LogoControls
from .text import render
from .text_controls import TextControls, show_color
from .widgets import load_ui

KINDS = {"PNG": ".png", "JPEG": ".jpg"}
LAYOUTS = ("one", "half", "corner")  # in the order of the dropdown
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


def half_and_half(left, right, left_part=0.5, right_part=0.5, line=("#ffffff", 0)):
    """Two frames of the same size side by side, with a straight cut. Each fills half the picture, so only half of it
    fits: left_part and right_part say which, from 0 (its left side) to 1 (its right side).
    line: color and width, for draw_line()."""
    w, h = left.width(), left.height()
    middle = w // 2
    image = left.copy()
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.drawImage(0, 0, left, round((w - middle) * left_part), 0, middle, h)
    painter.drawImage(middle, 0, right, round(middle * right_part), 0, w - middle, h)
    painter.end()
    draw_line(image, QPointF(middle, 0), QPointF(middle, h), *line)
    return image


def cut_direction(w, h, other_corners=False, angle=0):
    """Which way the second image lies from the cut, as (x, y) of length 1. Without an angle the cut goes from corner to
    corner; angle turns it, in degrees clockwise."""
    turned = math.degrees(math.atan2(-w if other_corners else w, h)) + angle
    straight = round(turned / 90) * 90
    if abs(turned - straight) <= 0.5:  # the slider goes in whole degrees, and would just miss upright and level
        turned = straight
    return math.cos(math.radians(turned)), math.sin(math.radians(turned))


def side_names(x, y):
    """What the two images are called, for a cut_direction()."""
    def name(x, y):
        words = ("bottom" if y > 0.001 else "top" if y < -0.001 else "", "right" if x > 0.001 else "left" if x < -0.001 else "")
        return f"{' '.join(word for word in words if word).capitalize()} image"
    return name(-x, -y), name(x, y)


def corner_to_corner(first, second, cut=0.5, other_corners=False, angle=0, line=("#ffffff", 0)):
    """Two frames of the same size with a slanting cut between them. first is at the top left and second at the bottom
    right; with other_corners, first is at the bottom left and second at the top right. angle turns the cut. At 0.5 it goes
    through the middle; less gives the first image less room, more gives it more. line: color and width, for draw_line()."""
    w, h = first.width(), first.height()
    x, y = cut_direction(w, h, other_corners, angle)
    reach = (abs(x) * w + abs(y) * h) * (cut - 0.5)  # how far from the middle the cut is: at 0 and 1 in the last corner
    middle = QPointF(w / 2 + x * reach, h / 2 + y * reach)
    along, away = QPointF(-y, x) * (w + h), QPointF(x, y) * (w + h)  # far enough to end outside the picture
    path = QPainterPath()
    path.addPolygon(QPolygonF([middle + along, middle - along, middle - along - away, middle + along - away]))
    path.closeSubpath()
    image = second.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # first cut the first image's side out, then add that image there: this keeps see-through clips right
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    painter.fillPath(path, QBrush("black"))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    painter.fillPath(path, QBrush(first))
    painter.end()
    draw_line(image, middle + along, middle - along, *line)
    return image.convertToFormat(first.format())


def draw_line(image, start, end, color, width):
    """The line over the cut. width: % of the picture's shorter side, so it looks the same on small and large clips."""
    if width <= 0:
        return
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), max(1, round(min(image.width(), image.height()) * width / 100)),
                        Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
    painter.drawLine(start, end)
    painter.end()


def with_layers(image, settings, logo=QImage()):
    """The picture with the logo and the text drawn on it, where the preview shows them."""
    size = image.width(), image.height()
    layers = []
    if settings.use_logo and not logo.isNull():
        layer = video.logo_layer(settings, *size)
        layers.append((layer, logo.scaled(layer.w, layer.h, mode=Qt.TransformationMode.SmoothTransformation), settings.opacity / 100))
    if video.has_text(settings):
        layers.append((video.text_layer(settings, *size), render(settings.text, *size), 1.0))
    if image.isNull() or not layers:
        return image
    image = image.copy()
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    for layer, picture, opacity in layers:
        x, y, wide, tall = layer.box()  # the space it takes once it is turned
        painter.save()
        painter.setOpacity(opacity)
        painter.translate(x + wide / 2, y + tall / 2)
        painter.rotate(layer.motion.angle)
        painter.drawImage(QPointF(-layer.w / 2, -layer.h / 2), picture)
        painter.restore()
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
    """ask() shows the window and gives (picture, "PNG" or "JPEG", the settings to remember, the five logos), or None when it
    is cancelled. The settings are {"text": ..., "layout": ..., "logo": ...}, and are given back the next time."""

    def __init__(self, parent, path, kind="PNG", text=None, layout=None, logo=None, slots=("",) * 5):
        super().__init__()
        self.ui = ui = load_ui("thumbnail.ui", parent)
        self.path, self.clip = str(path), is_video(path)
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        self.image = QImage()
        self.task = None  # the frame being taken: one at a time
        self.open = True
        self.timer = QTimer(self, singleShot=True, interval=150)  # wait until the slider rests
        self.timer.timeout.connect(self.take_frame)
        room = ui.screen().availableGeometry()
        ui.resize(min(ui.width(), room.width() - 20), min(ui.height(), room.height() - 60))  # its title bar and a little air
        ui.kindCombo.addItems(list(KINDS))
        ui.kindCombo.setCurrentText(kind)
        self.facts = None  # what video.probe() says about the clip
        self.frames = [None, None]  # the two images, each as (the slider's value, the frame); the second only when it is used
        self.frame_sliders = (ui.frameSlider, ui.secondSlider)
        self.layout_sliders = {"part": ui.partSlider, "second_part": ui.secondPartSlider, "cut": ui.cutSlider,
                               "angle": ui.turnSlider, "line_width": ui.lineSlider}  # the width in tenths of a percent
        self.line_color = "#ffffff"
        self.other_corners = False  # Corner to corner: from the top left to the bottom right
        self.restore_layout(layout or {})
        ui.layoutCombo.currentIndexChanged.connect(self.arrange)
        for slider in self.layout_sliders.values():
            slider.valueChanged.connect(self.arrange)
        ui.cornersButton.clicked.connect(self.switch_corners)
        ui.resetTurnButton.clicked.connect(lambda: ui.turnSlider.setValue(0))
        ui.lineColorButton.clicked.connect(self.pick_line_color)
        self.arrange()
        self.text = TextControls(ui, self)
        self.logo = LogoControls(ui, slots, self)
        self.text.restore(text or {})
        self.logo.restore(logo or {})
        self.text.changed.connect(self.show_layers)
        self.logo.changed.connect(self.show_layers)
        self.show_layers()
        ui.preview.placePicked.connect(lambda layer, _place: ui.preview.set_active(layer))  # the last one touched is on top
        ui.preview.placeDragged.connect(lambda layer, _place, where: (self.text if layer == "text" else self.logo).set_position(where))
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
            self.arrange()  # what the two images are called depends on the clip's shape
            ui.sizeLabel.setText(f"{size[0]} × {size[1]}, the same as the clip")
            early, middle, late = default_times(seconds)
            for slider, at in zip(self.frame_sliders, (middle if self.layout() == "one" else early, late)):
                slider.setRange(0, int(max(0.0, seconds - LAST) * 10))  # tenths of a second
                slider.setValue(round(at * 10))
                slider.valueChanged.connect(self.moved)
            self.show_time()
            self.take_frame()
        else:
            self.show_picture(without_notes(images.read(self.path)))
            if not self.image.isNull():
                ui.sizeLabel.setText(f"{self.image.width()} × {self.image.height()}, the same as the picture")

    # ----- the logo and the text
    def layers(self):
        """Their settings together, as the preview and with_layers() want them."""
        return replace(self.text.settings(), **self.logo.settings())

    def show_layers(self):
        self.ui.preview.set_settings(self.layers(), self.logo.logo)

    # ----- one image or two
    def layout(self):
        return LAYOUTS[max(0, self.ui.layoutCombo.currentIndex())] if self.clip else "one"

    def restore_layout(self, data):
        """Anything that can't be used is left as it is."""
        if data.get("layout") in LAYOUTS:
            self.ui.layoutCombo.setCurrentIndex(LAYOUTS.index(data["layout"]))
        for name, slider in self.layout_sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        self.other_corners = data.get("other_corners") is True
        if isinstance(data.get("line_color"), str) and re.fullmatch("#[0-9a-f]{6}", data["line_color"]):
            self.line_color = data["line_color"]

    def save_layout(self):
        return {"layout": LAYOUTS[max(0, self.ui.layoutCombo.currentIndex())], "other_corners": self.other_corners,
                "line_color": self.line_color,
                **{name: slider.value() for name, slider in self.layout_sliders.items()}}

    def switch_corners(self):
        """The cut exactly between the other two corners."""
        self.other_corners = not self.other_corners
        self.ui.turnSlider.setValue(0)
        self.arrange()

    def pick_line_color(self):
        color = QColorDialog.getColor(QColor(self.line_color), self.ui, "Line color")
        if color.isValid():
            self.line_color = color.name()
            if self.ui.lineSlider.value() == 0:
                self.ui.lineSlider.setValue(10)  # or the color would not be seen
            self.arrange()

    def arrange(self):
        """Show the sliders this layout uses, and the picture with them."""
        ui, layout = self.ui, self.layout()
        ui.layoutPicker.setVisible(self.clip)
        ui.framePicker.setVisible(self.clip)
        ui.secondPicker.setVisible(layout != "one")
        ui.partPicker.setVisible(layout == "half")
        ui.secondPartPicker.setVisible(layout == "half")
        ui.cutPicker.setVisible(layout == "corner")
        ui.turnPicker.setVisible(layout == "corner")
        ui.linePicker.setVisible(layout != "one")
        first, second = {"one": ("Frame", ""), "half": ("Left image", "Right image"),
                         "corner": side_names(*cut_direction(*ui.preview.video_size, self.other_corners, ui.turnSlider.value()))}[layout]
        ui.frameLabel.setText(first)
        ui.secondLabel.setText(second)
        for slider, value in ((ui.partSlider, ui.partValue), (ui.secondPartSlider, ui.secondPartValue), (ui.cutSlider, ui.cutValue)):
            value.setText("Middle" if slider.value() == 50 else f"{slider.value()}%")
        ui.turnValue.setText(f"{ui.turnSlider.value()}°")
        ui.lineValue.setText(f"{ui.lineSlider.value() / 10:.1f}%" if ui.lineSlider.value() else "No line")
        show_color(ui.lineColorButton, self.line_color)
        self.show_result()
        if self.missing() is not None:
            self.timer.start()

    # ----- the frames, taken in the background
    def missing(self):
        """Which image still needs its frame: 0 or 1, or None when all are there."""
        if self.facts is None:
            return None
        for index in range(1 if self.layout() == "one" else 2):
            if self.frames[index] is None or self.frames[index][0] != self.frame_sliders[index].value():
                return index
        return None

    def show_time(self):
        self.ui.frameClock.setText(clock(self.ui.frameSlider.value() / 10))
        self.ui.secondClock.setText(clock(self.ui.secondSlider.value() / 10))

    def moved(self):
        self.show_time()
        self.ui.continueButton.setEnabled(False)  # not the frame the slider is at
        self.timer.start()

    def take_frame(self):
        index = self.missing()
        if self.task is not None or index is None:
            return  # frame_taken() takes the next one
        at = self.frame_sliders[index].value()
        self.task = Task(lambda: without_notes(frame_of(self.path, at / 10, self.facts, self.temp.name)), self)
        self.task.index, self.task.at = index, at
        self.task.done.connect(self.frame_taken)
        self.task.start()

    def frame_taken(self, task):
        if not self.open:
            return
        task.wait()
        self.task = None
        self.frames[task.index] = (task.at, task.result or QImage())
        self.show_result()
        if not self.timer.isActive():
            self.take_frame()  # the other image's, or this one's when the slider moved again meanwhile

    def show_result(self):
        """The picture from the frames that are there."""
        if self.facts is None:
            return
        first, second = (frame[1] if frame else None for frame in self.frames)
        if first is None:
            return  # still loading
        ui, layout = self.ui, self.layout()
        line = self.line_color, ui.lineSlider.value() / 10
        if layout == "one" or second is None or first.isNull() or second.isNull():
            image = first if layout == "one" or second is None else QImage()
        elif layout == "half":
            image = half_and_half(first, second, ui.partSlider.value() / 100, ui.secondPartSlider.value() / 100, line)
        else:
            image = corner_to_corner(first, second, ui.cutSlider.value() / 100, self.other_corners,
                                     ui.turnSlider.value(), line)
        self.show_picture(image)

    def show_picture(self, image):
        self.image = image
        size = (image.width(), image.height()) if not image.isNull() else self.ui.preview.video_size
        self.ui.preview.set_video(size, "No picture could be read here")
        self.ui.preview.set_frame(image)
        self.ui.continueButton.setEnabled(not image.isNull() and self.missing() is None)

    def ask(self):
        accepted = self.ui.exec() == QDialog.DialogCode.Accepted
        answer = (with_layers(self.image, self.layers(), self.logo.logo), self.ui.kindCombo.currentText(),
                  {"text": self.text.save(), "layout": self.save_layout(), "logo": self.logo.save()}, self.logo.slots)
        self.open = False
        self.timer.stop()
        if self.task is not None:
            self.task.wait()
        self.temp.cleanup()
        self.ui.deleteLater()
        return answer if accepted and not self.image.isNull() else None
