"""The Notes & Ideas page. Drawn off-screen, so the tests don't take focus. Message boxes are answered
by the test, and the system's Recycle Bin is never used: a folder in the test's temp folder stands in for it."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QWidget

from kexvyn import menus, notes, notes_page, video

APP = QApplication.instance() or QApplication([])


class FakeGallery:
    """The Notes page only needs the Gallery page's list of gallery folders."""

    def __init__(self, folders):
        self.folders = folders


class NotesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.gallery = self.dir / "gallery å"
        self.gallery.mkdir()
        (self.gallery / "gallery.json").write_text("{}", encoding="utf-8")
        self.messages = []
        self.answer = QMessageBox.StandardButton.Yes
        for kind in ("information", "warning"):
            p = patch.object(notes_page.QMessageBox, kind, lambda *a: self.messages.append(a[2]))
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(notes_page.QMessageBox, "question", lambda *a: self.answer)
        p.start()
        self.addCleanup(p.stop)
        self.bin = self.dir / "bin"  # never the real Recycle Bin
        self.bin.mkdir()

        def to_bin(path):
            target = self.bin / Path(path).name
            shutil.move(str(path), str(target))
            return str(target)
        for name, value in (("to_system_trash", to_bin), ("system_trash_usable", lambda _path: True)):
            p = patch.object(notes_page, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.where = "gallery"  # the answer to "Where should your notes be saved?"
        self.asked = []  # the gallery place offered, each time it was asked

        def where_dialog(_page, place):
            self.asked.append(place)
            return self.where
        p = patch.object(notes_page.NotesPage, "where_dialog", where_dialog)
        p.start()
        self.addCleanup(p.stop)
        self.parent = QWidget()
        self.addCleanup(self.parent.deleteLater)
        self.page = notes_page.NotesPage(FakeGallery([str(self.gallery)]), self.parent)
        self.ui = self.page.ui

    def picture(self, name="idea å.png", color="#ff0000"):
        path = self.dir / name
        image = QImage(320, 200, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        image.save(str(path))
        return path

    def type_note(self, title, text):
        self.ui.noteTitleEdit.setText(title)
        self.ui.noteTitleEdit.textEdited.emit(title)  # setText isn't typing, so say it was
        self.ui.noteTextEdit.setPlainText(text)

    def test_where_notes_are_kept(self):
        self.assertEqual(notes.place_for(self.gallery), self.gallery / "Notes")  # never mixed with the gallery
        item = self.gallery / "0001"
        item.mkdir()
        self.assertEqual(notes.place_for(item), self.gallery / "Notes")
        plain = self.dir / "my notes"
        self.assertEqual(notes.place_for(plain), plain)
        self.page.shown()  # the first time, it asks; "In the Gallery" was answered
        self.assertEqual(self.asked, [self.gallery / "Notes"])
        self.assertEqual(self.page.root(), self.gallery / "Notes")
        self.assertTrue(self.ui.notesMessageLabel.isHidden())  # the folder is in Settings, under Folders
        self.page.shown()
        self.assertEqual(len(self.asked), 1)  # only once
        with patch.object(notes_page.QFileDialog, "getExistingDirectory", lambda *a: str(self.gallery)):
            self.page.choose_folder()
        self.assertEqual(self.page.save()["notes_folder"], str(self.gallery / "Notes"))
        with patch.object(notes_page.QFileDialog, "getExistingDirectory", lambda *a: str(plain)):
            self.page.choose_folder()
        self.assertEqual(self.page.root(), plain)
        again = notes_page.NotesPage(FakeGallery([]), self.parent)
        again.restore(self.page.save())
        self.assertEqual(again.root(), plain)

    def test_later_and_no_gallery(self):
        page = notes_page.NotesPage(FakeGallery([]), self.parent)
        self.where = "later"
        page.shown()
        self.assertEqual(self.asked, [None])  # no gallery folder: "In the Gallery" isn't offered
        self.assertIsNone(page.root())
        self.assertIn("No folder chosen", page.ui.notesMessageLabel.text())
        self.assertFalse(page.ui.notesMessageLabel.isHidden())
        page.new_note()  # asked again, "Later" again: no note
        self.assertEqual((len(self.asked), page.note), (2, None))
        # "Choose a folder…": a gallery folder still gets its own Notes folder
        self.where = "choose"
        with patch.object(notes_page.QFileDialog, "getExistingDirectory", lambda *a: str(self.gallery)):
            page.new_note()
        self.assertEqual(page.root(), self.gallery / "Notes")
        self.assertIsNotNone(page.note)
        # Choose a folder…, then cancelled: still no folder
        other = notes_page.NotesPage(FakeGallery([]), self.parent)
        with patch.object(notes_page.QFileDialog, "getExistingDirectory", lambda *a: ""):
            other.shown()
        self.assertIsNone(other.root())

    def test_notes_made_before_the_question_are_kept(self):
        notes.new_note(self.gallery / "Notes")
        self.page.shown()
        self.assertEqual((self.asked, self.page.root()), ([], self.gallery / "Notes"))  # not asked
        self.assertEqual(self.ui.notesList.count(), 1)

    def test_a_note_is_saved_as_you_type(self):
        self.page.shown()
        self.page.new_note()
        self.type_note("Dragon clip", "Make the wings slower\nand add rain")
        self.assertTrue(self.page.save_timer.isActive())  # saved after a short pause, not on every key
        self.page.save_note()
        saved = notes.load_all(self.gallery / "Notes")
        self.assertEqual([(n.title, n.text) for n in saved], [("Dragon clip", "Make the wings slower\nand add rain")])
        self.assertIn("Dragon clip", self.ui.notesList.item(0).text())
        # a second note, then back to the first: each keeps its own words
        self.page.new_note()
        self.type_note("Logo idea", "Gold letters")
        self.page.shown()  # leaving and coming back reads them again
        titles = [self.ui.notesList.item(i).text().split("\n")[0] for i in range(self.ui.notesList.count())]
        self.assertEqual(titles, ["Logo idea", "Dragon clip"])  # the most recently changed first
        self.ui.notesList.setCurrentRow(1)
        self.assertEqual(self.ui.noteTextEdit.toPlainText(), "Make the wings slower\nand add rain")

    def test_search(self):
        self.page.shown()
        for title, text in (("Dragon clip", "wings"), ("Logo idea", "gold letters")):
            self.page.new_note()
            self.type_note(title, text)
        self.ui.notesSearchEdit.setText("GOLD")
        self.assertEqual(self.ui.notesList.count(), 1)
        self.assertEqual(self.ui.noteTitleEdit.text(), "Logo idea")
        self.ui.notesSearchEdit.setText("nothing like this")
        self.assertEqual(self.ui.notesList.count(), 0)
        self.assertFalse(self.ui.noteTextEdit.isEnabled())
        self.ui.notesSearchEdit.clear()
        self.assertEqual(self.ui.notesList.count(), 2)

    def test_sort(self):
        self.page.shown()
        for title in ("beta", "Alpha", "gamma"):
            self.page.new_note()
            self.type_note(title, "words")
        self.page.save_note()
        for number, title in enumerate(("beta", "Alpha", "gamma")):  # one after another, whatever the clock says
            note = next(note for note in self.page.notes if note.title == title)
            note.changed = 1000 + number
            note.save()
        self.page.reload()
        self.assertEqual(self.ui.notesCountLabel.text(), "3 notes")
        combo = self.ui.notesSortCombo
        self.ui.notesList.setCurrentRow(1)
        for key, order in (("newest", "gamma Alpha beta"), ("oldest", "beta Alpha gamma"), ("name", "Alpha beta gamma"),
                           ("name_back", "gamma beta Alpha")):
            combo.setCurrentIndex(combo.findData(key))
            combo.activated.emit(combo.currentIndex())
            titles = [self.ui.notesList.item(i).text().split("\n")[0] for i in range(self.ui.notesList.count())]
            self.assertEqual((titles, self.ui.noteTitleEdit.text()), (order.split(), "Alpha"), key)  # it stays open

    def test_clips_and_pictures_are_copied_into_the_note(self):
        self.page.shown()
        self.page.new_note()
        original = self.picture()
        clip = self.dir / "clip å.mp4"
        subprocess.run([video.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=1",
                        "-pix_fmt", "yuv420p", str(clip)], check=True, creationflags=video.NO_WINDOW)
        text_file = self.dir / "list.txt"
        text_file.write_text("not a picture", encoding="utf-8")
        self.page.add_files([str(original), str(clip), str(text_file), str(original)])
        note = self.page.note
        self.assertEqual(note.files, ["idea å.png", "clip å.mp4", "idea å_2.png"])  # never overwritten
        for name in note.files:
            self.assertTrue(note.path(name).is_file() and note.thumb(name).is_file(), name)
        self.assertEqual(len(self.messages), 1)
        self.assertIn("1 file skipped", self.messages[0])
        self.assertEqual(self.ui.noteFilesList.count(), 3)
        # the note's copies don't need the originals
        original.unlink()
        clip.unlink()
        self.page.shown()
        self.assertEqual(notes.load_all(self.gallery / "Notes")[0].files, ["idea å.png", "clip å.mp4", "idea å_2.png"])
        self.assertTrue(note.path("clip å.mp4").is_file())
        # Remove from note: the copy goes to the (stand-in) Recycle Bin
        self.ui.noteFilesList.setCurrentRow(0)
        self.page.remove_file()
        self.assertEqual(self.page.note.files, ["clip å.mp4", "idea å_2.png"])
        self.assertTrue((self.bin / "idea å.png").is_file())

    def test_right_click_menus(self):
        page, ui = self.page, self.ui
        page.shown()
        page.new_note()
        self.type_note("Beach", "waves first\nthen the fox")
        page.add_files([str(self.picture("waves.png")), str(self.picture("fox.png"))])
        page.new_note()
        self.type_note("Empty", "")
        page.save_note()
        self.parent.resize(1100, 700)
        ui.resize(1100, 700)
        self.parent.show()  # so the lists get their real size, with an empty place in them
        self.addCleanup(self.parent.hide)
        QTest.qWait(50)
        self.assertGreater(ui.notesList.viewport().height(), 300)

        def menu_of(view, row, choose=None):
            """Right-click that row of the list. Gives the menu's rows, and clicks the one to choose."""
            rows = []

            def answer(_page, menu):
                rows.extend("-" if action.isSeparator() else action.text() for action in menu.actions())
                if choose:
                    next(action for action in menu.actions() if action.text() == choose).trigger()
            with patch.object(notes_page.NotesPage, "show_menu", answer):
                view.customContextMenuRequested.emit(view.visualItemRect(view.item(row)).center())
            return rows
        row_of = lambda title: next(i for i in range(ui.notesList.count())
                                    if ui.notesList.item(i).text().split("\n")[0] == title)
        # a note: it is shown first. Copy text only when it has a text
        self.assertEqual(page.note.title, "Empty")
        self.assertEqual(menu_of(ui.notesList, row_of("Empty")), ["Rename", "-", "Add clip or picture…", "-", "Delete note"])
        with patch.object(notes_page, "copy_text") as copied:
            self.assertEqual(menu_of(ui.notesList, row_of("Beach"), "Copy text"),
                             ["Rename", "Copy text", "-", "Add clip or picture…", "-", "Delete note"])
        copied.assert_called_once_with("waves first\nthen the fox")
        self.assertEqual(page.note.title, "Beach")
        menu_of(ui.notesList, row_of("Beach"), "Rename")
        self.assertEqual(ui.noteTitleEdit.selectedText(), "Beach")
        more = self.picture("more.png")
        with patch.object(notes_page.QFileDialog, "getOpenFileNames", lambda *a: ([str(more)], "")):
            menu_of(ui.notesList, row_of("Beach"), "Add clip or picture…")
        self.assertEqual(page.note.files, ["waves.png", "fox.png", "more.png"])

        # a clip or picture in it
        page.open_in_viewer = lambda paths, at, _kept: opened.append(Path(paths[at]).name) or True
        opened = []
        self.assertEqual(menu_of(ui.noteFilesList, 1, "View"), ["View", "Show in folder", "Copy path", "-", "Remove from note"])
        self.assertEqual(opened, ["fox.png"])
        with patch.object(notes_page, "show_in_folder") as shown:
            menu_of(ui.noteFilesList, 0, "Show in folder")
        shown.assert_called_once_with(page.note.path("waves.png"))
        with patch.object(menus, "copy_text") as copied:
            menu_of(ui.noteFilesList, 0, "Copy path")
        copied.assert_called_once_with(f'"{page.note.path("waves.png")}"')
        menu_of(ui.noteFilesList, 1, "Remove from note")
        self.assertEqual(page.note.files, ["waves.png", "more.png"])
        self.assertTrue((self.bin / "fox.png").is_file())
        page.note.path("more.png").unlink()  # gone from the disk: it can only be removed
        self.assertEqual(menu_of(ui.noteFilesList, 1), ["Remove from note"])

        # nothing under the mouse: no menu
        with patch.object(notes_page.NotesPage, "show_menu") as opened_menu:
            ui.notesList.customContextMenuRequested.emit(ui.notesList.viewport().rect().bottomRight())
            ui.noteFilesList.customContextMenuRequested.emit(ui.noteFilesList.viewport().rect().bottomRight())
        opened_menu.assert_not_called()
        # Delete note asks first
        self.answer = QMessageBox.StandardButton.No
        menu_of(ui.notesList, row_of("Beach"), "Delete note")
        self.assertEqual(len(page.notes), 2)
        self.answer = QMessageBox.StandardButton.Yes
        menu_of(ui.notesList, row_of("Beach"), "Delete note")
        self.assertEqual([note.title for note in notes.load_all(self.gallery / "Notes")], ["Empty"])

    def test_dropping_with_no_note_starts_one(self):
        self.page.shown()
        self.page.add_files([str(self.picture())])
        self.assertEqual(len(notes.load_all(self.gallery / "Notes")), 1)
        self.assertEqual(self.page.note.files, ["idea å.png"])

    def test_delete_goes_to_the_recycle_bin(self):
        self.page.shown()
        self.page.new_note()
        self.type_note("Keep", "")
        self.page.new_note()
        self.type_note("Throw away", "")
        self.answer = QMessageBox.StandardButton.No
        self.page.delete_note()
        self.assertEqual(self.ui.notesList.count(), 2)  # said no: nothing happens
        self.answer = QMessageBox.StandardButton.Yes
        self.page.delete_note()
        self.assertEqual([n.title for n in notes.load_all(self.gallery / "Notes")], ["Keep"])
        self.assertEqual([notes.load(folder).title for folder in self.bin.iterdir()], ["Throw away"])
        self.assertEqual(self.ui.noteTitleEdit.text(), "Keep")

    def add_from(self, path, act):
        """+ Note for this file; act(window) is what the user does in the window."""
        def fake_exec(window):
            window.show()
            act(window)
            return window.result()
        button, green = QPushButton(self.parent), []
        with patch.object(notes_page.NoteWindow, "exec", fake_exec), \
                patch.object(notes_page, "flash_saved", green.append):
            self.page.add_from([str(path)], button)
        self.assertIn(green, ([], [button]))
        return bool(green)  # the button turned green

    def test_add_to_note_window(self):
        self.page.shown()
        self.page.new_note()
        self.type_note("Dragon clip", "fire")

        def into_saved(window):
            self.assertIs(window.parent(), self.parent)  # over the window that was clicked in
            self.assertEqual([window.choice.itemText(row) for row in range(window.choice.count())], ["New note", "Dragon clip"])
            self.assertTrue(window.title.isVisible() and not window.kept.isVisible())
            window.choice.setCurrentIndex(1)
            self.assertFalse(window.title.isVisible() or window.text.isVisible())
            window.save_button.click()
        self.assertTrue(self.add_from(self.picture(), into_saved))
        self.assertEqual((self.page.note.title, self.page.note.text, self.page.note.files), ("Dragon clip", "fire", ["idea å.png"]))
        other = self.picture("other.png", "#00ff00")
        self.assertFalse(self.add_from(other, lambda window: window.cancel_button.click()))  # makes nothing
        self.assertEqual(len(notes.load_all(self.gallery / "Notes")), 1)

        def into_first(window):
            window.choice.setCurrentIndex(1)
            window.save_button.click()

        def fill_in(window):
            window.task.wait()
            APP.processEvents()
            self.assertFalse(window.picture.pixmap().isNull())  # the file is shown
            QTest.keyClicks(window.title, "Green")
            QTest.keyClick(window.title, Qt.Key.Key_Return)  # on to the text, not Save
            self.assertTrue(window.isVisible())
            window.text.setPlainText("try it å\nagain")
            window.save_button.click()
        self.assertTrue(self.add_from(other, fill_in))
        saved = {n.title: n for n in notes.load_all(self.gallery / "Notes")}
        self.assertEqual({title: n.files for title, n in saved.items()},
                         {"Dragon clip": ["idea å.png"], "Green": ["other.png"]})
        self.assertEqual(saved["Green"].text, "try it å\nagain")
        self.assertEqual(self.ui.noteTextEdit.toPlainText(), "try it å\nagain")  # on the page too
        self.assertTrue(other.is_file())
        with patch.object(notes.Note, "add_file", side_effect=OSError("disk full")), \
                patch.object(notes_page.QMessageBox, "information", lambda *a: None):
            self.assertFalse(self.add_from(other, into_first))
        # "Later" when no folder is chosen yet: no window
        self.page, asked = notes_page.NotesPage(FakeGallery([]), self.parent), []
        self.where = "later"
        self.add_from(other, asked.append)
        self.assertEqual(asked, [])

    def test_a_broken_note_file_is_skipped(self):
        root = self.gallery / "Notes"
        (root / "0001").mkdir(parents=True)
        (root / "0001" / "note.json").write_text("{not json", encoding="utf-8")
        self.page.shown()
        self.assertEqual(self.ui.notesList.count(), 0)
        self.page.new_note()
        self.assertEqual(self.page.note.folder.name, "0002")  # the broken one is left alone

    def make_note(self):
        """A note with a title, text and a picture, as the page makes it."""
        self.page.shown()
        self.page.new_note()
        self.type_note("Dragon clip", "Make the wings slower")
        self.page.add_files([str(self.picture())])
        self.page.save_note()
        return self.page.note.folder

    def files_in(self, folder):
        return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}

    def test_a_deleted_note_file_comes_back_from_its_backup(self):
        folder = self.make_note()
        self.assertEqual((folder / "note.json.bak").read_bytes(), (folder / "note.json").read_bytes())
        (folder / "note.json").unlink()
        self.page.shown()
        note = self.page.find(folder)
        self.assertEqual((note.title, note.text, note.files), ("Dragon clip", "Make the wings slower", ["idea å.png"]))
        self.assertIn("1 note had a missing or damaged note file and was recovered. Nothing was deleted.",
                      self.ui.notesMessageLabel.text())
        self.assertTrue((folder / "note.json").is_file())  # written again, so it is told only once
        self.page.shown()
        self.assertNotIn("recovered", self.ui.notesMessageLabel.text())

    def test_a_damaged_note_file_is_kept_beside_the_recovered_note(self):
        folder = self.make_note()
        (folder / "note.json").write_text("{ damaged", encoding="utf-8")
        self.page.shown()
        self.assertEqual(self.page.find(folder).text, "Make the wings slower")
        self.assertEqual((folder / "note-damaged.json").read_text(encoding="utf-8"), "{ damaged")
        self.assertEqual(notes.read(folder / "note.json")["title"], "Dragon clip")

    def test_a_note_without_any_note_file_comes_back_with_its_files(self):
        folder = self.make_note()
        (folder / "note.json").unlink()
        (folder / "note.json.bak").unlink()
        self.page.shown()
        note = self.page.find(folder)
        self.assertEqual((note.title, note.files), ("Recovered note", ["idea å.png"]))
        self.assertIn("recovered", self.ui.notesMessageLabel.text())

    def test_folders_that_were_never_notes_are_left_alone(self):
        root = self.gallery / "Notes"
        (root / "Holiday").mkdir(parents=True)  # the user's own folder of pictures
        shutil.copyfile(self.picture(), root / "Holiday" / "beach.png")
        (root / "0007").mkdir()  # numbered, but nothing shows Kexvyn made it
        shutil.copyfile(self.picture(), root / "0007" / "sea.png")
        before = self.files_in(root)
        self.page.shown()
        self.assertEqual(self.ui.notesList.count(), 0)
        self.assertEqual(self.files_in(root), before)

    def test_recovering_never_removes_a_file(self):
        folder = self.make_note()
        (folder / "note.json").write_text("[]", encoding="utf-8")
        before = self.files_in(folder)
        self.page.shown()
        after = self.files_in(folder)
        for name, content in before.items():
            if name not in ("note.json", "note.json.bak"):
                self.assertEqual(after.get(name), content, name)
        self.assertEqual(after["note-damaged.json"], b"[]")


if __name__ == "__main__":
    unittest.main()
