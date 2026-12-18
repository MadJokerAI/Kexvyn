"""The viewer: a file from the Feed, large, in a window of Kexvyn's own (like IrfanView).

- The mouse wheel and the arrow keys go to the next or previous file, in the Feed's order and filter.
- Ctrl + wheel (or + and -) zooms; 0 fits the picture to the window again. Zoomed in, drag to look around.
- Not zoomed in, dragging the picture drags the file out: onto ComfyUI in the browser (which opens the
  workflow saved in it), or into a folder. The grip button in the top bar does that at any zoom.
  The file is copied there, never moved.
- Clips play with the sound off, round and round.
- + Gallery and - Gallery work on the file shown, through the Feed's own buttons.

The picture is drawn by Canvas, a plain widget: it keeps the picture (or the clip's newest frame), works
out how big to draw it, and paints it. Clips are played by Qt's QMediaPlayer into a QVideoSink, which
hands over each frame as a picture, the same way the Video page's preview does.
"""
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import (QColor, QDesktopServices, QDrag, QImage, QImageReader, QPainter, QPixmap)
from PySide6.QtMultimedia import QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import theme
from .gallery import is_image, is_video

BACKGROUND = QColor("#0b0f17")
MOST_ZOOM = 16.0  # 1600%
ZOOM_STEP = 1.25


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
    fullScreenWanted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.message = ""
        self.zoom = None  # None: fitted to the window; otherwise how many screen pixels per picture pixel
        self.offset = QPointF(0, 0)  # how far the picture's middle is moved from the window's middle
        self.drag_from = None
        self.wheel_turned = 0  # a mouse wheel's notch is 120; touchpads send smaller bits
        self.setMouseTracking(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_image(self, image, message="", keep_view=False):
        self.image, self.message = image, message
        if not keep_view:  # a new file: fitted again
            self.zoom, self.offset = None, QPointF(0, 0)
        self.update()

    # ----- sizes
    def fit_scale(self):
        if self.image.isNull():
            return 1.0
        return min(self.width() / self.image.width(), self.height() / self.image.height())

    def scale(self):
        return self.fit_scale() if self.zoom is None else self.zoom

    def zoomed_in(self):
        return self.zoom is not None

    def zoom_by(self, factor, at=None):
        """Zoom in (factor > 1) or out, keeping the point under the mouse (at) where it is."""
        if self.image.isNull():
            return
        old, fit = self.scale(), self.fit_scale()
        new = min(old * factor, MOST_ZOOM)
        if new <= fit * 1.001:  # back to the whole picture
            self.fit()
            return
        middle = QPointF(self.width() / 2, self.height() / 2)
        at = middle if at is None else at
        # the picture point under the mouse stays under the mouse
        self.offset = at - middle - (at - middle - self.offset) * (new / old)
        self.zoom = new
        self.keep_in_view()
        self.update()

    def fit(self):
        self.zoom, self.offset = None, QPointF(0, 0)
        self.update()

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
        return QRectF(middle.x() - w / 2, middle.y() - h / 2, w, h)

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

    def resizeEvent(self, event):
        self.keep_in_view()
        super().resizeEvent(event)

    # ----- the mouse
    def wheelEvent(self, event):
        turned = event.angleDelta().y()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if turned:
                self.zoom_by(ZOOM_STEP if turned > 0 else 1 / ZOOM_STEP, event.position())
            return
        self.wheel_turned += turned
        while abs(self.wheel_turned) >= 120:  # one step per notch of the wheel
            step = -1 if self.wheel_turned > 0 else 1  # wheel away from you: the previous file
            self.wheel_turned += 120 * step
            self.stepWanted.emit(step)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_from = event.position()

    def mouseMoveEvent(self, event):
        if self.drag_from is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        moved = event.position() - self.drag_from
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
        self.drag_from = None

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.fullScreenWanted.emit()


class Viewer(QDialog):
    """The Feed's files, one at a time and large. paths: the files the Feed shows, in its order."""

    def __init__(self, feed, paths, start):
        super().__init__(feed.ui.window())
        self.feed, self.paths, self.index = feed, list(paths), start
        self.setWindowTitle("Kexvyn viewer")
        self.setWindowFlag(Qt.WindowType.Window)  # its own window, with maximise and full screen
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("viewer")

        self.canvas = Canvas(self)
        self.canvas.stepWanted.connect(self.step)
        self.canvas.dragOutWanted.connect(self.drag_out)
        self.canvas.fullScreenWanted.connect(self.toggle_full_screen)

        # the top bar: name and count, then the buttons
        self.tick = QLabel(self)
        self.tick.setProperty("iconSize", 16)
        theme.set_icon(self.tick, "check", "#4ade80")  # the file is in a gallery
        self.name = QLabel(self)
        self.count = QLabel(self)
        self.count.setProperty("muted", True)
        self.prev_button = self.button("‹", "Previous file (←, or the mouse wheel)", lambda: self.step(-1))
        self.next_button = self.button("›", "Next file (→, or the mouse wheel)", lambda: self.step(1))
        self.drag_button = self.button("", "Drag this file to ComfyUI, a folder or another program. "
                                       "It is copied, never moved.", None)
        theme.set_icon(self.drag_button, "grip")
        self.drag_button.setCursor(Qt.CursorShape.OpenHandCursor)
        self.drag_button.installEventFilter(self)
        self.add_button = self.button("+ Gallery", "Add this file to the gallery folder chosen on the Feed",
                                      self.add_to_gallery)
        self.remove_button = self.button("− Gallery", "Remove this file from its gallery. "
                                         "Your own file is not touched.", self.remove_from_gallery)
        self.open_button = self.button("Open", "Open it in the Windows program for this kind of file",
                                       self.open_outside)
        self.close_button = self.button("", "Close (Esc)", self.close)
        theme.set_icon(self.close_button, "x")

        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(6)
        bar.addWidget(self.tick)
        bar.addWidget(self.name, 1)
        bar.addWidget(self.count)
        bar.addSpacing(12)
        for widget in (self.prev_button, self.next_button, self.drag_button, self.add_button, self.remove_button,
                       self.open_button, self.close_button):
            bar.addWidget(widget)
        self.top = QWidget(self)
        self.top.setLayout(bar)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.top)
        layout.addWidget(self.canvas, 1)

        # clips: played without sound (no audio output), round and round
        self.sink = QVideoSink(self)
        self.player = QMediaPlayer(self)
        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.sink.videoFrameChanged.connect(self.show_frame)

        self.keys = {Qt.Key.Key_Right: lambda: self.step(1), Qt.Key.Key_Left: lambda: self.step(-1),
                Qt.Key.Key_PageDown: lambda: self.step(1), Qt.Key.Key_PageUp: lambda: self.step(-1),
                Qt.Key.Key_Space: lambda: self.step(1),
                Qt.Key.Key_Home: lambda: self.go(0), Qt.Key.Key_End: lambda: self.go(len(self.paths) - 1),
                Qt.Key.Key_Plus: lambda: self.canvas.zoom_by(ZOOM_STEP),
                Qt.Key.Key_Equal: lambda: self.canvas.zoom_by(ZOOM_STEP),  # + without Shift
                Qt.Key.Key_Minus: lambda: self.canvas.zoom_by(1 / ZOOM_STEP),
                Qt.Key.Key_0: self.canvas.fit, Qt.Key.Key_F: self.toggle_full_screen,
                Qt.Key.Key_Escape: self.escape}
        self.feed.gallery.filesAdded.connect(lambda *_: self.show_buttons())

        main = feed.ui.window()
        self.resize(main.size())
        self.move(main.pos())
        self.go(start)

    def button(self, text, tip, action):
        button = QPushButton(text, self)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
        button.setMinimumHeight(30)
        if action is not None:
            button.clicked.connect(action)
        return button

    # ----- which file
    def path(self):
        return self.paths[self.index] if self.paths else None

    def step(self, by):
        if self.paths:
            self.go(max(0, min(len(self.paths) - 1, self.index + by)))

    def go(self, index):
        if not self.paths:
            self.canvas.set_image(QImage(), "No files to show")
            return
        self.index = index
        path = self.path()
        self.player.stop()
        self.player.setSource(QUrl())  # Windows keeps a playing file locked
        self.feed.select_only(path)  # the Feed follows, so its details and buttons are about this file
        self.name.setText(Path(path).name)
        self.name.setToolTip(path)
        self.count.setText(f"{index + 1} / {len(self.paths)}")
        self.prev_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < len(self.paths) - 1)
        if is_video(path):
            thumb = self.feed.thumbs.get(self.feed.key(path))  # shown until the first frame arrives
            self.canvas.set_image(thumb[1] if thumb else QImage(), "Loading…")
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.play()
        else:
            reader = QImageReader(path)
            reader.setAutoTransform(True)  # turned the way the camera meant
            image = reader.read()
            self.canvas.set_image(image, "" if not image.isNull() else "This file can't be shown")
        self.show_buttons()

    def show_frame(self, frame):
        image = frame.toImage()
        if not image.isNull():
            self.canvas.set_image(image, keep_view=True)

    def show_buttons(self):
        path = self.path()
        known = bool(path) and self.feed.key(path) in self.feed.known
        self.tick.setVisible(known)
        self.add_button.setEnabled(bool(path))
        self.remove_button.setEnabled(known)
        for button in (self.drag_button, self.open_button):
            button.setEnabled(bool(path))

    # ----- what the buttons do
    def add_to_gallery(self):
        if self.path():
            self.feed.add_to_gallery([self.path()])

    def remove_from_gallery(self):
        if self.path():
            self.feed.remove_from_gallery([self.path()])
            self.show_buttons()

    def open_outside(self):
        if self.path():
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.path()))

    def drag_out(self):
        path = self.path()
        if path and Path(path).is_file():
            thumb = self.feed.thumbs.get(self.feed.key(path))
            picture = thumb[1].scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation) if thumb else None
            file_drag(self, path, QPixmap.fromImage(picture) if picture is not None else None)

    def eventFilter(self, watched, event):
        """The grip button: pressing and moving it drags the file out."""
        if watched is self.drag_button and event.type() == QEvent.Type.MouseMove \
                and event.buttons() & Qt.MouseButton.LeftButton:
            self.drag_out()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        action = self.keys.get(event.key())
        if action is None:
            super().keyPressEvent(event)
        else:
            action()

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def escape(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.close()

    def closeEvent(self, event):
        self.player.stop()
        self.player.setSource(QUrl())
        super().closeEvent(event)
