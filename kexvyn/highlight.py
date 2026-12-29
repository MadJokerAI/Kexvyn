"""Marks what is searched for in the texts of the Notes, Prompts, Projects and Gallery pages.

A text box can colour just the words. A one-line field, a button and a table cell can't, so the whole of it is
coloured when a word is in it."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

from . import theme
from .civitai import names

COLOUR = "#854d0e"  # the same as the find bar's matches


def has(words, text):
    text = text.lower()
    return any(word.lower() in text for word in words)


def boxes(words, *views):
    """Colour every word in these text boxes. A box not being typed in scrolls to the first one. No words: none."""
    for view in views:
        look = QTextCharFormat()
        look.setBackground(theme.color(COLOUR))
        marks = []
        for word in words:
            cursor = view.document().find(word)  # upper and lower case alike
            while not cursor.isNull():
                mark = QTextEdit.ExtraSelection()
                mark.cursor, mark.format = cursor, look
                marks.append(mark)
                cursor = view.document().find(word, cursor)
        view.setExtraSelections(marks)
        if marks and not view.hasFocus():
            first = QTextCursor(view.document())
            first.setPosition(min(mark.cursor.selectionStart() for mark in marks))
            view.setTextCursor(first)
            view.ensureCursorVisible()


def widget(widget, found):
    """Colour a one-line field or a button, or take the colour off. The colour is in main_window.ui."""
    if bool(widget.property("found")) != found:
        widget.setProperty("found", found)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def cells(words, table):
    table.blockSignals(True)  # a new colour isn't typing
    for row in range(table.rowCount()):
        for column in range(table.columnCount()):
            item = table.item(row, column)
            if item:
                item.setData(Qt.ItemDataRole.BackgroundRole,
                             theme.color(COLOUR) if has(words, names.named(item.text())) else None)
    table.blockSignals(False)
