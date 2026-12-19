"""The small window that lists the viewer's keys, opened by its ? button (or the ? or F1 key).

A key added to the viewer (Viewer.keys or keyPressEvent) goes in the list here too; a test checks that none is missing.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from . import theme
from .gallery import TRASH_NAME

FILES = ("Files", [
    ("←  →", "Previous and next file. The mouse wheel does the same"),
    ("Page Up  Page Down", "Previous and next file"),
    ("Home  End", "First and last file"),
    ("Space", "Next file, when a picture is shown"),
])
FEED_ONLY = [  # the Gallery and the Notes page have their own Remove
    ("Delete", f"Move the file to the {TRASH_NAME}"),
    ("Ctrl+Z", "Put the last deleted file back"),
]
LOOKING = ("Looking", [
    ("+  −", "Zoom in and out. Ctrl and the mouse wheel do the same"),
    ("1", "Real size, 100%"),
    ("0", "Fit to the window"),
    ("Drag", "Zoomed in: look around. Otherwise: drag the file to another program"),
    ("F", "Full screen on and off. A double-click does the same"),
    ("P", "Show the prompt and settings"),
    ("Esc", "Leave full screen, or close the viewer"),
    ("?  F1", "This list"),
])
CLIPS = ("Clips", [
    ("Space", "Pause and play. A click on the clip does the same"),
    ("M", "Sound on and off"),
])
EDITING = ("Editing a picture", [
    ("Ctrl+S", "Save"),
    ("Ctrl+Shift+S", "Save as…"),
    ("Ctrl+Z  Ctrl+Y", "Undo and redo"),
    ("[  ]", "Smaller and larger brush"),
    ("Alt+click", "Clone: choose where to copy from"),
    ("Enter", "Apply the crop"),
    ("Esc", "Cancel the crop, or put the brush away"),
])


class KeysWindow(QDialog):
    def __init__(self, parent, kept=False):
        """kept: the viewer shows files of the Gallery or a note, where Delete and its Undo don't work."""
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Keys in the viewer")
        columns = QHBoxLayout()
        columns.setSpacing(32)
        files = FILES if kept else (FILES[0], FILES[1] + FEED_ONLY)
        for sections in ((files, EDITING), (LOOKING, CLIPS)):
            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(7)
            grid.setColumnStretch(1, 1)
            for title, rows in sections:
                heading = QLabel(title, self)
                heading.setStyleSheet("font-weight: bold;")
                if grid.rowCount() > 1:
                    grid.setRowMinimumHeight(grid.rowCount(), 8)  # a little air above the second heading
                grid.addWidget(heading, grid.rowCount() + 1, 0, 1, 2)
                for keys, what in rows:
                    key = QLabel(keys, self)
                    key.setStyleSheet(f"background: {theme.color('#2a2e37').name()}; border-radius: 6px; padding: 3px 8px;")
                    key.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    text = QLabel(what, self)
                    text.setWordWrap(True)
                    text.setFixedWidth(240)
                    text.ensurePolished()
                    text.setMinimumHeight(text.heightForWidth(240))  # or the second line can be cut off
                    row = grid.rowCount()
                    grid.addWidget(key, row, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                    grid.addWidget(text, row, 1, Qt.AlignmentFlag.AlignVCenter)
            grid.setRowStretch(grid.rowCount(), 1)
            columns.addLayout(grid)
        self.close_button = QPushButton("Close", self)
        self.close_button.setMinimumSize(100, 34)
        self.close_button.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)
        layout.addLayout(columns)
        layout.addLayout(bottom)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Question, Qt.Key.Key_F1):
            self.accept()  # the key that opened it closes it too
        else:
            super().keyPressEvent(event)  # Esc and Enter
