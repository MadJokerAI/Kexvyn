"""Only one Kexvyn at a time (single.py). The second start is a real process of its own, as it is for the user."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from kexvyn.single import OnlyOne, line_name  # noqa: E402

APP = QApplication.instance() or QApplication([])

# another start of Kexvyn: says whether it goes on, and whether the first one answered
SECOND = """
import sys
from PySide6.QtCore import QCoreApplication
from kexvyn.single import OnlyOne
app = QCoreApplication([])
only = OnlyOne(sys.argv[1], *sys.argv[4:])
print(only.claim(float(sys.argv[2])), only.answered, flush=True)
if sys.argv[3:] == ["crash"]:
    import os
    os._exit(1)
"""


class OnlyOneTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.settings = Path(folder.name) / "state å.json"

    def claim(self, settings=None):
        only = OnlyOne(settings or self.settings)
        self.addCleanup(only.release)
        self.assertTrue(only.claim())
        return only

    def second(self, patience=10, settings=None, *more):
        """Start another process, and keep this one answering meanwhile."""
        other = subprocess.Popen([sys.executable, "-c", SECOND, str(settings or self.settings), str(patience), *more],
                                 cwd=ROOT, stdout=subprocess.PIPE, text=True)
        end = time.monotonic() + 30
        while other.poll() is None:
            self.assertLess(time.monotonic(), end, "timed out")
            APP.processEvents()
            time.sleep(0.01)
        return other.communicate()[0].strip()

    def test_a_second_start_asks_the_first_to_show_itself(self):
        only, shown = self.claim(), []
        only.listen(shown.append)
        self.assertEqual(self.second(), "False True")
        self.assertEqual(self.second(), "False True")  # every time
        self.assertEqual(shown, ["", ""])

    def test_the_file_is_handed_over(self):
        only, shown = self.claim(), []
        only.listen(shown.append)
        file = str(self.settings.with_name("räv 1.png"))
        self.assertEqual(self.second(10, None, "open", file), "False True")
        self.assertEqual(shown, [file])

    def test_one_that_is_still_starting_answers_once_it_listens(self):
        only, shown = self.claim(), []
        other = subprocess.Popen([sys.executable, "-c", SECOND, str(self.settings), "20"], cwd=ROOT,
                                 stdout=subprocess.PIPE, text=True)
        time.sleep(1.5)  # it knocks while nobody listens for it yet
        only.listen(shown.append)
        end = time.monotonic() + 30
        while other.poll() is None:
            self.assertLess(time.monotonic(), end, "timed out")
            APP.processEvents()
            time.sleep(0.01)
        self.assertEqual((other.communicate()[0].strip(), shown), ("False True", [""]))

    def test_one_that_is_closing_is_waited_for(self):
        only = self.claim()
        only.stop_listening()
        self.assertEqual(self.second(patience=1), "False False")  # still there: give up, without starting
        only.release()
        self.assertEqual(self.second(), "True False")

    def test_a_crash_does_not_keep_kexvyn_shut(self):
        self.assertEqual(self.second(10, None, "crash"), "True False")
        self.claim()

    def test_other_settings_are_another_kexvyn(self):
        self.claim()
        other = self.settings.with_name("test.json")
        self.assertNotEqual(line_name(other), line_name(self.settings))
        self.assertEqual(self.second(settings=other), "True False")


if __name__ == "__main__":
    unittest.main()
