"""The small windows of + Note and + Prompt (viewer, Feed and Gallery), and + To item (Feed): where should the file go?

They show the file, with Save and Cancel. NoteWindow: a new note, with a title and a text, or one of the saved notes.
CategoryWindow: the category of a new prompt, or of one to move, on three levels. StoryboardWindow: a new storyboard's name,
category and kind of images. ItemWindow: an item of the gallery. They only ask; the rest is
done by notes_page.py, prompts_page.py and feed_page.py, and only when Save is chosen.
"""
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QSizePolicy, QVBoxLayout)

from . import notes, theme
from .gallery import Gallery, place_of
from .gallery_page import Task
from .category_list import NONE, inside, known
from .widgets import ClickOpens

PICTURE = QSize(150, 150)
ITEM_PICTURE = QSize(96, 60)
STYLE = """QComboBox { combobox-popup: 0; padding: 4px 10px; }
QComboBox:hover { background: #363b46; }
QComboBox QAbstractItemView { padding: 4px; outline: none; }
QComboBox QAbstractItemView::item { color: #e8eaf0; padding: 6px 8px; border-radius: 6px; }
QComboBox QAbstractItemView::item:selected { background: #2563eb; color: #ffffff; }
QLabel#addPicture { background: #2a2e37; border-radius: 8px; }
QPushButton#saveButton { background: #3b82f6; color: #ffffff; font-weight: bold; }"""


