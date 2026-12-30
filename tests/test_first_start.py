"""The window of the first start. Drawn off-screen; the folder windows are answered by the test."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtWidgets import QApplication, QDialog

from kexvyn import app as kexvyn_app
sys.path.insert(0, str(Path(__file__).parent))
import quiet  # noqa: E402,F401  the tests make no sound
from kexvyn import first_start, notes

# Kexvyn in a process of its own: the window is answered with Later, and then Kexvyn is closed
START_AND_CLOSE = """
import sys
from PySide6.QtCore import QTimer
from kexvyn import app, first_start
real = first_start.FirstStart.ask
def ask(asked):
    QTimer.singleShot(0, asked.dialog.laterButton.click)
    QTimer.singleShot(0, asked.dialog.parent().close)
    answer = real(asked)
    QTimer.singleShot(0, app.QApplication.quit)
    print("answered", answer)
    return answer
first_start.FirstStart.ask = ask
sys.exit(app.main())
"""

APP = QApplication.instance() or QApplication([])


class FirstStartTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.messages, self.pick = [], ""
        self.documents = self.dir / "Documents å"
        for target, name, fake in (
                (first_start.QStandardPaths, "writableLocation", lambda *_: str(self.documents)),
                (first_start.QFileDialog, "getExistingDirectory", lambda *_: str(self.pick)),
                (first_start.QMessageBox, "warning", lambda *a: self.messages.append(a[2]))):
            self.enterContext(patch.object(target, name, fake))

    def window(self):
        window = kexvyn_app.MainWindow(self.dir / "state.json")
        self.addCleanup(window.shut_down)
        return window

    def answer(self, window, act):
        """Open the window from Kexvyn's own, with act(first) as what the user does in it."""
        def fake_exec(asked):
            act(asked)
            return asked.folders if asked.dialog.result() == QDialog.DialogCode.Accepted else {}
        with patch.object(first_start.FirstStart, "ask", fake_exec):
            window.ask_folders()

    @staticmethod
    def chosen(window):
        gallery = window.gallery.gallery
        return [str(gallery.root) if gallery else "", window.notes.chosen, window.projects.chosen, window.prompts.chosen,
                window.audio_page.chosen, window.storyboards.chosen]

    def test_one_folder_for_everything(self):
        window = self.window()

        def act(first):
            self.assertEqual(first.dialog.onePath.toolTip(), str(self.documents / "Kexvyn"))
            self.assertFalse(first.dialog.onePart.isHidden())
            self.assertTrue(first.dialog.eachPart.isHidden())
            self.assertFalse(self.documents.exists())  # nothing is made before the answer
            first.dialog.saveButton.click()
        self.answer(window, act)
        root = self.documents / "Kexvyn"
        expected = [str(root / name) for name in ("Gallery", "Notes", "Projects", "Prompts", "Audio", "Storyboards")]
        self.assertEqual(self.chosen(window), expected)
        self.assertEqual(sorted(str(path) for path in root.iterdir()), sorted(expected))
        self.assertTrue(window.gallery.ready())
        window.save_state()
        self.assertEqual(self.chosen(self.window()), expected)  # remembered

    def test_later_chooses_nothing(self):
        window = self.window()
        self.answer(window, lambda first: first.dialog.laterButton.click())
        self.assertEqual((self.chosen(window), self.documents.exists()), ([""] * 6, False))

    def test_choose_each_folder(self):
        window, mine, other = self.window(), self.dir / "mine", self.dir / "other"

        def act(first):
            dialog = first.dialog
            dialog.eachButton.click()
            self.assertTrue(dialog.onePart.isHidden())
            self.assertFalse(dialog.saveButton.isEnabled())  # nothing chosen yet
            dialog.notesChoose.click()  # cancelled
            self.assertIn("Asked when", dialog.notesPath.text())
            self.pick = mine
            dialog.notesChoose.click()
            self.assertEqual(dialog.notesPath.toolTip(), str(mine))
            dialog.galleryChoose.click()  # the same folder: the Gallery keeps it, notes get their own in it
            self.assertEqual((dialog.galleryPath.toolTip(), dialog.notesPath.toolTip()), (str(mine), str(mine / "Notes")))
            self.pick = other
            dialog.projectsChoose.click()
            dialog.saveButton.click()
        self.answer(window, act)
        self.assertEqual(self.chosen(window), [str(mine), str(mine / "Notes"), str(other), "", "", ""])

    def test_a_folder_with_a_gallery_is_used_as_it_is(self):
        old = self.dir / "old gallery"
        notes.new_note(old / "Notes")
        (old / "gallery.json").write_text("{}", encoding="utf-8")
        for folder in (old, old / "Notes"):
            places = first_start.in_one(folder)
            self.assertEqual((places["gallery"], places["notes"], places["prompts"]), (old, old / "Notes", old / "Prompts"))
        window = self.window()

        def act(first):
            self.pick = old
            first.dialog.oneChoose.click()
            first.dialog.saveButton.click()
        self.answer(window, act)
        self.assertEqual(len(window.notes.notes), 1)  # what was there is found again
        self.assertEqual((old / "gallery.json").read_text("utf-8"), "{}")

    def test_a_folder_that_cannot_be_made(self):
        window = self.window()
        self.documents.write_text("a file, not a folder", encoding="utf-8")

        def act(first):
            first.dialog.saveButton.click()
            self.assertIn("could not be made", self.messages.pop())
            self.assertEqual(first.folders, {})  # still open, to choose another
            self.pick = self.dir / "fine"
            first.dialog.oneChoose.click()
            first.dialog.saveButton.click()
        self.answer(window, act)
        self.assertEqual(self.chosen(window)[0], str(self.dir / "fine" / "Gallery"))

    def test_kexvyn_closes_normally_afterwards(self):
        """The window must be gone before Python ends, or Kexvyn crashes while closing."""
        for number in range(3):  # it didn't crash every time
            done = subprocess.run([sys.executable, "-c", START_AND_CLOSE, "--settings", str(self.dir / f"{number}.json")],
                                  cwd=Path(first_start.__file__).parents[1], capture_output=True, text=True, timeout=120)
            self.assertEqual((done.returncode, done.stdout.strip()), (0, "answered {}"), done.stderr)

    def test_only_shown_without_settings(self):
        """main() itself: asked with a new settings file, not with one that exists."""
        file, asked = self.dir / "other.json", []

        def run():
            for _ in range(5):
                QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)
            windows[-1].shut_down()
            windows[-1].ui.close()
            return 0
        windows = []
        real = kexvyn_app.MainWindow

        def make(settings):
            self.assertEqual(settings, file)
            windows.append(real(settings))
            return windows[-1]
        fake_app = type("App", (), {"__init__": lambda *_: None, "exec": lambda _self: run(),
                                    "setApplicationName": lambda *_: None, "opened": "", "setStyle": lambda *_: None,
                                    "aboutToQuit": APP.aboutToQuit})
        with patch.object(kexvyn_app, "MainWindow", make), patch.object(kexvyn_app, "KexvynApp", fake_app), \
                patch.object(kexvyn_app.sys, "argv", ["main.py", "--settings", str(file)]), \
                patch.object(real, "ask_folders", lambda _window: asked.append(1)), \
                patch.object(kexvyn_app, "MAC_FILE_WAIT", 0):  # a Mac waits for Finder before showing the window
            kexvyn_app.main()
            self.assertTrue(file.is_file())
            kexvyn_app.main()
        self.assertEqual((len(windows), len(asked)), (2, 1))


if __name__ == "__main__":
    unittest.main()
