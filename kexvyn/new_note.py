"""The small window for a new note, opened by New note in the Add to note menu (viewer, Feed and Gallery).

It asks for a title and a text, which may both be empty, and shows the file that goes in the note.
The note itself is made by notes_page.py, only when Save is chosen.
"""
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout

from . import notes, theme
from .gallery_page import Task

PICTURE = QSize(150, 150)


class NewNoteWindow(QDialog):
    def __init__(self, paths, parent):
        super().__init__(parent)
        self.setWindowTitle("New note")
        self.resize(560, 320)
        first = Path(paths[0])
        self.picture = QLabel(self)
        self.picture.setFixedSize(PICTURE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setStyleSheet(f"background: {theme.color('#2a2e37').name()}; border-radius: 8px;")
        more = f"\nand {len(paths) - 1} more" if len(paths) > 1 else ""
        name = QLabel(self)
        name.setText(name.fontMetrics().elidedText(first.name, Qt.TextElideMode.ElideMiddle, PICTURE.width()) + more)
        name.setToolTip("\n".join(Path(path).name for path in paths[:20]))
        name.setProperty("muted", True)
        self.title = QLineEdit(self)
        self.title.setPlaceholderText("Title")
        self.text = QPlainTextEdit(self)
        self.text.setPlaceholderText("Write your notes here, or leave it empty")
        self.text.setTabChangesFocus(True)
        self.title.returnPressed.connect(self.text.setFocus)  # Enter goes on to the text
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton("Save", self)
        self.save_button.setToolTip("Make the note (Ctrl+Enter)")
        self.save_button.setStyleSheet("background: #3b82f6; color: #ffffff; font-weight: bold;")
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
        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(self.title)
        right.addWidget(self.text, 1)
        top = QHBoxLayout()
        top.setSpacing(14)
        top.addLayout(left)
        top.addLayout(right, 1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self.cancel_button)
        bottom.addWidget(self.save_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        layout.addLayout(top, 1)
        layout.addLayout(bottom)
        self.title.setFocus()

        def small_picture():
            """In the background: finding a frame in a clip takes a moment."""
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                made = Path(folder) / "small.jpg"
                return QImage(str(made)) if notes.make_thumb(first, made) else QImage()
        self.task = Task(small_picture, self)
        self.task.done.connect(self.show_picture)
        self.task.start()

    def show_picture(self, task):
        if task.result is not None and not task.result.isNull():
            ratio = self.devicePixelRatioF()
            picture = QPixmap.fromImage(task.result.scaled(
                PICTURE * ratio, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            picture.setDevicePixelRatio(ratio)
            self.picture.setPixmap(picture)

    def ask(self):
        """The title and the text, or None when it was cancelled."""
        answer = self.exec()
        self.task.wait()
        self.deleteLater()
        return (self.title.text().strip(), self.text.toPlainText()) if answer else None
