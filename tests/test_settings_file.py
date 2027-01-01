"""Taking the settings to another computer (kexvyn/settings_file.py). The other computer is another folder here."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QFileDialog, QMessageBox

import quiet  # noqa: F401
from kexvyn import settings_file, state
from kexvyn.app import KexvynApp, MainWindow

app = KexvynApp.instance() or KexvynApp([])


class SettingsFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.file = self.dir / "mine.kexvyn"
        self.said, self.windows, self.answer = [], [], "Import and close"
        self.enterContext(patch.object(QMessageBox, "information", lambda *a: self.said.append(a[2])))
        self.enterContext(patch.object(QMessageBox, "warning", lambda *a: self.said.append(a[2])))
        self.enterContext(patch.object(QMessageBox, "exec", lambda box: self.question(box)))
        self.enterContext(patch.object(QFileDialog, "getSaveFileName", lambda *a: (str(self.file.with_suffix("")), "")))
        self.enterContext(patch.object(QFileDialog, "getOpenFileName", lambda *a: (str(self.file), "")))
        self.addCleanup(lambda: [self.close(window) for window in list(self.windows)])

    def question(self, box):
        self.said.append(box.text())
        next(button for button in box.buttons() if button.text().replace("&", "") == self.answer).click()
        return 0

    def open(self, name):
        window = MainWindow(self.dir / name / "s.json")
        self.windows.append(window)
        window.ui.show()
        window.show_app_settings()
        return window

    def close(self, window):
        window.shut_down()
        window.ui.close()
        self.windows.remove(window)

    def picture(self, path, color):
        path.parent.mkdir(parents=True, exist_ok=True)
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        image.save(str(path))
        return str(path)

    def folder(self, *parts):
        place = self.dir.joinpath(*parts)
        place.mkdir(parents=True, exist_ok=True)
        return str(place)

    def old_computer(self):
        """Its settings, exported."""
        logos = [self.picture(self.dir / "old" / "a" / "logo.png", "red"), self.picture(self.dir / "old" / "b" / "logo.png", "blue")]
        state.save(self.dir / "old" / "s.json", {
            "theme": "Light", "size": 33, "window": "old", "logo_slots": [logos[0], "", "", "", ""],
            "presets": [{"name": "Mine", "settings": {"size": 21, "logo_path": logos[1]}, "gallery": True}],
            "notes_folder": self.folder("old", "notes"), "audio_folder": self.folder("both"),
            "feed_folders": [self.folder("old", "feed"), self.folder("both")],
            "feed_folder_names": {self.folder("both"): "Shared", self.folder("old", "feed"): "Old one"},
            "feed_without_subfolders": [self.folder("both")]})
        window = self.open("old")
        window.settings_dialog.exportSettingsButton.click()
        self.assertIn("Saved as mine.kexvyn", self.said.pop())
        self.close(window)
        return logos

    def test_to_another_computer(self):
        logos = self.old_computer()
        # what is in "old" isn't on the new computer
        there, same = settings_file.is_folder, settings_file.same_content
        self.enterContext(patch.object(settings_file, "is_folder", lambda path: there(path) and "old" not in Path(path).parts))
        self.enterContext(patch.object(settings_file, "same_content",
                                       lambda path, content: "old" not in Path(path).parts and same(path, content)))
        self.folder("new")
        notes = self.folder("new", "notes")
        state.save(self.dir / "new" / "s.json", {"size": 12, "notes_folder": notes, "feed_folders": [notes],
                                                   "feed_folder_names": {notes: "Mine"}, "feed_without_subfolders": [notes]})
        window = self.open("new")
        window.save_state()
        before = (self.dir / "new" / "s.json").read_bytes()
        self.answer = "Cancel"
        window.settings_dialog.importSettingsButton.click()
        self.assertEqual((self.dir / "new" / "s.json").read_bytes(), before)
        self.assertTrue(window.ui.isVisible())
        self.assertEqual([path.name for path in (self.dir / "new").iterdir() if "logos" in path.name], [])
        self.answer = "Import and close"
        window.show_app_settings()
        window.settings_dialog.importSettingsButton.click()
        said = self.said.pop()
        for part in ("Notes: ", "Feed: "):
            self.assertIn(part + str(self.dir / "old"), said)
        self.assertNotIn(str(self.dir / "both"), said)
        self.assertFalse(window.ui.isVisible())
        self.close(window)  # as when Kexvyn ends
        self.assertEqual(json.loads((self.dir / "new" / "s.before-import.json").read_text("utf-8"))["size"], 12)
        window = self.open("new")
        self.assertEqual((window.theme_mode, window.ui.sizeSlider.value(), window.settings_damaged), ("Light", 33, ""))
        self.assertEqual((window.notes.chosen, window.audio_page.chosen), (notes, str(self.dir / "both")))
        self.assertEqual(window.feed.folders, [str(self.dir / "both"), notes])
        self.assertEqual(window.feed.folder_names, {str(self.dir / "both"): "Shared", notes: "Mine"})
        self.assertEqual(window.feed.alone, [str(self.dir / "both"), notes])
        # the logos came along. They have the same name, but are different pictures
        mine, preset = window.logo_slots[0], window.presets[0]["settings"]["logo_path"]
        self.assertEqual([Path(path).parent for path in (mine, preset)], [self.dir / "new" / "s.logos"] * 2)
        self.assertEqual([QImage(path).pixelColor(5, 5).name() for path in (mine, preset)], ["#ff0000", "#0000ff"])
        self.assertNotIn(logos[0], window.logo_slots)
        self.assertEqual((window.presets[0]["name"], window.presets[0]["gallery"]), ("Mine", True))

    def test_the_same_computer(self):
        """Nothing is copied that is still there."""
        logos = self.old_computer()
        window = self.open("old")
        window.settings_dialog.importSettingsButton.click()
        self.assertIsNotNone(window.imported)
        self.assertNotIn("not on this computer", self.said.pop())
        self.close(window)
        self.assertEqual(state.read(self.dir / "old" / "s.json")["logo_slots"][0], logos[0])
        self.assertFalse((self.dir / "old" / "s.logos").exists())

    def test_closing_is_cancelled(self):
        self.old_computer()
        self.folder("new")
        window = self.open("new")
        with patch.object(window.projects, "may_close", lambda: False):
            window.settings_dialog.importSettingsButton.click()
        self.assertIn("Use these settings", self.said.pop())
        self.assertTrue(window.ui.isVisible())
        self.assertIsNone(window.imported)
        self.assertNotEqual(state.read(self.dir / "new" / "s.json").get("size"), 33)

    def test_not_a_settings_file(self):
        self.folder("new")
        window = self.open("new")

        def zipped(files):
            with zipfile.ZipFile(self.file, "w") as file:
                for name, text in files.items():
                    file.writestr(name, text)
        about = '{"logos": {}}'
        for make in (lambda: self.file.write_bytes(b"hello"), lambda: self.file.write_bytes(b""), lambda: zipped({"a.txt": "x"}),
                     lambda: zipped({"settings.json": "[1]", "about.json": about}), lambda: zipped({"settings.json": "{", "about.json": about}),
                     lambda: zipped({"settings.json": '{"size": 1}', "about.json": "[]"}),
                     lambda: zipped({"settings.json": '{"size": 1}', "about.json": '{"logos": {"x": "logos/1 gone.png"}}'}),
                     self.file.unlink):
            make()
            window.settings_dialog.importSettingsButton.click()
            self.assertIn("is not a settings file from Kexvyn", self.said.pop())
        self.assertIsNone(window.imported)

    def test_a_logo_never_lands_elsewhere(self):
        names = {"a": "logos/1 ../../evil.png", "b": "logos/2 C:/evil.png", "c": "../3 evil.png", "d": "logos/4 ..", "e": "x"}
        with zipfile.ZipFile(self.file, "w") as file:
            file.writestr("settings.json", '{"size": 1}')
            for name in names.values():
                file.writestr(name, "x")
            file.writestr("about.json", json.dumps({"logos": names}))
        _data, logos = settings_file.read(self.file)
        self.assertEqual(len(logos), 5)
        for name, _content in logos.values():
            self.assertFalse(set(name) & set("/\\:"), name)
            self.assertNotIn(name, ("", ".", ".."))

    def test_a_logo_that_is_gone(self):
        self.folder("old")
        self.assertEqual(settings_file.export({"logo_slots": ["Z:/gone.png"]}, self.file), ["Z:/gone.png"])
        self.assertEqual(settings_file.read(self.file), ({"logo_slots": ["Z:/gone.png"]}, {}))
        with self.assertRaises(OSError):
            settings_file.export({}, self.dir / "no folder" / "x.kexvyn")


if __name__ == "__main__":
    unittest.main()
