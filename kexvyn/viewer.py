"""The viewer: a file from the Feed, large, in a window of Kexvyn's own (like IrfanView).

- The Gallery and the Notes page open their files in it too. They are kept copies, so Delete and - Gallery are
  hidden (for the Gallery + Gallery too), and an edit is never saved over them: Save makes a new version of the
  Gallery item, or a new file in the note.
- The mouse wheel and the arrow keys go to the next or previous file, in the Feed's order and filter.
- Ctrl + wheel (or + and -) zooms; 1 shows the picture at its real size, 0 fits it to the window again.
  Zoomed in, drag to look around. The top bar shows the picture's size and the zoom.
- Not zoomed in, dragging the picture drags the file out: onto ComfyUI in the browser (which opens the
  workflow saved in it), or into a folder. The grip button in the top bar does that at any zoom.
  The file is copied there, never moved.
- Clips play round and round, with sound unless it is turned off (M, or in Settings). Space or a click on the clip
  pauses; on a picture Space goes to the next file. The bar over the clip (clip_bar.py) does the same, and jumps around in it.
- + Gallery, - Gallery, + Note and Quick-Clip (clips only) work on the file shown, as the Feed's own buttons do.
- + Story opens the same menu as Add to storyboard in the right-click menus.
- Prompt (or P) opens a panel with the file's prompts and settings, to read and copy. It stays open from file to file.
- Edit (pictures only) opens a panel to correct the picture: colour, auto fix, turning, flipping and cropping.
  The work is done by photo_edit.PhotoEdit; Save makes a new file beside the original (…_edit.png).
- ? (or F1) lists all the keys (viewer_keys.py).

The picture is drawn by Canvas, a plain widget: it keeps the picture (or the clip's newest frame), works
out how big to draw it, and paints it. Clips are played by Qt's QMediaPlayer into a QVideoSink, which
hands over each frame as a picture, the same way the Video page's preview does.
"""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import shiboken6
from PySide6.QtCore import QByteArray, QElapsedTimer, QEvent, QMimeData, QPoint, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QCursor, QDrag, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox,
                               QPushButton, QScrollArea, QStyle, QToolTip, QVBoxLayout, QWidget)

from . import menus, theme
from .clip_bar import SHOWN_FOR, ClipBar
from .edit_panel import EditPanel
from .gallery import free_path, is_image, is_video, kept_in
from .photo_edit import ENDING as EDIT_ENDING, PhotoEdit
from .prompt_panel import PromptPanel
from .viewer_keys import KeysWindow
from .widgets import flash_saved

BACKGROUND = QColor("#0b0f17")
MOST_ZOOM = 16.0  # 1600%
ZOOM_STEP = 1.25
SAVE_NEW, SAVE_ORIGINAL = "new", "original"  # where Save puts an edited picture
# how large the viewer opens (chosen in Settings): as Kexvyn's window, maximized, as the picture, or as last time
SIZE_WINDOW, SIZE_MAXIMIZED, SIZE_PICTURE, SIZE_LAST = "window", "maximized", "picture", "last"
# where it opens with Kexvyn's or the picture's size: a place on the screen, or over the middle of Kexvyn's window
SIDE_LEFT, SIDE_CENTER, SIDE_RIGHT, SIDE_KEXVYN = "left", "center", "right", "kexvyn"
AGAIN_SAME, AGAIN_ANOTHER, AGAIN_ASK = "same", "another", "ask"  # opening a file while a viewer is open
# going to another file in the viewer: the page behind it selects that file too, or keeps what was selected
FOLLOW_EACH, FOLLOW_STAY = "each", "stay"
HEARD_FRONT, HEARD_ALL = "front", "all"  # with several viewers open: which of them play sound
STEP_ASIDE = 32  # how far to the side of the one before a new viewer opens, in pixels
CAN_EDIT = ("Edit: correct the picture: color, auto fix, turn, flip, crop and touch-up brushes. "
            "Nothing is saved until you choose Save.")
CANT_EDIT = "Only pictures can be edited here"
SAVED = "Saved ✓"  # on a button, for a moment
SHARE_SAYS = {"saving": "…", "copying": "…"}  # on the Share button in place of its icon; a tick when it is done
SHARE_TIP = "Save or copy this file without the prompt, workflow or other hidden data. The original is not changed."
QUICK = "Quick-Clip"
CAN_QUICK = "Save this clip at once with one of your presets from the Video page"
CANT_QUICK = "Quick-Clip is for clips"
CORNER = 14  # pixels: how close to a corner of the crop box a press resizes it


def file_drag(source, path, picture=None):
    """Drag a file out of Kexvyn to another program. It is copied there, never moved."""
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(path))])
    drag = QDrag(source)
    drag.setMimeData(data)
    if picture is not None and not picture.isNull():
        drag.setPixmap(picture)
    drag.exec(Qt.DropAction.CopyAction)


