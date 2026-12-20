"""The find bar (Ctrl+F) on the Metadata and Gallery pages. Layout: the *FindBar frames in main_window.ui."""
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

from . import theme


class FindBar(QObject):
    """The search field with its arrows and count. Says what was typed; the page does the searching."""

    changed = Signal(str)  # the words to find; empty when the bar is closed
    stepped = Signal(int)  # +1 next, -1 previous

    def __init__(self, ui, prefix, toggle, parent=None):
        super().__init__(parent)
        self.bar, self.edit = getattr(ui, f"{prefix}FindBar"), getattr(ui, f"{prefix}FindEdit")
        self.count, self.toggle = getattr(ui, f"{prefix}FindCount"), toggle
        self.edit.textChanged.connect(lambda: self.changed.emit(self.term()))
        self.edit.returnPressed.connect(lambda: self.stepped.emit(1))
        self.edit.installEventFilter(self)
        getattr(ui, f"{prefix}FindNextButton").clicked.connect(lambda: self.stepped.emit(1))
        getattr(ui, f"{prefix}FindPreviousButton").clicked.connect(lambda: self.stepped.emit(-1))
        getattr(ui, f"{prefix}FindCloseButton").clicked.connect(self.close)
        toggle.toggled.connect(lambda on: self.open() if on else self.close())

    def term(self):
        return self.edit.text().strip() if not self.bar.isHidden() else ""

    def open(self):
        self.bar.show()
        self.toggle.blockSignals(True)
        self.toggle.setChecked(True)
        self.toggle.blockSignals(False)
        self.edit.setFocus()
        self.edit.selectAll()
        self.changed.emit(self.term())

    def close(self):
        if self.bar.isHidden():
            return
        self.bar.hide()
        self.toggle.blockSignals(True)
        self.toggle.setChecked(False)
        self.toggle.blockSignals(False)
        self.changed.emit("")  # the words stay in the field for next time

    def show_count(self, text, found):
        self.count.setText(text)
        missing = bool(self.term()) and not found
        if self.edit.property("noMatch") != missing:
            self.edit.setProperty("noMatch", missing)
            self.edit.style().unpolish(self.edit)
            self.edit.style().polish(self.edit)

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.close()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.stepped.emit(-1)
                return True
        return False


class TextFinder:
    """Highlights every match in some text boxes and steps through them, box after box."""

    def __init__(self, views, sheet=None):
        """sheet: a SettingsSheet whose list is one of the views. It is searched while closed too, and opens at a match."""
        self.views, self.matches, self.index, self.sheet = views, [], -1, sheet

    def search(self, term):
        self.matches = []
        for view in self.views:
            shown = self.sheet if self.sheet and view is self.sheet.view else view
            if not term or not shown.isVisibleTo(shown.window()):  # a hidden box has nothing to show
                continue
            document, cursor = view.document(), QTextCursor(view.document())
            while True:
                cursor = document.find(term, cursor)  # upper and lower case alike
                if cursor.isNull():
                    break
                self.matches.append((view, QTextCursor(cursor)))
        self.index = 0 if self.matches else -1
        self.paint()
        return len(self.matches)

    def step(self, direction):
        if self.matches:
            self.index = (self.index + direction) % len(self.matches)
            self.paint()

    def go_to(self, index):
        if self.matches:
            self.index = index % len(self.matches)
            self.paint()

    def position(self):
        """("Match 3 of 12", found) for the find bar."""
        if not self.matches:
            return "No matches", False
        return f"Match {self.index + 1} of {len(self.matches)}", True

    def paint(self):
        every, current = QTextCharFormat(), QTextCharFormat()
        every.setBackground(theme.color("#854d0e"))
        current.setBackground(QColor("#f59e0b"))
        current.setForeground(QColor("#111827"))
        for view in self.views:
            marks = []
            for i, (owner, cursor) in enumerate(self.matches):
                if owner is view:
                    mark = QTextEdit.ExtraSelection()
                    mark.cursor, mark.format = cursor, current if i == self.index else every
                    marks.append(mark)
            view.setExtraSelections(marks)
        if self.sheet:
            self.sheet.show_match(self.matches[self.index][0] if self.index >= 0 else None)
        if self.index >= 0:
            view, cursor = self.matches[self.index]
            spot = QTextCursor(cursor)
            spot.clearSelection()
            view.setTextCursor(spot)
            view.ensureCursorVisible()
