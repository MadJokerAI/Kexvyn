"""Custom widgets. Designer shows these as plain boxes; the app draws the real thing."""
import html
from pathlib import Path

import shiboken6
from PySide6.QtCore import (QEvent, QFile, QIODevice, QObject, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QTimer, QUrl,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QGuiApplication, QImage, QPainter, QPen, QTextDocument
from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import (QApplication, QFrame, QLabel, QLayout, QScrollArea, QStyle, QStyledItemDelegate, QStyleOptionComboBox,
                               QStyleOptionViewItem, QStylePainter, QToolTip, QVBoxLayout, QWidget)

from . import icons, theme
from .civitai import HINT_ASKING, hashes, names
from .model_files import ENDINGS, HINT_MISSING, HINT_READING, models
from .color import LUMA, apply
from .dividers import is_divider
from .text import render
from .video import Settings, clamp_area, has_text, logo_layer, text_layer

ACCENT = QColor("#3b82f6")
SAVED_GREEN = QColor("#16a34a")
HANDLE = 12  # size of the corner handles on the bounce area
LEFT = Qt.MouseButton.LeftButton


def load_ui(name, parent=None):
    """Load a layout made in Qt Widgets Designer."""
    path = Path(__file__).resolve().parent / "ui" / name
    loader = QUiLoader()
    loader.registerCustomWidget(PreviewWidget)
    loader.registerCustomWidget(ShortLabel)
    file = QFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError(f"Could not open {path}: {file.errorString()}")
    try:
        window = loader.load(file, parent)
    finally:
        file.close()
    if window is None:
        raise RuntimeError(f"Could not load {path}: {loader.errorString()}")
    theme.restyle(window)
    return window


class Spinner(QWidget):
    """A small turning circle: something is still being worked on. Hidden, it keeps its place, so nothing moves."""
    def __init__(self, parent=None, size=16):
        super().__init__(parent)
        self.setFixedSize(size, size)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.angle = 0
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.turn)
        self.hide()

    def set_busy(self, busy):
        if busy != self.timer.isActive():
            self.setVisible(busy)
            self.timer.start() if busy else self.timer.stop()

    def turn(self):
        self.angle = (self.angle + 24) % 360
        self.update()

    def paintEvent(self, _event):
        draw_circle(QPainter(self), QRectF(self.rect()), self.angle, 2.5)


def draw_circle(painter, rect, angle, thick):
    """Three quarters of a circle, turned this many degrees."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#3b82f6"), thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    # Qt counts angles in sixteenths of a degree, and against the clock
    painter.drawArc(rect.adjusted(2, 2, -2, -2), -angle * 16, 270 * 16)


class TextCircle(QObject):
    """The same circle among the words of a text box, wherever its HTML has TextCircle.HTML. A text can't have a widget in
    it, so it is a picture, which is swapped for one that is turned a little further. They all turn together."""
    SIZE, URL = 13, QUrl("kexvyn:circle")
    HTML = f"&nbsp;&nbsp;<img src='kexvyn:circle' width='{SIZE}' height='{SIZE}'>"

    def __init__(self, view):
        super().__init__(view)
        self.view, self.angle = view, 0
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.turn)

    def set_busy(self, busy):
        if busy:
            self.put()  # a new text has lost the picture
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def turn(self):
        self.angle = (self.angle + 24) % 360
        if self.view.isVisible():
            self.put()
            self.view.viewport().update()

    def put(self):
        ratio = self.view.devicePixelRatioF()  # sharp on a screen with larger text too
        picture = QImage(QSize(self.SIZE, self.SIZE) * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        picture.setDevicePixelRatio(ratio)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        draw_circle(painter, QRectF(0, 0, self.SIZE, self.SIZE), self.angle, 2)
        painter.end()
        self.view.document().addResource(QTextDocument.ResourceType.ImageResource, self.URL, picture)


class TreeHold(QObject):
    """While something is dragged over a tree of categories: held near the top or bottom the tree scrolls, and a folded
    category opens after a moment. mark(row) is called with the line under the mouse, to colour it, and rested(row), if
    given, when the mouse has stayed on a line for that moment."""
    TICK, OPENS, EDGE = 120, 6, 28  # ms between two steps, steps until a folded line opens, pixels from the top or bottom

    def __init__(self, tree, mark, rested=None):
        super().__init__(tree)
        self.tree, self.mark, self.rested = tree, mark, rested
        self.point, self.row, self.ticks = None, None, 0  # where the mouse is, over which line, for how many steps
        self.timer = QTimer(self, interval=self.TICK)
        self.timer.timeout.connect(self.step)

    def hold(self, point):
        self.point = point
        row = self.tree.itemAt(point)
        if row is not self.row:
            self.row, self.ticks = row, 0
        self.mark(row)
        if not self.timer.isActive():  # or it would never fire while the mouse moves
            self.timer.start()

    def step(self):
        height, bar = self.tree.viewport().height(), self.tree.verticalScrollBar()
        way = -1 if self.point.y() < self.EDGE else 1 if self.point.y() > height - self.EDGE else 0
        bar.setValue(bar.value() + way * bar.singleStep())
        self.hold(self.point)  # another line may be under the mouse now
        self.ticks += 1
        if self.row and self.ticks == self.OPENS:
            if not self.row.isExpanded():
                self.row.setExpanded(True)
            if self.rested:
                self.rested(self.row)

    def end(self):
        self.timer.stop()
        self.row = None


class ShortLabel(QLabel):
    """A label that ends in … when there is no room for its text, instead of making the window wider. The whole text is then
    its tooltip."""
    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        if self.sizeHint().width() <= self.width():
            super().paintEvent(event)
            return
        painter = QPainter(self)
        self.style().drawItemText(painter, self.contentsRect(), int(self.alignment()), self.palette(), self.isEnabled(),
                                  self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()),
                                  self.foregroundRole())


class TabScroll(QScrollArea):
    """What is in a tab, so it can be scrolled when the tab is lower than it needs. It asks for its full height."""
    def __init__(self, tab, wide):
        """Put everything in this tab into a scroll area. In Designer the tab is an ordinary one. wide: how wide the tab
        is, as a text on several lines is higher when it is narrow."""
        super().__init__()
        self.wide = wide
        self.setObjectName("tabScroll")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidgetResizable(True)
        inside = QWidget()
        inside.setObjectName("tabScrollContents")
        inside.setLayout(tab.layout())  # its widgets come along
        self.setWidget(inside)
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self)

    def sizeHint(self):
        inside = self.widget()
        return inside.sizeHint().expandedTo(QSize(0, inside.layout().totalHeightForWidth(self.wide)))


class WrapLayout(QLayout):
    """Buttons in a row that wraps like the words in a text: one row when there is room, more when it is narrow.
    A button with the property gapBefore gets that many pixels of extra space in front of it."""
    def __init__(self, parent, gap=6):
        super().__init__(parent)
        self.rows = []  # the layout's items, in order
        self.gap = gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.rows.append(item)

    def count(self):
        return len(self.rows)

    def itemAt(self, index):
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def takeAt(self, index):
        return self.rows.pop(index) if 0 <= index < len(self.rows) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.arrange(QRect(0, 0, width, 0), move=False)

    def minimumSize(self):  # as narrow as the widest button
        size = QSize()
        for item in self.rows:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize().expandedTo(item.sizeHint()))
        return size

    def sizeHint(self):
        return self.minimumSize()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self.arrange(rect, move=True)

    def arrange(self, rect, move):
        """Put each button after the one before it, or first on a new row when it doesn't fit. Returns the height."""
        x = y = tallest = 0
        for item in self.rows:
            if item.isEmpty():  # a hidden button takes no room
                continue
            size = item.sizeHint().expandedTo(item.minimumSize())
            before = int(item.widget().property("gapBefore") or 0) if x else 0
            if x and x + before + size.width() > rect.width():
                x, y, before, tallest = 0, y + tallest + self.gap, 0, 0
            if move:
                item.setGeometry(QRect(QPoint(rect.x() + x + before, rect.y() + y), size))
            x += before + size.width() + self.gap
            tallest = max(tallest, size.height())
        return y + tallest


