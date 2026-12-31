"""Compare: two pictures side by side, or on top of each other with a line to drag across them.

- Opened by right-clicking two selected pictures on the Feed, or with "Compare with…" on an item or a version in the Gallery.
- Both pictures zoom and move together. The place looked at is kept as a part of the picture (0.5, 0.5 is its middle) and
  not in pixels, so it is the same spot in both, also when one of them is larger, such as an upscaled copy.
- Show differences lists what isn't the same in the prompts and the settings, with the words that differ coloured.
- The files are only read, and not held open, so they can be moved or renamed while the window is there.
"""
import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QDialog, QHBoxLayout, QLabel, QPushButton, QSplitter, QTextBrowser, QVBoxLayout, QWidget

from . import theme
from .civitai import names
from .highlight import COLOUR
from .viewer import BACKGROUND, MOST_ZOOM, ZOOM_STEP
from .widgets import ShortLabel

GAP = 6  # pixels between the pictures side by side
NEAR = 14  # pixels: how close to the line a press takes hold of it, when zoomed in


@dataclass
class Picture:
    path: str
    name: str  # what stands under it
    read: Callable  # gives its (positive prompt, negative prompt, settings), read when the differences are shown


# ----- what differs
def rows_of(texts):
    """(positive, negative, settings) as a dict: name -> text. A setting that is there twice gets a line for each."""
    positive, negative, settings = texts[:3]
    rows = {"Positive": positive.strip(), "Negative": negative.strip()}
    for name, value in settings:
        value = names.named(str(value)).strip()  # with the names from Civitai that are known
        rows[str(name)] = f"{rows[str(name)]}\n{value}" if str(name) in rows else value
    return rows


def differences(one, two):
    """What differs: (name, the first one's text, the second one's), and the names of what is the same in both."""
    one, two = rows_of(one), rows_of(two)
    differ, same = [], []
    for name in dict.fromkeys((*one, *two)):  # each name once, in the first one's order
        left, right = one.get(name, ""), two.get(name, "")
        if left.split() != right.split():  # spaces and line breaks don't matter
            differ.append((name, left, right))
        elif left:
            same.append(name)
    return differ, same


def marked(left, right):
    """Both texts as HTML, with the words that are only in one of them coloured."""
    parts = [re.findall(r"\s+|,|[^\s,]+", text) for text in (left, right)]
    done = "", ""
    look = f"<span style='background-color: {theme.color(COLOUR).name()}'>"
    for kind, a, b, c, d in SequenceMatcher(None, *parts, autojunk=False).get_opcodes():
        pieces = [html.escape("".join(words)).replace("\n", "<br>") for words in (parts[0][a:b], parts[1][c:d])]
        if kind != "equal":
            pieces = [f"{look}{piece}</span>" if piece.strip() else piece for piece in pieces]
        done = done[0] + pieces[0], done[1] + pieces[1]
    return done


