"""The strip shown with Merge into one on the Video page: the clips as blocks, with a gap between each two where the cut is.

A block is as wide as its clip is long and shows a few frames of it. The gap shows how the two clips meet.
Click a clip or a gap to select it, drag a clip to move it, drag a clip's edge to trim it, right-click for the
menus. The window decides what the clicks do: this widget only draws and reports.
"""
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QScrollArea, QSizePolicy, QWidget

from . import icons, theme

BLOCK_HEIGHT = 62  # the smallest: the blocks grow with the timeline (drag the handle above the control bar)
MAX_BLOCK_HEIGHT = 180  # the frames are about this tall; bigger would only blur them
GAP_WIDTH = 86
PADDING = 8
MIN_BLOCK = 64
DEFAULT_SECONDS = 3.0  # until the clip's length is known
BLUE = "#3b82f6"
DRAG_DISTANCE = 6
EDGE = 60  # while dragging this close to the edge of the view, it scrolls
GRIP = 7  # this close to a block's side, dragging trims the clip instead of moving it
HANDLE = 22  # the round handle on top of the playhead: drag it along the clips; click it to play (or, with Split on, to split)
TOP = 14  # room above the blocks for the handle
SCROLLBAR = 14  # room below the blocks for the scroll bar


@dataclass(frozen=True)
class Clip:
    path: str  # the piece's name (see the Video list): its file, or file|piece2 for another piece of it
    name: str
    seconds: float | None  # None: not known yet
    file: str = ""  # the file it is part of, for its frames; empty: path is the file
    part: str = ""  # which part of the file, when it isn't all of it: "0.0–2.4 s"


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
        self.trim = None  # (clip index, "start" or "end", seconds moved) while a side is being dragged
        self.scrub = None  # (where the mouse went down, moved yet) while the handle is held
        self.playhead = None  # (clip, seconds into it): where the preview is
        self.cutting = False  # Split is on: the handle is scissors, and a click on it splits
        self.playing = False  # the preview plays: the play handle shows stop
        self.per_second = 6.0
        self.block_height = BLOCK_HEIGHT
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # after a click, the arrow keys move the handle
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(TOP + BLOCK_HEIGHT + 2 * PADDING)
        self.layout_blocks()

    def set_block_height(self, height):
        height = max(BLOCK_HEIGHT, min(MAX_BLOCK_HEIGHT, round(height)))
        if height != self.block_height:
            self.block_height = height
            self.setFixedHeight(TOP + height + 2 * PADDING)
            self.layout_blocks()

    # ----- where everything is
    def layout_blocks(self):
        available = max(200, self.owner.viewport().width() - 2 * PADDING)
        count = len(self.clips)
        seconds = [clip.seconds or DEFAULT_SECONDS for clip in self.clips]
        room = available - max(0, count - 1) * GAP_WIDTH
        per_second = self.per_second = min(60.0, max(6.0, room / (sum(seconds) or 1)))
        x, self.block_rects, self.gap_rects = PADDING, [], []
        for index, length in enumerate(seconds):
            width = max(MIN_BLOCK, length * per_second)
            self.block_rects.append(QRectF(x, TOP + PADDING, width, self.block_height))
            x += width
            if index < count - 1:
                self.gap_rects.append(QRectF(x, TOP + PADDING, GAP_WIDTH, self.block_height))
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

    def side_at(self, point):
        """(clip index, "start" or "end") when the point is on a block's side, where dragging trims it."""
        clip = self.clip_at(point)
        if clip < 0 or self.clips[clip].seconds is None:
            return None
        rect = self.block_rects[clip]
        if point.x() - rect.left() <= GRIP:
            return clip, "start"
        if rect.right() - point.x() <= GRIP:
            return clip, "end"
        return None

    def playhead_x(self):
        """(clip index, x) of the playhead, or None when it isn't on a clip."""
        if self.playhead is None:
            return None
        key, at = self.playhead
        index = next((i for i, clip in enumerate(self.clips) if clip.path == key), -1)
        if index < 0 or not self.clips[index].seconds:
            return None
        rect = self.block_rects[index]
        return index, rect.left() + rect.width() * max(0.0, min(1.0, at / self.clips[index].seconds))

    def handle_rect(self):
        place = self.playhead_x()
        if place is None:
            return QRectF()
        top = self.block_rects[place[0]].top() - TOP - PADDING + 4  # room for its ring above
        return QRectF(place[1] - HANDLE / 2, top, HANDLE, HANDLE)

    def place_at(self, x):
        """(clip index, 0 to 1 along it) for a point dragged to x: over a cut or past the ends,
        the nearest clip's nearest end."""
        if not self.block_rects:
            return None
        def distance(rect):
            return 0 if rect.left() <= x <= rect.right() else min(abs(x - rect.left()), abs(x - rect.right()))
        index = min(range(len(self.block_rects)), key=lambda i: distance(self.block_rects[i]))
        rect = self.block_rects[index]
        return index, max(0.0, min(1.0, (x - rect.left()) / max(1.0, rect.width())))

    def trimmed_seconds(self):
        """While trimming: the clip's length as it would become."""
        index, side, moved = self.trim
        length = self.clips[index].seconds or 0
        return length - moved if side == "start" else length + moved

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
        if self.handle_rect().contains(point):  # the handle: drag it along the clips; a click plays or splits
            self.scrub = (point, False)
            return
        side = self.side_at(point)
        if side is not None:
            self.trim = (*side, 0.0)
            self.press = (side[0], point)
            return
        if clip >= 0:
            self.press = (clip, point)
            rect = self.block_rects[clip]
            self.owner.clipClicked.emit(self.clips[clip].path, (point.x() - rect.left()) / max(1.0, rect.width()))
        else:
            self.owner.emptyClicked.emit()

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.scrub is not None and event.buttons() & Qt.MouseButton.LeftButton:
            moved = self.scrub[1] or abs(point.x() - self.scrub[0].x()) > 2
            self.scrub = (self.scrub[0], moved)
            place = self.place_at(point.x())
            if moved and place is not None:
                index, where = place
                clip = self.clips[index]
                self.playhead = (clip.path, where * (clip.seconds or 0))  # at once, not after the preview
                self.selected_clip = clip.path
                self.update()
                self.owner.ensureVisible(round(point.x()), round(self.height() / 2), EDGE, 0)  # near an edge: scroll
                self.owner.clipClicked.emit(clip.path, where)
            return
        if self.trim is not None and event.buttons() & Qt.MouseButton.LeftButton:
            index, side, _moved = self.trim
            self.trim = (index, side, (point.x() - self.press[1].x()) / self.per_second)
            self.update()
            return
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
        side = self.side_at(point)
        on_handle = self.handle_rect().contains(point)
        self.setCursor(Qt.CursorShape.SizeHorCursor if side or on_handle else Qt.CursorShape.ArrowCursor)
        tip = (("Drag the scissors along the clips, or move them with the arrow keys (Shift: a second at a time). "
                "Click them to split the clip there. Click Split again for the play handle")
               if on_handle and self.cutting else
               ("Drag along the clips, or move with the arrow keys (Shift: a second at a time). "
                "Click to play from here") if on_handle else
               self.gaps[hover].tip if 0 <= hover < len(self.gaps) else
               "Drag to trim the clip's " + ("start" if side[1] == "start" else "end") if side else
               clip_tip(self.clips[clip]) if clip >= 0 else "")
        if tip != self.toolTip():
            self.setToolTip(tip)

    def mouseReleaseEvent(self, event):
        if self.scrub is not None:
            moved = self.scrub[1]
            self.scrub = None
            if not moved:
                (self.owner.splitRequested if self.cutting else self.owner.playRequested).emit()
            return
        if self.trim is not None:
            index, side, moved = self.trim
            self.trim = self.press = None
            self.update()
            if abs(moved) > 0.01:
                self.owner.clipTrimmed.emit(self.clips[index].path, side, moved)
            return
        if self.drag is not None:
            index, x = self.drag
            target = self.drop_index(index, x)
            self.press = self.drag = None
            self.update()
            if target != index:
                self.owner.clipMoved.emit(self.clips[index].path, target)
            return
        self.press = None

    def keyPressEvent(self, event):
        """Left and Right move the handle one frame; with Shift, one second."""
        step = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1}.get(event.key())
        if step is None or self.playhead is None:
            super().keyPressEvent(event)
            return
        self.owner.playheadNudged.emit(step, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.update()  # the handle shows it listens to the arrow keys

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.update()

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
        self.paint_playhead(p)
        if self.trim:
            self.paint_trim(p)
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

    def paint_playhead(self, p):
        """A white line in the selected clip, where the preview is, with the handle on top: play (stop while
        playing), or scissors while Split is on."""
        place = self.playhead_x()
        if place is None or self.trim or self.drag:
            return
        rect, x = self.block_rects[place[0]], place[1]
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawLine(QPointF(x, rect.top() - 3), QPointF(x, rect.bottom() + 3))
        handle = self.handle_rect()
        if self.hasFocus():  # a ring: the arrow keys move it now
            p.setPen(QPen(QColor(BLUE), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(handle.adjusted(-3, -3, 3, 3))
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.setBrush(QColor(BLUE))
        p.drawEllipse(handle)
        icon = "scissors" if self.cutting else "stop" if self.playing else "play"
        p.drawPixmap(handle.adjusted(5, 5, -5, -5).toRect(), icons.pixmap(icon, "#ffffff", 12))

    def paint_trim(self, p):
        """While a side is dragged: where it would go, and the clip's new length."""
        index, side, moved = self.trim
        rect = self.block_rects[index]
        x = (rect.left() if side == "start" else rect.right()) + moved * self.per_second
        x = max(rect.left() - 4000, min(x, rect.right() + 4000))
        p.setPen(QPen(QColor(BLUE), 3))
        p.drawLine(QPointF(x, 2), QPointF(x, self.height() - 2))
        text = length_text(max(0.0, self.trimmed_seconds()), tenths=True)
        font = QFont(p.font())
        font.setPointSizeF(9)
        font.setBold(True)
        p.setFont(font)
        width = QFontMetrics(font).horizontalAdvance(text) + 14
        pill = QRectF(x - width / 2, 2, width, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BLUE))
        p.drawRoundedRect(pill, 10, 10)
        p.setPen(QColor("#ffffff"))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def paint_block(self, p, clip, rect, selected, faded):
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        p.save()
        p.setClipPath(path)
        p.fillPath(path, theme.color("#2a2e37"))
        frames = self.frames.get(clip.file or clip.path) or []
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
            text = length_text(clip.seconds, tenths=abs(clip.seconds - round(clip.seconds)) > 0.05)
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
    if clip.part:
        length += f", the part {clip.part}"
    return f"{clip.name}\n{length}\nClick to show that moment. Drag to move it, or drag a side to trim it. " \
           "Right-click for more."


def length_text(seconds, tenths=False):
    if tenths:  # 0:02.4
        return f"{int(seconds) // 60}:{seconds % 60:04.1f}"
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


class Timeline(QScrollArea):
    clipClicked = Signal(str, float)  # the clip, and where in it (0 to 1)
    emptyClicked = Signal()
    clipMoved = Signal(str, int)  # the clip, and its new place in the order
    clipTrimmed = Signal(str, str, float)  # the clip, "start" or "end", and the seconds that side moved
    splitRequested = Signal()  # the handle was clicked while Split is on
    playRequested = Signal()  # the handle was clicked: play from there, or stop
    playheadNudged = Signal(int, bool)  # an arrow key: -1 or 1, and whether by a second (Shift) or a frame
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
        self.setMinimumHeight(self.strip.height() + SCROLLBAR)  # taller when the handle above it is dragged up
        self.setMaximumHeight(TOP + MAX_BLOCK_HEIGHT + 2 * PADDING + SCROLLBAR)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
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

    def set_playhead(self, clip, seconds):
        """Where the preview is: seconds into that clip. None: nowhere."""
        playhead = (clip, seconds) if clip else None
        if playhead != self.strip.playhead:
            self.strip.playhead = playhead
            self.strip.update()

    def set_cutting(self, on):
        """Split on: the handle becomes scissors."""
        self.strip.cutting = on
        self.strip.update()

    def set_playing(self, on):
        if on != self.strip.playing:
            self.strip.playing = on
            self.strip.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.strip.set_block_height(self.height() - SCROLLBAR - TOP - 2 * PADDING)  # the blocks fill the height
        self.strip.layout_blocks()
        self.strip.resize(max(self.strip.minimumWidth(), self.viewport().width()), self.strip.height())
