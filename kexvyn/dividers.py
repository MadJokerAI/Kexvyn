"""Named dividers between subcategories, in the lists of the Gallery, Prompts, Projects and Audio pages.

In a category that has subcategories, the items are grouped by subcategory, and a line with its name stands above each
group. It is off until turned on in Settings, which also has its colour. A divider is a row in the list, as the items
are, but it can't be selected. So anything that counts or steps through the items uses cards(), number_of_current(),
select() and step() below, which leave the dividers out.
"""
from PySide6.QtCore import QObject, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import QListWidgetItem, QStyledItemDelegate

DEFAULT = {"on": False, "colour": "#3e88ff", "text": "left"}  # until changed in Settings
TEXT_PLACES = ("left", "Left"), ("center", "Centered"), ("right", "Right")  # where the name is, as in Settings
DIVIDER_ROLE = Qt.ItemDataRole.UserRole + 50  # in the list: the divider's name; an item has none
HINT = "Tip: a divider between subcategories can be turned on in Settings, under Appearance"
HINT_SECONDS = 15


class Dividers(QObject):
    """How they look, the same on every page. app.py makes one and gives it to the pages."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.look = dict(DEFAULT)
        self.hinted = False  # the hint is shown once, on whichever page comes first

    def set_look(self, **look):
        if self.look != self.look | look:
            self.look |= look
            self.changed.emit()

    def hint(self):
        """What to say when a subcategory was made: the hint the first time, later "". Not when they are on already."""
        if self.hinted or self.look["on"]:
            return ""
        self.hinted = True
        self.changed.emit()  # remembered
        return HINT

    def save(self):
        return self.look | {"hinted": self.hinted}

    def restore(self, saved):
        """From the settings file; anything missing or unusable keeps its value."""
        if not isinstance(saved, dict):
            return
        for name in ("on", "hinted"):
            if isinstance(saved.get(name), bool):
                if name == "on":
                    self.look["on"] = saved["on"]
                else:
                    self.hinted = saved["hinted"]
        if isinstance(saved.get("colour"), str) and QColor.isValidColorName(saved["colour"]):
            self.look["colour"] = saved["colour"]
        if saved.get("text") in [place for place, _name in TEXT_PLACES]:
            self.look["text"] = saved["text"]

    def groups(self, items, shown, place_of):
        """[(divider's name, its items), ...] for the items of the shown place, which keep their order within a group.
        Those that are not in a subcategory come first, without a name. shown: (category, subcategory, sub-subcategory),
        or None for All. place_of(item) gives an item's own place."""
        above = [name.casefold() for name in shown or () if name]
        if not self.look["on"] or not 0 < len(above) < 3:
            return [("", items)]
        found = {}  # the names below the shown place, whatever their capitals -> (the name to show, the items)
        for item in items:
            place = place_of(item)
            inside = [name.casefold() for name in place[:len(above)]] == above
            names = [name for name in place[len(above):] if name] if inside else []
            found.setdefault(tuple(name.casefold() for name in names), (" › ".join(names), []))[1].append(item)
        return [found[key] for key in sorted(found)]


def add(view, name):
    """A divider at the end of the list. No name, no divider."""
    if name:
        row = QListWidgetItem(view)
        row.setFlags(Qt.ItemFlag.NoItemFlags)  # not selected by the mouse or the arrow keys
        row.setData(DIVIDER_ROLE, name)
        row.setData(Qt.ItemDataRole.AccessibleTextRole, name)


def is_divider(row):
    return row.data(DIVIDER_ROLE) is not None


def cards(view):
    """The list's rows without the dividers."""
    return [row for row in map(view.item, range(view.count())) if not is_divider(row)]


def card_at(view, point):
    """The item at this point, or None, also on a divider."""
    row = view.itemAt(point)
    return row if row is not None and not is_divider(row) else None


def number_of_current(view):
    """Which item is selected, counted without the dividers. -1 for none."""
    row = view.currentItem()
    return -1 if row is None else sum(not is_divider(view.item(number)) for number in range(view.row(row)))


def select(view, number):
    """Select the item with this number, counted without the dividers; the last one when there are fewer."""
    rows = cards(view)
    if rows:
        view.setCurrentItem(rows[max(0, min(number, len(rows) - 1))])


def step(view, direction):
    """Select the next item, or with -1 the one before, round the list."""
    count = len(cards(view))
    if count:
        select(view, (number_of_current(view) + direction) % count)


def draw(painter, room, name, font, look):
    """The name on the left, in the middle or on the right, and a line through the rest of the row."""
    painter.save()
    font = QFont(font)
    font.setBold(True)
    metrics, colour = QFontMetrics(font), QColor(look["colour"])
    text = metrics.elidedText(name, Qt.TextElideMode.ElideRight, room.width() * 3 // 4)  # some of the line always shows
    painter.setFont(font)
    painter.setPen(colour)
    wide = metrics.horizontalAdvance(text)
    free = room.width() - wide
    start = room.left() + {"left": 0, "center": free // 2, "right": free}[look["text"]]
    painter.drawText(QRect(start, room.top(), wide + 2, room.height()), Qt.AlignmentFlag.AlignVCenter, text)
    for left, right in ((room.left(), start - 12), (start + wide + 12, room.right())):  # before and after the name
        if right > left:
            painter.fillRect(QRect(left, room.center().y(), right - left, 2), colour)
    painter.restore()


class DividerDelegate(QStyledItemDelegate):
    """Draws the dividers, and everything else as usual."""

    def __init__(self, view, look):
        """look(): the Dividers' look now."""
        super().__init__(view)
        self.view, self.look = view, look

    def sizeHint(self, option, index):
        if index.data(DIVIDER_ROLE) is None:
            return super().sizeHint(option, index)
        # as wide as the list, so it gets a row of its own. Room for the scroll bar is always kept, as Qt does itself
        room = self.view.maximumViewportSize().width() - self.view.verticalScrollBar().sizeHint().width()
        return QSize(max(60, room - 2 * self.view.spacing() - 4), QFontMetrics(self.view.font()).height() + 14)

    def paint(self, painter, option, index):
        name = index.data(DIVIDER_ROLE)
        if name is None:
            super().paint(painter, option, index)
            return
        draw(painter, option.rect.adjusted(4, 0, -4, 0), name, self.view.font(), self.look())


def preview(look, font, ratio=2):
    """A small sample for the Settings window."""
    room = QRect(0, 0, 94, 28)  # what the window has room for
    picture = QPixmap(round(room.width() * ratio), round(room.height() * ratio))
    picture.setDevicePixelRatio(ratio)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setOpacity(1.0 if look["on"] else 0.4)
    draw(painter, room, "Jungle", font, look)
    painter.end()
    return picture
