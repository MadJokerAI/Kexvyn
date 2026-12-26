"""The Queue window: every job Kexvyn has sent to ComfyUI since it started, how far each is, and Cancel.

The jobs themselves, and what happens to them, are in comfy_jobs.py. This only shows them.
"""
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout

from . import comfy_jobs
from .widgets import load_ui


def show_progress(job, label, bar, button):
    """A job's words, bar and Cancel button, here and in the Generate window."""
    label.setText(job.words())
    bar.setVisible(job.state == comfy_jobs.RUNNING and not job.lost)
    bar.setRange(0, job.most)  # 0 to 0 is a bar that only moves to and fro
    bar.setValue(job.value)
    button.setVisible(job.active())
    button.setEnabled(not job.cancelling)


class Row(QFrame):
    """One job."""

    def __init__(self, job, jobs):
        super().__init__()
        self.setObjectName("queueRow")
        self.job = job
        name = QLabel(job.name)
        name.setTextFormat(Qt.TextFormat.PlainText)  # it may be a prompt's own words
        name.setToolTip(job.name)
        name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # a long one makes nothing wider
        name.setObjectName("queueName")
        where = QLabel(f"{job.server['name']}   ·   {job.sent}")
        where.setTextFormat(Qt.TextFormat.PlainText)
        where.setProperty("muted", True)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)  # to copy an error
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        self.button = QPushButton("Cancel job")
        self.button.setMinimumSize(110, 32)
        self.button.setAutoDefault(False)
        self.button.setToolTip("Take this job out of ComfyUI's queue, or stop it when it is running. "
                               "Other jobs in ComfyUI are not touched")
        self.button.clicked.connect(lambda: jobs.cancel(self.job))
        texts = QVBoxLayout()
        texts.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(name, 1)
        top.addWidget(where)
        texts.addLayout(top)
        texts.addWidget(self.label)
        texts.addWidget(self.bar)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(12)
        row.addLayout(texts, 1)
        row.addWidget(self.button)

    def show_job(self):
        show_progress(self.job, self.label, self.bar, self.button)


class QueueWindow(QObject):
    """The newest job is at the top."""

    def __init__(self, parent, jobs):
        self.ui = ui = load_ui("queue.ui", parent)
        super().__init__(ui)
        self.jobs, self.rows = jobs, []
        ui.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        ui.queueClearButton.clicked.connect(jobs.clear_finished)
        ui.queueCloseButton.clicked.connect(ui.close)
        jobs.changed.connect(self.show_job)
        jobs.cleared.connect(self.fill)
        self.fill()

    def fill(self):
        """Show the jobs that are on the list now."""
        for row in self.rows:
            if row.job not in self.jobs.jobs:
                row.hide()
                row.deleteLater()
        self.rows = [row for row in self.rows if row.job in self.jobs.jobs]
        shown = [row.job for row in self.rows]
        for job in self.jobs.jobs:
            if job not in shown:
                row = Row(job, self.jobs)
                self.ui.queueRows.layout().insertWidget(0, row)
                self.rows.append(row)
                row.show_job()
        self.show_buttons()

    def show_job(self, job):
        row = next((row for row in self.rows if row.job is job), None)
        if row is None:
            self.fill()
        else:
            row.show_job()
            self.show_buttons()

    def redraw(self):
        """After a change of theme."""
        for row in self.rows:
            row.show_job()

    def show_buttons(self):
        self.ui.queueEmptyLabel.setVisible(not self.rows)
        self.ui.queueClearButton.setEnabled(any(not row.job.active() for row in self.rows))