class AddWindow(QDialog):
    """What both have: the file on the left, room for the question on the right (self.right), Cancel and Save."""

    def __init__(self, paths, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setStyleSheet(STYLE)
        theme.restyle(self)  # the colours above are the dark ones
        first = Path(paths[0]) if paths else None  # a prompt to move may have no files: then only the question is there
        self.picture = QLabel(self)
        self.picture.setObjectName("addPicture")
        self.picture.setFixedSize(PICTURE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        more = f"\nand {len(paths) - 1} more" if len(paths) > 1 else ""
        name = QLabel(self)
        name.setText(name.fontMetrics().elidedText(first.name if first else "", Qt.TextElideMode.ElideMiddle, PICTURE.width()) + more)
        name.setToolTip("\n".join(Path(path).name for path in paths[:20]))
        name.setProperty("muted", True)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton("Save", self)
        self.save_button.setObjectName("saveButton")
        self.save_button.setToolTip("Save (Ctrl+Enter)")
        self.save_button.clicked.connect(self.accept)
        for button in (self.cancel_button, self.save_button):
            button.setMinimumSize(100, 34)
            button.setAutoDefault(False)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self.accept)

        left = QVBoxLayout()
        left.addWidget(self.picture)
        left.addWidget(name)
        left.addStretch(1)
        self.right = QVBoxLayout()
        self.right.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(14)
        if first:
            top.addLayout(left)
        else:
            self.picture.hide()
            name.hide()
        top.addLayout(self.right, 1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.cancel_button)
        bottom.addWidget(self.save_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addLayout(top, 1)
        layout.addLayout(bottom)

        def small_picture():
            """In the background: finding a frame in a clip takes a moment."""
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                made = Path(folder) / "small.jpg"
                return QImage(str(made)) if first and notes.make_thumb(first, made) else QImage()
        self.task = Task(small_picture, self)
        self.task.done.connect(self.show_picture)
        self.task.start()

    def add_dropdown(self, text):
        """A dropdown with a line of text above it, at the top of the right side."""
        combo = QComboBox(self)
        combo.setMinimumHeight(32)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)  # a long name is cut
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.right.addWidget(QLabel(text, self))
        self.right.addWidget(combo)
        return combo

    def show_picture(self, task):
        if task.result is not None and not task.result.isNull():
            ratio = self.devicePixelRatioF()
            picture = QPixmap.fromImage(task.result.scaled(
                PICTURE * ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            picture.setDevicePixelRatio(ratio)
            self.picture.setPixmap(picture)

    def ask(self):
        """Show the window and wait. Returns the answer (see each window), or None when it was cancelled."""
        accepted = self.exec()
        self.task.wait()
        self.deleteLater()
        return self.answer() if accepted else None


class NoteWindow(AddWindow):
    """saved: the notes there are, as (name, folder). The answer: (folder, "", "") for one of them, or
    (None, title, text) for a new note."""

    def __init__(self, paths, parent, saved):
        super().__init__(paths, parent, "Add to note")
        self.resize(560, 370)
        self.choice = self.add_dropdown("Add to")
        self.choice.addItem("New note", None)
        for name, folder in saved:
            self.choice.addItem(name, str(folder))
            self.choice.setItemData(self.choice.count() - 1, name, Qt.ItemDataRole.ToolTipRole)
        self.title = QLineEdit(self)
        self.title.setPlaceholderText("Title")
        self.text = QPlainTextEdit(self)
        self.text.setPlaceholderText("Write your notes here, or leave it empty")
        self.text.setTabChangesFocus(True)
        self.title.returnPressed.connect(self.text.setFocus)  # Enter goes on to the text
        self.kept = QLabel("A copy is added to this note. Its title and text stay as they are.", self)
        self.kept.setProperty("muted", True)
        self.kept.setWordWrap(True)
        self.right.addWidget(self.title)
        self.right.addWidget(self.text, 1)
        self.right.addWidget(self.kept)
        self.right.addStretch(0)
        self.choice.currentIndexChanged.connect(self.show_choice)
        self.show_choice()
        self.title.setFocus()

    def show_choice(self, *_):
        new = self.choice.currentData() is None
        self.title.setVisible(new)
        self.text.setVisible(new)
        self.kept.setVisible(not new)

    def answer(self):
        folder = self.choice.currentData()
        return (folder, "", "") if folder else (None, self.title.text().strip(), self.text.toPlainText())


class CategoryWindow(AddWindow):
    """names: the categories, as category_list.categories() gives them; suggested: the place chosen at first. The answer: a
    place (category, subcategory, sub-subcategory). They can be new names, or "" for none."""

    def __init__(self, paths, parent, names, suggested=("", "", ""), title="Save as a prompt"):
        super().__init__(paths, parent, title)
        self.resize(480, 350)
        self.names = names
        self.choice, self.sub_choice, self.third_choice = self.choices = [
            self.add_dropdown(text) for text in ("Category", "Subcategory", "Sub-subcategory")]
        for level, combo in enumerate(self.choices):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.lineEdit().returnPressed.connect(self.accept)
            ClickOpens(combo)
            self.show_names(level)
            combo.setCurrentText(suggested[level] or NONE[level])
            if level < 2:
                combo.currentTextChanged.connect(lambda _text, below=level + 1: self.show_names(below))
        hint = QLabel("Pick one, or type the name of a new one.", self)
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        self.right.addWidget(hint)
        self.right.addStretch(1)
        self.choice.setFocus()
        self.choice.lineEdit().selectAll()  # so typing replaces it

    def show_names(self, level):
        """Fill the dropdown of this level with what is inside the ones above it. Without those there is nothing."""
        combo, above = self.choices[level], self.picked(level)
        combo.clear()
        combo.addItems([NONE[level], *(inside(self.names, *above) if len(above) == level else ())])
        combo.setEnabled(len(above) == level)

    def picked(self, levels):
        """The names chosen on the first so many levels, in the spelling they have already. It stops at the first that
        is none."""
        found = []
        for combo, none in zip(self.choices[:levels], NONE):
            name = combo.currentText().strip()
            if not name or known([none], name):
                break
            found.append(known(inside(self.names, *found), name) or name)
        return found

    def answer(self):
        return tuple(self.picked(3) + ["", "", ""])[:3]


class StoryboardWindow(CategoryWindow):
    """+ Storyboard. The answer: (name, place, True for copies of the images or False for linked ones)."""

    def __init__(self, parent, names, suggested=("", "", "")):
        super().__init__([], parent, names, suggested, "New storyboard")
        self.resize(480, 480)
        self.save_button.setText("Create")
        self.save_button.setToolTip("Create (Ctrl+Enter)")
        self.name = QLineEdit(self)
        self.name.setMaxLength(100)
        self.name.setMinimumHeight(32)
        self.name.returnPressed.connect(self.accept)
        self.right.insertWidget(0, QLabel("Name", self))
        self.right.insertWidget(1, self.name)
        self.kind = self.add_dropdown("Images")
        self.kind.addItem("Keep own copies", True)
        self.kind.addItem("Link to my files", False)
        self.about = QLabel(self)
        self.about.setProperty("muted", True)
        self.about.setWordWrap(True)
        self.right.addWidget(self.about)
        self.kind.currentIndexChanged.connect(self.show_kind)
        self.show_kind()
        self.name.setFocus()

    def show_kind(self, *_):
        self.about.setText("The images are copied into the storyboard, so your own can be moved or deleted."
                           if self.kind.currentData() else
                           "The images stay where they are and take no extra room, but they are missing here if you move them.")

    def answer(self):
        return self.name.text().strip(), super().answer(), self.kind.currentData()


class ItemWindow(AddWindow):
    """items: the gallery's list, kept in the folder root; selected: the id of the one chosen at first. The answer: the item."""

    def __init__(self, paths, parent, items, root, selected=None):
        super().__init__(paths, parent, "Add to an item in the Gallery")
        self.resize(640, 520)
        self.gallery = Gallery(root)
        self.save_button.setText("Add")
        self.save_button.setToolTip("Add (Ctrl+Enter)")
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("Search by number, title, file name or category")
        self.search.setClearButtonEnabled(True)
        self.list = QListWidget(self)
        self.list.setIconSize(ITEM_PICTURE)
        self.list.setUniformItemSizes(True)  # quicker with many items
        self.waiting = []  # rows that have no picture yet
        blank = QPixmap(ITEM_PICTURE)
        blank.fill(Qt.GlobalColor.transparent)
        for item in reversed(items):  # the last saved first
            title = " ".join(str(item.get("title") or "").split())
            place = " / ".join(filter(None, place_of(item)))
            row = QListWidgetItem(QIcon(blank), f"{item['id']}{f'  {title}' if title else ''}\n{item.get('file') or ''}\n{place}",
                                  self.list)
            row.setData(Qt.ItemDataRole.UserRole, item)
            self.waiting.append(row)
            if item["id"] == selected:
                self.list.setCurrentItem(row)
        if self.list.currentItem() is None:
            self.list.setCurrentRow(0)
        self.waiting.reverse()
        hint = QLabel("Copies are added to the item, beside its other versions. The files here stay as they are.", self)
        hint.setProperty("muted", True)
        hint.setWordWrap(True)
        self.right.addWidget(self.search)
        self.right.addWidget(self.list, 1)
        self.right.addWidget(hint)
        self.search.textChanged.connect(self.show_matches)
        self.search.returnPressed.connect(self.accept)
        self.list.currentItemChanged.connect(lambda *_: self.show_button())
        self.list.itemDoubleClicked.connect(lambda _row: self.accept())
        self.picture_timer = QTimer(self, interval=0)
        self.picture_timer.timeout.connect(self.load_some_pictures)
        self.picture_timer.start()
        self.search.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        self.list.scrollToItem(self.list.currentItem())

    def load_some_pictures(self):
        """A few at a time, so a big gallery opens at once."""
        for _ in range(4):
            if not self.waiting:
                self.picture_timer.stop()
                return
            row, ratio = self.waiting.pop(), self.devicePixelRatioF()
            image = QImage(str(self.gallery.thumbs(row.data(Qt.ItemDataRole.UserRole))[0]))
            if not image.isNull():
                picture = QPixmap.fromImage(image.scaled(ITEM_PICTURE * ratio, Qt.AspectRatioMode.KeepAspectRatio,
                                                         Qt.TransformationMode.SmoothTransformation))
                picture.setDevicePixelRatio(ratio)
                row.setIcon(QIcon(picture))

    def show_matches(self):
        """Only the items that have every word that was typed."""
        words = self.search.text().casefold().split()
        rows = [self.list.item(i) for i in range(self.list.count())]
        for row in rows:
            row.setHidden(not all(word in row.text().casefold() for word in words))
        current = self.list.currentItem()
        if current is None or current.isHidden():
            self.list.setCurrentItem(next((row for row in rows if not row.isHidden()), None))
        self.show_button()

    def show_button(self):
        self.save_button.setEnabled(self.answer() is not None)

    def accept(self):
        if self.answer() is not None:  # nothing found: there is nothing to add to
            super().accept()

    def answer(self):
        row = self.list.currentItem()
        return row.data(Qt.ItemDataRole.UserRole) if row and not row.isHidden() else None
