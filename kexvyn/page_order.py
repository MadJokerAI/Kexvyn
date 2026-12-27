"""The order of the page buttons at the top, and the list in Settings (Appearance) that changes it.

An order is a list of the pages' names as in app.py's PAGE_BUTTONS, whose own order is the default one.
"""
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QListWidgetItem, QWidget

NAME_ROLE = Qt.ItemDataRole.UserRole  # in the list: the page's name
EDGES = 10  # pixels: the list's own edges, above and below its rows


def tidy(saved, default):
    """The saved order with every page once. Unknown names are left out, and a page it doesn't have, such as one that
    came with a later version, goes after the page it follows in the default order."""
    order = [name for name in dict.fromkeys(name for name in saved if isinstance(name, str)) if name in default] \
        if isinstance(saved, list) else []
    for number, name in enumerate(default):
        if name not in order:
            order.insert(order.index(default[number - 1]) + 1 if number else 0, name)
    return order


def put_in_order(layout, buttons):
    """Move the buttons to the front of their row, in this order. The Tab key follows it."""
    for place, button in enumerate(buttons):
        layout.insertWidget(place, button)  # it leaves its old place by itself
    for button, following in zip(buttons, buttons[1:]):
        QWidget.setTabOrder(button, following)


class OrderList(QObject):
    """The list in Settings: drag a page, or use the buttons beside it."""
    changed = Signal(list)  # the new order

    def __init__(self, dialog, default, texts):
        super().__init__(dialog)
        self.dialog, self.list = dialog, dialog.pageOrderList
        self.default, self.texts = default, texts  # texts: page name -> what its button says
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.model().rowsMoved.connect(self.tell)
        self.list.currentRowChanged.connect(self.show_buttons)
        dialog.pageUpButton.clicked.connect(lambda: self.move(-1))
        dialog.pageDownButton.clicked.connect(lambda: self.move(1))
        dialog.pageOrderDefaultButton.clicked.connect(self.use_default)

    def order(self):
        return [self.list.item(row).data(NAME_ROLE) for row in range(self.list.count())]

    def show(self, order, selected=0):
        self.list.blockSignals(True)
        self.list.clear()
        for name in order:
            item = QListWidgetItem(self.texts[name])
            item.setData(NAME_ROLE, name)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)  # dropped between pages, never onto one
            self.list.addItem(item)
        self.list.setCurrentRow(selected)
        self.list.blockSignals(False)
        self.fit()
        self.show_buttons()

    def fit(self):
        """Tall enough for every page: the rows are a little higher on Mac and Linux. Never lower than in the layout file."""
        self.list.ensurePolished()  # so the rows have the height they are drawn with
        rows = sum(self.list.sizeHintForRow(row) for row in range(self.list.count()))
        self.list.setFixedHeight(max(self.list.minimumHeight(), rows + EDGES))

    def show_buttons(self, *_):
        row = self.list.currentRow()
        self.dialog.pageUpButton.setEnabled(row > 0)
        self.dialog.pageDownButton.setEnabled(0 <= row < self.list.count() - 1)
        self.dialog.pageOrderDefaultButton.setEnabled(self.order() != self.default)

    def tell(self, *_):
        self.show_buttons()
        self.changed.emit(self.order())

    def move(self, step):
        row, order = self.list.currentRow(), self.order()
        order.insert(row + step, order.pop(row))
        self.show(order, row + step)
        self.tell()

    def use_default(self):
        self.show(self.default)
        self.tell()
