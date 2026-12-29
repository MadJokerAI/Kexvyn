"""A picture or clip opened from outside (outside.py): only the viewer shows, and Kexvyn ends when it is closed."""
import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from kexvyn import app as kexvyn_app  # noqa: E402
sys.path.insert(0, str(Path(__file__).parent))
import quiet  # noqa: E402,F401  the tests make no sound
from kexvyn import gallery_page, outside, widgets  # noqa: E402
from kexvyn.gallery import IMAGE_EXTS  # noqa: E402
from kexvyn.video import VIDEO_EXTS  # noqa: E402

APP = QApplication.instance() or QApplication([])


class OutsideTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.pictures = self.dir / "pictures"
        self.pictures.mkdir()
        for name in ("p10.png", "P2.png", "p1.png"):
            image = QImage(40, 30, QImage.Format.Format_RGB32)
            image.fill(0x336699)
            image.save(str(self.pictures / name))
        (self.pictures / "notes.txt").write_text("not a picture")
        self.state = self.dir / "state.json"
        self.quits = []
        for name, fake in (("quit", lambda: self.quits.append(1)), ("setQuitOnLastWindowClosed", lambda _on: None)):
            patcher = patch.object(kexvyn_app.QApplication, name, fake)  # the tests' own program must go on
            patcher.start()
            self.addCleanup(patcher.stop)

    def window(self):
        window = kexvyn_app.MainWindow(self.state)

        def end():
            if window.viewer_only:
                window.quit_timer.stop()  # or it goes on into the next test
            window.shut_down()
            window.ui.close()
            window.ui.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(end)
        return window

    def test_only_the_viewer_with_the_folder_in_name_order(self):
        window = self.window()
        window.open_outside(str(self.pictures / "P2.png"))
        viewer = window.feed.viewer
        self.assertEqual([Path(path).name for path in viewer.paths], ["p1.png", "P2.png", "p10.png"])
        self.assertEqual(Path(viewer.path()).name, "P2.png")
        self.assertTrue(viewer.isVisible())
        self.assertFalse(window.ui.isVisible())
        self.assertIsNone(viewer.parent())  # its own button on the taskbar
        self.assertEqual(viewer.styleSheet(), window.ui.styleSheet())
        window.open_outside(str(self.pictures / "p10.png"))  # another one takes its place
        self.assertEqual(Path(window.feed.viewer.path()).name, "p10.png")
        QTest.qWait(600)
        self.assertEqual(self.quits, [])

    def test_kexvyn_ends_after_the_viewer_and_the_work(self):
        window = self.window()
        window.open_outside(str(self.pictures / "p1.png"))
        with patch.object(window, "busy", lambda: True):  # still copying
            window.feed.viewer.close()
            QTest.qWait(700)
            self.assertEqual(self.quits, [])
        QTest.qWait(700)
        self.assertEqual(self.quits, [1])

    def test_nothing_about_the_hidden_window_is_changed(self):
        window = self.window()
        window.ui.show()
        for page in ("gallery", "metadata", "images", "feed"):  # not the pages that ask for a folder the first time
            window.go_to_page(page)
        QTest.qWait(50)
        window.shut_down()
        before = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(before["last_page"], "feed")
        hidden = self.window()
        hidden.open_outside(str(self.pictures / "p1.png"))
        QTest.qWait(50)
        hidden.feed.viewer.close()
        hidden.shut_down()
        after = json.loads(self.state.read_text(encoding="utf-8"))
        changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
        self.assertEqual(changed - {"viewer_place"}, set())

    def test_the_folders_are_asked_about_when_the_window_first_opens(self):
        window, asked = self.window(), []
        window.folders_unasked = True  # as main() does at a first start with a file
        window.open_outside(str(self.pictures / "p1.png"))
        window.save_state()
        self.assertTrue(json.loads(self.state.read_text(encoding="utf-8"))["ask_folders"])
        with patch.object(window, "ask_folders", lambda: asked.append(1)):
            window.asked_again("")  # Kexvyn started again, without a file
            QTest.qWait(50)
        self.assertEqual((asked, window.ui.isVisible(), window.viewer_only), ([1], True, False))
        window.feed.viewer.close()
        QTest.qWait(600)
        self.assertEqual(self.quits, [])  # the window is open: closing the viewer ends nothing
        with patch.object(kexvyn_app, "FirstStart") as first:
            first.return_value.ask.return_value = {}
            window.ask_folders()
        window.save_state()
        self.assertNotIn("ask_folders", json.loads(self.state.read_text(encoding="utf-8")))

    def test_add_to_gallery_with_the_window_hidden(self):
        (self.dir / "gallery").mkdir()
        self.state.write_text(json.dumps({"gallery": str(self.dir / "gallery"),
                                          "gallery_folders": [str(self.dir / "gallery")]}), encoding="utf-8")
        window = self.window()
        window.open_outside(str(self.pictures / "p1.png"))
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            window.feed.viewer.add_button.click()
            window.feed.viewer.close()  # at once: the copying still finishes
            for _ in range(100):
                QTest.qWait(100)
                if self.quits:
                    break
        self.assertEqual(self.quits, [1])
        self.assertEqual(len(list((self.dir / "gallery").glob("*/p1.png"))), 1)
        window.open_outside(str(self.pictures / "p1.png"))
        for _ in range(100):
            if not window.feed.viewer.tick.isHidden():
                break
            QTest.qWait(100)
        self.assertFalse(window.feed.viewer.tick.isHidden())  # it knows the file is in the gallery
        window.feed.viewer.close()

    def test_delete_and_undo(self):
        window = self.window()
        window.open_outside(str(self.pictures / "p1.png"))
        viewer = window.feed.viewer
        with patch("kexvyn.feed_page.trash_file", lambda path: os.replace(path, str(self.dir / "bin.png"))), \
                patch("kexvyn.feed_page.untrash_file", lambda _where, path: os.replace(self.dir / "bin.png", path) or path):
            viewer.delete_button.click()
            self.assertFalse((self.pictures / "p1.png").exists())
            self.assertEqual(Path(viewer.path()).name, "P2.png")
            self.assertFalse(viewer.undo_button.isHidden())
            viewer.undo_button.click()
        self.assertTrue((self.pictures / "p1.png").exists())
        self.assertEqual(Path(viewer.path()).name, "p1.png")
        viewer.close()

    def test_open_kexvyn_and_where_questions_open(self):
        window = self.window()
        window.open_outside(str(self.pictures / "p1.png"))
        viewer = window.feed.viewer
        self.assertIs(widgets.over(window.ui), viewer)  # Kexvyn's window isn't shown
        self.assertFalse(viewer.open_button.isHidden())
        viewer.open_button.click()
        self.assertTrue(window.ui.isVisible())
        self.assertTrue(viewer.isVisible())
        self.assertTrue(viewer.open_button.isHidden())
        self.assertFalse(window.viewer_only)
        viewer.close()
        QTest.qWait(600)
        self.assertEqual(self.quits, [])

    def test_the_installer_offers_open_with_for_every_type(self):
        script = (Path(__file__).resolve().parent.parent / "packaging" / "installer.iss").read_text(encoding="utf-8")
        for progid, types in (("Kexvyn.Picture", IMAGE_EXTS), ("Kexvyn.Clip", VIDEO_EXTS)):
            listed = re.findall(r'Classes\\(\.\w+)\\OpenWithProgids"; ValueType: string; ValueName: "' + re.escape(progid), script)
            self.assertEqual(sorted(listed), sorted(types))
        supported = re.findall(r'SupportedTypes"; ValueType: string; ValueName: "(\.\w+)"', script)
        self.assertEqual(sorted(supported), sorted(IMAGE_EXTS + VIDEO_EXTS))

    def test_the_linux_desktop_file_has_every_type(self):
        spec = importlib.util.spec_from_file_location("kexvyn_build", Path(__file__).parent.parent / "packaging" / "build.py")
        build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build)
        self.assertEqual(sorted(build.MIME_TYPES), sorted(IMAGE_EXTS + VIDEO_EXTS))
        line = next(line for line in build.desktop_file().splitlines() if line.startswith("MimeType="))
        self.assertEqual(sorted(line[9:].split(";")[:-1]), sorted(set(build.MIME_TYPES.values())))

    def test_a_file_from_finder_waits_for_the_window(self):
        got = []

        class Stand:  # stands in for the program: there is only one QApplication, and the tests have made it
            opened, show_opened = "", None
        picture = str(self.pictures / "p1.png")
        outside.KexvynApp.file_opened(Stand, str(self.pictures / "notes.txt"))
        outside.KexvynApp.file_opened(Stand, picture)
        self.assertEqual(Stand.opened, picture)
        Stand.show_opened = got.append
        outside.KexvynApp.file_opened(Stand, picture)
        self.assertEqual(got, [picture])

    def test_the_start_arguments(self):
        picture = str(self.pictures / "p1.png")
        usual = Path("usual.json")
        self.assertEqual(outside.read_arguments([], usual), (usual, ""))
        self.assertEqual(outside.read_arguments([picture], usual), (usual, picture))
        self.assertEqual(outside.read_arguments(["--settings", "a.json"], usual), (Path("a.json"), ""))
        self.assertEqual(outside.read_arguments(["--settings", "a.json", picture], usual), (Path("a.json"), picture))
        for other in (str(self.pictures / "notes.txt"), str(self.pictures / "gone.png"), str(self.pictures)):
            self.assertEqual(outside.read_arguments([other], usual), (usual, ""))


if __name__ == "__main__":
    unittest.main()
