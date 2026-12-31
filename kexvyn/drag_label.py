"""What follows the mouse while something is dragged: a small label with its name. A thumbnail there covered the categories
it is dragged onto. The Gallery and the Feed start their own drags; CardDrag does it for the cards of the other pages."""
from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt
from PySide6.QtGui import QDrag, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QListView

from . import dividers, theme

WIDEST = 200  # pixels: a longer name is cut in the middle, so the ending of a file stays
ASIDE = QPoint(16, 20)  # how far the label is from the tip of the mouse pointer, so what it points at can be seen


def draw_label(text, view):
    """The label as a picture, with an empty part at the top and the left where the pointer is."""
    font = QFont(view.font())
    letters = QFontMetrics(font)
    text = letters.elidedText(" ".join(str(text).split()), Qt.TextElideMode.ElideMiddle, WIDEST)
    wide, high = letters.horizontalAdvance(text) + 20, letters.height() + 8
    sharp = view.devicePixelRatioF()  # on a screen set to 150% the picture has 1.5 times the pixels
    picture = QPixmap(round((ASIDE.x() + wide) * sharp), round((ASIDE.y() + high) * sharp))
    picture.setDevicePixelRatio(sharp)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setFont(font)
    box = QRectF(ASIDE.x() + 0.5, ASIDE.y() + 0.5, wide - 1, high - 1)
    painter.setPen(QPen(theme.color("#3b82f6"), 1))
    painter.setBrush(theme.color("#2a2e37"))
    painter.drawRoundedRect(box, 6, 6)
    painter.setPen(theme.color("#e8eaf0"))
    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return picture


def put_label(drag, text, view):
    """Show this text at the mouse during a drag that starts in view."""
    drag.setPixmap(draw_label(text, view))
    drag.setHotSpot(QPoint(0, 0))  # the picture's corner is at the pointer, and the label is inside it


class CardDrag(QObject):
    """Drags the cards of a list, for example onto a category. Qt can do that itself, but then the whole card follows the
    mouse. name: gives the name of the selected card."""
    def __init__(self, view, name):
        super().__init__(view)
        self.view, self.name = view, name
        self.pressed = None  # where the mouse was pressed on a card
        view.setDragDropMode(QListView.DragDropMode.NoDragDrop)  # or Qt would start its own
        view.viewport().installEventFilter(self)

    def eventFilter(self, _watched, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            point = event.position().toPoint()
            on_card = event.button() == Qt.MouseButton.LeftButton and dividers.card_at(self.view, point) is not None
            self.pressed = point if on_card else None
        elif kind == QEvent.Type.MouseButtonRelease:
            self.pressed = None
        elif kind == QEvent.Type.MouseMove and self.pressed is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.position().toPoint() - self.pressed).manhattanLength() >= QApplication.startDragDistance():
                card = dividers.card_at(self.view, self.pressed)
                self.pressed = None
                if card is not None:
                    self.start(card)
            return True  # or Qt would select the cards the mouse passes
        return False

    def start(self, card):
        drag = QDrag(self.view)
        drag.setMimeData(self.view.model().mimeData([self.view.indexFromItem(card)]))  # what Qt puts in its own drags
        put_label(drag, self.name(), self.view)
        drag.exec(Qt.DropAction.CopyAction)
