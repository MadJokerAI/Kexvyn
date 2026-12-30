"""The Metadata window: every tag of one file, from ExifTool. Layout: ui/metadata_window.ui."""
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QKeySequence, QShortcut

from . import exiftool
from .find import FindBar, TextFinder
from .gallery_page import Task
from .widgets import load_ui

SIZES = (8, 22)  # smallest and largest text, in points


def set_text_size(view, points):
    view.setStyleSheet(f"font-size: {points}pt;")


class MetadataWindow(QObject):
    zoomed = Signal(int)  # the new text size

    def __init__(self, parent_ui, points, parent=None):
        super().__init__(parent)
        self.ui = ui = load_ui("metadata_window.ui", parent_ui)
        self.points = points
        self.tasks = []
        ui.zoomOutButton.clicked.connect(lambda: self.zoom(-1))
        ui.zoomInButton.clicked.connect(lambda: self.zoom(1))
        ui.closeButton.clicked.connect(ui.close)
        self.find, self.finder = FindBar(ui, "metadata", self), TextFinder([ui.allMetadataView])
        self.find.changed.connect(self.search)
        self.find.stepped.connect(self.step)
        self.find.toggled.connect(lambda: ui.metadataSearchButton.setChecked(not self.find.bar.isHidden()))
        ui.metadataSearchButton.clicked.connect(lambda pressed: self.find.open() if pressed else self.find.close())
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), ui, self.find.open)
        self.zoom(0)

    def search(self, term):
        self.finder.search(term)
        self.show_count()

    def step(self, direction):
        self.finder.step(direction)
        self.show_count()

    def show_count(self):
        self.find.show_count(*(self.finder.position() if self.find.term() else ("", True)))

    def zoom(self, step):
        self.points = max(SIZES[0], min(SIZES[1], self.points + step))
        set_text_size(self.ui.allMetadataView, self.points)
        self.ui.textSizeLabel.setText(f"{self.points} pt")
        if step:
            self.zoomed.emit(self.points)

    def show_file(self, path):
        ui = self.ui
        ui.setWindowTitle(f"Metadata — {Path(path).name}")
        ui.metadataFileLabel.setText(Path(path).name)
        ui.metadataFileLabel.setToolTip(str(path))
        ui.metadataSourceLabel.setText("")
        ui.allMetadataView.setPlainText("Reading metadata…")
        self.search("")  # until the tags are there
        self.tasks = [task for task in self.tasks if not task.isFinished()]
        task = Task(lambda: exiftool.full_list(path), self)
        self.tasks.append(task)
        task.done.connect(self.show_list)  # a method, so it runs in the window's thread
        task.start()
        if not ui.isVisible():
            ui.resize(max(560, round(ui.parentWidget().width() * 0.6)), max(420, round(ui.parentWidget().height() * 0.8)))
        ui.show()
        ui.closeButton.setFocus()
        ui.raise_()
        ui.activateWindow()

    def show_list(self, task):
        assert QThread.currentThread() is self.thread()
        if task is self.tasks[-1]:  # otherwise another file was chosen meanwhile
            text, source = task.result or (f"Could not read the metadata.\n\n{task.error}", "")
            self.ui.allMetadataView.setPlainText(text)
            self.ui.metadataSourceLabel.setText(source)
            self.search(self.find.term())  # left open: the same words in this file

    def shut_down(self):
        for task in self.tasks:
            task.wait()