def wrap_buttons(box):
    """Let the buttons in box wrap. In Designer they stand in an ordinary row, so they can still be moved there."""
    row = box.layout()
    buttons = [row.itemAt(i).widget() for i in range(row.count())]
    gap = row.spacing()
    shiboken6.delete(row)  # a widget has one layout at a time
    wrapped = WrapLayout(box, gap)
    for button in filter(None, buttons):
        wrapped.addWidget(button)


class RowWheel(QObject):
    """One notch of the mouse wheel moves a list of thumbnails by one row, stopping with a whole row at the top.
    (By itself Qt moves 3 rows for a notch.) A touchpad's small movements are left to Qt, so they scroll smoothly."""

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        view.viewport().installEventFilter(self)
        view.verticalScrollBar().installEventFilter(self)  # the wheel over the scroll bar does the same

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Wheel or event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        turned = event.angleDelta().y()
        if not turned or turned % 120 or not event.pixelDelta().isNull():  # a notch is 120; touchpads send other amounts
            return False
        for _notch in range(abs(turned) // 120):
            self.step(down=turned < 0)
        return True

    def step(self, down):
        view, bar = self.view, self.view.verticalScrollBar()
        now, page = bar.value(), view.viewport().height()
        # where the scroll bar stands when each row is at the top, with the space above the row in sight
        shown = [view.item(i) for i in range(view.count()) if not view.item(i).isHidden()]
        # the items right below a divider are no stop: it stops at the divider, with them in sight
        below = {view.visualItemRect(row).top() for above, row in zip(shown, shown[1:]) if is_divider(above)}
        tops = {view.visualItemRect(row).top() for row in shown} - below
        rows = sorted({max(0, top + now - view.spacing()) for top in tops})
        # a row taller than the window is gone through a window's height at a time, so all of it can be seen
        if down:
            row = next((top for top in rows if top > now), bar.maximum())
            bar.setValue(min(row, now + page))
        else:
            row = next((top for top in reversed(rows) if top < now), 0)
            bar.setValue(max(row, now - page))


def fit_row(card, row, fixed, count, text, word, sliders):
    """The row above the thumbnails on the Gallery, Feed, Projects, Storyboard and Prompts pages. fixed: the parts that keep their width; count: the label for
    the number of files, and text what it says in full; word: "Spacing"; sliders: the size and the spacing.
    The two sliders share the room that is left, up to 140 pixels each. In a small window the word Spacing goes away first,
    then the word "files", and last the number is cut short."""
    margins, metrics = card.layout().contentsMargins(), count.fontMetrics()
    room = card.width() - margins.left() - margins.right() - sum(part.sizeHint().width() for part in fixed)
    room -= row.spacing() * (len(fixed) + 3)  # beside the number of files, the empty space and the sliders too
    smallest = sum(slider.minimumWidth() for slider in sliders)
    with_word = word.sizeHint().width() + row.spacing()
    shown = text
    shows_word = room - smallest - with_word >= max(count.minimumWidth(), metrics.horizontalAdvance(text) + 2)
    if shows_word:
        room -= with_word
    elif room - smallest < metrics.horizontalAdvance(text) + 2:
        shown = text.removeprefix("The first ").removesuffix(" files").removesuffix(" projects").removesuffix(" prompts")
        shown = shown.removesuffix(" storyboards")
        shown = metrics.elidedText(shown, Qt.TextElideMode.ElideRight, max(count.minimumWidth(), room - smallest) - 2)
    word.setVisible(shows_word)
    count.setText(shown)
    count.setToolTip(text if shown != text else "")
    room -= max(count.minimumWidth(), metrics.horizontalAdvance(shown) + 2)
    for slider in sliders:
        slider.setMaximumWidth(max(slider.minimumWidth(), min(140, room // 2)))


FOLDER_ROLE = Qt.ItemDataRole.UserRole + 1  # in a folder dropdown: the folder's path, shown dimmed beside its name
DIMMED = "#8b93a3"


def draw_name_and_path(painter, box, name, path, ink, dim):
    """A folder's name, and after it its path, dimmed and cut short in the middle when there is no room."""
    metrics = painter.fontMetrics()
    name = metrics.elidedText(name, Qt.TextElideMode.ElideRight, box.width())
    painter.setPen(ink)
    painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
    rest = box.adjusted(metrics.horizontalAdvance(name) + 12, 0, 0, 0)
    if path and rest.width() > 40:
        painter.setPen(dim)
        painter.drawText(rest, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(path, Qt.TextElideMode.ElideMiddle, rest.width()))


class FolderRowDelegate(QStyledItemDelegate):
    """A row of an open folder dropdown. A row without a path (Rebuild, Remove) is drawn as usual."""

    def paint(self, painter, option, index):
        path = index.data(FOLDER_ROLE)
        if not path:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        name, opt.text = opt.text, ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)  # the background
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        ink = QColor("#ffffff") if selected else theme.color(theme.TEXT)
        dim = QColor("#cbd5e1") if selected else theme.color(DIMMED)
        painter.save()
        draw_name_and_path(painter, opt.rect.adjusted(11, 0, -8, 0), name, path, ink, dim)
        painter.restore()


class ClickOpens(QObject):
    """For a dropdown you can also type in, which has no arrow: a click in it opens the list, and typing closes the
    list and writes in the box instead."""

    def __init__(self, combo):
        super().__init__(combo)
        self.combo = combo
        combo.lineEdit().installEventFilter(self)
        combo.view().installEventFilter(self)

    def eventFilter(self, watched, event):
        if not shiboken6.isValid(self.combo):  # the window is being closed
            return False
        line = self.combo.lineEdit()
        if watched is line:
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                line.selectAll()  # so typing a new name replaces the old one
                self.combo.showPopup()
                return True
        elif event.type() == QEvent.Type.KeyPress:
            typed = event.text() and event.text().isprintable()
            if typed or event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                self.combo.hidePopup()
                QApplication.sendEvent(line, event)
                return True
        return False


class FolderCombo(QObject):
    """A dropdown of folders that says title while it is closed; the open list shows each folder's name and path."""

    def __init__(self, combo, title):
        super().__init__(combo)
        self.combo, self.title = combo, title
        combo.setItemDelegate(FolderRowDelegate(combo))
        combo.installEventFilter(self)
        combo.view().setMinimumWidth(360)  # the open list is wider than the box, to read the folders

    def eventFilter(self, _watched, event):
        if event.type() != QEvent.Type.Paint:
            return False
        combo = self.combo
        painter = QStylePainter(combo)
        option = QStyleOptionComboBox()
        option.initFrom(combo)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)  # the box and its arrow
        box = combo.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, combo)
        ink = theme.color(theme.TEXT if combo.isEnabled() else DIMMED)
        painter.setPen(ink)
        painter.drawText(box.adjusted(2, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)
        return True


CHECKED = (Qt.CheckState.Checked, Qt.CheckState.Checked.value)  # a check state, as an enum or as a number
MARK_ROLE = Qt.ItemDataRole.UserRole + 1  # ("saved", saved file) or ("failed", reason), after Start
WARN_ROLE = Qt.ItemDataRole.UserRole + 4  # Merge / Edit: (width, height) of a clip that isn't the first clip's size


class StartProgress:
    """How far saving is, shown in the Start button itself: while working it reads "Saving 42%" and fills
    up from the left. The words afterwards ("Completed", "Cancelled") stand in the label beside it."""

    def __init__(self, button, status):
        self.button, self.status = button, status
        self.fraction, self.text = 0.0, ""
        self.working, self.word, self.idle_text = False, "", ""

    def begin(self, word):
        """Saving starts: word is "Saving" or "Merging"."""
        self.working, self.word, self.idle_text = True, word, self.button.text()
        self.text = ""
        self.set(0.0)

    def set(self, fraction):
        self.fraction = max(0.0, min(1.0, fraction))
        self.show()

    def end(self, text):
        """Saving is over: the button is itself again, and text says how it went."""
        self.working, self.text = False, text
        self.button.setText(self.idle_text)
        self.button.setStyleSheet("")
        self.show()

    def clear(self):
        if not self.working:
            self.fraction, self.text = 0.0, ""
            self.show()

    def show(self):
        self.status.setText(self.text)
        if not self.working:
            return
        self.button.setText(f"{self.word} {round(self.fraction * 100)}%")
        done, rest = theme.color("#3b82f6").name(), theme.color("#1e3a5f").name()
        if self.fraction <= 0:
            fill = rest
        elif self.fraction >= 1:
            fill = done
        else:  # a hard edge: blue up to the fraction, dark after it
            edge = f"{self.fraction:.3f}"
            fill = (f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {done}, stop:{edge} {done}, "
                    f"stop:{min(self.fraction + 0.001, 1):.3f} {rest}, stop:1 {rest})")
        # the button is disabled while working; this keeps it from greying out
        self.button.setStyleSheet(f"QPushButton, QPushButton:disabled {{ background: {fill}; color: #ffffff; }}")


class RemoveButtonDelegate(QStyledItemDelegate):
    """Draws a small × at the end of each row of a list; clicking it asks for the row to be removed.
    A row that was saved gets a green tick before the ×, one that failed a red warning sign.
    An empty list shows the hint in the middle."""

    removeClicked = Signal(int)  # row
    warnClicked = Signal(int, QPoint)  # row, where to open its menu
    SIZE = 22
    WARN = "#f59e0b"  # orange

    def __init__(self, view, hint=""):
        super().__init__(view)
        self.view = view
        self.enabled = True
        self.hint = hint
        self.numbered = False  # Merge / Edit: the ticked rows are numbered in the order they are merged
        view.setMouseTracking(True)  # to show the × in red under the mouse
        view.viewport().installEventFilter(self)

    def set_numbered(self, on):
        self.numbered = on
        self.view.viewport().update()

    def set_hint(self, hint):
        self.hint = hint
        self.view.viewport().update()

    def warn_rect(self, rect):
        """The orange warning button, just before the ×."""
        return self.button_rect(rect).translated(-self.SIZE - 2, 0)

    def mark_rect(self, rect, index=None):
        """The saved or failed mark: before the × (and before the warning, when there is one)."""
        steps = 2 if index is not None and index.data(WARN_ROLE) else 1
        return self.button_rect(rect).translated(-(self.SIZE + 2) * steps, 0)

    def button_rect(self, rect):
        return QRect(rect.right() - self.SIZE - 4, rect.center().y() - self.SIZE // 2 + 1, self.SIZE, self.SIZE)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        mark = index.data(MARK_ROLE)
        warn = index.data(WARN_ROLE) if self.numbered else None
        if self.numbered and index.data(Qt.ItemDataRole.CheckStateRole) in CHECKED:
            model = index.model()
            number = sum(model.index(row, 0).data(Qt.ItemDataRole.CheckStateRole) in CHECKED
                         for row in range(index.row() + 1))
            opt.text = f"{number}.  {opt.text}"
        room = opt.rect.width() - self.SIZE * (1 + bool(mark) + bool(warn)) - 40  # keep the name clear of the buttons
        opt.text = opt.fontMetrics.elidedText(opt.text, Qt.TextElideMode.ElideMiddle, max(room, 20))
        style = self.view.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, self.view)
        if mark:
            name, ink = ("check", "#22c55e") if mark[0] == "saved" else ("alert", "#ef4444")
            painter.drawPixmap(self.mark_rect(opt.rect, index).adjusted(3, 3, -3, -3), icons.pixmap(name, ink, self.SIZE - 6))
        if warn:
            box = self.warn_rect(opt.rect)
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            under_mouse = box.contains(self.view.viewport().mapFromGlobal(QCursor.pos()))
            color = theme.color(self.WARN)
            color.setAlpha(90 if under_mouse else 45)
            painter.setBrush(color)
            painter.drawRoundedRect(box, 5, 5)
            painter.restore()
            painter.drawPixmap(box.adjusted(3, 3, -3, -3), icons.pixmap("alert", theme.color(self.WARN).name(), self.SIZE - 6))
        if not self.enabled:
            return
        box = self.button_rect(opt.rect)
        hovered = box.contains(self.view.viewport().mapFromGlobal(QCursor.pos()))
        if hovered:
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(theme.color("#363b46"))
            painter.drawRoundedRect(box, 5, 5)
            painter.restore()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        ink = theme.color("#ef4444" if hovered else "#ffffff" if selected else "#8b93a3").name()
        painter.drawPixmap(box.adjusted(4, 4, -4, -4), icons.pixmap("x", ink, self.SIZE - 8))

    def editorEvent(self, event, model, option, index):
        if (self.numbered and index.data(WARN_ROLE) and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease)
                and event.button() == Qt.MouseButton.LeftButton
                and self.warn_rect(option.rect).contains(event.position().toPoint())):
            if event.type() == QEvent.Type.MouseButtonRelease:
                box = self.warn_rect(option.rect)
                self.warnClicked.emit(index.row(), self.view.viewport().mapToGlobal(box.bottomLeft()))
            return True  # don't select or tick the row
        if (self.enabled and event.type() == QEvent.Type.MouseButtonRelease
                and event.button() == Qt.MouseButton.LeftButton
                and self.button_rect(option.rect).contains(event.position().toPoint())):
            self.removeClicked.emit(index.row())
            return True
        if (self.enabled and event.type() == QEvent.Type.MouseButtonPress
                and self.button_rect(option.rect).contains(event.position().toPoint())):
            return True  # don't select or tick the row on the way
        return super().editorEvent(event, model, option, index)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.Leave):
            self.view.viewport().update()  # redraw the × under the mouse
        elif event.type() == QEvent.Type.Paint and self.hint and self.view.count() == 0:
            self.view.viewport().removeEventFilter(self)  # draw the list first, then the hint over it
            QGuiApplication.sendEvent(watched, event)
            watched.installEventFilter(self)
            painter = QPainter(watched)
            painter.setPen(theme.color("#8b93a3"))
            painter.drawText(watched.rect().adjusted(12, 12, -12, -12),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.hint)
            return True
        return False

    def set_enabled(self, on):
        self.enabled = on
        self.view.viewport().update()