class Canvas(QWidget):
    """Draws the picture: fitted to the window, or zoomed in and moved around."""
    stepWanted = Signal(int)  # +1 next file, -1 previous
    dragOutWanted = Signal()
    clicked = Signal()  # pressed and let go in the same place
    fullScreenWanted = Signal()
    strokeStarted = Signal(QPointF)  # painting with a brush, in the picture's own pixels
    strokeMoved = Signal(QPointF)
    strokeEnded = Signal()
    viewChanged = Signal()  # another picture, or another zoom
    sourcePicked = Signal(QPointF)  # Alt-click with a brush: where Clone copies from

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.real = QSize()  # the picture's real size: image can be a smaller copy of it. Empty: not known yet
        self.message = ""
        self.zoom = None  # None: fitted to the window; otherwise how many screen pixels per picture pixel
        self.offset = QPointF(0, 0)  # how far the picture's middle is moved from the window's middle
        self.drag_from = None
        self.pressed_at = None  # where the mouse was pressed, until it has moved too far to be a click
        self.wheel_turned = 0  # a mouse wheel's notch is 120; touchpads send smaller bits
        self.crop_box = None  # while cropping: the box, in the picture's own pixels
        self.crop_ratio = None  # the box's shape (width / height), or None for any
        self.crop_action = None  # what the mouse is doing to the box: ("move", grab point) or ("size", fixed corner)
        self.brush = None  # while a brush is picked: its size on the screen, in pixels
        self.mouse = None  # where the mouse is, for the brush's outline
        self.painting = False
        self.marked = None  # Spot heal: the area painted so far, drawn see-through over the picture
        self.clone_source = None  # Clone: where it copies from (picture pixels), until the first stroke
        self.clone_offset = None  # Clone: after the first stroke, how far away it copies from
        self.setMouseTracking(True)  # the brush's outline follows the mouse
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_image(self, image, message="", keep_view=False, real=None):
        """real: the picture's real size, when image is a smaller copy of it."""
        before = self.real_zoom()
        self.image, self.message = image, message
        self.real = image.size() if real is None else real
        if not keep_view:  # a new file: fitted again
            self.zoom, self.offset = None, QPointF(0, 0)
        elif self.zoom is not None:
            self.zoom *= self.real_zoom() / before  # a smaller copy is drawn larger, so it looks the same
        self.update()
        self.viewChanged.emit()

    # ----- sizes
    def fit_scale(self):
        if self.image.isNull():
            return 1.0
        return min(self.width() / self.image.width(), self.height() / self.image.height())

    def scale(self):
        return self.fit_scale() if self.zoom is None else self.zoom

    def real_zoom(self):
        """The zoom at which one pixel of the real picture is one pixel of the screen (100%)."""
        shrunk = self.real.width() / self.image.width() if not self.real.isEmpty() and not self.image.isNull() else 1
        return shrunk / self.devicePixelRatioF()

    def zoomed_in(self):
        """Larger than fitted. (A small picture at its real size is smaller than that.)"""
        return self.zoom is not None and self.zoom > self.fit_scale()

    def zoom_by(self, factor, at=None):
        """Zoom in (factor > 1) or out, keeping the point under the mouse (at) where it is."""
        old, fit = self.scale(), self.fit_scale()
        new = min(old * factor, max(MOST_ZOOM, fit))
        if self.zoom is not None and min(old, new) <= fit <= max(old, new):  # stop at the whole picture on the way
            self.fit()
        else:
            self.zoom_to(max(new, min(fit, self.real_zoom())), at)

    def zoom_to(self, new, at=None):
        """Zoom to this many screen pixels per picture pixel, keeping the point under the mouse (at) where it is."""
        if self.image.isNull():
            return
        old, fit = self.scale(), self.fit_scale()
        if abs(new - fit) <= fit * 0.001:  # the whole picture
            self.fit()
            return
        middle = QPointF(self.width() / 2, self.height() / 2)
        at = middle if at is None else at
        # the picture point under the mouse stays under the mouse
        self.offset = at - middle - (at - middle - self.offset) * (new / old)
        self.zoom = new
        self.keep_in_view()
        self.update()
        self.viewChanged.emit()

    def fit(self):
        self.zoom, self.offset = None, QPointF(0, 0)
        self.update()
        self.viewChanged.emit()

    def keep_in_view(self):
        """No moving the picture so far that empty space shows where picture could be."""
        s = self.scale()
        room_x = max(0.0, (self.image.width() * s - self.width()) / 2)
        room_y = max(0.0, (self.image.height() * s - self.height()) / 2)
        self.offset = QPointF(max(-room_x, min(room_x, self.offset.x())), max(-room_y, min(room_y, self.offset.y())))

    def picture_rect(self):
        s = self.scale()
        w, h = self.image.width() * s, self.image.height() * s
        middle = QPointF(self.width() / 2, self.height() / 2) + self.offset
        ratio = self.devicePixelRatioF()  # starts on a whole screen pixel: at 100% that keeps it sharp
        return QRectF(round((middle.x() - w / 2) * ratio) / ratio, round((middle.y() - h / 2) * ratio) / ratio, w, h)

    # ----- drawing
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        if self.image.isNull():
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.message)
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale() < 2)  # sharp pixels close up
        painter.drawImage(self.picture_rect(), self.image)
        if self.marked is not None:
            painter.setOpacity(0.45)
            painter.drawImage(self.picture_rect(), self.marked)
            painter.setOpacity(1)
        if self.crop_box is not None:
            self.paint_crop(painter)
        if self.brush and self.mouse is not None:
            self.paint_brush(painter)
        mark = self.clone_mark()
        if mark is not None:
            self.paint_mark(painter, mark)

    def to_screen(self, point):
        rect, s = self.picture_rect(), self.scale()
        return QPointF(rect.x() + point.x() * s, rect.y() + point.y() * s)

    def clone_mark(self):
        """Where Clone copies from, on the screen: the picked spot, or once painting, the mouse plus the offset."""
        if not self.brush:
            return None
        if self.clone_offset is not None and self.mouse is not None:
            return self.to_screen(self.to_image(self.mouse) + self.clone_offset)
        if self.clone_source is not None:
            return self.to_screen(self.clone_source)
        return None

    def paint_mark(self, painter, at):
        """A small cross in a circle where Clone copies from."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        radius = max(4.0, self.brush / 2)
        for colour, width in ((QColor(0, 0, 0, 160), 3), (QColor("#60a5fa"), 1.4)):
            painter.setPen(QPen(colour, width, Qt.PenStyle.DashLine if width < 2 else Qt.PenStyle.SolidLine))
            painter.drawEllipse(at, radius, radius)
            painter.drawLine(at - QPointF(6, 0), at + QPointF(6, 0))
            painter.drawLine(at - QPointF(0, 6), at + QPointF(0, 6))

    def paint_brush(self, painter):
        """The brush's outline: white with a dark edge, so it shows on light and dark pictures."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        radius = self.brush / 2
        for colour, width in ((QColor(0, 0, 0, 160), 3), (QColor("white"), 1.2)):
            painter.setPen(QPen(colour, width))
            painter.drawEllipse(self.mouse, radius, radius)

    def set_brush(self, size):
        """size in screen pixels, or None for no brush."""
        self.brush = size
        self.setCursor(Qt.CursorShape.CrossCursor if size else Qt.CursorShape.ArrowCursor)
        self.update()

    def leaveEvent(self, event):
        self.mouse = None
        self.update()
        super().leaveEvent(event)

    def paint_crop(self, painter):
        """Outside the box darker; the box with thirds lines and its corners."""
        box = self.screen_box()
        outside = QPainterPath()
        outside.addRect(QRectF(self.rect()))
        inside = QPainterPath()
        inside.addRect(box)
        painter.fillPath(outside.subtracted(inside), QColor(0, 0, 0, 150))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
        for third in (1, 2):
            x = box.left() + box.width() * third / 3
            y = box.top() + box.height() * third / 3
            painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            painter.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        painter.setPen(QPen(QColor("white"), 1.5))
        painter.drawRect(box)
        painter.setBrush(QColor("white"))
        for corner in (box.topLeft(), box.topRight(), box.bottomLeft(), box.bottomRight()):
            painter.drawRect(QRectF(corner.x() - 4, corner.y() - 4, 8, 8))

    # ----- cropping
    def cropping(self):
        return self.crop_box is not None

    def start_crop(self, ratio):
        """A box in the middle, as big as fits with the chosen shape."""
        if self.image.isNull():
            return
        self.fit()
        w, h = self.image.width(), self.image.height()
        if ratio is None:
            bw, bh = w * 0.9, h * 0.9
        else:
            bw = min(w * 0.9, h * 0.9 * ratio)
            bh = bw / ratio
        self.crop_ratio = ratio
        self.crop_box = QRectF((w - bw) / 2, (h - bh) / 2, bw, bh)
        self.update()

    def stop_crop(self):
        self.crop_box = self.crop_action = None
        self.update()

    def crop_fractions(self):
        b, w, h = self.crop_box, self.image.width(), self.image.height()
        return b.x() / w, b.y() / h, b.width() / w, b.height() / h

    def to_image(self, point):
        """A point on the screen, in the picture's own pixels."""
        rect, s = self.picture_rect(), self.scale()
        return QPointF((point.x() - rect.x()) / s, (point.y() - rect.y()) / s)

    def screen_box(self):
        rect, s, b = self.picture_rect(), self.scale(), self.crop_box
        return QRectF(rect.x() + b.x() * s, rect.y() + b.y() * s, b.width() * s, b.height() * s)

    def box_from(self, fixed, point):
        """A box from a fixed corner to the mouse: the chosen shape, and inside the picture."""
        w, h = self.image.width(), self.image.height()
        dx, dy = point.x() - fixed.x(), point.y() - fixed.y()
        room_x = w - fixed.x() if dx >= 0 else fixed.x()  # how far it can go toward the mouse
        room_y = h - fixed.y() if dy >= 0 else fixed.y()
        bw, bh = min(abs(dx), room_x), min(abs(dy), room_y)
        ratio = self.crop_ratio
        if ratio:
            bw = max(bw, bh * ratio)
            bh = bw / ratio
            if bw > room_x:
                bw, bh = room_x, room_x / ratio
            if bh > room_y:
                bw, bh = room_y * ratio, room_y
        return QRectF(fixed.x() if dx >= 0 else fixed.x() - bw, fixed.y() if dy >= 0 else fixed.y() - bh, bw, bh)

    def crop_press(self, at):
        box, point = self.screen_box(), self.to_image(at)
        corners = ((box.topLeft(), self.crop_box.bottomRight()), (box.topRight(), self.crop_box.bottomLeft()),
                   (box.bottomLeft(), self.crop_box.topRight()), (box.bottomRight(), self.crop_box.topLeft()))
        for corner, opposite in corners:
            if (at - corner).manhattanLength() <= CORNER:
                self.crop_action = ("size", opposite)  # resized from the corner across
                return
        if self.crop_box.contains(point):
            self.crop_action = ("move", point - self.crop_box.topLeft())
        else:  # a new box, from here
            fixed = QPointF(max(0.0, min(self.image.width(), point.x())), max(0.0, min(self.image.height(), point.y())))
            self.crop_action = ("size", fixed)

    def crop_move(self, at):
        kind, value = self.crop_action
        point = self.to_image(at)
        if kind == "size":
            box = self.box_from(value, point)
            if box.width() >= 4 and box.height() >= 4:
                self.crop_box = box
        else:
            top_left = point - value
            x = max(0.0, min(self.image.width() - self.crop_box.width(), top_left.x()))
            y = max(0.0, min(self.image.height() - self.crop_box.height(), top_left.y()))
            self.crop_box.moveTo(x, y)
        self.update()

    def resizeEvent(self, event):
        self.keep_in_view()
        super().resizeEvent(event)
        self.viewChanged.emit()

    # ----- the mouse
    def wheelEvent(self, event):
        turned = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if turned:
                self.zoom_by(ZOOM_STEP if turned > 0 else 1 / ZOOM_STEP, event.position())
            return
        if self.cropping():
            return  # no other file while cropping
        self.wheel_turned += turned
        while abs(self.wheel_turned) >= 120:  # one step per notch of the wheel
            step = -1 if self.wheel_turned > 0 else 1  # wheel away from you: the previous file
            self.wheel_turned += 120 * step
            self.stepWanted.emit(step)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.cropping():
                self.crop_press(event.position())
                return
            if self.brush and event.modifiers() & Qt.KeyboardModifier.AltModifier:
                self.sourcePicked.emit(self.to_image(event.position()))
                return
            if self.brush:
                self.painting = True
                self.strokeStarted.emit(self.to_image(event.position()))
                return
            self.drag_from = self.pressed_at = event.position()
        elif event.button() == Qt.MouseButton.RightButton and self.brush:
            self.drag_from = event.position()  # with a brush, the right button looks around

    def mouseMoveEvent(self, event):
        if self.brush:
            self.mouse = event.position()
            if self.painting:
                self.strokeMoved.emit(self.to_image(event.position()))
            elif self.drag_from is not None and event.buttons() & Qt.MouseButton.RightButton:
                self.offset += event.position() - self.drag_from
                self.drag_from = event.position()
                self.keep_in_view()
            self.update()
            return
        if self.cropping():
            if self.crop_action is not None and event.buttons() & Qt.MouseButton.LeftButton:
                self.crop_move(event.position())
            return
        if self.drag_from is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        moved = event.position() - self.drag_from
        if self.pressed_at and (event.position() - self.pressed_at).manhattanLength() >= QApplication.startDragDistance():
            self.pressed_at = None
        if not self.zoomed_in():
            if moved.manhattanLength() >= QApplication.startDragDistance():
                self.drag_from = None
                self.dragOutWanted.emit()
            return
        self.offset += moved  # zoomed in: look around
        self.drag_from = event.position()
        self.keep_in_view()
        self.update()

    def mouseReleaseEvent(self, _event):
        self.drag_from = self.crop_action = None
        if self.painting:
            self.painting = False
            self.strokeEnded.emit()
        if self.pressed_at is not None:
            self.pressed_at = None
            self.clicked.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.cropping() and not self.brush:
            self.fullScreenWanted.emit()


