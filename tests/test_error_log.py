"""The error log (kexvyn/error_log.py). Real crashes happen in a program of their own, started here."""
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QThread, QTimer
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest

import quiet  # noqa: F401
from kexvyn import error_log
from kexvyn.app import KexvynApp, MainWindow

app = KexvynApp.instance() or KexvynApp([])


class ErrorLogTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.file, self.crash = self.dir / "s.errors.txt", self.dir / "s.errors.crash"
        self.log = error_log.ErrorLog()
        self.addCleanup(self.log.stop)
        # the hooks there were: they would print these errors between the test results
        for module, name in ((sys, "excepthook"), (threading, "excepthook")):
            self.enterContext(patch.object(module, name, lambda *_: None))

    def text(self):
        return self.file.read_text(encoding="utf-8")

    def test_errors_from_everywhere(self):
        before = sys.excepthook, threading.excepthook
        self.log.start(self.file)
        self.assertFalse(self.log.has_errors())  # no file while nothing went wrong

        def fail(words):
            raise ValueError(words)
        QTimer.singleShot(0, lambda: fail("from a button"))
        QTest.qWait(30)
        thread = threading.Thread(target=fail, args=("from a thread",))
        thread.start()
        thread.join()

        class Work(QThread):
            def run(self):
                fail("from Qt's thread")
        work = Work()
        work.start()
        QTest.qWait(50)
        work.wait()
        self.assertTrue(self.log.has_errors())
        for words in ("from a button", "from a thread", "from Qt's thread"):
            self.assertEqual(self.text().count(f"ValueError: {words}"), 1)
        self.assertIn(f"Kexvyn {error_log.__version__}", self.text())
        self.assertIn("test_error_log.py", self.text())  # where it went wrong
        self.log.stop()
        self.assertEqual((sys.excepthook, threading.excepthook), before)
        self.assertFalse(self.crash.exists())
        self.assertIn("from a button", self.text())  # stays for the next time

    def test_it_stays_small(self):
        self.log.start(self.file)
        for _ in range(500):
            self.log.write("the same every second")
        self.assertEqual(self.text().count("the same every second"), 1)
        for number in range(200):
            self.log.write(f"error {number}")
        self.assertEqual(self.text().count(error_log.LINE), error_log.MOST)
        self.log.stop()
        with patch.object(error_log, "LARGEST", 2000):
            self.log.start(self.file)
            self.log.write("the newest")
        self.assertLess(self.file.stat().st_size, 2000)
        self.assertTrue(self.text().startswith(error_log.TOP) and "the newest" in self.text())

    def test_no_name_of_the_user(self):
        home = Path.home()
        text = f"{home / 'a.png'} and {str(home).replace(chr(92), '/')}/b and {str(home / 'c')!r}"
        self.assertNotIn(home.name, error_log.without_home(text))
        self.assertIn("a.png", error_log.without_home(text))

    def test_nowhere_to_write(self):
        self.log.start(self.dir / "not there" / "s.errors.txt")
        self.log.write("x")
        self.assertFalse(self.log.has_errors())

    def run_and(self, last):
        """Another Kexvyn, as far as the log goes, that ends with this line."""
        code = (f"import sys; sys.path.insert(0, {str(Path(__file__).parents[1])!r}); from kexvyn.error_log import log\n"
                f"log.start({str(self.file)!r})\n{last}")
        subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60)

    def test_a_real_crash(self):
        self.run_and("import faulthandler; faulthandler._sigsegv()")  # reads memory that isn't there
        self.assertFalse(self.file.exists())
        self.log.start(self.file)  # the next time
        self.assertIn("closed unexpectedly", self.text())
        self.assertIn("most recent call first", self.text())  # with where it happened
        self.log.stop()
        self.log.start(self.file)
        self.assertEqual(self.text().count("closed unexpectedly"), 1)

    def test_stopped_without_a_crash(self):
        for last in ("import os; os._exit(1)", "log.stop()"):  # Windows shut down, and closed as usual
            self.run_and(last)
            self.log.start(self.file)
            self.assertFalse(self.file.exists(), last)
            self.log.stop()
        self.crash.write_text("Windows fatal exception: code 0x8001010d\n\nThread 1:\n", encoding="utf-8")
        self.log.start(self.file)  # a message between Windows' own programs
        self.assertFalse(self.file.exists())

    def test_the_button(self):
        self.enterContext(patch.object(error_log.log, "file", None))
        window = MainWindow(self.dir / "s.json")
        self.addCleanup(window.shut_down)
        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertFalse(dialog.errorLogButton.isEnabled())
        self.assertIn("No errors so far", dialog.errorLogHint.text())
        error_log.log.file = self.file
        self.file.write_text("x", encoding="utf-8")
        window.show_app_settings()
        self.assertTrue(dialog.errorLogButton.isEnabled())
        self.assertNotIn("No errors", dialog.errorLogHint.text())
        opened = []
        with patch.object(QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            dialog.errorLogButton.click()
        self.assertEqual([Path(path) for path in opened], [self.file])


if __name__ == "__main__":
    unittest.main()