COPY_ONE = ("LoRA", "Model", "Seed")  # settings that get their own copy icon
_shown = {}  # id(view) -> (view, rows), so the icons can be redrawn for light or dark mode


def show_settings(view, rows):
    """A file's settings as headings with a value below; LoRA, Model and Seed can be copied one by one. A number from
    Civitai is shown as its name when that is known (civitai.py), and else with a hint when the mouse is over it."""
    rows = [(str(name), str(value)) for name, value in rows]
    for key, (other, _rows) in list(_shown.items()):  # forget views that are gone
        if not shiboken6.isValid(other):
            del _shown[key]
    _shown[id(view)] = (view, rows)
    copy = QUrl.fromLocalFile(icons.file("copy", theme.color("#8b93a3").name())).toString()
    parts = []
    for i, ((name, value), fingerprint) in enumerate(zip(rows, hashes(rows))):
        link = ""
        if name in COPY_ONE and value and value != "none active":
            link = (f"&nbsp;&nbsp;<a href='copy:{i}'><img src='{copy}' width='14' height='14'"
                    f" title='Copy this {html.escape(name)}'></a>")
        parts.append(f"<p><b style='color: {ACCENT.name()}'>{html.escape(name)}</b>{link}<br>"
                     f"{'<br>'.join(setting_line(line, fingerprint, name in ("Model", "LoRA")) for line in value.split(chr(10)))}</p>")
    text = "".join(parts)
    busy, circle = TextCircle.HTML in text, view.findChild(TextCircle)
    if busy and circle is None:
        circle = TextCircle(view)
    if busy:
        circle.put()  # there before the text asks for it
    view.setHtml(text)
    if circle is not None:
        circle.set_busy(busy)