# ----- the pictures
class CompareArea(QWidget):
    """Draws the two pictures, in one of two ways, and moves and zooms them together."""
    viewChanged = Signal()
    fullScreenWanted = Signal()

    def __init__(self, images, parent=None):
        super().__init__(parent)
        self.images = images
        self.slider = False  # on top of each other, with a line
        self.line = 0.5  # where the line is, as a part of the width
        self.zoom = 1.0  # 1: the whole picture fits
        self.middle = QPointF(0.5, 0.5)  # the spot of the pictures that is in the middle, as a part of their size
        self.drag_from = None
        self.on_line = False  # the mouse is moving the line
        self.setMouseTracking(True)  # the mouse's shape changes over the line
        self.setMinimumSize(320, 200)

    # ----- sizes
    def panes(self):
        """The area each picture has."""
        whole = QRectF(self.rect())
        if self.slider:
            return whole, whole
        half = (whole.width() - GAP) / 2
        return QRectF(0, 0, half, whole.height()), QRectF(half + GAP, 0, half, whole.height())

    def fit_scale(self, number):
        image, pane = self.images[number], self.panes()[number]
        return 1.0 if image.isNull() else min(pane.width() / image.width(), pane.height() / image.height())

    def size_of(self, number):
        """How large this picture is drawn."""
        scale = self.fit_scale(number) * self.zoom
        return self.images[number].width() * scale, self.images[number].height() * scale

    def picture_rect(self, number):
        middle, (wide, high) = self.panes()[number].center(), self.size_of(number)
        return QRectF(middle.x() - wide * self.middle.x(), middle.y() - high * self.middle.y(), wide, high)

    def real_zoom(self):
        """The zoom at which the picture with the most pixels is shown at its real size (100%)."""
        sharpest = min((self.fit_scale(number) for number in (0, 1) if not self.images[number].isNull()), default=1.0)
        return 1 / (sharpest * self.devicePixelRatioF())

    # ----- zooming and moving
    def zoom_by(self, factor, at=None):
        self.zoom_to(self.zoom * factor, at)

    def zoom_to(self, new, at=None):
        """at: the point under the mouse, which stays where it is."""
        real = self.real_zoom()
        new = max(min(1.0, real), min(new, max(1.0, MOST_ZOOM * real)))
        if min(self.zoom, new) < 1 < max(self.zoom, new):
            new = 1.0  # stop at the whole picture on the way
        number = self.pane_at(at) if at is not None else 0
        if at is not None and not self.images[number].isNull():
            away = at - self.panes()[number].center()
            old_size = self.size_of(number)
            self.zoom = new
            size = self.size_of(number)
            self.middle += QPointF(away.x() / old_size[0] - away.x() / size[0], away.y() / old_size[1] - away.y() / size[1])
        self.zoom = new
        self.keep_in_view()

    def fit(self):
        self.zoom = 1.0
        self.keep_in_view()

    def pane_at(self, point):
        first, second = self.panes()
        return 1 if point.x() > (self.width() * self.line if self.slider else first.right()) else 0

    def keep_in_view(self):
        """No moving so far that empty space shows where there could be picture. Then draw it again."""
        def held(value, room, sizes):
            half = min(0.5, room / 2 / max(max(sizes), 1))  # how much of the picture fits beside its middle
            return max(half, min(1 - half, value))
        pane, sizes = self.panes()[0], [self.size_of(number) for number in (0, 1)]
        self.middle = QPointF(held(self.middle.x(), pane.width(), [size[0] for size in sizes]),
                              held(self.middle.y(), pane.height(), [size[1] for size in sizes]))
        self.update()
        self.viewChanged.emit()

    def move_by(self, moved):
        """Drag the pictures along with the mouse."""
        size = max(self.size_of(0), self.size_of(1))
        if size[0] and size[1]:
            self.middle -= QPointF(moved.x() / size[0], moved.y() / size[1])
            self.keep_in_view()

    def set_slider(self, on):
        self.slider = on
        self.unsetCursor()
        self.keep_in_view()

    def move_line(self, x):
        self.line = max(0.0, min(1.0, x / max(1, self.width())))
        self.update()

    # ----- drawing
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        x = self.width() * self.line
        for number, pane in enumerate(self.panes()):
            if self.slider:  # the first picture left of the line, the second right of it
                pane = QRectF(x, 0, self.width() - x, self.height()) if number else QRectF(0, 0, x, self.height())
            painter.setClipRect(pane)
            image, rect = self.images[number], self.picture_rect(number)
            if image.isNull():
                painter.setPen(QColor("#94a3b8"))
                painter.drawText(pane, Qt.AlignmentFlag.AlignCenter, "This file can't be shown")
                continue
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, rect.width() < image.width() * 2)  # sharp pixels close up
            painter.drawImage(rect, image)
        painter.setClipping(False)
        if self.slider:
            self.paint_line(painter, x)

    def paint_line(self, painter, x):
        """White with a dark edge, so it shows on light and dark pictures, and a round grip with two arrows."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = QPointF(x, self.height() / 2)
        for colour, width in ((QColor(0, 0, 0, 130), 5), (QColor("white"), 2)):
            painter.setPen(QPen(colour, width))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        painter.setPen(QPen(QColor(0, 0, 0, 130), 1.5))
        painter.setBrush(QColor("white"))
        painter.drawEllipse(middle, 15, 15)
        painter.setPen(QPen(QColor("#1f2430"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for side in (-1, 1):
            painter.drawPolyline([middle + QPointF(side * 5, -4), middle + QPointF(side * 9, 0), middle + QPointF(side * 5, 4)])

    # ----- the mouse
    def near_line(self, point):
        return self.slider and abs(point.x() - self.width() * self.line) <= NEAR

    def wheelEvent(self, event):
        turned = event.angleDelta().y()
        if turned:
            self.zoom_by(ZOOM_STEP ** (turned / 120), event.position())  # touchpads send small bits

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_from = event.position()
            # there is nothing to move around while the whole picture shows: then the line comes to the mouse
            self.on_line = self.near_line(event.position()) or self.slider and self.zoom <= 1
            if self.on_line:
                self.move_line(event.position().x())

    def mouseMoveEvent(self, event):
        if self.drag_from is None:
            self.setCursor(Qt.CursorShape.SplitHCursor if self.near_line(event.position()) else Qt.CursorShape.ArrowCursor)
        elif self.on_line:
            self.move_line(event.position().x())
        else:
            self.move_by(event.position() - self.drag_from)
            self.drag_from = event.position()

    def mouseReleaseEvent(self, _event):
        self.drag_from, self.on_line = None, False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.fullScreenWanted.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.keep_in_view()


# ----- the window
class CompareWindow(QDialog):
    closed = Signal()

    def __init__(self, main, pictures):
        """main: Kexvyn's window. pictures: two of Picture."""
        super().__init__(None)  # no parent, as the viewer: Windows would keep it in front of Kexvyn's own window
        self.main, self.pictures = main, pictures
        self.setWindowTitle(f"Compare {pictures[0].name} and {pictures[1].name} – Kexvyn")
        self.setWindowIcon(main.windowIcon())
        self.setWindowFlag(Qt.WindowType.Window)  # its own window, with maximise and full screen
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("viewer")  # the same look
        self.texts = None  # what the two files say, once it has been read
        self.area = CompareArea([self.load(picture.path) for picture in pictures], self)
        self.area.viewChanged.connect(self.show_zoom)
        self.area.fullScreenWanted.connect(self.toggle_full_screen)

        self.side_button = self.button("Side by side", "The pictures beside each other. They zoom and move together")
        self.slider_button = self.button("Slider", "The pictures on top of each other, with a line to drag across them")
        self.ways = QButtonGroup(self)  # one of the two is always on
        self.ways.addButton(self.side_button)
        self.ways.addButton(self.slider_button)
        self.side_button.setChecked(True)
        self.slider_button.toggled.connect(self.area.set_slider)
        self.zoom_label = QLabel(self)
        self.zoom_label.setProperty("muted", True)
        self.zoom_label.setToolTip("The mouse wheel zooms, and dragging moves the pictures when they are zoomed in. "
                                   "1 shows them at their real size, 0 fits them to the window, F is full screen.")
        self.differences_button = self.button("Show differences", "What isn't the same in the prompts and the settings")
        self.differences_button.toggled.connect(self.show_differences)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(6)
        bar.addWidget(self.side_button)
        bar.addWidget(self.slider_button)
        bar.addStretch(1)
        bar.addWidget(self.zoom_label)
        bar.addSpacing(12)
        bar.addWidget(self.differences_button)

        under = QHBoxLayout()
        under.setContentsMargins(12, 6, 12, 8)
        under.setSpacing(GAP + 12)
        self.labels = []
        for picture, image in zip(pictures, self.area.images):
            label = ShortLabel(self)
            size = "" if image.isNull() else f"{image.width()} × {image.height()}  ·  "
            label.setText(size + picture.name)
            label.setToolTip(picture.path)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            under.addWidget(label, 1)
            self.labels.append(label)
        top = QWidget(self)
        above = QVBoxLayout(top)
        above.setContentsMargins(0, 0, 0, 0)
        above.setSpacing(0)
        above.addWidget(self.area, 1)
        above.addLayout(under)
        self.text = QTextBrowser(self)
        self.text.setOpenLinks(False)
        self.text.setMinimumHeight(90)
        self.text.hide()
        self.split = QSplitter(Qt.Orientation.Vertical, self)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(top)
        self.split.addWidget(self.text)
        self.split.setStretchFactor(0, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(bar)
        layout.addWidget(self.split, 1)
        self.redraw()
        self.resize(main.size().expandedTo(self.minimumSizeHint()) if main.isVisible() else main.size())
        self.show_zoom()

    def button(self, text, tip):
        button = QPushButton(text, self)
        button.setToolTip(tip)
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # so the keys go to the window
        return button

    @staticmethod
    def load(path):
        reader = QImageReader(path)
        reader.setAutoTransform(True)  # turned the way the camera meant
        image = reader.read()
        if image.isNull():
            return QImage()
        # the kind Qt draws fastest, as both are drawn again all the time while the mouse moves
        return image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied if image.hasAlphaChannel()
                                     else QImage.Format.Format_RGB32)

    def redraw(self):
        """Kexvyn's look, also after going to light or dark mode."""
        self.setStyleSheet(self.main.styleSheet())
        if self.texts is not None:
            self.fill_differences()

    def show_zoom(self):
        self.zoom_label.setText(f"{self.area.zoom / self.area.real_zoom():.0%}")

    # ----- the differences
    def show_differences(self, on):
        if on and self.texts is None:
            self.texts = [picture.read() for picture in self.pictures]
            self.fill_differences()
        self.text.setVisible(on)
        if on and self.split.sizes()[1] < 200:
            whole = sum(self.split.sizes())
            self.split.setSizes([whole - whole // 3, whole // 3])

    def fill_differences(self):
        differ, same = differences(*self.texts)
        quiet = theme.color("#8b93a3").name()
        parts = []
        if differ:
            cell = "style='padding: 6px 10px'"
            for name, left, right in differ:
                left, right = (text or f"<span style='color: {quiet}'>none</span>" for text in marked(left, right))
                parts.append(f"<tr><td {cell} width='14%'><b style='color: {theme.color('#60a5fa').name()}'>{html.escape(name)}</b></td>"
                             f"<td {cell} width='43%'>{left}</td><td {cell} width='43%'>{right}</td></tr>")
            parts = [f"<table width='100%' cellspacing='0'>{''.join(parts)}</table>"]
        elif same:
            parts.append("<p>The prompts and the settings are the same.</p>")
        else:
            parts.append("<p>No prompt or settings were found in these files.</p>")
        if differ and same:
            parts.append(f"<p style='color: {quiet}'>The same in both: {html.escape(', '.join(same))}</p>")
        self.text.setHtml("".join(parts))

    # ----- keys
    def toggle_full_screen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def keyPressEvent(self, event):
        key, area = event.key(), self.area
        if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):  # = is + without Shift
            area.zoom_by(ZOOM_STEP)
        elif key == Qt.Key.Key_Minus:
            area.zoom_by(1 / ZOOM_STEP)
        elif key == Qt.Key.Key_0:
            area.fit()
        elif key == Qt.Key.Key_1:
            area.zoom_to(area.real_zoom())
        elif key == Qt.Key.Key_F:
            self.toggle_full_screen()
        elif key == Qt.Key.Key_Escape:
            self.showNormal() if self.isFullScreen() else self.close()
        elif key not in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            super().keyPressEvent(event)

    def closeEvent(self, event):
        super().closeEvent(event)
        self.closed.emit()
