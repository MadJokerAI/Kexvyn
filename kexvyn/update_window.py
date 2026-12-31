"""Check for updates, show the release notes, then download, check and install: a small update or the whole installer (see
updates.py). Layout: ui/update.ui."""
from PySide6.QtCore import QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication

import starter

from . import __version__, theme, updates
from .gallery_page import Task
from .widgets import load_ui


def megabytes(size):
    """In words: 0.8 MB, or 138 MB."""
    return f"{size / 1e6:.1f} MB" if size < 9.95e6 else f"{size / 1e6:.0f} MB"


class Download(QThread):
    progress = Signal(int, int)  # bytes done, total (0 when unknown)
    done = Signal(object)  # this download

    def __init__(self, release, small, parent=None):
        super().__init__(parent)
        self.release, self.small, self.path, self.error, self.stop = release, small, None, "", False

    def run(self):
        try:
            self.path = (updates.download_small if self.small else updates.download)(self.release, self.progress.emit, lambda: self.stop)
        except updates.UpdateError as exc:
            self.error = str(exc)
        except Exception as exc:  # noqa: BLE001  shown to the user
            self.error = f"The download failed: {exc}"
        self.done.emit(self)


class Updater(QObject):
    status = Signal(str)  # for the Settings window

    def __init__(self, window, busy=lambda: False, parent=None):
        super().__init__(parent)
        self.window, self.busy = window, busy
        self.dialog = self.release = self.download = None
        self.small = False  # the release shown is downloaded as a small update
        self.tasks = []

    # ----- checking
    def check(self, quiet=False):
        """quiet: at start, where only a newer version is worth a word."""
        if any(task.isRunning() for task in self.tasks):
            return
        if not quiet:
            self.status.emit("Checking…")
        task = Task(updates.latest, self)
        task.quiet = quiet
        task.done.connect(self.checked)
        self.tasks = [t for t in self.tasks if not t.isFinished()] + [task]
        task.start()

    def checked(self, task):
        if task.error:
            if not task.quiet:
                self.status.emit(task.error)
            return
        release = task.result
        if not updates.newer(release["version"]):
            if not task.quiet:
                self.status.emit(f"You have the newest version ({__version__}).")
            return
        self.status.emit(f"Version {release['version']} is available.")
        self.show_release(release)

    # ----- the window
    def show_release(self, release):
        self.release = release
        if self.dialog is None:
            self.dialog = dialog = load_ui("update.ui", self.window)
            dialog.laterButton.clicked.connect(self.later)
            dialog.installButton.clicked.connect(self.install)
            dialog.releasePageButton.clicked.connect(self.open_page)
            dialog.rejected.connect(self.stop_download)
        dialog = self.dialog
        dialog.updateTitleLabel.setText(f"Kexvyn {release['version']} is available")
        self.small = updates.is_small(release)
        size = release.get("small_size" if self.small else "installer_size")
        dialog.updateVersionLabel.setText(f"You have version {__version__}." + (f" The download is {megabytes(size)}." if size else ""))
        dialog.releaseNotesView.setMarkdown(release["notes"] or "_No release notes._")
        theme.color_links(dialog.releaseNotesView.document(), theme.color("#60a5fa"))
        dialog.updateProgress.hide()
        dialog.updateStatusLabel.setText("")
        installable = updates.can_install() and (self.small or release.get("installer") and release.get("checksum"))
        dialog.installButton.setText("Download and install" if installable else "Open release page")
        dialog.releasePageButton.setVisible(bool(installable))
        dialog.installButton.setEnabled(True)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def open_page(self):
        QDesktopServices.openUrl(QUrl(self.release["page"]))

    def later(self):
        self.stop_download()
        self.dialog.reject()

    def stop_download(self):
        if self.download is not None:
            self.download.stop = True

    # ----- installing
    def install(self):
        dialog, release = self.dialog, self.release
        if dialog.installButton.text() != "Download and install":
            self.open_page()
            dialog.accept()
            return
        if self.busy():
            dialog.updateStatusLabel.setText("Wait until the video being saved is done, then try again.")
            return
        dialog.installButton.setEnabled(False)
        dialog.updateProgress.setRange(0, 0)
        dialog.updateProgress.show()
        dialog.updateStatusLabel.setText("Downloading…")
        self.download = Download(release, self.small, self)
        self.download.progress.connect(self.downloading)
        self.download.done.connect(self.downloaded)
        self.download.start()

    def downloading(self, done, total):
        dialog = self.dialog
        if total:
            dialog.updateProgress.setRange(0, 1000)
            dialog.updateProgress.setValue(round(done * 1000 / total))
            dialog.updateStatusLabel.setText(f"Downloading… {done / 1e6:.{1 if total < 9.95e6 else 0}f} of {megabytes(total)}")
        else:
            dialog.updateStatusLabel.setText(f"Downloading… {megabytes(done)}")

    def downloaded(self, download):
        self.download = None
        dialog = self.dialog
        if download.error:
            dialog.updateProgress.hide()
            dialog.updateStatusLabel.setText(download.error)
            dialog.installButton.setEnabled(True)
            return
        if self.busy():  # started saving a video meanwhile
            dialog.updateStatusLabel.setText("Wait until the video being saved is done, then try again.")
            dialog.installButton.setEnabled(True)
            return
        if download.small:
            dialog.updateStatusLabel.setText("Checked. Kexvyn will close and start again with the new version.")
            QTimer.singleShot(500, self.start_again)
            return
        dialog.updateStatusLabel.setText("Checked. Installing — Kexvyn will close and start again.")
        try:
            updates.run_installer(download.path)
        except OSError as exc:
            dialog.updateStatusLabel.setText(f"The installer could not be started: {exc}")
            dialog.installButton.setEnabled(True)
            return
        QTimer.singleShot(500, QApplication.quit)  # the installer waits for Kexvyn to close

    def start_again(self):
        """Close Kexvyn. starter.py starts it again after that, with the new version."""
        self.dialog.accept()
        starter.again = True
        QApplication.quit()
        QTimer.singleShot(1000, self.still_open)

    def still_open(self):
        """Cancel was picked in a question about unsaved changes: then it must not start again whenever it is closed."""
        if QApplication.activeModalWidget() is not None:  # the question is still there
            QTimer.singleShot(1000, self.still_open)
            return
        starter.again = False
        self.status.emit("The new version is used the next time Kexvyn starts.")

    def shut_down(self):
        self.stop_download()
        for thread in [*self.tasks, self.download]:
            if thread is not None:
                thread.wait()