def setting_line(line, fingerprint="", is_model=False):
    """One line of a setting's value, as HTML. fingerprint: of the model or LoRA it names, when the file has it. When it
    hasn't, a ComfyUI model's own file is looked for (model_files.py)."""
    from_comfy = is_model and names.on and line.strip().lower().endswith(ENDINGS)
    text = names.named(line, ask=True)
    hint = names.hint(text)
    page, after = names.page(line), ""  # after: a small picture behind the name
    if not page and not hint and fingerprint and not from_comfy:  # the file has a name of its own: that stays, and Civitai's is in the tip
        page, hint = names.of_hash(fingerprint, ask=True)
    elif is_model and names.on and not page and not hint:
        if not fingerprint:
            fingerprint, hint = models.fingerprint(line)
        if fingerprint:
            page, hint = names.of_hash(fingerprint, ask=True)
            hint = hint or names.hash_hint(fingerprint)
        if not page and hint in (HINT_READING, HINT_ASKING):
            after = TextCircle.HTML
        elif not page and hint:  # no link, and the hint says why
            picture = QUrl.fromLocalFile(icons.file("link-missing" if hint == HINT_MISSING else "link-none", theme.color("#e8eaf0").name())).toString()
            after = f"&nbsp;&nbsp;<img src='{picture}' width='18' height='18'>"
    if page:  # the name, or the number while there is no name, opens the model's page
        hint = "\n".join(filter(None, (hint, names.page_hint())))
    elif not hint:
        return html.escape(text)
    hint = html.escape(hint, quote=False)  # in double quotes: Qt doesn't know the code for a ' in a tip
    if names.on and not page:
        return f'<span title="{hint}">' f"{html.escape(text)}{after}</span>"
    return (f"<a href='{f'civitai:{page}' if page else 'names:'}' title=\"{hint}\" style='color: {theme.color('#93b4f5').name()};"
            f" text-decoration: underline'>{html.escape(text)}</a>")


