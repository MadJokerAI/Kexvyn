"""The window for a new subcategory or sub-subcategory: its name, and which other categories should get the same one.

It only asks. The Gallery and the pages with a category list (category_list.py) make them.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from . import theme
from .gallery import NO_CATEGORY, same

TICKED, NOT_TICKED = Qt.CheckState.Checked, Qt.CheckState.Unchecked
PLACE_ROLE = Qt.ItemDataRole.UserRole
STYLE = """QTreeWidget::item { padding: 5px 4px; }
QTreeWidget::indicator { width: 14px; height: 14px; border: 1px solid #8b93a3; border-radius: 4px; background: #13151a; }
QTreeWidget::indicator:indeterminate { border: 1px solid #93c5fd; background: #1e3a8a; }
QTreeWidget::indicator:checked { border: 1px solid #93c5fd; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 #ffffff, stop:0.45 #ffffff, stop:0.55 #3b82f6, stop:1 #3b82f6); }"""


def other_places(names, *above):
    """The other places on the same level as this one, (category,) or (category, subcategory), that can get the same new
    name. names: {category: names of its subcategories}, in the order to show them."""
    places = [(category,) for category in names] if len(above) == 1 else \
        [(category, sub) for category, subs in names.items() for sub in subs]
    return [place for place in places if not same(place[0], NO_CATEGORY)
            and not all(same(name, own) for name, own in zip(place, above))]


def made(name, count):
    """What to say when it was made. count: in how many places it is now; some may have had it already."""
    return f"“{name[:30]}” is now in {count} places" if count > 1 else f"Made “{name[:30]}”"


def taken_back(name, gone, kept):
    """What to say when Undo took it away again. gone: the places. kept: in how many it is in use by now, so it stays."""
    if kept:
        return f"“{name[:30]}” is kept in {kept} place{'s' * (kept > 1)}, as something is in it now"
    return f"Took “{name[:30]}” away again" if gone else f"“{name[:30]}” was gone already"


class SubcategoryWindow(QDialog):
    def __init__(self, parent, title, above, others):
        """above: where it is made anyway, (category,) or (category, subcategory). others: from other_places()."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(420, 480)
        self.setStyleSheet(STYLE)
        theme.restyle(self)  # the colours above are the dark ones
        self.name = QLineEdit(self)
        self.name.setMinimumHeight(34)
        self.name.setMaxLength(100)
        self.name.textChanged.connect(self.show_state)
        where = QLabel(f"It is made in {' › '.join(above)}. Tick the others that should get the same one:", self)
        where.setTextFormat(Qt.TextFormat.PlainText)
        where.setWordWrap(True)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(len(above) > 1)
        self.fill(others)
        self.state_before = None
        self.tree.itemPressed.connect(self.remember_state)
        self.tree.itemClicked.connect(self.tick_row)
        self.tree.itemChanged.connect(self.show_state)
        self.all_button = QPushButton("Tick all", self)
        self.all_button.clicked.connect(self.tick_all)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self.reject)
        self.make_button = QPushButton("Create", self)
        self.make_button.setProperty("primary", True)
        self.make_button.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        for button in (self.all_button, self.cancel_button, self.make_button):
            button.setMinimumSize(100, 34)
            button.setAutoDefault(False)
            bottom.addWidget(button)
        bottom.insertStretch(1, 1)
        self.make_button.setDefault(True)  # Enter
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        for widget in (QLabel("Name", self), self.name, where):
            layout.addWidget(widget)
        layout.addWidget(self.tree, 1)
        layout.addLayout(bottom)
        self.show_state()
        self.name.setFocus()

    def fill(self, others):
        """A row to tick for each place. Subcategories are under their category, and ticking that one ticks all of them."""
        self.rows, categories = [], {}
        for place in others:
            above = self.tree
            if len(place) > 1:
                if place[0] not in categories:
                    categories[place[0]] = QTreeWidgetItem(self.tree, [place[0]])
                    categories[place[0]].setFlags(categories[place[0]].flags() | Qt.ItemFlag.ItemIsAutoTristate)
                above = categories[place[0]]
            row = QTreeWidgetItem(above, [place[-1]])
            row.setData(0, PLACE_ROLE, place)
            row.setCheckState(0, NOT_TICKED)
            self.rows.append(row)
        self.tree.expandAll()

    def remember_state(self, row):
        self.state_before = row.checkState(0)

    def tick_row(self, row):
        """A click on the name ticks it too. A click on the box has done it already."""
        if row.checkState(0) == self.state_before:
            row.setCheckState(0, NOT_TICKED if self.state_before == TICKED else TICKED)

    def all_ticked(self):
        return all(row.checkState(0) == TICKED for row in self.rows)

    def tick_all(self):
        state = NOT_TICKED if self.all_ticked() else TICKED
        for row in self.rows:
            row.setCheckState(0, state)

    def show_state(self, *_):
        self.all_button.setText("Tick none" if self.all_ticked() else "Tick all")
        self.make_button.setEnabled(bool(self.name.text().strip()))

    def answer(self):
        """The name, and the other places that were ticked."""
        return self.name.text().strip(), [tuple(row.data(0, PLACE_ROLE)) for row in self.rows if row.checkState(0) == TICKED]


def ask(parent, title, above, others):
    """The name and the ticked places, or ("", []) when Cancel was picked."""
    window = SubcategoryWindow(parent, title, above, others)
    answer = window.answer() if window.exec() == QDialog.DialogCode.Accepted else ("", [])
    window.deleteLater()
    return answer