@dataclass
class Kept:
    """The viewer opened from the Gallery or a note: its files are kept copies, so nothing in the viewer removes them."""
    follow: Callable  # called with the file shown, so the page selects it too
    folder_for: Callable  # a file -> the folder its edited copy is saved in
    saved: Callable  # called with the file and its edited copy, so the page adds that copy. Returns the file the copy
    # comes after in the viewer, or None for the last place
    saved_as: str  # what the copy is, in words: "a new version of this Gallery item"
    prompt_of: Callable | None = None  # a file -> (positive, negative, settings[, borrowed]), when not read from the file itself
    can_add: bool = False  # + Gallery: for a note's files
    part_of: Callable | None = None  # a file -> which version it is, in words: "Version 1 of 2"


class Viewer(QDialog):
    """Files one at a time and large. paths: the files the Feed shows, in its order, or with kept the Gallery's or a note's."""

    def __init__(self, feed, paths, start, kept=None, outside=False):
        # A window with no parent: Windows keeps a window with a parent in front of it, and then Kexvyn's own window
        # could never come in front of the viewer. So the viewer also has its own button on the taskbar, and Kexvyn's
        # look is given to it here (and in app.py's apply_theme). outside: opened for a file from outside (outside.py)
        super().__init__(None)
        self.setStyleSheet(feed.ui.window().styleSheet())
        self.setWindowIcon(feed.ui.window().windowIcon())
        self.sound_on = feed.viewer_sound  # its own, for when all open viewers are heard
        self.kept = kept
        self.feed, self.paths, self.index = feed, list(paths), start
        self.setWindowTitle("Kexvyn viewer")
        self.setWindowFlag(Qt.WindowType.Window)  # its own window, with maximise and full screen
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("viewer")

        self.canvas = Canvas(self)
        self.canvas.stepWanted.connect(self.step)
        self.canvas.dragOutWanted.connect(self.drag_out)
        self.canvas.fullScreenWanted.connect(self.toggle_full_screen)

        # the top bar: size, zoom and count, then the buttons. The name is in the window's title
        self.tick = QLabel(self)
        self.tick.setProperty("iconSize", 16)
        theme.set_icon(self.tick, "check", "#4ade80")  # the file is in a gallery
        self.name = QLabel(self)  # only in full screen, where the window has no title
        self.name.hide()
        self.size_label = QLabel(self)
        self.size_label.setProperty("muted", True)
        self.size_label.setToolTip("The picture's size and the zoom. 1 shows it at its real size (100%), "
                                   "0 fits it to the window, Ctrl + mouse wheel zooms.")
        # always room for its longest text, so the window doesn't get wider when the zoom changes
        self.size_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.size_label.ensurePolished()
        self.size_label.setMinimumWidth(self.size_label.fontMetrics().horizontalAdvance("8888 × 8888  ·  1600%") + 4)
        self.canvas.viewChanged.connect(self.show_size)
        self.count = QLabel(self)
        self.count.setProperty("muted", True)
        self.count.setToolTip("← and →, or the mouse wheel, go to the previous and the next file")
        self.drag_button = self.button("", "Drag this file to ComfyUI, a folder or another program. "
                                       "It is copied, never moved.", None)
        theme.set_icon(self.drag_button, "grip")
        self.drag_button.setCursor(Qt.CursorShape.OpenHandCursor)
        self.drag_button.installEventFilter(self)
        self.add_button = self.button("+ Gallery", "Add this file to the gallery folder chosen on the Feed",
                                      self.add_to_gallery)
        self.remove_button = self.button("− Gallery", "Remove this file from its gallery. "
                                         "Your own file is not touched.", self.remove_from_gallery)
        self.note_button = self.button("+ Note", "Put a copy of this file in a note on the Notes & Ideas page, "
                                       "or start a new note with it", self.add_to_note)
        self.save_prompt_button = self.button("+ Prompt", "Save the prompt stored in this file as a new prompt on the "
                                              "Prompts page, with a copy of the file", self.add_to_prompts)
        self.story_button = self.button("+ Story", "Add this file to a storyboard: a picture to one of its scenes, or a clip "
                                        "as a scene's finished clip", self.add_to_storyboard)
        self.generate_button = self.button("Generate…", "Generate again: change the prompts or the seed, and "
                                           "ComfyUI makes a new version. For a file that has its ComfyUI workflow in it",
                                           self.generate_again)
        self.quick_button = self.button(QUICK, CAN_QUICK, self.quick_clip)
        self.share_button = self.button("", SHARE_TIP, self.share_copy)
        self.share_button.setAccessibleName("Share")
        self.share_button.setFixedWidth(44)  # so the bar doesn't move while a copy is saved
        self.show_share("")
        self.edit_button = self.button("", CAN_EDIT, None)
        self.edit_button.setCheckable(True)
        theme.set_icon(self.edit_button, "pencil")
        self.edit_button.toggled.connect(self.set_editing)
        self.prompt_button = self.button("Show prompt", "Show the prompt saved in the file (P)", None)
        self.prompt_button.setCheckable(True)
        self.prompt_button.toggled.connect(self.show_prompt_panel)
        self.delete_button = self.button("", "Delete: move this file to the Recycle Bin (Delete key). Undo puts it back",
                                         self.delete)
        self.delete_button.setAccessibleName("Delete")
        theme.set_icon(self.delete_button, "bin")
        self.undo_button = self.button("", "Put the last deleted file back (Ctrl+Z)", self.feed.undo_delete)
        theme.set_icon(self.undo_button, "undo")
        self.keys_button = self.button("?", "Show all the keys (? or F1)", self.show_keys)
        self.hide_bar_button = self.button("", "Hide this row. Move the mouse over the picture to get it back",
                                           lambda: self.show_top_bar(False))
        theme.set_icon(self.hide_bar_button, "chevron-up")
        # only when this file was opened from outside and Kexvyn's own window isn't there
        self.open_button = self.button("Open Kexvyn", "Show Kexvyn's own window", feed.kexvynWanted.emit)
        self.open_button.setVisible(outside and not feed.ui.window().isVisible())
        self.gone = {}  # deleted file -> its place among the files, for Undo

        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(6)
        bar.addWidget(self.tick)
        bar.addWidget(self.name)
        bar.addStretch(1)
        bar.addWidget(self.size_label)
        bar.addSpacing(12)
        bar.addWidget(self.count)
        bar.addSpacing(12)
        for widget in (self.drag_button, self.add_button, self.remove_button, self.note_button,
                       self.save_prompt_button, self.story_button, self.generate_button, self.prompt_button, self.edit_button, self.quick_button, self.share_button, self.delete_button, self.undo_button,
                       self.keys_button, self.hide_bar_button, self.open_button):
            bar.addWidget(widget)
        self.top = QWidget(self)
        self.top.setLayout(bar)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.top)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.canvas, 1)
        self.prompt_panel = PromptPanel(self)
        self.prompt_panel.hide()
        self.prompt_panel.open_settings(feed.viewer_settings)  # open when it was open the last time
        self.prompt_panel.settingsToggled.connect(self.remember_settings)
        self.prompt_panel.divider.set_share(feed.viewer_split)
        self.prompt_panel.divider.moved.connect(self.remember_split)
        body.addWidget(self.prompt_panel)
        self.panel = EditPanel(self)
        # the panel scrolls when the window is too short for it
        self.panel_area = QScrollArea(self)
        self.panel_area.setWidget(self.panel)
        self.panel_area.setWidgetResizable(True)
        self.panel_area.setFrameShape(QFrame.Shape.NoFrame)
        self.panel_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.panel_area.setFixedWidth(self.panel.width() + self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent))
        self.panel_area.hide()
        body.addWidget(self.panel_area)
        layout.addLayout(body, 1)
        panel = self.panel
        panel.gradeChanged.connect(lambda grade, slider: self.changed(self.edit.set_grade, grade, slider, keep_view=True))
        panel.autoWanted.connect(lambda: self.changed(self.edit.auto_fix, keep_view=True))
        panel.turnWanted.connect(lambda by: self.changed(self.edit.turn, by))
        panel.flipWanted.connect(lambda way: self.changed(self.edit.flip, way))
        for moved in (panel.turnWanted, panel.flipWanted, panel.cropApplied, panel.resetWanted):
            moved.connect(lambda *_: self.forget_clone_source())
        panel.cropStarted.connect(self.start_crop)
        panel.cropApplied.connect(self.apply_crop)
        panel.cropCancelled.connect(self.cancel_crop)
        panel.undoWanted.connect(lambda: self.changed(self.edit.undo))
        panel.redoWanted.connect(lambda: self.changed(self.edit.redo))
        panel.resetWanted.connect(lambda: self.changed(self.edit.reset))
        panel.saveWanted.connect(self.save_pressed)
        self.save_tips = panel.save_button.toolTip(), panel.gallery_button.toolTip()  # for the Feed's files
        self.show_for_kind()
        panel.saveAsWanted.connect(self.save_edit_as)
        panel.saveToGalleryWanted.connect(self.save_to_gallery)
        panel.brushChanged.connect(self.brush_changed)
        self.canvas.strokeStarted.connect(self.stroke_started)
        self.canvas.strokeMoved.connect(self.stroke_moved)
        self.canvas.strokeEnded.connect(self.stroke_ended)
        self.canvas.sourcePicked.connect(self.source_picked)
        self.edit = None  # the corrections of the picture shown, while Edit is on
        self.picture = QImage()  # the picture shown, as read from its file
        self.shown = None  # the file shown
        self.fit_wanted = False  # a clip opened at the picture's size: known when its first frame arrives
        self.last_saved = None

        # clips: played round and round, without sound (no audio output) until it is turned on
        self.sink = QVideoSink(self)
        self.player = QMediaPlayer(self)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.sink.videoFrameChanged.connect(self.show_frame)
        self.audio = None  # made when a clip is first played with sound
        self.volume = feed.viewer_volume
        self.clip_bar = bar = ClipBar(self.canvas)
        self.canvas.installEventFilter(self)  # the mouse moving over a clip shows the bar
        # while the top row is hidden: an arrow in the corner, shown while the mouse moves, brings it back
        self.show_bar_button = QPushButton(self.canvas)
        self.show_bar_button.setToolTip("Show the row of buttons again")
        self.show_bar_button.setFixedSize(34, 30)
        self.show_bar_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_bar_button.setAutoDefault(False)
        # dark in light mode too: it lies on the picture
        self.show_bar_button.setStyleSheet("QPushButton { background: rgba(0, 0, 0, 160); border: none; "
                                           "border-radius: 6px; }")
        theme.set_icon(self.show_bar_button, "chevron-down", "#ffffff")
        self.show_bar_button.clicked.connect(lambda: self.show_top_bar(True))
        self.show_bar_button.hide()
        self.show_bar_timer = QTimer(self, singleShot=True, interval=SHOWN_FOR)
        self.show_bar_timer.timeout.connect(self.hide_bar_arrow)
        self.top.setVisible(feed.viewer_top_bar)  # as it was the last time
        bar.pauseWanted.connect(self.toggle_pause)
        bar.soundWanted.connect(self.toggle_sound)
        bar.jumpWanted.connect(self.player.setPosition)
        self.player.durationChanged.connect(bar.show_length)
        self.player.positionChanged.connect(bar.show_time)
        self.player.hasAudioChanged.connect(lambda _has: self.show_sound())
        bar.volumeMoved.connect(self.try_volume)
        bar.volumeChosen.connect(self.keep_volume)
        # a click pauses at once. A double-click is for full screen: its first click paused, so that is undone
        self.canvas.clicked.connect(self.toggle_pause)
        self.canvas.fullScreenWanted.connect(self.toggle_pause)

        self.keys = {Qt.Key.Key_Right: lambda: self.step(1), Qt.Key.Key_Left: lambda: self.step(-1),
                Qt.Key.Key_PageDown: lambda: self.step(1), Qt.Key.Key_PageUp: lambda: self.step(-1),
                Qt.Key.Key_Space: lambda: self.toggle_pause() if self.clip_shown() else self.step(1),
                Qt.Key.Key_M: self.toggle_sound,
                Qt.Key.Key_Home: lambda: self.go(0), Qt.Key.Key_End: lambda: self.go(len(self.paths) - 1),
                Qt.Key.Key_Plus: lambda: self.canvas.zoom_by(ZOOM_STEP),
                Qt.Key.Key_Equal: lambda: self.canvas.zoom_by(ZOOM_STEP),  # + without Shift
                Qt.Key.Key_Minus: lambda: self.canvas.zoom_by(1 / ZOOM_STEP),
                Qt.Key.Key_0: self.canvas.fit,
                Qt.Key.Key_1: lambda: self.canvas.zoom_to(self.canvas.real_zoom()), Qt.Key.Key_F: self.toggle_full_screen,
                Qt.Key.Key_P: self.prompt_button.toggle, Qt.Key.Key_Question: self.show_keys, Qt.Key.Key_F1: self.show_keys,
                Qt.Key.Key_Delete: self.delete, Qt.Key.Key_Escape: self.escape}
        self.feed.workflows.found.connect(self.show_buttons)
        self.feed.gallery.filesAdded.connect(self.files_added)  # no lambda: Qt lets go of a method when the window closes

        main = feed.ui.window()
        self.resize(main.size())
        self.move(main.pos())
        self.end_told = False  # the sound for the first or last file was played, and no other file was shown since
        self.end_timer = QElapsedTimer()  # since the last try to go past it
        self.held = False  # the key is held down
        self.go(start)
        self.prompt_button.setChecked(feed.viewer_prompt)  # open when it was open the last time

    def show_for_kind(self):
        """The buttons and their texts for the Feed's files, or for those the Gallery or a note keeps (self.kept)."""
        kept, panel = self.kept, self.panel
        for button in (self.remove_button, self.delete_button):
            button.setVisible(kept is None)  # the Gallery and the Notes page have their own Remove
        self.add_button.setVisible(kept is None or kept.can_add)
        save, gallery = self.save_tips
        if kept:
            save = f"Save the edited picture as {kept.saved_as} (Ctrl+S)"
            gallery = f"Save it as {kept.saved_as}, then add it to the gallery folder too"
        panel.save_button.setToolTip(save)
        panel.gallery_button.setToolTip(gallery)
        panel.gallery_button.setVisible(kept is None or kept.can_add)

    def take(self, paths, start, kept, size):
        """Show other files in this window, which stays where it is. size: Settings' size of the viewer.
        False when the picture has unsaved changes and Cancel was picked."""
        if not self.leave_ok():
            return False
        self.canvas.stop_crop()
        self.panel.set_brush(None)
        self.edit = None
        self.edit_button.setChecked(False)
        self.kept, self.paths, self.index = kept, list(paths), start
        self.shown = self.last_saved = None
        self.gone = {}
        self.end_told = False
        self.show_for_kind()
        self.go(start)
        if size == SIZE_PICTURE and not (self.isMaximized() or self.isFullScreen()):  # fitted around the new one
            if is_video(self.path() or ""):
                self.fit_wanted = True
            else:
                self.fit_window(self.picture.size())
        return True

    # ----- how large the window is
    def show_sized(self, size, place, side=SIDE_CENTER):
        """Show the window. size: one of the SIZE_ choices; place: what place() gave the last time, or "";
        side: one of the SIDE_ choices."""
        main = self.feed.ui.window()
        if not main.isVisible():
            side = SIDE_CENTER if side == SIDE_KEXVYN else side  # there is no window to be over
            if size == SIZE_WINDOW and main.windowState() & Qt.WindowState.WindowMaximized:
                size = SIZE_MAXIMIZED  # as large as Kexvyn's window will be
        self.side = side
        self.corner = None
        self.ensurePolished()
        if size == SIZE_LAST and place:
            self.restoreGeometry(QByteArray.fromBase64(place.encode("utf-8")))  # kept on a screen by Qt
        elif size == SIZE_PICTURE:
            if is_video(self.path() or ""):
                self.fit_wanted = True
            else:
                self.fit_window(self.picture.size())
        if size == SIZE_MAXIMIZED:
            self.showMaximized()
        else:
            self.show()
        if size in (SIZE_WINDOW, SIZE_PICTURE):
            self.move_to_side()

    def place(self):
        """The window's size and place as text, for the settings file. None in full screen: that isn't kept."""
        return None if self.isFullScreen() else self.saveGeometry().toBase64().toStdString()

    def fit_window(self, picture):
        """Make the window fit around a picture of this size, at its real size when the screen has room for it,
        over the middle of Kexvyn's window."""
        if picture.isEmpty():
            return
        main = self.feed.ui.window()
        screen = main.screen().availableGeometry()
        room = screen.size() - QSize(16, 48)  # for the window's own frame and title bar
        side = self.prompt_panel.width() if self.prompt_button.isChecked() else 0
        room.setWidth(room.width() - side)
        top = 0 if self.top.isHidden() else self.top.sizeHint().height()
        wide, high = (side / self.devicePixelRatioF() for side in (picture.width(), picture.height()))
        shrink = min(1.0, room.width() / wide, (room.height() - top) / high)
        size = QSize(round(wide * shrink) + side, round(high * shrink) + top).expandedTo(self.minimumSizeHint())
        self.resize(size)
        corner = main.geometry().center() - QPoint(size.width() // 2, size.height() // 2)
        self.move(max(screen.left() + 8, min(screen.right() - size.width() - 8, corner.x())),
                  max(screen.top() + 8, min(screen.bottom() - size.height() - 40, corner.y())))
        self.move_to_side()
        if self.corner is not None:
            self.move(self.corner)  # beside the viewer before it, as when it opened

    def step_aside(self, other):
        """A little to the right of and below the other viewer, so both can be reached. At the screen's edge it starts
        again from the other side. A maximized window stays."""
        if self.isMaximized() or self.isFullScreen():
            return
        screen = self.feed.ui.window().screen().availableGeometry()
        corner = other.pos() + QPoint(STEP_ASIDE, STEP_ASIDE)
        if corner.x() + self.width() > screen.right() - 8:
            corner.setX(screen.left())
        if corner.y() + self.height() > screen.bottom() - 40:
            corner.setY(screen.top())
        self.corner = corner
        self.move(corner)

    def move_to_side(self):
        """To the left, the middle or the right of the screen Kexvyn is on, halfway up. Over Kexvyn: it stays."""
        if self.side == SIDE_KEXVYN:
            return
        screen = self.feed.ui.window().screen().availableGeometry()
        wide = max(0, screen.width() - self.width() - 16)  # the room left beside it; 16 and 40: the window's frame
        high = max(0, screen.height() - self.height() - 40)
        self.move(screen.left() + {SIDE_LEFT: 0, SIDE_CENTER: wide // 2, SIDE_RIGHT: wide}[self.side],
                  screen.top() + high // 2)

    def button(self, text, tip, action):
        button = QPushButton(text, self)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
        button.setMinimumHeight(30)
        button.setAutoDefault(False)  # Enter never presses a button by itself
        if action is not None:
            button.clicked.connect(action)
        return button

    # ----- which file
    def path(self):
        return self.paths[self.index] if self.paths else None

    def step(self, by):
        if self.paths:
            to = max(0, min(len(self.paths) - 1, self.index + by))
            if to == self.index:
                self.tell_end()
            self.go(to)

    def tell_end(self):
        """There is no file further on: the sound chosen in Settings. Once while a key is held down or the wheel is
        still turning."""
        turning = self.end_timer.isValid() and self.end_timer.elapsed() < 300
        self.end_timer.start()
        if not (self.end_told and (self.held or turning)):
            self.end_told = True
            self.feed.end_sound.play()

    def go(self, index):
        if not self.paths:
            self.shown, self.picture = None, QImage()
            self.canvas.set_image(QImage(), "No files to show")
            self.setWindowTitle("Kexvyn viewer")
            self.name.setText("")
            self.count.setText("")
            self.edit_button.setEnabled(False)
            self.edit_button.setChecked(False)
            self.clip_bar.put_away()
            self.show_prompt()
            self.show_buttons()
            return
        if self.paths[index] == self.shown or not self.leave_ok():
            return  # already shown, or the changes to this one aren't saved yet and Cancel was picked
        self.index = index
        self.end_told = False
        path = self.shown = self.path()
        self.fit_wanted = False  # only for the file it opened with: the window stays as it is after that
        self.edit = None
        self.edit_button.setChecked(False)  # another file: the Edit panel closes (see set_editing)
        self.player.stop()
        self.player.setSource(QUrl())  # Windows keeps a playing file locked
        self.clip_bar.put_away()
        if self.feed.is_front(self):
            self.follow()
        self.setWindowTitle(f"{Path(path).name} – Kexvyn")
        self.name.setText(Path(path).name)
        self.name.setToolTip(path)
        self.count.setToolTip(path)
        self.edit_button.setEnabled(not is_video(path))  # pictures only; grey on a clip, so the buttons don't move
        self.edit_button.setToolTip(CANT_EDIT if is_video(path) else CAN_EDIT)
        self.show_place()
        self.show_prompt()
        self.picture = QImage()
        if is_video(path):
            thumb = self.feed.thumbs.get(self.feed.key(path))  # shown until the first frame arrives
            self.canvas.set_image(thumb[1].image() if thumb else QImage(), "Loading…", real=QSize())
            self.set_sound(self.wants_sound())
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
            self.clip_bar.show_paused(False)
            self.clip_bar.wake()
        else:
            reader = QImageReader(path)
            reader.setAutoTransform(True)  # turned the way the camera meant
            self.picture = reader.read()
            self.canvas.set_image(self.picture, "" if not self.picture.isNull() else "This file can't be shown")
        self.show_buttons()

    def follow(self):
        """The page's details are about the file shown here too, unless Settings says the page keeps its selection."""
        if self.shown and self.feed.viewer_follow == FOLLOW_EACH:
            (self.kept.follow if self.kept else self.feed.select_only)(self.shown)

    def show_size(self):
        """The picture's size and the zoom, in the top bar."""
        real, canvas = self.canvas.real, self.canvas
        if real.isEmpty():
            self.size_label.setText("")  # a clip whose first frame isn't there yet, or no picture
        else:
            self.size_label.setText(f"{real.width()} × {real.height()}  ·  "
                                    f"{canvas.scale() / canvas.real_zoom():.0%}")

    def show_place(self):
        part = self.kept.part_of(self.path()) if self.kept and self.kept.part_of and self.paths else ""
        self.count.setText(f"{self.index + 1} / {len(self.paths)}" + (f"  ·  {part}" if part else ""))

    def show_frame(self, frame):
        image = frame.toImage()
        if not image.isNull():
            if self.fit_wanted:
                self.fit_wanted = False
                if not self.isMaximized() and not self.isFullScreen():
                    self.fit_window(image.size())
            self.canvas.set_image(image, keep_view=True)

    # ----- clips: pause and sound
    def clip_shown(self):
        return bool(self.shown) and is_video(self.shown)

    def toggle_pause(self):
        if not self.clip_shown():
            return
        paused = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        self.player.pause() if paused else self.player.play()
        self.clip_bar.show_paused(paused)
        self.clip_bar.wake()

    def toggle_sound(self):
        if self.clip_shown() and self.player.hasAudio():
            self.sound_on = self.feed.viewer_sound = not self.wants_sound()  # also for the next clips
            self.set_sound(self.sound_on)
            self.clip_bar.wake()

    def wants_sound(self):
        """Whether the sound is on here. When all open viewers are heard, each has its own; otherwise they share it."""
        return self.sound_on if self.feed.viewer_heard == HEARD_ALL else self.feed.viewer_sound

    def set_sound(self, on):
        on = on and (self.feed.viewer_heard == HEARD_ALL or self.feed.is_front(self))
        if on and self.audio is None:
            self.audio = QAudioOutput(self)
        wanted = self.audio if on else None
        if on:  # ears hear 50% of full strength as much louder than half, so the slider's steps are evened out
            self.audio.setVolume(QAudio.convertVolume(self.volume / 100, QAudio.VolumeScale.LogarithmicVolumeScale,
                                                      QAudio.VolumeScale.LinearVolumeScale))
        if self.player.audioOutput() is not wanted:
            self.player.setAudioOutput(wanted)
        self.show_sound()

    def show_sound(self):
        self.clip_bar.show_sound(self.wants_sound(), self.player.hasAudio(), self.volume)

    def try_volume(self, percent):
        """The volume slider is being dragged: hear it at once. At 0 the sound is off."""
        self.sound_on = self.feed.viewer_sound = percent > 0
        if percent:
            self.volume = percent
        self.set_sound(self.sound_on)

    def keep_volume(self, percent):
        """The volume slider is let go. Dragged to 0: the volume from before comes back with the sound."""
        if percent:
            self.feed.keep_viewer_volume(percent)
        self.volume = self.feed.viewer_volume
        self.show_sound()

    def files_added(self, _root, _pairs):
        self.show_buttons()  # the tick

    def show_buttons(self):
        path = self.path()
        known = bool(path) and self.feed.key(path) in self.feed.known
        self.tick.setVisible(known and (not self.kept or self.kept.can_add))
        self.add_button.setEnabled(bool(path))
        self.remove_button.setEnabled(known)
        self.undo_button.setVisible(bool(self.feed.deleted) and not self.kept)
        for button in (self.drag_button, self.note_button, self.save_prompt_button, self.story_button, self.share_button,
                       self.delete_button):
            button.setEnabled(bool(path))
        comfy = self.feed.comfy_on
        self.generate_button.setVisible(comfy)
        self.generate_button.setEnabled(comfy and bool(path) and self.feed.workflows.has(id(self), path))
        self.quick_button.setEnabled(bool(path) and is_video(path))  # grey on a picture, so the buttons don't move
        self.quick_button.setToolTip(CAN_QUICK if self.quick_button.isEnabled() else CANT_QUICK)

    # ----- the prompt
    def show_prompt_panel(self, on):
        self.feed.viewer_prompt = on  # remembered
        self.show_prompt()
        self.prompt_panel.setVisible(on)

    def remember_settings(self, on):
        self.feed.viewer_settings = on

    def remember_split(self):
        self.feed.viewer_split = self.prompt_panel.divider.share
        self.feed.changed.emit()

    def show_prompt(self):
        """The prompt of the file shown. Only read while the panel is open."""
        if self.prompt_button.isChecked():
            path = self.path()
            read = self.kept and self.kept.prompt_of or self.feed.prompt_of
            self.prompt_panel.show_prompt(*(read(path) if path else ("", "", [])))

    # ----- correcting the picture
    def set_editing(self, on):
        """The Edit button: the panel opens; closing it asks first when there are unsaved changes."""
        if on:
            other = self.feed.editing(self.shown, but=self)
            if other is not None:  # never the same picture in two
                self.edit_button.setChecked(False)
                self.feed.bring_forward(other)
                return
            self.panel_area.show()
            if self.edit is None:
                self.start_edit()
            return
        if not self.leave_ok():
            self.edit_button.blockSignals(True)
            self.edit_button.setChecked(True)  # Cancel: still editing
            self.edit_button.blockSignals(False)
            return
        self.canvas.stop_crop()
        self.panel.set_brush(None)
        self.edit = None
        self.panel_area.hide()
        self.canvas.set_image(self.picture, keep_view=True)

    def start_edit(self):
        if self.picture.isNull():
            return
        self.edit = PhotoEdit(self.path(), self.picture)
        self.forget_clone_source()
        self.last_saved = None  # the file the last save made
        self.panel.status.setText("")
        self.show_edit()
        self.brush_changed()

    def show_edit(self, keep_view=False):
        edit = self.edit
        if edit is None:
            return
        self.canvas.set_image(edit.preview(), keep_view=keep_view, real=edit.full_size())
        self.panel.show_state(edit.state, edit.can_undo(), edit.can_redo(), edit.unsaved(), self.canvas.cropping())

    def changed(self, action, *values, keep_view=False):
        """Do one correction (a PhotoEdit method), then show the result."""
        if self.edit is not None and not self.canvas.cropping():
            action(*values)
            self.panel.status.setText("")
            self.show_edit(keep_view)

    def start_crop(self, ratio):
        if self.edit is not None:
            self.canvas.set_image(self.edit.preview(), real=self.edit.full_size())
            self.canvas.start_crop(ratio)
            self.show_edit(keep_view=True)

    def apply_crop(self):
        if self.edit is not None and self.canvas.cropping():
            box = self.canvas.crop_fractions()
            self.canvas.stop_crop()
            self.edit.crop(box)
            self.show_edit()

    def cancel_crop(self):
        self.canvas.stop_crop()
        self.show_edit(keep_view=True)

    def save_edit(self, target=None):
        """A new file beside the original (see Kept for one of the Gallery's or a note's), or the target Save as
        chose. True when it was saved."""
        if self.edit is None or self.canvas.cropping():
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            into = self.kept.folder_for(self.edit.path) if self.kept and target is None else None
            target = self.edit.save(target, into)
        except OSError as error:
            self.panel.status.setText(str(error))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.last_saved = target
        self.panel.status.setText(f"Saved as {target.name}" + (f", {self.kept.saved_as}" if into else ""))
        if into:
            after = self.kept.saved(self.edit.path, target)
            self.paths.insert(self.paths.index(after) + 1 if after in self.paths else len(self.paths), str(target))
            self.index = self.paths.index(self.shown)
            self.show_place()
        self.show_edit(keep_view=True)
        return True

    def brush_changed(self):
        on = self.panel.brush() is not None and self.edit is not None
        self.canvas.set_brush(self.panel.size_slider.value() if on else None)
        if self.panel.brush() == "clone" and self.canvas.clone_source is None and self.canvas.clone_offset is None:
            self.panel.status.setText("Clone: Alt-click a good area to copy from, then paint over the bad one.")

    def forget_clone_source(self):
        """After turning, flipping, cropping or another picture, the spot picked is somewhere else."""
        self.canvas.clone_source = self.canvas.clone_offset = None
        self.canvas.update()

    def source_picked(self, point):
        if self.panel.brush() != "clone":
            return
        self.canvas.clone_source, self.canvas.clone_offset = point, None  # the next stroke starts copying here
        self.panel.status.setText("")
        self.canvas.update()

    def stroke_started(self, point):
        if self.edit is None or self.panel.brush() is None:
            return
        radius = self.panel.size_slider.value() / 2 / self.canvas.scale()  # in the picture's pixels
        offset = None
        if self.panel.brush() == "clone":
            canvas = self.canvas
            if canvas.clone_offset is None:
                if canvas.clone_source is None:
                    self.panel.status.setText("Clone: first Alt-click a good area to copy from.")
                    return
                canvas.clone_offset = canvas.clone_source - point  # kept for the next strokes too
            offset = (canvas.clone_offset.x(), canvas.clone_offset.y())
        self.edit.begin_stroke(self.panel.brush(), radius, self.panel.strength_slider.value() / 100, offset)
        self.canvas.set_image(self.edit.stroke_to(point.x(), point.y()), keep_view=True, real=self.canvas.real)
        self.canvas.marked = self.edit.marked

    def stroke_moved(self, point):
        if self.edit is not None and self.edit.stroke is not None:
            self.edit.stroke_to(point.x(), point.y())
            self.canvas.update()

    def stroke_ended(self):
        if self.edit is not None and self.edit.stroke is not None:
            self.edit.end_stroke()
            self.canvas.marked = None
            self.panel.status.setText("")
            self.show_edit(keep_view=True)

    def save_to_gallery(self):
        """Save (unless just saved) and add the new file to the gallery, with the same popup as + Gallery."""
        if self.edit is None or self.canvas.cropping():
            return
        if (self.edit.unsaved() or self.last_saved is None) and not self.save_edit():
            return
        self.feed.add_to_gallery([str(self.last_saved)], self.panel.gallery_button, from_viewer=True)

    def save_pressed(self):
        """Save, Ctrl+S: over the original or as a new file beside it; asks first unless told not to.
        True when it was saved."""
        if self.edit is None or self.canvas.cropping():
            return False
        if self.kept:
            return self.save_edit()  # never over a kept copy, so there is nothing to ask
        mode = self.feed.save_mode
        if self.feed.save_ask:
            answer = self.ask_where()
            if answer is None:
                return False  # Cancel
            mode, dont_ask = answer
            if dont_ask:  # remembered; Settings can turn the question on again
                self.feed.set_save_choice(ask=False, mode=mode)
        return self.save_edit(self.edit.path if mode == SAVE_ORIGINAL else None)

    def ask_where(self):
        """The question: (SAVE_ORIGINAL or SAVE_NEW, and whether "Don't ask again" was ticked), or None."""
        name = Path(self.edit.path)
        box = QMessageBox(QMessageBox.Icon.Question, "Kexvyn", "Where should the edited picture be saved?", parent=self)
        box.setInformativeText(f"Over the original replaces {name.name}.\n"
                               f"As a new file keeps it and saves {name.stem}{EDIT_ENDING}{name.suffix} beside it.")
        original = box.addButton("Save over the original", QMessageBox.ButtonRole.DestructiveRole)
        new = box.addButton("Save as a new file", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(original if self.feed.save_mode == SAVE_ORIGINAL else new)
        remember = QCheckBox("Don't ask again (Settings can turn it back on)", box)
        box.setCheckBox(remember)
        box.exec()
        if box.clickedButton() not in (original, new):
            return None
        return (SAVE_ORIGINAL if box.clickedButton() is original else SAVE_NEW), remember.isChecked()

    def save_edit_as(self):
        """The Windows save window, in the picture's folder with name_edit filled in."""
        if self.edit is None or self.canvas.cropping():
            return False
        source = Path(self.edit.path)
        suffix = source.suffix.lower() if source.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
        # a copy of a kept file goes outside the Gallery and the notes: Save is the way to keep it there
        folder = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)) if self.kept \
            else source.parent
        suggested = free_path(folder, f"{source.stem}{EDIT_ENDING}{suffix}")
        kinds = {".png": "PNG picture (*.png)", ".jpg": "JPG picture (*.jpg *.jpeg)",
                 ".jpeg": "JPG picture (*.jpg *.jpeg)", ".webp": "WebP picture (*.webp)"}
        target, _kind = QFileDialog.getSaveFileName(self, "Save the picture as", str(suggested),
                                                    ";;".join(dict.fromkeys(kinds.values())), kinds[suffix])
        if not target:
            return False  # Cancel
        if self.kept and kept_in(target):
            self.panel.status.setText(f"Not saved: that folder belongs to {kept_in(target)}. Choose another one, or "
                                      f"use Save to keep it as {self.kept.saved_as}.")
            return False
        return self.save_edit(target)

    def leave_ok(self):
        """Before going to another file or closing: unsaved changes are saved, thrown away, or it stays."""
        if self.edit is None or not self.edit.unsaved():
            return True
        answer = QMessageBox.question(
            self, "Kexvyn", f"Save the changes to {Path(self.edit.path).name}?\n\n"
            f"They are saved as {self.kept.saved_as if self.kept else 'a new file beside it'}; "
            "the original is not changed.",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        if answer == QMessageBox.StandardButton.Save:
            return self.save_pressed()
        if answer == QMessageBox.StandardButton.Discard:
            self.edit = None
            return True
        return False

    # ----- what the buttons do
    def add_to_gallery(self):
        if self.path():
            self.feed.add_to_gallery([self.path()], self.add_button, from_viewer=True)

    def remove_from_gallery(self):
        if self.path():
            self.feed.remove_from_gallery([self.path()])
            self.show_buttons()

    def finished_file(self):
        """The file shown. While editing it is the edited picture, saved first if it isn't yet. None: not now."""
        path = self.path()
        if not path or not self.crop_finished():
            return None
        if self.edit is not None:
            if self.edit.unsaved() and not self.save_pressed():
                return None
            path = str(self.last_saved or path)
        return path

    def crop_finished(self):
        """False, and said why, while the crop box is open."""
        if self.canvas.cropping():
            QMessageBox.information(self, "Kexvyn", "Finish the crop first: click Crop to keep what is in the box, or Cancel.")
        return not self.canvas.cropping()

    def add_to_note(self):
        path = self.finished_file()
        if path:
            self.feed.noteWanted.emit([path], self.note_button)

    def add_to_prompts(self):
        path = self.finished_file()
        if path:
            self.feed.promptWanted.emit([path], self.save_prompt_button)

    def add_to_storyboard(self):
        """A menu with the storyboards and their scenes, under the button. An edited picture is saved first, once a scene
        is chosen."""
        def find_files():
            path = self.finished_file()
            return [path] if path else []
        if self.path() and self.crop_finished():
            menu = QMenu(self)
            self.feed.fill_storyboard_menu(menu, [self.path()], self.story_said, find_files)
            self.show_menu(menu)
            if shiboken6.isValid(menu):  # replacing the clip shown closes this window, and its menu with it
                menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu under + Story. The tests answer it in its place."""
        menus.open_menu(menu, self.story_button.mapToGlobal(self.story_button.rect().bottomLeft()))

    def story_said(self, text):
        """It is added: the button turns green, as + Note does, and the text is where the mouse is."""
        if shiboken6.isValid(self.story_button):
            flash_saved(self.story_button)
        QToolTip.showText(QCursor.pos(), text)

    def generate_again(self):
        """From the file as it is: changes in the Edit panel have nothing to do with the workflow."""
        if self.path():
            self.feed.generateWanted.emit(self.path(), self)

    def quick_clip(self):
        if self.path():
            self.feed.quickClipWanted.emit([self.path()], self.quick_button)

    def quick_said(self, text):
        """How Quick-Clip goes, on the button itself. An empty text: it has stopped."""
        self.quick_button.setText(text or QUICK)
        if text == SAVED:
            QTimer.singleShot(2500, self, lambda: self.quick_button.setText(QUICK))

    def share_copy(self):
        """The Share menu for the file shown. An edited picture is saved first, once something is chosen."""
        def find_files():
            path = self.finished_file()
            return [path] if path else []
        if self.path():
            self.feed.share_copy(self.share_button, find_files)

    def share_said(self, text, state):
        """How it goes, on the button itself: the Feed's own message is behind this window."""
        self.show_share(state)
        self.share_button.setToolTip(text)
        if state in ("saved", "copied"):
            QTimer.singleShot(2500, self, lambda: (self.show_share(""), self.share_button.setToolTip(SHARE_TIP)))

    def show_share(self, state):
        """The Share button: its icon, "…" while a copy is made, and a green tick when it is done."""
        button, says = self.share_button, SHARE_SAYS.get(state, "")
        button.setText(says)
        done = state in ("saved", "copied")
        theme.set_icon(button, None if says else "check" if done else "share", "#4ade80" if done else None)
        if says:
            button.setIcon(QIcon())

    # Delete and Undo: the Feed does the work, and tells the viewer through the three functions after this one
    def delete(self):
        if self.path() and not self.canvas.cropping() and not self.kept:
            self.feed.delete_files([self.path()])

    def let_go(self, paths):
        """Before these are deleted: close the file shown if it is one of them, as Windows can't move an open file.
        False when it has unsaved changes and Cancel was picked."""
        if self.shown not in paths:
            return True
        if not self.leave_ok():
            return False
        self.canvas.stop_crop()
        self.player.stop()
        self.player.setSource(QUrl())
        self.edit = self.shown = None
        return True

    def files_gone(self, gone):
        """These were deleted: go on to the next file. A file that couldn't be deleted is shown again."""
        self.gone |= {path: self.paths.index(path) for path in gone if path in self.paths}
        before = sum(path in gone for path in self.paths[:self.index])
        self.paths = [path for path in self.paths if path not in gone]
        self.index = max(0, min(self.index - before, len(self.paths) - 1))
        if self.shown is None:
            self.go(self.index)
        else:
            self.show_place()
            self.show_buttons()

    def files_back(self, back):
        """Undo put these back, as (old path, new path): each in its old place, and the first is shown."""
        for old, new in back:
            self.paths.insert(min(self.gone.pop(old, 0), len(self.paths)), new)
        if self.shown in self.paths:
            self.index = self.paths.index(self.shown)
        self.go(self.paths.index(back[0][1]))
        self.show_place()
        self.show_buttons()

    def drag_out(self):
        path = self.path()
        if path and Path(path).is_file():
            thumb = self.feed.thumbs.get(self.feed.key(path))
            picture = thumb[1].image().scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation) if thumb else None
            file_drag(self, path, QPixmap.fromImage(picture) if picture is not None else None)

    def eventFilter(self, watched, event):
        """The grip button: pressing and moving it drags the file out. The mouse over a clip: its bar shows."""
        if watched is self.canvas:
            if event.type() == QEvent.Type.MouseMove:
                if self.clip_shown():
                    self.clip_bar.wake()
                if self.top.isHidden():
                    self.wake_bar_arrow()
            elif event.type() == QEvent.Type.Resize:
                self.clip_bar.place()
                self.place_bar_arrow()
            return False
        if watched is self.drag_button and event.type() == QEvent.Type.MouseMove \
                and event.buttons() & Qt.MouseButton.LeftButton:
            self.drag_out()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        key = event.key()
        self.held = event.isAutoRepeat()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and self.edit is not None:
            action = {Qt.Key.Key_Z: self.panel.undoWanted.emit, Qt.Key.Key_Y: self.panel.redoWanted.emit,
                      Qt.Key.Key_S: self.save_edit_as if event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                      else self.save_pressed}.get(key)
            if action is not None:
                action()
                return
        if event.matches(QKeySequence.StandardKey.Undo) and self.edit is None:
            if not self.kept:
                self.feed.undo_delete()
            return
        if key in (Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight) and self.edit is not None:
            self.panel.resize_brush(0.8 if key == Qt.Key.Key_BracketLeft else 1.25)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.canvas.cropping():
                self.apply_crop()
            return
        if key == Qt.Key.Key_Space and event.isAutoRepeat() and self.clip_shown():
            return  # held down: pause once, not on and off
        if self.canvas.cropping() and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_PageUp,
                                              Qt.Key.Key_PageDown, Qt.Key.Key_Space, Qt.Key.Key_Home, Qt.Key.Key_End):
            return  # no other file while cropping
        action = self.keys.get(key)
        if action is None:
            super().keyPressEvent(event)
        else:
            action()

    def show_top_bar(self, on):
        self.top.setVisible(on)
        self.show_bar_timer.stop()
        self.show_bar_button.hide()
        self.feed.viewer_top_bar = on
        self.feed.changed.emit()

    def place_bar_arrow(self):
        self.show_bar_button.move(self.canvas.width() - self.show_bar_button.width() - 10, 10)

    def wake_bar_arrow(self):
        self.place_bar_arrow()
        self.show_bar_button.show()
        self.show_bar_button.raise_()
        self.show_bar_timer.start()

    def hide_bar_arrow(self):
        if self.show_bar_button.underMouse():
            self.show_bar_timer.start()  # not from under the mouse
        else:
            self.show_bar_button.hide()

    def show_keys(self):
        KeysWindow(self, kept=self.kept is not None).open()

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def changeEvent(self, event):
        """Into or out of full screen, also when Windows does it. Clicked: it is the one in front now."""
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.feed.came_forward(self)
        if event.type() == QEvent.Type.WindowStateChange:
            self.name.setVisible(self.isFullScreen())
        super().changeEvent(event)

    def escape(self):
        if self.canvas.cropping():
            self.cancel_crop()
        elif self.panel.brush() is not None:
            self.panel.set_brush(None)  # Esc puts the brush away first
        elif self.isFullScreen():
            self.showNormal()
        else:
            self.close()

    def closeEvent(self, event):
        if not self.leave_ok():
            event.ignore()  # Cancel: the viewer stays open
            return
        self.feed.keep_viewer_place(self)
        self.player.stop()
        self.player.setSource(QUrl())
        super().closeEvent(event)
        self.feed.forget_viewer(self)
