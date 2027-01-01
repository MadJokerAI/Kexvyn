"""The colours an item in the Gallery can be marked with. An item keeps the name on the left ("red") in gallery.json and in
its info.json, so a colour can be changed here without touching anyone's gallery."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

MARKS = {"red": "#ef4444", "orange": "#f97316", "yellow": "#facc15", "green": "#22c55e", "turquoise": "#22d3ee",
         "blue": "#3b82f6", "purple": "#8b5cf6", "pink": "#f472b6", "gray": "#9ca3af", "white": "#ffffff"}
BEFORE = {"brown": "white"}  # brown looked too much like orange: what was marked with it is white now


def mark_of(item):
    """The item's colour, as it is called in MARKS, or "" without one (also for one this version doesn't know)."""
    mark = item.get("mark")
    mark = BEFORE.get(mark, mark) if isinstance(mark, str) else ""
    return mark if mark in MARKS else ""


def draw_dot(painter, x, y, size, mark, line):
    """A dot in the mark's colour. mark: a name in MARKS, or a colour itself ("#2563eb"). Its dark edge, line wide, keeps it visible on every picture."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#13151a"), line))
    painter.setBrush(QColor(MARKS.get(mark, mark)))
    painter.drawEllipse(QRectF(x + line / 2, y + line / 2, size - line, size - line))


def dot_icon(mark, checked=False):
    """The dot for the category list and the menu. checked: with a tick in it."""
    ratio, side = 3, 16  # drawn three times as large, so it is sharp on every screen
    picture = QPixmap(side * ratio, side * ratio)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    draw_dot(painter, ratio, ratio, (side - 2) * ratio, mark, ratio)
    if checked:
        painter.setPen(QPen(QColor("#13151a"), 2 * ratio, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for start, end in (((5, 8.2), (7.2, 10.4)), ((7.2, 10.4), (11.2, 5.8))):
            painter.drawLine(*(round(at * ratio) for at in (*start, *end)))
    painter.end()
    picture.setDevicePixelRatio(ratio)
    icon = QIcon(picture)
    icon.addPixmap(picture, QIcon.Mode.Selected)  # or Qt would tint it blue on the selected row
    return icon