def shown_settings(view):
    """The rows in a settings view, as they are read there: with the names from Civitai that are known."""
    shown = _shown.get(id(view))
    return [(name, names.named(value)) for name, value in shown[1]] if shown and shown[0] is view else []


def settings_text(rows):
    """All settings as plain lines, for copying."""
    return "\n".join(f"{name}: {names.named(value).replace(chr(10), ', ')}" for name, value in rows)


def redraw_settings():
    for view, rows in list(_shown.values()):
        if not shiboken6.isValid(view):
            continue
        scroll = view.verticalScrollBar().value()
        show_settings(view, rows)
        view.verticalScrollBar().setValue(scroll)


def over(widget):
    """What a question should open over. Usually widget itself. But the viewers are windows of their own: when the user
    is in one, or Kexvyn's window isn't shown (outside.py), the question opens over that viewer."""
    own = [window for window in QApplication.topLevelWidgets()
           if window.objectName() == "viewer" and window.isVisible()]
    if QApplication.activeWindow() in own:
        return QApplication.activeWindow()
    if own and not widget.window().isVisible():
        return own[0]
    return widget


def copy_text(text, button=None):
    """Put text on the clipboard; the button shows a check and "Copied" for a moment."""
    QGuiApplication.clipboard().setText(text)
    if button is not None:
        theme.set_icon(button, "check", "#4ade80")
        button.setText("Copied")

        def back():
            theme.set_icon(button, "copy", "#8b93a3")
            button.setText("")
        QTimer.singleShot(1200, button, back)
    else:
        QToolTip.showText(QCursor.pos(), "Copied")


def draw_grip(handle):
    """A short line in the middle of something to drag: blue under the mouse."""
    painter = QPainter(handle)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(theme.color("#3b82f6" if handle.underMouse() else "#4b5263"))
    painter.drawRoundedRect(QRectF(handle.width() / 2 - 22, handle.height() / 2 - 2, 44, 4), 2, 2)
    painter.end()


