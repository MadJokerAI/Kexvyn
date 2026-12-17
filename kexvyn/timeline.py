"""The strip shown with Merge into one on the Video page: the clips as blocks, with a gap between each two where the cut is.

A block is as wide as its clip is long and shows a few frames of it. The gap shows how the two clips meet.
Click a clip or a gap to select it, drag a clip to move it, right-click for the menus. The window decides
what the clicks do: this widget only draws and reports.
"""
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QWidget

from . import theme

BLOCK_HEIGHT = 62
GAP_WIDTH = 86
PADDING = 8
MIN_BLOCK = 64
DEFAULT_SECONDS = 3.0  # until the clip's length is known
BLUE = "#3b82f6"
DRAG_DISTANCE = 6
EDGE = 60  # while dragging this close to the edge of the view, it scrolls


@dataclass(frozen=True)
class Clip:
    path: str
    name: str
    seconds: float | None  # None: not known yet


@dataclass(frozen=True)
class Gap:
    name: str  # what the cut is called
    detail: str  # how long
    tip: str


class Strip(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.clips, self.gaps, self.frames = [], [], {}
        self.selected_clip, self.selected_gap = "", -1
        self.hover_gap = -1
        self.press = None  # (clip index, where the mouse went down)
        self.drag = None  # (clip index, mouse x) while a clip is being dragged
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(BLOCK_HEIGHT + 2 * PADDING)
        self.layout_blocks()

    # ----- where everything is
    def layout_blocks(self):
        available = max(200, self.owner.viewport().width() - 2 * PADDING)
        count = len(self.clips)
        seconds = [clip.seconds or DEFAULT_SECONDS for clip in self.clips]
        room = available - max(0, count - 1) * GAP_WIDTH
        per_second = min(60.0, max(6.0, room / (sum(seconds) or 1)))
        x, self.block_rects, self.gap_rects = PADDING, [], []
        for index, length in enumerate(seconds):
            width = max(MIN_BLOCK, length * per_second)
            self.block_rects.append(QRectF(x, PADDING, width, BLOCK_HEIGHT))
            x += width
            if index < count - 1:
                self.gap_rects.append(QRectF(x, PADDING, GAP_WIDTH, BLOCK_HEIGHT))
                x += GAP_WIDTH
        self.setMinimumWidth(round(x + PADDING))
        self.update()

    def clip_rect(self, path):
        return next((self.block_rects[i] for i, clip in enumerate(self.clips) if clip.path == path), QRectF())

    def gap_rect(self, index):
        return self.gap_rects[index] if 0 <= index < len(self.gap_rects) else QRectF()

    def clip_at(self, point):
        return next((i for i, rect in enumerate(self.block_rects) if rect.contains(point)), -1)

    def gap_at(self, point):
        return next((i for i, rect in enumerate(self.gap_rects) if rect.contains(point)), -1)

    # ----- what happens
    def gap_parts(self, index):
        """The two dropdowns of a cut: its transition (top) and its length (bottom)."""
        rect = self.gap_rect(index)
        pill = QRectF(rect.left() + 8, rect.center().y() - 19, rect.width() - 16, 38)
        return QRectF(pill.left(), pill.top(), pill.width(), 19), QRectF(pill.left(), pill.top() + 19, pill.width(), 19)

    def mousePressEvent(self, event):
        point = event.position()
        clip, gap = self.clip_at(point), self.gap_at(point)
        if event.button() == Qt.MouseButton.LeftButton and gap >= 0:  # a dropdown opens under the cut
            name, length = self.gap_parts(gap)
            where = self.mapToGlobal(QPointF(name.left(), length.bottom() + 2).toPoint())
            if self.gaps[gap].detail and point.y() >= length.top():
                self.owner.lengthMenuRequested.emit(gap, where)
            else:
                self.owner.cutMenuRequested.emit(gap, where)
            return
        if event.button() == Qt.MouseButton.RightButton:
            where = event.globalPosition().toPoint()
            if gap >= 0:
                self.owner.cutMenuRequested.emit(gap, where)
            elif clip >= 0:
                self.owner.clipMenuRequested.emit(self.clips[clip].path, where)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if clip >= 0:
            self.press = (clip, point)
            self.owner.clipClicked.emit(self.clips[clip].path)
        else:
            self.owner.emptyClicked.emit()

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.press is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self.drag is not None or abs(point.x() - self.press[1].x()) > DRAG_DISTANCE:
                self.drag = (self.press[0], point.x())
                self.owner.ensureVisible(round(point.x()), round(self.height() / 2), EDGE, 0)  # near an edge: scroll
                self.update()
            return
        hover = self.gap_at(point)
        if hover != self.hover_gap:
            self.hover_gap = hover
            self.update()
        clip = self.clip_at(point)
        tip = (self.gaps[hover].tip if 0 <= hover < len(self.gaps) else
               clip_tip(self.clips[clip]) if clip >= 0 else "")
        if tip != self.toolTip():
            self.setToolTip(tip)

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            index, x = self.drag
            target = self.drop_index(index, x)
            self.press = self.drag = None
            self.update()
            if target != index:
                self.owner.clipMoved.emit(self.clips[index].path, target)
            return
        self.press = None

    def leaveEvent(self, _event):
        if self.hover_gap != -1:
            self.hover_gap = -1
            self.update()

    def drop_index(self, index, x):
        """Where a clip dragged to x would end up in the order."""
        others = [rect for i, rect in enumerate(self.block_rects) if i != index]
        return sum(rect.center().x() < x for rect in others)

    # ----- drawing
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.clips:
            p.setPen(theme.color("#8b93a3"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Your clips show up here")
            return
        dragged = self.drag[0] if self.drag else -1
        for index, clip in enumerate(self.clips):
            self.paint_block(p, clip, self.block_rects[index], clip.path == self.selected_clip, index == dragged)
        for index, gap in enumerate(self.gaps):
            self.paint_gap(p, gap, self.gap_rects[index], index == self.selected_gap, index == self.hover_gap)
        if self.drag:
            index, x = self.drag
            target = self.drop_index(index, x)
            others = [rect for i, rect in enumerate(self.block_rects) if i != index]
            line = (others[target].left() - GAP_WIDTH / 2 if target < len(others) else others[-1].right() + GAP_WIDTH / 2) \
                if others else PADDING
            p.setPen(QPen(QColor(BLUE), 3))
            p.drawLine(QPointF(line, 2), QPointF(line, self.height() - 2))
            ghost = self.block_rects[index].translated(x - self.block_rects[index].center().x(), 0)
            p.setOpacity(0.7)
            self.paint_block(p, self.clips[index], ghost, True, False)
            p.setOpacity(1.0)

    def paint_block(self, p, clip, rect, selected, faded):
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, theme.color("#2a2e37"))
        frames = self.frames.get(clip.path) or []
        if frames and not faded:
            width = rect.width() / len(frames)
            for number, picture in enumerate(frames):
                cell = QRectF(rect.left() + number * width, rect.top(), width, rect.height())
                scale = max(cell.width() / picture.width(), cell.height() / picture.height())
                source_w, source_h = cell.width() / scale, cell.height() / scale
                source = QRectF((picture.width() - source_w) / 2, (picture.height() - source_h) / 2, source_w, source_h)
                p.drawImage(cell, picture, source)
        elif frames:
            p.setOpacity(0.3)
        p.fillRect(QRectF(rect.left(), rect.bottom() - 20, rect.width(), 20), QColor(0, 0, 0, 150))
        font = QFont(p.font())
        font.setPointSizeF(8.5)
        p.setFont(font)
        p.setPen(QColor("#ffffff"))
        metrics = QFontMetrics(font)
        p.drawText(QRectF(rect.left() + 6, rect.bottom() - 20, rect.width() - 12, 20),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   metrics.elidedText(clip.name, Qt.TextElideMode.ElideRight, round(rect.width() - 12)))
        if clip.seconds is not None:  # the length, in the middle of the picture part
            font.setPointSizeF(10.5)
            font.setBold(True)
            p.setFont(font)
            text = length_text(clip.seconds)
            width = QFontMetrics(font).horizontalAdvance(text) + 14
            middle = QRectF(rect.center().x() - width / 2, rect.top() + (rect.height() - 20) / 2 - 11, width, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawRoundedRect(middle, 11, 11)
            p.setPen(QColor("#ffffff"))
            p.drawText(middle, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()
        if selected:
            p.setPen(QPen(QColor(BLUE), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)

    def paint_gap(self, p, gap, rect, selected, hover):
        pill = QRectF(rect.left() + 8, rect.center().y() - 19, rect.width() - 16, 38)
        p.setPen(QPen(QColor(BLUE), 2) if selected else Qt.PenStyle.NoPen)
        p.setBrush(theme.color("#363b46") if hover or selected else theme.color("#2a2e37"))
        p.drawRoundedRect(pill, 8, 8)
        font = QFont(p.font())
        font.setPointSizeF(8)
        font.setBold(True)
        p.setFont(font)
        metrics = QFontMetrics(font)
        p.setPen(theme.color("#e8eaf0"))
        top = QRectF(pill.left() + 2, pill.top() + 3, pill.width() - 4, 16)
        arrow = " ▾"  # both lines open a dropdown
        p.drawText(top, Qt.AlignmentFlag.AlignCenter,
                   metrics.elidedText(gap.name, Qt.TextElideMode.ElideRight,
                                      round(top.width()) - metrics.horizontalAdvance(arrow)) + arrow)
        if gap.detail:
            font.setBold(False)
            font.setPointSizeF(7.5)
            p.setFont(font)
            p.setPen(theme.color("#8b93a3"))
            p.drawText(QRectF(pill.left(), pill.top() + 19, pill.width(), 14), Qt.AlignmentFlag.AlignCenter,
                       gap.detail + arrow)


def clip_tip(clip):
    length = "Length not known yet" if clip.seconds is None else f"{length_text(clip.seconds)} long"
    return f"{clip.name}\n{length}\nDrag to move it. Right-click for more."


def length_text(seconds):
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


class Timeline(QScrollArea):
    clipClicked = Signal(str)
    emptyClicked = Signal()
    clipMoved = Signal(str, int)  # the clip, and its new place in the order
    cutMenuRequested = Signal(int, QPoint)
    lengthMenuRequested = Signal(int, QPoint)
    clipMenuRequested = Signal(str, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.strip = Strip(self)
        self.setWidget(self.strip)
        self.setFixedHeight(self.strip.height() + 14)
        self.setStyleSheet("QScrollArea { background: transparent; } QWidget { background: transparent; }")

    def set_clips(self, clips, gaps):
        self.strip.clips, self.strip.gaps = list(clips), list(gaps)
        self.strip.layout_blocks()
        self.strip.resize(max(self.strip.minimumWidth(), self.viewport().width()), self.strip.height())

    def set_frames(self, path, pictures):
        self.strip.frames[path] = pictures
        self.strip.update()

    def select(self, clip, gap):
        self.strip.selected_clip, self.strip.selected_gap = clip, gap
        self.strip.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.strip.layout_blocks()
        self.strip.resize(max(self.strip.minimumWidth(), self.viewport().width()), self.strip.height())
