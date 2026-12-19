"""A small window with the prompts stored in a picture or clip, to select and copy from while writing on the Prompts page.

It stays above Kexvyn's window without blocking it, and closes only with its own X (or when Kexvyn closes).
"""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget

from . import theme
from .prompt_panel import GREEN, RED, copy_button
from .widgets import copy_text


class PromptWindow(QWidget):
    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window)  # a window of its own; having a parent keeps it above that one
        self.setObjectName("promptWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet("QWidget#promptWindow { background: %s; } QPlainTextEdit { padding: 6px 8px; }"
                           % theme.color("#13151a").name())
        self.setMinimumSize(300, 260)
        self.resize(420, 460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)
        self.positive, self.copy_positive = self.part(layout, "Positive", GREEN, 2)
        self.negative, self.copy_negative = self.part(layout, "Negative", RED, 1)

    def part(self, layout, title, colour, share):
        """A title with its Copy button, and the text under it. share: how much of the height it gets."""
        label = QLabel(title, self)
        label.setStyleSheet(f"color: {theme.color(colour).name()}; font-weight: bold;")
        text = QPlainTextEdit(self)
        text.setReadOnly(True)
        text.setPlaceholderText(f"No {title.lower()} prompt in this file")
        copy = copy_button(self, f"Copy the whole {title.lower()} prompt. To copy a part, select it and press Ctrl+C")
        copy.clicked.connect(lambda: copy_text(text.toPlainText(), copy))
        row = QHBoxLayout()
        row.addWidget(label, 1)
        row.addWidget(copy)
        layout.addLayout(row)
        layout.addWidget(text, share)
        return text, copy

    def show_prompts(self, path, positive, negative):
        self.setWindowTitle(f"Prompts in {Path(path).name}")
        for box, button, text in ((self.positive, self.copy_positive, positive), (self.negative, self.copy_negative, negative)):
            box.setPlainText(text)
            button.setEnabled(bool(text))
        self.showNormal()  # also when it was minimised
        self.raise_()
        self.activateWindow()