class PromptDivider(QWidget):
    """The line between the Positive and the Negative box: drag it to give one of them more room, double-click to put it back.

    It lies over the gap between the boxes, so it takes no room itself. share: how much of their height Positive has,
    from 0 to 1, or None for the page's own layout. third: another box that shares the height, and its part of it when
    the two prompts together have 1. sheet: the Settings that can lie over the boxes."""
    moved = Signal()  # dragged or put back: worth remembering

    def __init__(self, layout, positive, negative, third=None, part=0.0, sheet=None):
        super().__init__(positive.parentWidget())
        self.layout_, self.positive, self.negative, self.third, self.part = layout, positive, negative, third, part
        self.sheet, self.share, self.from_y = sheet, None, None
        boxes = [box for box in (positive, negative, third) if box is not None]
        self.before = [(box, layout.stretch(layout.indexOf(box)), box.maximumHeight()) for box in boxes]
        self.setCursor(Qt.CursorShape.SplitVCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)  # drawn again when the mouse comes and goes
        self.setToolTip("Drag to give one of the prompts more room. Double-click to put it back")
        for widget in (positive, sheet):
            if widget is not None:
                widget.installEventFilter(self)
        self.place()

    def set_share(self, share):
        """Positive's part of the height; anything but a number between 0 and 1 is the page's own layout."""
        self.share = share if isinstance(share, float) and 0 < share < 1 else None
        for box, stretch, highest in self.before:
            if self.share is not None:
                part = {self.positive: self.share, self.negative: 1 - self.share}.get(box, self.part)
                stretch, highest = max(1, round(part * 10000)), 16777215  # Qt's "no limit"
            box.setMaximumHeight(highest)
            self.layout_.setStretchFactor(box, stretch)

    def place(self):
        gap = self.layout_.spacing()
        box = self.positive.geometry()
        self.setGeometry(box.x(), box.bottom() + 1 + gap // 2 - 6, box.width(), 12)
        if self.sheet is not None:
            self.stackUnder(self.sheet)
            self.setVisible(self.sheet.isHidden() or not self.sheet.geometry().intersects(self.geometry()))
        else:
            self.raise_()

    def eventFilter(self, _watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.Hide):
            self.place()
        return False

    def paintEvent(self, _event):
        draw_grip(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.from_y = event.globalPosition().y(), self.positive.height(), self.share

    def mouseMoveEvent(self, event):
        if self.from_y is None:
            return
        start, height, _share = self.from_y
        both = self.positive.height() + self.negative.height()
        lowest, highest = self.positive.minimumHeight(), both - self.negative.minimumHeight()
        wanted = height + event.globalPosition().y() - start
        if lowest < highest and wanted != height:
            self.set_share(max(lowest, min(highest, wanted)) / both)

    def mouseReleaseEvent(self, _event):
        if self.from_y is not None and self.share != self.from_y[2]:
            self.moved.emit()
        self.from_y = None

    def mouseDoubleClickEvent(self, _event):
        self.from_y = None
        self.set_share(None)
        self.moved.emit()


class FloatingMessage(QObject):
    """A short message over the bottom of a card, so nothing else has to move for it. It goes away by itself, but not while
    the mouse is on it, and not before the page it is on has been seen. In Designer it stands at the end of the card.
    keep: a button in it (Undo). It can stand there alone, and goes with the message when the time is up.
    bar: a progress bar under the text, there only for a message with a percent."""
    BAR_WIDTH = 380  # wide enough to be noticed, and the box keeps its width while the numbers change

    def __init__(self, box, label, card, keep=None, bar=None):
        super().__init__(box)
        self.box, self.label, self.card, self.keep, self.bar = box, label, card, keep, bar
        if bar is not None:
            bar.hide()
        card.layout().removeWidget(box)  # from now on it floats
        box.hide()
        self.seconds = 0
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.time_up)
        box.installEventFilter(self)
        card.installEventFilter(self)

    def show(self, text, seconds=5, percent=None):
        """seconds: how long it stays, or 0 for until the next message. An empty text takes it away. percent: how far
        something is, for the progress bar."""
        self.timer.stop()
        if self.bar is not None:
            self.bar.setVisible(percent is not None)
            self.bar.setValue(percent or 0)
        self.label.setText(text)
        self.seconds = seconds
        self.update()
        self.count_down()

    def update(self):
        """Show what there is: the text, the kept button, both or nothing. Also called when that button comes or goes."""
        text, kept = bool(self.label.text()), self.keep is not None and not self.keep.isHidden()
        self.label.setVisible(text)
        self.box.setVisible(text or kept)
        self.place()

    def time_up(self):
        if self.keep is not None:
            self.keep.hide()
        self.show("", 0)

    def count_down(self):
        if self.seconds and self.card.isVisible() and not self.box.isHidden() and not self.box.underMouse():
            self.timer.start(self.seconds * 1000)

    def place(self):
        """In the middle, near the bottom. A long text gets more lines."""
        room = self.card.width() - 48
        if self.bar is not None:
            margins = self.box.layout().contentsMargins()
            self.bar.setMinimumWidth(max(0, min(self.BAR_WIDTH, room - margins.left() - margins.right())))
        self.label.setWordWrap(False)
        self.box.layout().activate()
        size = self.box.sizeHint()
        if size.width() > room:
            self.label.setWordWrap(True)
            self.box.layout().activate()
            size = QSize(room, max(self.box.layout().heightForWidth(room), self.box.minimumSizeHint().height()))
        self.box.setGeometry((self.card.width() - size.width()) // 2, self.card.height() - size.height() - 26,
                             size.width(), size.height())
        self.box.raise_()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.box and kind == QEvent.Type.Enter:
            self.timer.stop()
        elif watched is self.box and kind == QEvent.Type.Leave:
            QTimer.singleShot(0, self, self.count_down)
        elif watched is self.card and kind == QEvent.Type.Resize:
            self.place()
        elif watched is self.card and kind == QEvent.Type.Show:
            QTimer.singleShot(0, self, self.count_down)  # it came while another page was open
        return False


def flash_saved(button):
    """The + button fades to green and back, because what it was clicked for is saved now."""
    if button is None or not shiboken6.isValid(button):
        return  # its window (the viewer) was closed while the file was being copied
    old = button.findChild(QVariantAnimation, "flash")
    if old is not None:  # still fading from the click before: start again from the button's own colour
        old.setObjectName("")
        old.stop()  # which also deletes it
        button.setStyleSheet("")
    picture = button.grab().toImage()
    own = picture.pixelColor(round(6 * button.devicePixelRatioF()), picture.height() // 2)  # left of its text
    fade = QVariantAnimation(button, duration=1500, objectName="flash")
    for at, colour in ((0, own), (0.2, SAVED_GREEN), (0.6, SAVED_GREEN), (1, own)):
        fade.setKeyValueAt(at, colour)
    fade.valueChanged.connect(lambda colour: button.setStyleSheet(f"background: {colour.name()};"))
    fade.finished.connect(lambda: button.setStyleSheet(""))  # the colours of the window's style sheet again
    fade.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)


def copy_setting(view, url):
    """A click inside the settings: on a copy icon, on a model from Civitai, or on its number when names aren't looked up."""
    if url.scheme() == "civitai" and url.path().isdigit():
        QDesktopServices.openUrl(QUrl(names.address(url.path())))
        return
    if url.scheme() == "names" and not names.on:
        names.settingsWanted.emit()
        return
    rows = shown_settings(view)
    if url.scheme() == "copy" and url.path().isdigit() and int(url.path()) < len(rows):
        copy_text(rows[int(url.path())][1])


def draw_glow(painter, rect, strength, colour=ACCENT):
    """A frame with a little of its colour inside. strength: 0 (nothing) to 1."""
    painter.save()
    painter.setOpacity(strength)
    painter.setPen(QPen(colour, 3))
    painter.setBrush(QColor(colour.red(), colour.green(), colour.blue(), 50))
    painter.drawRoundedRect(rect, 6, 6)
    painter.restore()


class TabGlow(QWidget):
    """The same blue frame on a tab's name. It lies on top of the tab and lets the mouse through."""
    def __init__(self, tabs, page):
        super().__init__(tabs.tabBar())
        self.tabs, self.page, self.strength = tabs, page, 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def show_strength(self, strength):
        self.strength = strength
        # without the tab's margins: 4 to its right and 8 below it (QTabBar::tab in main_window.ui)
        self.setGeometry(self.tabs.tabBar().tabRect(self.tabs.indexOf(self.page)).adjusted(0, 0, -4, -8))
        self.setVisible(strength > 0)
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # the open tab is blue itself: a white frame shows on it
        here = self.tabs.currentWidget() is self.page
        draw_glow(painter, QRectF(self.rect()).adjusted(2, 2, -2, -2), self.strength, QColor("#ffffff") if here else ACCENT)


class SettingGlow(QWidget):
    """The same blue frame around a setting for a few seconds, when Settings was opened to show it. It lies on top of the
    setting's widgets, which share a parent, and lets the mouse through."""
    def __init__(self, *widgets):
        super().__init__(widgets[0].parentWidget())
        self.widgets, self.strength = widgets, 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()
        self.fade = QVariantAnimation(self, duration=4000)
        for at, strength in ((0, 0.0), (0.1, 1.0), (0.7, 1.0), (1, 0.0)):
            self.fade.setKeyValueAt(at, strength)
        self.fade.valueChanged.connect(self.show_strength)
        self.fade.finished.connect(self.hide)

    def start(self):
        self.fade.stop()  # from the beginning, when it was still showing
        self.fade.start()

    def show_strength(self, strength):
        self.strength = strength
        around = QRect()
        for widget in self.widgets:
            around |= widget.geometry()
        self.setGeometry(around.adjusted(-10, -8, 10, 8) & self.parentWidget().rect())
        self.setVisible(strength > 0)
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_glow(painter, QRectF(self.rect()).adjusted(2, 2, -2, -2), self.strength)


class PreviewWidget(QFrame):
    """The current video frame, with the logo and text drawn where the export will put them.

    While the video is stopped they can be dragged, and so can the bounce area.
    Layers are called "logo" and "text". The active one shows its route and handles."""

    placePicked = Signal(str, str)  # layer, start/end/appear/finish
    placeDragged = Signal(str, str, object)  # layer, place, (x, y) as fractions of the video
    areaDragged = Signal(str, object)  # layer, (x, y, width, height) as fractions of the video
    glowChanged = Signal(float)  # how strongly the logo and text are highlighted now, 0 to 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.frame = QImage()
        self.logo = QImage()
        self.logo_film = None  # a moving_logo.Film when the logo moves, once it is read
        self.settings = Settings()
        self.active = "logo"
        self.video_size = (1920, 1080)
        self.duration = 0.0
        self.luma = LUMA["bt709"]
        self.graded = (None, QImage())  # what it was made from, and the result
        self.time = None  # seconds while playing, None while stopped
        self.message = "Add a video to see it here"
        self.drag = None  # (layer, what, grab offset or the area's fixed corner)
        self.setMouseTracking(True)
        self.glow = 0.0
        self.glow_waits = False  # for the first frame of a clip that is still loading
        self.glowing = QVariantAnimation(self, duration=1500, startValue=0.0, endValue=0.0)
        self.glowing.setKeyValueAt(0.2, 1.0)
        self.glowing.setKeyValueAt(0.6, 1.0)
        self.glowing.valueChanged.connect(self.set_glow)

    def highlight(self):
        """A blue frame around the logo and the text that fades in and out, once the picture or clip shows."""
        self.glow_waits = self.frame.isNull()
        if not self.glow_waits and self.layers():
            self.glowing.stop()
            self.glowing.start()

    def set_glow(self, strength):
        self.glow = strength
        self.glowChanged.emit(strength)
        self.update()

    def set_settings(self, settings, logo):
        self.settings, self.logo = settings, logo
        self.update()

    def set_logo_film(self, film):
        self.logo_film = film
        self.update()

    def set_active(self, layer):
        self.active = layer
        self.update()

    def set_video(self, size, message="", duration=0.0, luma=LUMA["bt709"]):
        """Switch to another video. Its frames arrive through set_frame."""
        self.video_size, self.message, self.duration, self.luma = size, message, duration, luma
        self.frame, self.time, self.drag = QImage(), None, None
        self.glow_waits = False
        self.update()

    def set_frame(self, image, time=None, duration=None):
        """duration: when it isn't the clip's own, as for a clip in a merged video."""
        self.frame, self.time = image, time
        self.duration = duration or self.duration
        if self.glow_waits:
            self.highlight()
        self.update()

    # ----- geometry
    def video_rect(self):
        area = QRectF(self.contentsRect()).adjusted(10, 10, -10, -10)
        vw, vh = self.video_size
        scale = max(0.001, min(area.width() / vw, area.height() / vh))
        rect = QRectF(0, 0, vw * scale, vh * scale)
        rect.moveCenter(area.center())
        return rect

    def scale(self):
        return self.video_rect().width() / self.video_size[0]

    def to_screen(self, x, y, w, h):
        """Video pixels to widget coordinates."""
        video, scale = self.video_rect(), self.scale()
        return QRectF(video.x() + x * scale, video.y() + y * scale, w * scale, h * scale)

    def layers(self):
        """What is on the video, bottom first."""
        found = {}
        if self.settings.use_logo and not self.logo.isNull():
            found["logo"] = logo_layer(self.settings, *self.video_size)
        if has_text(self.settings):
            found["text"] = text_layer(self.settings, *self.video_size)
        return found

    def places(self, name):
        """The places that matter for the layer's movement, with their rectangles."""
        layer = self.layers().get(name)
        if layer is None or layer.motion.move == "Bounce":
            return {}
        m = layer.motion
        found = {"start": m.position}
        if m.move in ("Slide", "Slide2"):
            found["end"] = m.end
        if m.move == "Slide2":
            found |= {"appear": m.appear, "finish": m.finish}
        return {place: self.to_screen(*layer.box(where)) for place, where in found.items()}

    def area_rect(self, name):
        x, y, w, h = clamp_area(self.layers()[name].motion.area)
        vw, vh = self.video_size
        return self.to_screen(x * vw, y * vh, w * vw, h * vh)

    def handles(self, name):
        """Corner handles of the bounce area, each with the opposite corner that stays put."""
        r = self.area_rect(name)
        corners = ((r.topLeft(), r.bottomRight()), (r.topRight(), r.bottomLeft()),
                   (r.bottomRight(), r.topLeft()), (r.bottomLeft(), r.topRight()))
        result = []
        for corner, opposite in corners:
            box = QRectF(0, 0, HANDLE, HANDLE)
            box.moveCenter(corner)
            # inside the video, so the handles of a full-size area are not cut off
            box.moveLeft(max(r.left(), min(box.left(), r.right() - HANDLE)))
            box.moveTop(max(r.top(), min(box.top(), r.bottom() - HANDLE)))
            result.append((box, opposite))
        return result

    # ----- dragging
    def hit(self, pos):
        """(layer, what, anchor) under the mouse. The active layer wins, except that its
        bounce area comes last, because it can cover everything else."""
        layers = self.layers()
        if self.time is not None:
            return None
        bouncing = self.active in layers and layers[self.active].motion.move == "Bounce"
        if bouncing:
            for box, opposite in self.handles(self.active):
                if box.adjusted(-4, -4, 4, 4).contains(pos):
                    return self.active, "corner", opposite
        for name in sorted(layers, key=lambda n: n != self.active):
            for place, rect in reversed(self.places(name).items()):  # the one drawn last is on top
                if rect.contains(pos):
                    return name, place, pos - rect.topLeft()
        if bouncing:
            r = self.area_rect(self.active)
            if r.contains(pos):
                return self.active, "area", pos - r.topLeft()
        return None

    def mousePressEvent(self, event):
        if event.button() != LEFT:
            return
        self.drag = self.hit(event.position())
        if self.drag and self.drag[1] not in ("corner", "area"):
            self.placePicked.emit(*self.drag[:2])

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not event.buttons() & LEFT:
            hit = self.hit(pos)
            self.setCursor(Qt.CursorShape.ArrowCursor if hit is None else
                           Qt.CursorShape.CrossCursor if hit[1] == "corner" else Qt.CursorShape.SizeAllCursor)
            return
        if self.drag is None or self.time is not None:
            return
        name, what, anchor = self.drag
        layer = self.layers().get(name)
        if layer is None:
            return
        video = self.video_rect()

        def fraction(point):
            return (point.x() - video.x()) / video.width(), (point.y() - video.y()) / video.height()

        if what == "corner":
            fixed = fraction(anchor)
            moved = [max(0.0, min(1.0, v)) for v in fraction(pos)]
            low = [min(a, b) for a, b in zip(fixed, moved)]
            self.areaDragged.emit(name, clamp_area((*low, *(abs(a - b) for a, b in zip(fixed, moved)))))
        elif what == "area":
            self.areaDragged.emit(name, clamp_area((*fraction(pos - anchor), *layer.motion.area[2:])))
        else:
            x, y, _w, _h = layer.box(layer.place_of(*fraction(pos - anchor)))  # keeps it within its limits
            self.placeDragged.emit(name, what, layer.place_of(x / layer.vw, y / layer.vh))

    def mouseReleaseEvent(self, event):
        self.drag = None

    # ----- painting
    def picture(self, size):
        """The frame with the Color tab applied, at the size it is shown (quicker than the full frame)."""
        s = self.settings
        if not s.use_color or s.grade.neutral:
            return self.frame
        source = (self.frame.cacheKey(), s.grade, self.luma, size.width(), size.height())
        if self.graded[0] != source:
            small = self.frame.scaled(size, mode=Qt.TransformationMode.SmoothTransformation)
            self.graded = (source, apply(small, s.grade, self.luma))
        return self.graded[1]

    def draw_layer(self, painter, name, layer, x, y, visible=1.0):
        """x, y is the top left of the turned picture, in video pixels."""
        if name == "text":
            image, opacity = render(self.settings.text, *self.video_size), 100
        else:  # one that moves shows its first picture while the video is stopped
            playing = self.logo_film is not None and self.time is not None
            image, opacity = self.logo_film.at(self.time) if playing else self.logo, self.settings.opacity
        _x, _y, bw, bh = layer.box()
        w, h = layer.w * self.scale(), layer.h * self.scale()
        painter.save()
        painter.setOpacity(opacity / 100 * visible)
        painter.translate(self.to_screen(x, y, bw, bh).center())
        painter.rotate(layer.motion.angle)
        painter.drawImage(QRectF(-w / 2, -h / 2, w, h), image)
        painter.restore()
        if self.glow and visible:
            inside = self.video_rect().adjusted(2, 2, -2, -2)  # so all four sides show, also at the edge
            draw_glow(painter, self.to_screen(x, y, bw, bh).adjusted(-5, -5, 5, 5).intersected(inside), self.glow)

    def draw_editing(self, painter, name, layer):
        """Route and handles, only while the video is stopped."""
        places = self.places(name)
        dashes = QPen(ACCENT, 2, Qt.PenStyle.DashLine)
        painter.setPen(dashes)
        for a, b in (("start", "end"), ("appear", "finish")):
            if a in places and b in places:
                painter.drawLine(places[a].center(), places[b].center())
                for place in (a, b):
                    painter.drawRect(places[place])
                    label = QRectF(places[place].topLeft() - QPointF(0, 19), QSizeF(52, 18))
                    if label.top() < self.video_rect().top():  # no room above
                        label.moveTop(places[place].bottom() + 1)
                    painter.fillRect(label, ACCENT)
                    painter.setPen(QColor("#ffffff"))
                    painter.drawText(label, Qt.AlignmentFlag.AlignCenter, place.capitalize())
                    painter.setPen(dashes)
        if layer.motion.move == "Drift":  # everything it covers while it circles; it moves with the place
            painter.drawRect(self.to_screen(*layer.drift_area()))
        if layer.motion.move == "Bounce":
            painter.drawRect(self.area_rect(name))
            for box, _opposite in self.handles(name):
                painter.fillRect(box, ACCENT)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        video = self.video_rect()
        if self.frame.isNull():
            painter.fillRect(video, theme.color("#2a2e37"))
            painter.setPen(theme.color("#8b93a3"))
            painter.drawText(video, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
        else:
            painter.drawImage(video, self.picture((video.size() * self.devicePixelRatioF()).toSize()))
        painter.setClipRect(video)
        layers = self.layers()
        for name, layer in layers.items():
            m = layer.motion
            if self.time is not None:
                for track in layer.tracks(self.duration):
                    self.draw_layer(painter, name, layer, *track.at(self.time))
            elif m.move == "Bounce":  # where the bounce begins
                x, y, _visible = layer.tracks(self.duration or 1.0)[0].at(0)
                self.draw_layer(painter, name, layer, x, y)
            else:
                stops = {"start": m.position, "end": m.end, "appear": m.appear, "finish": m.finish}
                for place in self.places(name):
                    x, y, _w, _h = layer.box(stops[place])
                    self.draw_layer(painter, name, layer, x, y, 1.0 if place == "start" else 0.6)
        if self.time is None and self.active in layers:
            self.draw_editing(painter, self.active, layers[self.active])
