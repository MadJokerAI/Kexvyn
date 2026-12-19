"""The viewer's Prompt panel: the positive and the negative prompt of the file shown, each with a Copy button."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from . import theme
from .widgets import copy_text

WIDTH = 320
GREEN, RED = "#4ade80", "#f87171"  # as on the Feed


class PromptText(QPlainTextEdit):
    """Text to read and copy from. Only Ctrl+C and Ctrl+A are its own: the other keys go to the viewer."""
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.SelectAll):
            super().keyPressEvent(event)
        else:
            event.ignore()


class PromptPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self.positive, self.copy_positive = self.part(layout, "Positive", GREEN, 2)
        self.negative, self.copy_negative = self.part(layout, "Negative", RED, 1)
        self.positive.setPlaceholderText("No prompt found in this file")
        self.negative.setPlaceholderText("No negative prompt found in this file")

    def part(self, layout, title, colour, share):
        """A title with its Copy button, and the text under it. share: how much of the height it gets."""
        label = QLabel(title, self)
        label.setStyleSheet(f"color: {theme.color(colour).name()};")
        text = PromptText(self)
        text.setReadOnly(True)
        text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # no blue frame until it is clicked
        copy = QPushButton(self)
        copy.setProperty("copyButton", True)  # looks like the ones on the Gallery page
        copy.setMinimumWidth(26)
        copy.setFixedHeight(22)
        copy.setToolTip(f"Copy the {title.lower()} prompt")
        copy.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
        copy.setAutoDefault(False)
        theme.set_icon(copy, "copy", "#8b93a3")
        copy.clicked.connect(lambda: copy_text(text.toPlainText(), copy))
        row = QHBoxLayout()
        row.addWidget(label, 1)
        row.addWidget(copy)
        layout.addLayout(row)
        layout.addWidget(text, share)
        return text, copy

    def show_prompt(self, positive, negative):
        for view, button, text in ((self.positive, self.copy_positive, positive),
                                   (self.negative, self.copy_negative, negative)):
            if view.toPlainText() != text:
                view.setPlainText(text)
            button.setEnabled(bool(text))
