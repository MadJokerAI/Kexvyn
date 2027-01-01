"""The Feed page, with real folders and files:  py -m unittest tests.test_feed"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))  # so test_app is found however the tests are started
import test_app  # noqa: E402  draws windows off-screen, as all the tests do; also gives ffmpeg() and wait_for()
from test_app import ffmpeg, pick_choice, wait_for

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (QCloseEvent, QColor, QImage, QImageIOHandler, QImageWriter, QKeyEvent, QKeySequence, QMouseEvent,
                           QPainter, QWheelEvent)
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from kexvyn import app as kexvyn_app
from kexvyn import comfy, feed_page, gallery, gallery_page, notes_page, shapes, sounds, widgets, win_thumbs
from kexvyn import viewer as viewer_module, viewer_keys
from kexvyn.gallery import Gallery

GRAPH = test_app.AppTest.GRAPH  # a ComfyUI prompt: "a red fox, {snow}", negative "blurry"


class Silent(viewer_module.QAudioOutput):
    """The viewer plays with sound, but the tests never make any."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMuted(True)


class FeedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.enterContext(patch.object(viewer_module, "QAudioOutput", Silent))
        self.boxes = []  # messages that would have been shown
        for module in (kexvyn_app, gallery_page, feed_page):
            for kind in ("information", "warning", "critical"):
                p = patch.object(module.QMessageBox, kind, lambda *a: self.boxes.append(a[2]))
                p.start()
                self.addCleanup(p.stop)
        for name, fake in (("to_system_trash", lambda folder: None), ("system_trash_usable", lambda path: False)):
            p = patch.object(gallery, name, fake)  # never the real Recycle Bin
            p.start()
            self.addCleanup(p.stop)
        # the viewer's "where should it be saved?" question, answered here: a new file, unless a test says otherwise
        self.asked, self.answer = [], (viewer_module.SAVE_NEW, False)
        p = patch.object(viewer_module.Viewer, "ask_where", lambda viewer: self.asked.append(1) or self.answer)
        p.start()
        self.addCleanup(p.stop)
        self.state_file = self.dir / "state.json"  # never the real one
        self.output = self.dir / "ComfyUI" / "output"
        self.output.mkdir(parents=True)
        self.open_window()

    def open_window(self):
        self.window = kexvyn_app.MainWindow(self.state_file)
        self.addCleanup(self.window.shut_down)
        self.window.audio.setMuted(True)
        self.window.music_audio.setMuted(True)
        self.ui = self.window.ui
        self.feed = self.window.feed
        self.f = self.feed.ui  # the Feed page's own controls
        self.ui.resize(1280, 800)
        self.ui.show()

    def restart(self):
        self.window.shut_down()
        self.ui.close()
        self.open_window()

    # ----- helpers
    def picture(self, name, color="#336699", age=0, folder=None, prompt=None):
        """A picture in the output folder, age seconds old."""
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        if prompt:
            image.setText("prompt", prompt)
        path = (folder or self.output) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        self.assertTrue(image.save(str(path)))
        when = time.time() - age
        os.utime(path, (when, when))
        return path

    def watch(self, folder, subfolders=True):
        """Add folder…, and the answer when it asks about the subfolders."""
        with patch.object(feed_page.QFileDialog, "getExistingDirectory", lambda *a: str(folder)), \
                patch.object(feed_page.FeedPage, "ask_subfolders", lambda *_: subfolders):
            self.click(self.f.feedAddFolderButton)

    def click(self, button):
        button.click()
        QApplication.processEvents()

    def open_feed(self):
        self.click(self.ui.feedPageButton)

    def names(self):
        view = self.f.feedList
        # "✓ " marks a file with the green tick: one already in a gallery
        return [("✓ " if view.item(i).data(feed_page.ADDED_ROLE) else "") + view.item(i).text()
                for i in range(view.count())] if view.isVisible() else []

    def thumbs_made(self):
        wait_for(lambda: all(feed_page.file_key(view_path) in self.feed.thumbs or
                             feed_page.file_key(view_path) in self.feed.failed
                             for view_path in (self.f.feedList.item(i).data(feed_page.PATH_ROLE)
                                               for i in range(self.f.feedList.count()))))

    def icon(self, row):
        """The file as the list draws it."""
        item = self.f.feedList.item(row)
        return self.feed.icon_for(item.data(feed_page.PATH_ROLE), item.data(feed_page.CHANGED_ROLE))

    def select(self, *names):
        view = self.f.feedList
        view.clearSelection()
        for i in range(view.count()):
            if view.item(i).text().removeprefix("✓ ") in names:
                if view.currentItem() is None or not view.currentItem().isSelected():
                    view.setCurrentItem(view.item(i))
                view.item(i).setSelected(True)
        QApplication.processEvents()

    def make_gallery(self, name="Gallery"):
        root = self.dir / name
        root.mkdir()
        with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(root)):
            self.window.gallery.choose_folder()
        return root

    def gallery_idle(self):
        page = self.window.gallery
        wait_for(lambda: all(task.isFinished() for task in page.tasks))
        QTest.qWait(50)

    # ----- tests
    def test_watched_folder_shows_newest_first_with_thumbnails(self):
        self.open_feed()
        self.assertEqual(self.f.feedEmptyLabel.text(), "Add a folder to watch, such as ComfyUI's output folder.")
        self.picture("old.png", age=300)
        self.picture("new.png", age=10)
        (self.output / "video").mkdir()
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=1", "-pix_fmt", "yuv420p", self.output / "video" / "clip.mp4")
        os.utime(self.output / "video" / "clip.mp4", (time.time() - 100,) * 2)
        self.watch(self.output)
        self.assertEqual(self.names(), ["new.png", "clip.mp4", "old.png"])  # newest first, subfolders too
        self.assertEqual(self.f.feedCountLabel.text(), "3 files")
        self.thumbs_made()
        self.assertEqual(len(self.feed.thumbs), 3)  # the clip's too, from one of its frames
        colour = self.feed.thumbs[feed_page.file_key(self.output / "new.png")][1].image().pixelColor(10, 10)
        for found, real in zip(colour.getRgb(), (0x33, 0x66, 0x99)):
            self.assertLessEqual(abs(found - real), 2)  # a JPEG is almost the same
        # Images or Videos only
        self.f.feedVideosCheck.setChecked(True)
        self.assertEqual(self.names(), ["clip.mp4"])
        self.f.feedImagesCheck.setChecked(True)  # both: everything
        self.assertEqual(len(self.names()), 3)

    def test_the_wheel_moves_one_row(self):
        picture = QImage(64, 64, QImage.Format.Format_RGB32)
        picture.fill(QColor("red"))
        for i in range(80):
            picture.save(str(self.output / f"{i:02}.png"))
        self.open_feed()
        self.watch(self.output)
        view = self.f.feedList
        bar = view.verticalScrollBar()
        self.thumbs_made()
        wait_for(lambda: bar.maximum() > 0)
        QTest.qWait(300)  # laid out again after the thumbnails arrived

        def wheel(angle, target=view.viewport()):
            event = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(0, 0), QPoint(0, angle), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(target, event)

        def tops():
            return sorted({view.visualItemRect(view.item(i)).top() for i in range(view.count())})

        row = tops()[1] - tops()[0]
        wheel(-120)
        self.assertEqual(bar.value(), row)
        self.assertIn(view.spacing(), tops())  # a whole row at the top
        wheel(-240)  # two notches at once
        self.assertEqual(bar.value(), 3 * row)
        wheel(120, bar)  # over the scroll bar too
        self.assertEqual(bar.value(), 2 * row)
        bar.setValue(2 * row + 5)  # dragged to between two rows: up goes to the start of this one
        wheel(120)
        self.assertEqual(bar.value(), 2 * row)
        for _ in range(100):
            wheel(-120)
        self.assertEqual(bar.value(), bar.maximum())  # the end can be reached
        # large and small thumbnails, without names too: every notch stops with a whole row at the top
        for names, side in ((False, 96), (False, 300), (True, 300), (True, 96)):
            self.f.feedNamesCheck.setChecked(names)
            self.f.feedSizeSlider.setValue(side)  # redrawn a moment after the slider stops
            QTest.qWait(300)
            bar.setValue(0)
            for _ in range(3):
                before = bar.value()
                wheel(-120)
                self.assertGreater(bar.value(), before)
                if bar.value() < bar.maximum():
                    self.assertIn(view.spacing(), tops(), (names, side))
        # a row taller than the window is gone through a window's height at a time
        self.f.feedSizeSlider.setValue(600)
        QTest.qWait(300)
        view.setFixedHeight(200)
        QTest.qWait(300)
        bar.setValue(0)
        row, height = tops()[1] - tops()[0], view.viewport().height()
        self.assertGreater(row, height)
        height = view.viewport().height()
        stops = []
        while bar.value() < row:
            wheel(-120)
            stops.append(bar.value())
        self.assertEqual(stops, [*range(height, row, height), row])  # nothing skipped, then the next row

    def test_new_files_show_up_by_themselves(self):
        self.picture("first.png", age=60)
        self.open_feed()
        self.watch(self.output)
        self.assertEqual(self.names(), ["first.png"])
        self.picture("second.png")  # as ComfyUI saves a new one
        wait_for(lambda: self.names() == ["second.png", "first.png"], 15)
        (self.output / "later").mkdir()  # a new subfolder is watched too
        wait_for(lambda: any("later" in folder for folder in self.feed.watcher.directories()), 15)
        self.picture("inside.png", folder=self.output / "later")
        wait_for(lambda: self.names()[:1] == ["inside.png"], 15)
        # while another page is shown, nothing is read; it catches up when the Feed is shown again
        self.click(self.ui.galleryPageButton)
        self.picture("meanwhile.png")
        wait_for(lambda: self.feed.dirty, 15)  # a slow computer may need more than SCAN_PAUSE to notice
        self.open_feed()
        self.assertEqual(self.names()[0], "meanwhile.png")

    def test_details_of_the_chosen_file(self):
        self.picture("fox.png", prompt=json.dumps(GRAPH))
        self.picture("plain.png", age=20)
        self.open_feed()
        self.watch(self.output)
        self.assertEqual(self.f.feedTitle.text(), "Nothing selected")
        self.assertFalse(self.f.feedOpenButton.isEnabled())
        self.select("fox.png")
        self.assertEqual(self.f.feedTitle.text(), "fox.png")
        self.assertTrue(self.f.feedMeta.text().startswith("output   ·   "))
        # as in the Gallery: the picture, then its resolution, then Positive
        self.assertRegex(self.f.feedFacts.text(), r"^\d+ × \d+$")
        QApplication.processEvents()
        tops = [part.y() for part in (self.f.feedFileButtons, self.f.feedPreview, self.f.feedFacts, self.f.feedPositiveLabel)]
        self.assertEqual(tops, sorted(tops))
        self.assertEqual(self.f.feedPositiveView.toPlainText(), "a red fox, {snow}")
        self.assertEqual(self.f.feedNegativeView.toPlainText(), "blurry")
        self.assertIsNotNone(self.f.feedPreview.pixmap())
        self.select("plain.png")
        self.assertEqual(self.f.feedPositiveView.toPlainText(), "")
        self.assertEqual(self.f.feedPositiveView.placeholderText(), "No prompt found in this file")
        opened = []
        with patch.object(feed_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            self.click(self.f.feedOpenButton)
        self.assertEqual(Path(opened[0]), self.output / "plain.png")

    def test_add_to_gallery_ticks_the_files(self):
        root = self.make_gallery("Pets")
        self.picture("cat.png", age=30)
        self.picture("dog.png", age=20)
        self.picture("other.png", age=10)
        self.open_feed()
        self.watch(self.output)
        self.assertEqual(self.f.feedGalleryCombo.currentText(), "Pets")
        self.select("cat.png", "dog.png")
        self.assertEqual(self.f.feedAddButton.text(), "+ Gallery (2)")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Animals", "", ""), None)):
            self.click(self.f.feedAddButton)
        self.gallery_idle()
        items = Gallery(root).load()["items"]
        self.assertEqual(sorted(item["file"] for item in items), ["cat.png", "dog.png"])
        self.assertEqual({item["category"] for item in items}, {"Animals"})
        self.assertEqual(self.names(), ["other.png", "✓ dog.png", "✓ cat.png"])
        self.assertEqual(self.f.feedStatus.text(), "Added 2 files to Pets.")
        self.assertIn("Already in the gallery: Pets 000", self.f.feedList.item(1).toolTip())
        self.assertTrue((self.output / "cat.png").is_file())  # copied, not moved
        # hidden when asked
        self.f.feedHideAddedCheck.setChecked(True)
        self.assertEqual(self.names(), ["other.png"])
        # known again after a restart, from the gallery's own notes
        self.f.feedHideAddedCheck.setChecked(False)
        self.window.save_state()
        self.restart()
        self.open_feed()
        wait_for(lambda: self.names() == ["other.png", "✓ dog.png", "✓ cat.png"])
        # cancelling the category window adds nothing
        self.select("other.png")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: None):
            self.click(self.f.feedAddButton)
        self.assertEqual(self.f.feedStatus.text(), "")
        self.assertEqual(len(Gallery(root).load()["items"]), 2)

    def drag_in_list(self, start, modifiers=Qt.KeyboardModifier.NoModifier):
        """Press in the Feed's list, move in small steps and let go. Returns the files of each drag it started."""
        area, dragged = self.f.feedList.viewport(), []

        def fake(drag, *_args):
            dragged.append([Path(url.toLocalFile()).name for url in drag.mimeData().urls()])
            return Qt.DropAction.CopyAction
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        steps = [(QEvent.Type.MouseButtonPress, 0, left, left)]
        steps += [(QEvent.Type.MouseMove, far, none, left) for far in (2, 4, 40, 60)]
        steps += [(QEvent.Type.MouseButtonRelease, 60, left, none)]
        with patch.object(feed_page.QDrag, "exec", fake):
            for kind, far, button, buttons in steps:
                where = QPointF(start) + QPointF(far, 0)
                QApplication.sendEvent(area, QMouseEvent(kind, where, area.mapToGlobal(where), button, buttons, modifiers))
        return dragged

    def test_files_are_dragged_out_of_the_list(self):
        for age, name in enumerate(("a.png", "b.png", "c.png")):
            self.picture(name, age=age * 10)
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        view = self.f.feedList
        middle = [view.visualItemRect(view.item(i)).center() for i in range(3)]
        # one that isn't selected yet is selected and dragged
        self.assertEqual(self.drag_in_list(middle[1]), [["b.png"]])
        self.assertEqual([Path(p).name for p in self.feed.chosen()], ["b.png"])
        # several selected files follow along
        self.select("a.png", "c.png")
        self.assertEqual(self.drag_in_list(middle[0]), [["a.png", "c.png"]])
        # from the empty space nothing is dragged
        empty = view.viewport().rect().bottomRight() - QPoint(80, 10)
        self.assertIsNone(view.itemAt(empty))
        self.assertEqual(self.drag_in_list(empty), [])
        self.assertEqual(self.drag_in_list(middle[0], Qt.KeyboardModifier.ControlModifier), [])
        # a click on one of several still selects only that one
        self.select("a.png", "c.png")
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=middle[0])
        self.assertEqual([Path(p).name for p in self.feed.chosen()], ["a.png"])

    def test_add_to_an_item_of_the_gallery(self):
        root = self.make_gallery("Pets")
        for name in ("cat.png", "dog.png"):
            self.picture(name)
        self.open_feed()
        self.watch(self.output)
        button = self.f.feedToItemButton
        self.f.feedList.clearSelection()
        self.assertFalse(button.isEnabled())
        self.select("cat.png", "dog.png")
        self.click(button)  # an empty gallery: says so
        self.assertIn("no items in Pets", self.f.feedStatus.text())
        kept = Gallery(root)
        for name, category in (("fox.png", "Forest"), ("owl.png", "Birds")):
            kept.add(self.picture(name, folder=self.dir / "other"), category)
        before = [(item["id"], item["file"]) for item in kept.load()["items"]]
        seen = []

        def pick(window):
            wait_for(lambda: not window.waiting)
            seen.extend(window.list.item(i).text().split()[0] for i in range(window.list.count()))
            window.search.setText("nothing like this")
            self.assertFalse(window.save_button.isEnabled())
            window.accept()
            self.assertEqual(window.result(), 0)  # still open
            window.search.setText("FOREST fox")
            self.assertTrue(window.save_button.isEnabled())
            return choice
        choice = 0
        self.enterContext(patch.object(feed_page.ItemWindow, "exec", pick))
        self.click(button)  # Cancel
        self.assertEqual(seen, ["0002", "0001"])
        self.assertFalse((root / "0001" / "versions").exists())
        choice = 1
        self.click(button)
        self.gallery_idle()
        self.assertEqual(sorted(p.name for p in (root / "0001" / "versions").iterdir()), ["cat.png", "dog.png"])
        self.assertEqual([(item["id"], item["file"]) for item in kept.load()["items"]], before)  # no new items
        self.assertFalse((root / "0002" / "versions").exists())
        self.assertEqual(self.f.feedStatus.text(), "Added 2 files to 0001 in Pets.")
        self.assertTrue((self.output / "cat.png").is_file())  # copied, not moved

    def test_the_button_turns_green_when_it_is_saved(self):
        self.make_gallery("Pets")
        for name in ("cat.png", "dog.png"):
            self.picture(name)
        self.open_feed()
        self.watch(self.output)
        self.select("cat.png")
        button, answer = self.f.feedAddButton, (("", "", ""), None)

        def is_green():
            wait_for(lambda: "#16a34a" in button.styleSheet(), 5)
        self.enterContext(patch.object(gallery_page.AddDialog, "ask", lambda dialog: answer))
        answer = None  # Cancel
        self.click(button)
        self.gallery_idle()
        self.assertEqual(button.styleSheet(), "")
        answer = ("", "", ""), None
        with patch.object(Gallery, "add", side_effect=OSError("disk full")):
            self.click(button)
            self.gallery_idle()
        self.assertIn("disk full", self.boxes.pop())
        self.assertEqual(button.styleSheet(), "")
        self.click(button)
        is_green()
        self.assertEqual(button.grab().toImage().pixelColor(6, button.height() // 2).name(), "#16a34a")
        widgets.flash_saved(button)  # again while it is still green: back to its own colour afterwards
        is_green()
        wait_for(lambda: button.styleSheet() == "", 5)
        self.assertNotEqual(button.grab().toImage().pixelColor(6, button.height() // 2).name(), "#16a34a")
        # in the viewer its own button; closed before the copying is done, nothing goes wrong
        self.feed.open_viewer()
        button = self.feed.viewer.add_button
        self.click(button)
        is_green()
        saved = threading.Event()
        real = Gallery.add

        def slow(*args, **kwargs):
            saved.wait(10)
            return real(*args, **kwargs)
        with patch.object(Gallery, "add", slow):
            self.click(button)
            self.feed.viewer.close()
            wait_for(lambda: self.feed.viewer is None)
            saved.set()
            self.gallery_idle()
        self.assertEqual(self.boxes, [])

    def test_remove_from_gallery(self):
        pets = self.make_gallery("Pets")
        birds = self.make_gallery("Birds")
        self.picture("cat.png", age=30)
        self.picture("dog.png", age=20)
        self.picture("bird.png", age=10)
        self.open_feed()
        self.watch(self.output)
        button = self.f.feedRemoveButton
        self.assertEqual((button.text(), button.isEnabled()), ("− Gallery", False))
        self.assertTrue(self.f.feedTitleTick.isHidden())
        for name, folder in (("cat.png", "Pets"), ("dog.png", "Pets"), ("bird.png", "Birds")):
            index = self.f.feedGalleryCombo.findText(folder)
            self.f.feedGalleryCombo.setCurrentIndex(index)
            self.f.feedGalleryCombo.activated.emit(index)
            self.select(name)
            with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
                self.click(self.f.feedAddButton)
            self.gallery_idle()
        self.assertEqual(self.names(), ["✓ bird.png", "✓ dog.png", "✓ cat.png"])
        # the button names the gallery of what is selected, and the tick shows in front of the title
        self.select("dog.png")
        self.assertEqual((button.text(), button.isEnabled()), ("− Gallery", True))
        self.assertTrue(button.toolTip().startswith("Remove from Pets."))
        self.assertFalse(self.f.feedTitleTick.isHidden())
        self.select("dog.png", "bird.png")
        self.assertEqual(button.text(), "− Gallery (2)")
        self.assertTrue(button.toolTip().startswith("Remove from galleries."))
        # asks first; No keeps it
        asked = []
        with patch.object(gallery_page.GalleryPage, "confirm", lambda page, text, action: asked.append(text) or False):
            self.select("dog.png")
            self.click(button)
        self.assertTrue(asked[0].startswith("Remove dog.png from Pets?"))
        self.assertEqual(len(Gallery(pets).load()["items"]), 2)
        with patch.object(gallery_page.GalleryPage, "confirm", lambda page, text, action: True):
            self.click(button)
        self.assertEqual([item["file"] for item in Gallery(pets).load()["items"]], ["cat.png"])
        self.assertEqual(self.f.feedStatus.text(), "Removed 1 file from Pets.")
        self.assertEqual(self.names(), ["✓ bird.png", "dog.png", "✓ cat.png"])
        self.assertTrue((self.output / "dog.png").is_file())  # the file here is not touched
        self.assertEqual((button.text(), button.isEnabled()), ("− Gallery", False))  # dog.png is still selected
        self.assertTrue(self.f.feedTitleTick.isHidden())
        # several at once, from two galleries
        self.select("cat.png", "bird.png")
        with patch.object(gallery_page.GalleryPage, "confirm", lambda page, text, action: True):
            self.click(button)
        self.assertEqual((Gallery(pets).load()["items"], Gallery(birds).load()["items"]), ([], []))
        self.assertEqual(self.f.feedStatus.text(), "Removed 2 files from Birds and Pets.")
        # the Gallery page's own Undo can put one back
        self.click(self.ui.galleryPageButton)
        self.click(self.ui.galleryUndoButton)
        self.open_feed()
        wait_for(lambda: sum(name.startswith("✓ ") for name in self.names()) == 1)  # its tick is back

    def test_double_click_opens_the_viewer(self):
        self.picture("a.png", age=30)
        self.picture("b.png", "#aa5500", age=20)
        self.picture("c.png", age=10)
        self.open_feed()
        self.watch(self.output)
        QTest.mouseDClick(self.f.feedPreview, Qt.MouseButton.LeftButton)
        self.assertIsNone(self.feed.viewer)  # nothing chosen yet
        self.select("b.png")
        QTest.mouseDClick(self.f.feedPreview, Qt.MouseButton.LeftButton)
        v = self.feed.viewer
        self.assertIsNotNone(v)  # Kexvyn's own viewer is the default
        self.assertEqual((v.name.text(), v.count.text()), ("b.png", "2 / 3"))  # the Feed's order: newest first
        self.assertEqual(v.canvas.image.pixelColor(5, 5).name(), "#aa5500")
        # the arrow keys and the mouse wheel go through the Feed's files, and the Feed follows
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual((v.name.text(), v.count.text()), ("a.png", "3 / 3"))
        self.assertEqual(self.feed.current(), str(self.output / "a.png"))
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(v.count.text(), "3 / 3")  # stays on the last one
        self.wheel(v.canvas, 120)  # wheel away from you: the previous file
        self.assertEqual(v.name.text(), "b.png")
        QTest.keyClick(v, Qt.Key.Key_Home)
        self.assertEqual(v.name.text(), "c.png")
        self.assertTrue(v.count.text().startswith("1 / "))
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(v.name.text(), "b.png")
        QTest.keyClick(v, Qt.Key.Key_Escape)  # Esc closes it
        QApplication.processEvents()
        wait_for(lambda: self.feed.viewer is None, 5)

    def test_viewer_follows_the_feeds_filter_and_plays_clips_silently(self):
        self.picture("still.png", age=30)
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        self.open_feed()
        self.watch(self.output)
        self.f.feedVideosCheck.setChecked(True)  # clips only
        self.select("clip.mp4")
        self.feed.double_clicked()
        v = self.feed.viewer
        self.assertEqual(v.count.text(), "1 / 1")  # the picture is filtered out, as on the Feed
        self.assertEqual(Path(v.player.source().toLocalFile()), self.output / "clip.mp4")
        self.assertIs(v.player.audioOutput(), v.audio)  # with sound
        self.assertEqual((v.edit_button.isVisible(), v.edit_button.isEnabled()), (True, False))  # no editing clips
        self.assertEqual(v.player.loops(), QMediaPlayer.Loops.Infinite)  # round and round
        wait_for(lambda: not v.canvas.image.isNull(), 15)  # a frame of the clip
        player = v.player
        v.closeEvent(QCloseEvent())  # what closing does first
        self.assertTrue(player.source().isEmpty())  # the file is let go
        v.close()
        wait_for(lambda: self.feed.viewer is None, 5)

    def test_copy_buttons_and_short_names(self):
        self.picture("a.png")
        self.open_feed()
        self.watch(self.output)
        self.assertEqual((self.f.feedPositiveCopy.isEnabled(), self.f.feedNegativeCopy.isEnabled()), (False, False))
        with patch.object(feed_page.comfy, "read_all", lambda _path: ("a red fox", "", [], {})):
            self.select("a.png")
            self.feed.show_details()
        self.assertEqual((self.f.feedPositiveCopy.isEnabled(), self.f.feedNegativeCopy.isEnabled()), (True, False))
        copied = []
        with patch.object(feed_page, "copy_text", lambda text, button: copied.append((text, button))):
            self.click(self.f.feedPositiveCopy)
        self.assertEqual(copied, [("a red fox", self.f.feedPositiveCopy)])

        metrics, name = self.f.feedList.fontMetrics(), "ComfyUI_long_name_00042_.png"
        wide = metrics.horizontalAdvance(name)
        self.assertEqual(feed_page.short_name(name, metrics, wide), name)
        self.assertEqual(feed_page.short_name(name, metrics, metrics.horizontalAdvance("ComfyUI_long_name_00042_")),
                         "ComfyUI_long_name_00042_")
        # on Mac and Linux elidedText() cuts a text that fits exactly
        strict = SimpleNamespace(horizontalAdvance=metrics.horizontalAdvance,
                                 elidedText=lambda text, where, room: metrics.elidedText(text, where, room - 1))
        self.assertEqual(feed_page.short_name(name, strict, metrics.horizontalAdvance("ComfyUI_long_name_00042_")),
                         "ComfyUI_long_name_00042_")
        for room in (wide * 2 // 3, 70):  # the number at the end stays
            short = feed_page.short_name(name, metrics, room)
            self.assertTrue("…" in short and short.endswith("42_"), short)
            self.assertLessEqual(metrics.horizontalAdvance(short), room)

    def test_viewer_zoom_and_drag_out(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        self.select("fox.png")
        self.feed.open_viewer()
        v, canvas = self.feed.viewer, self.feed.viewer.canvas
        dragged = []
        with patch.object(viewer_module, "file_drag", lambda source, path, picture=None: dragged.append(path)):
            self.drag(canvas)  # not zoomed in: the file is dragged out
            self.assertEqual([Path(path) for path in dragged], [self.output / "fox.png"])
            self.wheel(canvas, 120, Qt.KeyboardModifier.ControlModifier)  # Ctrl + wheel zooms in
            self.wheel(canvas, 120, Qt.KeyboardModifier.ControlModifier)
            self.wheel(canvas, 120, Qt.KeyboardModifier.ControlModifier)
            self.assertTrue(canvas.zoomed_in())
            self.assertEqual(v.name.text(), "fox.png")  # still the same file
            before = QPointF(canvas.offset)
            self.drag(canvas)  # zoomed in: dragging looks around, nothing is dragged out
            self.assertNotEqual(canvas.offset, before)
            self.assertEqual(len(dragged), 1)
            QTest.keyClick(v, Qt.Key.Key_0)  # back to the whole picture
            self.assertFalse(canvas.zoomed_in())
            self.drag(v.drag_button)  # the grip drags it out at any zoom
            self.assertEqual(len(dragged), 2)
        v.close()

    def test_viewer_clip_controls(self):
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=4", "-f", "lavfi", "-i", "sine=d=4", "-pix_fmt", "yuv420p",
               self.output / "sound.mp4")
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=2", "-pix_fmt", "yuv420p", self.output / "silent.mp4")
        for age, name in enumerate(("sound.mp4", "silent.mp4")):
            os.utime(self.output / name, (time.time() - age,) * 2)
        self.picture("still.png", age=30)
        self.open_feed()
        self.watch(self.output)
        self.select("sound.mp4")

        self.feed.open_viewer()
        v = self.feed.viewer
        bar, player = v.clip_bar, v.player
        playing = QMediaPlayer.PlaybackState.PlayingState
        wait_for(lambda: player.position() > 200 and player.hasAudio(), 15)
        self.assertTrue(bar.isVisible())
        self.assertTrue(bar.time.text().endswith("/ 0:04"))
        # Space and the button pause and play; held down, Space pauses once
        QTest.keyClick(v, Qt.Key.Key_Space)
        self.assertNotEqual(player.playbackState(), playing)
        self.assertEqual(v.name.text(), "sound.mp4")  # still this file
        again = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ", True)
        QApplication.sendEvent(v, again)
        self.assertNotEqual(player.playbackState(), playing)
        bar.hide_if_idle()
        self.assertTrue(bar.isVisible())  # stays while paused
        # a click on the slider jumps, also while paused
        slider = bar.slider
        QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=QPoint(slider.width() * 3 // 4, slider.height() // 2))
        wait_for(lambda: abs(player.position() - 3000) < 250)
        self.assertTrue(bar.time.text().startswith("0:0"))
        self.click(bar.pause_button)
        self.assertEqual(player.playbackState(), playing)
        # the sound: on at first, at full volume; M turns it off and on
        self.assertIs(player.audioOutput(), v.audio)
        self.assertEqual(bar.volume.value(), 100)
        QTest.keyClick(v, Qt.Key.Key_M)
        self.assertIsNone(player.audioOutput())
        self.assertEqual(bar.volume.value(), 0)
        QTest.keyClick(v, Qt.Key.Key_M)
        self.assertIs(player.audioOutput(), v.audio)
        self.assertEqual(bar.sound_button.toolTip(), "Sound off (M)")
        position = player.position()
        wait_for(lambda: player.position() != position)  # plays on
        # the bar hides, and the mouse over the clip shows it
        with patch.object(bar, "underMouse", lambda: False):
            bar.hide_if_idle()
        self.assertFalse(bar.isVisible())
        size = v.canvas.size()
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(60, 60), QPointF(v.canvas.mapToGlobal(QPoint(60, 60))),
                           Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(v.canvas, move)
        self.assertTrue(bar.isVisible())
        over = QPointF(slider.mapTo(v, slider.rect().center()))
        QTest.wheelEvent(v.windowHandle(), over, QPoint(0, -120))  # over the bar too: the next file
        QApplication.processEvents()
        self.assertEqual(v.name.text(), "silent.mp4")
        wait_for(lambda: player.position() > 0, 15)
        self.assertFalse(bar.sound_button.isEnabled())  # no sound in this one
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual((v.name.text(), bar.isVisible()), ("still.png", False))
        self.assertEqual(v.canvas.size(), size)  # nothing moved
        QApplication.sendEvent(v.canvas, move)
        self.assertFalse(bar.isVisible())  # not over a picture
        QTest.keyClick(v, Qt.Key.Key_Home)
        self.assertIs(player.audioOutput(), v.audio)  # the sound is still on
        wait_for(player.hasAudio, 15)
        self.click(bar.sound_button)
        self.assertIsNone(player.audioOutput())
        v.close()

    def test_viewer_click_pauses_and_volume(self):
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=4", "-f", "lavfi", "-i", "sine=d=4", "-pix_fmt", "yuv420p",
               self.output / "sound.mp4")
        self.picture("still.png", age=30)
        self.open_feed()
        self.watch(self.output)
        self.select("sound.mp4")
        self.feed.open_viewer()
        v = self.feed.viewer
        player, playing = v.player, QMediaPlayer.PlaybackState.PlayingState
        wait_for(lambda: player.position() > 100 and player.hasAudio(), 15)
        # a click on the clip pauses at once; another plays
        for paused in (True, False):
            QTest.mouseClick(v.canvas, Qt.MouseButton.LeftButton, pos=QPoint(80, 80))
            self.assertEqual(player.playbackState() != playing, paused)
        # a double-click is for full screen: the clip plays on
        middle = QPoint(80, 80)
        QTest.mouseClick(v.canvas, Qt.MouseButton.LeftButton, pos=middle)
        QTest.mouseDClick(v.canvas, Qt.MouseButton.LeftButton, pos=middle)
        self.assertTrue(v.isFullScreen())
        self.assertEqual(player.playbackState(), playing)
        QTest.keyClick(v, Qt.Key.Key_F)
        # dragging it out doesn't pause either
        with patch.object(v, "drag_out"):
            self.drag(v.canvas)
        self.assertEqual(player.playbackState(), playing)
        QTest.keyClick(v, Qt.Key.Key_Right)
        QTest.mouseClick(v.canvas, Qt.MouseButton.LeftButton, pos=middle)
        self.assertNotEqual(player.playbackState(), playing)  # nothing to play or pause on a picture
        self.assertFalse(v.clip_bar.isVisible())
        QTest.keyClick(v, Qt.Key.Key_Left)
        wait_for(lambda: player.position() > 100 and player.hasAudio(), 15)
        # the volume slider: heard while dragging, kept when let go
        slider = v.clip_bar.volume
        at = QPoint(slider.width() // 2, slider.height() // 2)
        QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=at)
        half = self.feed.viewer_volume
        self.assertTrue(40 <= half <= 60, half)
        self.assertEqual(slider.value(), half)
        self.assertLess(v.audio.volume(), 0.5)
        # at 0 the sound is off, and M brings back the volume from before
        QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=at)
        v.try_volume(3)
        v.try_volume(0)
        slider.setValue(0)
        QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=at)
        self.assertIsNone(player.audioOutput())
        QTest.keyClick(v, Qt.Key.Key_M)
        self.assertEqual((slider.value(), self.feed.viewer_volume), (half, half))
        # turned off with M only until Kexvyn is closed; the volume is remembered
        QTest.keyClick(v, Qt.Key.Key_M)
        v.close()
        self.restart()
        self.assertEqual((self.feed.viewer_sound, self.feed.viewer_volume), (True, half))
        # Settings: without sound, and a fixed volume
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertTrue(dialog.viewerSoundCheck.isChecked())
        self.assertEqual(dialog.volumeStartCombo.currentData(), "last")
        self.assertFalse(dialog.volumeFixedSlider.isEnabled())
        pick_choice(dialog.volumeStartCombo, "fixed")
        self.assertTrue(dialog.volumeFixedSlider.isEnabled())
        dialog.volumeFixedSlider.setValue(30)
        self.assertEqual(dialog.volumeFixedValue.text(), "30%")
        dialog.viewerSoundCheck.setChecked(False)
        self.feed.keep_viewer_volume(80)  # set in the viewer later
        self.restart()
        self.assertEqual((self.feed.viewer_sound, self.feed.viewer_volume), (False, 30))
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertFalse(dialog.viewerSoundCheck.isChecked())
        self.assertEqual(dialog.volumeStartCombo.currentData(), "fixed")

    def test_viewer_note_and_quick_clip(self):
        clip = self.output / "fox.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", clip)
        still = self.picture("still.png", age=10)
        out = self.dir / "quick"
        self.ui.useLogoCheck.setChecked(False)
        self.ui.useTextCheck.setChecked(False)
        self.ui.suffixEdit.setText("_quick")
        self.ui.outputFolderEdit.setText(str(out))
        self.window.presets = [{"name": "Quick", "settings": self.window.preset_settings(), "gallery": False}]
        self.open_feed()
        self.watch(self.output)
        self.select("fox.mp4")
        self.feed.open_viewer()
        v = self.feed.viewer
        menus = []
        with patch.object(kexvyn_app.MainWindow, "show_menu", lambda _window, menu, *a: menus.append(menu)):
            self.click(v.quick_button)
        self.assertEqual([action.text() for action in menus[0].actions()], ["Quick"])
        asked = []

        def save_as(window, _title, suggested, _kinds):
            asked.append((window, Path(suggested)))
            return answer, ""
        patcher = patch.object(kexvyn_app.QFileDialog, "getSaveFileName", save_as)
        patcher.start()
        self.addCleanup(patcher.stop)
        answer = ""  # cancelled: nothing is saved, and no empty folder is left
        menus[0].actions()[0].trigger()
        self.assertIsNone(self.window.quick)
        self.assertFalse(out.exists())
        self.assertEqual(asked, [(v, out / "fox_quick.mp4")])  # over the viewer, with the preset's folder and name
        answer = str(clip)  # the original is never written over
        menus[0].actions()[0].trigger()
        self.assertIsNone(self.window.quick)
        self.assertIn("the clip itself", self.boxes.pop())
        answer = str(self.dir / "mine")  # another name and folder; the ending is added
        menus[0].actions()[0].trigger()
        self.assertTrue(v.quick_button.text().endswith("%"))  # how far it is, on the button
        wait_for(lambda: self.window.quick is None, 60)
        self.assertEqual(v.quick_button.text(), viewer_module.SAVED)
        self.assertTrue((self.dir / "mine.mp4").is_file())
        wait_for(lambda: v.quick_button.text() == viewer_module.QUICK)
        # + Note: the same window as on the Feed, for the file shown
        asked, told = [], []
        self.window.notes.set_root(self.dir / "notes")
        with patch.object(notes_page.NoteWindow, "exec", lambda window: asked.append(window.parent())), \
                patch.object(viewer_module.QMessageBox, "information", lambda *a: told.append(a[2])):
            self.click(v.note_button)
            QTest.keyClick(v, Qt.Key.Key_Right)
            self.click(v.note_button)
            self.assertEqual(asked, [v, v])  # over the viewer
            self.assertFalse(v.quick_button.isEnabled())  # a picture
            # an edited picture: the edit is saved first, and Cancel adds nothing
            self.click(v.edit_button)
            self.click(v.panel.flip_h_button)
            with patch.object(v, "save_pressed", lambda: False):
                self.click(v.note_button)
                self.click(v.save_prompt_button)
            self.assertEqual((len(asked), self.window.prompts.prompts), (2, []))
            v.start_crop(1.0)  # while cropping it says why not
            self.click(v.note_button)
            self.click(v.save_prompt_button)
            self.assertEqual((len(asked), len(told)), (2, 2))
            self.assertIn("Finish the crop first", told[0])
            v.cancel_crop()
        with patch.object(v, "leave_ok", lambda: True):
            # without presets the menu leads to the Video page, and the viewer is out of the way
            self.window.go_to_video_page()
        self.assertEqual(self.window.page_name(), "video")
        wait_for(lambda: self.feed.viewer is None)

    def test_save_a_files_prompt(self):
        """+ Prompt on the Feed, in the viewer and in the Gallery makes a prompt on the Prompts page."""
        ui, page, saved = self.ui, self.window.gallery, self.window.prompts
        saved.set_root(self.dir / "prompts")
        self.enterContext(patch.object(saved, "ask_category", lambda _paths: ("Mine", "Own", "")))
        path = self.picture("a.png", prompt=json.dumps(GRAPH))
        positive, negative, _settings = comfy.read(path)
        self.assertTrue(positive)
        self.make_gallery()
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            page.add([str(path)])
            self.gallery_idle()
        self.click(ui.galleryPageButton)
        ui.galleryList.setCurrentRow(0)
        self.click(ui.galleryPromptButton)
        self.assertEqual((saved.prompt.text, saved.prompt.negative, saved.prompt.files), (positive, negative, ["a.png"]))
        self.assertEqual((saved.prompt.category, saved.prompt.subcategory), ("Mine", "Own"))
        self.click(ui.galleryOpenButton)
        self.click(self.feed.viewer.save_prompt_button)
        self.assertEqual(len(saved.prompts), 2)
        self.feed.viewer.close()
        sent = []
        self.feed.promptWanted.disconnect()
        self.feed.promptWanted.connect(lambda paths, button: sent.append((paths, button)))
        with patch.object(self.feed, "chosen", lambda: [path]):
            self.feed.show_buttons()
            self.click(self.f.feedPromptButton)
        self.assertEqual(sent, [([str(path)], self.f.feedPromptButton)])
        self.assertEqual(self.boxes, [])

    def test_a_version_shows_its_own_prompt(self):
        ui, page = self.ui, self.window.gallery
        root = self.make_gallery()
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            page.add([str(self.picture("a.png", prompt=json.dumps(GRAPH)))])
            self.gallery_idle()
        other = json.dumps(GRAPH).replace("a red fox, {snow}", "a grey wolf")
        versions = [self.picture("own.png", folder=self.dir / "elsewhere", prompt=other),
                    self.picture("bare.png", "#ff0000", folder=self.dir / "elsewhere")]
        for version in versions:
            page.gallery.add_edit("0001", version)
        page.refresh()
        self.click(ui.galleryPageButton)
        before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
        # file name -> the positive prompt shown, and whether it is said to be the original's
        wanted = {"a.png": ("a red fox, {snow}", False), "own.png": ("a grey wolf", False),
                  "bare.png": ("a red fox, {snow}", True)}
        strip = ui.galleryVersionsList
        for row in [*range(strip.count()), 0]:  # in the strip, and back to the original
            strip.setCurrentRow(row)
            text, borrowed = wanted[Path(strip.currentItem().data(gallery_page.ROLE)).name]
            self.assertEqual(ui.galleryPositiveView.toPlainText(), text)
            self.assertEqual(ui.galleryNegativeView.toPlainText(), "blurry")
            self.assertEqual(ui.galleryVersionNote.isVisibleTo(ui.galleryDetailCard), borrowed)
            self.assertEqual(bool(ui.galleryPositiveView.styleSheet()), borrowed)  # dimmed
        page.open_item(alone=True)
        v = self.feed.viewer
        QTest.keyClick(v, Qt.Key.Key_P)
        panel = v.prompt_panel
        QTest.keyClick(v, Qt.Key.Key_Home)
        for _ in v.paths:  # and in the viewer
            text, borrowed = wanted[Path(v.path()).name]
            self.assertEqual(panel.positive.toPlainText(), text)
            self.assertEqual(panel.note.isVisibleTo(panel), borrowed)
            self.assertEqual(bool(panel.positive.styleSheet()), borrowed)
            self.assertEqual(ui.galleryPositiveView.toPlainText(), text)  # the page follows
            QTest.keyClick(v, Qt.Key.Key_Right)
        v.close()
        self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)  # only read

    def test_category_and_thumbnails_of_a_saved_item(self):
        ui, page = self.ui, self.window.gallery
        root = self.make_gallery()
        clip = self.output / "b.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x180:r=25:d=4", clip)
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Animals", "", ""), [0.5, 2.0, 3.8])):
            page.add([str(clip)])
            self.gallery_idle()
        folder = root / "0001"
        self.click(ui.galleryPageButton)
        self.assertIn("thumbnails", ui.galleryFilingButton.toolTip())

        def files():
            return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}
        before, seen = files(), []

        def answer(change):
            def ask(dialog):
                seen.append([slider.value() for slider in dialog.sliders])
                return change(dialog)
            return patch.object(gallery_page.AddDialog, "ask", ask)
        with answer(lambda dialog: None):  # Cancel
            self.click(ui.galleryFilingButton)
        self.assertEqual(seen[-1], [5, 20, 38])  # starts at the moments picked before
        with answer(lambda dialog: (("Animals", "", ""), dialog.times())):  # Save with nothing changed
            self.click(ui.galleryFilingButton)
        self.assertEqual(files(), before)
        with answer(lambda dialog: (("Cars", "Red", ""), [1.0, 2.5, 3.0])):
            self.click(ui.galleryFilingButton)
        after = files()
        changed = {name for name in after if after[name] != before.get(name)}
        self.assertEqual(changed, {"gallery.json", "gallery.json.bak", "0001/info.json", "0001/thumb.jpg",
                                   "0001/thumb_mid.jpg", "0001/thumb_end.jpg"})
        self.assertEqual(set(after), set(before))  # nothing added or left over
        info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
        self.assertEqual((info["category"], info["subcategory"], info["thumb_at"]), ("Cars", "Red", [1.0, 2.5, 3.0]))
        item = page.current()
        self.assertEqual((item["category"], item["subcategory"]), ("Cars", "Red"))  # still selected
        self.assertIn("Red", page.data["subcategories"]["Cars"])
        # a frame that can't be taken: the old thumbnails stay
        with patch.object(gallery, "grab_frame", lambda *a, **k: False), answer(lambda dialog: (("Cars", "", ""), [0.1, 0.2, 0.3])):
            self.click(ui.galleryFilingButton)
        self.assertEqual(files(), after)
        self.assertIn("No picture could be taken", self.boxes.pop())

    def test_a_picture_is_moved_to_another_category(self):
        ui, page = self.ui, self.window.gallery
        root = self.make_gallery()
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Animals", "", ""), None)):
            page.add([str(self.picture("a.png"))])
            self.gallery_idle()
        self.click(ui.galleryPageButton)
        page.view = "Animals", "", ""
        page.refresh()
        thumb = (root / "0001" / "thumb.jpg").read_bytes()
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Cars", "", ""), dialog.times())):
            self.click(ui.galleryFilingButton)
        self.assertEqual((page.view, page.current()["category"]), (("Cars", "", ""), "Cars"))  # the view follows it
        self.assertEqual((root / "0001" / "thumb.jpg").read_bytes(), thumb)

    def test_gallery_opens_files_in_the_viewer(self):
        ui, page = self.ui, self.window.gallery
        root = self.make_gallery()
        paths = [self.picture("a.png", prompt=json.dumps(GRAPH)), self.output / "b.mp4", self.picture("c.png", "#ff0000")]
        ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", paths[1])
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            for path in paths:
                page.add([str(path)])
                self.gallery_idle()
        version = self.dir / "elsewhere" / "a_edit.png"
        self.picture("a_edit.png", folder=version.parent)
        page.gallery.add_edit("0001", version)
        page.refresh()
        self.click(ui.galleryPageButton)
        view = ui.galleryList

        def pick(item_id):
            for row in range(view.count()):
                if view.item(row).data(gallery_page.ROLE)["id"] == item_id:
                    view.setCurrentRow(row)
        before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
        pick("0001")
        self.click(ui.galleryOpenButton)  # the View button: only this item's files
        self.assertEqual([Path(path) for path in self.feed.viewer.paths], [root / "0001" / "a.png", version])
        self.feed.viewer.close()
        view.itemActivated.emit(view.currentItem())  # a double-click in the list: everything shown
        v = self.feed.viewer
        wanted = []  # what the Gallery shows, in its order, and after an item its versions
        for row in range(view.count()):
            item = view.item(row).data(gallery_page.ROLE)
            wanted += [page.gallery.media(item)] + ([version] if item["id"] == "0001" else [])
        self.assertEqual([Path(path) for path in v.paths], wanted)
        self.assertTrue(v.count.text().endswith("  ·  Original"))
        self.assertEqual(Path(v.path()), root / "0001" / "a.png")
        # kept copies: nothing in the viewer removes or changes them
        for button in (v.add_button, v.remove_button, v.delete_button, v.undo_button, v.tick):
            self.assertTrue(button.isHidden())
        for button in (v.note_button, v.prompt_button, v.share_button, v.quick_button):
            self.assertFalse(button.isHidden())
        with patch.object(self.feed, "delete_files") as delete, patch.object(self.feed, "undo_delete") as undo:
            QTest.keyClick(v, Qt.Key.Key_Delete)
            QTest.keyClick(v, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(delete.called or undo.called)
        # the prompt the Gallery shows, and the Gallery follows to the next file
        QTest.keyClick(v, Qt.Key.Key_P)
        self.assertEqual(v.prompt_panel.positive.toPlainText(), ui.galleryPositiveView.toPlainText())
        self.assertTrue(v.prompt_panel.positive.toPlainText())
        shown = set()
        QTest.keyClick(v, Qt.Key.Key_Home)
        for _ in v.paths:
            self.assertEqual(page.version() or page.gallery.media(page.current()), Path(v.path()))
            self.assertEqual("Version 1 of 1" in v.count.text(), Path(v.path()) == version)
            shown.add(Path(v.path()).name)
            QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(shown, {"a.png", "a_edit.png", "b.mp4", "c.png"})
        v.close()
        self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)  # only read
        # the card opens the file its thumbnail shows, whatever is picked in the strip: here a version chosen as thumbnail
        pick("0001")
        ui.galleryVersionsList.setCurrentRow(1)
        page.open_item()
        self.assertEqual(Path(self.feed.viewer.path()), root / "0001" / "a.png")
        self.feed.viewer.close()
        page.gallery.set_thumbnail("0001", str(version))
        page.refresh()
        self.gallery_idle()
        pick("0001")
        self.assertIsNone(page.version())
        page.open_item()
        v = self.feed.viewer
        self.assertEqual(Path(v.path()), version)
        self.assertEqual(page.version(), version)
        # and back to the original
        QTest.keyClick(v, Qt.Key.Key_Left)
        self.assertEqual((Path(v.path()), page.version()), (root / "0001" / "a.png", None))
        # one saved now can be reached at once, as the newest
        v.edit_button.setChecked(True)
        self.click(v.panel.left_button)
        self.assertTrue(v.save_edit())
        self.assertEqual((Path(v.path()).name, v.paths[v.index + 1]), ("a.png", str(v.last_saved)))
        v.edit_button.setChecked(False)
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(Path(v.path()), v.last_saved)
        self.assertIn("Version 1 of 2", v.count.text())
        self.assertEqual(page.version(), v.last_saved)
        # a double-click in the Versions strip: only that item's files
        v.close()
        pick("0001")
        strip = ui.galleryVersionsList
        files = [strip.item(row).data(gallery_page.ROLE) for row in range(strip.count())]
        strip.setCurrentRow(2)
        strip.itemActivated.emit(strip.item(2))
        v = self.feed.viewer
        self.assertEqual((v.paths, v.index, len(files)), (files, 2, 3))
        QTest.keyClick(v, Qt.Key.Key_Right)  # no further
        self.assertEqual((v.index, page.version()), (2, version))
        QTest.keyClick(v, Qt.Key.Key_Home)
        self.assertEqual((Path(v.path()), page.version()), (root / "0001" / "a.png", None))
        # renaming or removing while a clip plays: the viewer closes first, or Windows couldn't do it
        v.close()
        pick("0002")
        page.open_item()
        v = self.feed.viewer
        wait_for(lambda: v.player.position() > 0, 15)
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("new name", True)):
            self.click(ui.galleryRenameFileButton)
        self.assertTrue((root / "0002" / "new name.mp4").is_file())
        wait_for(lambda: self.feed.viewer is None)
        # the Windows program, when Settings says so
        self.feed.set_open_with(feed_page.WINDOWS)
        opened = []
        with patch.object(gallery_page.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile()).name)):
            view.itemActivated.emit(view.currentItem())
        self.assertEqual(opened, ["new name.mp4"])

    def test_a_sound_at_the_first_and_last_file(self):
        played = []
        self.enterContext(patch.object(sounds.QSoundEffect, "play", lambda effect: played.append(
            (Path(effect.source().toLocalFile()).name, effect.volume()))))
        for name in sounds.SOUNDS:
            self.assertTrue(sounds.file_of(name).is_file())
        for number in range(3):
            self.picture(f"{number}.png", age=10 * number)
        self.open_feed()
        self.watch(self.output)
        self.select("0.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        QTest.keyClick(v, Qt.Key.Key_Home)
        QTest.keyClick(v, Qt.Key.Key_Left)
        self.assertEqual(played, [])  # off at first
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertFalse(dialog.endVolumeSlider.isEnabled() or dialog.endSoundPlayButton.isEnabled())
        pick_choice(dialog.endSoundCombo, "drop")
        self.assertEqual([name for name, _loud in played], ["end_drop.wav"])  # heard when chosen
        dialog.endVolumeSlider.setValue(30)
        self.assertEqual(dialog.endVolumeValue.text(), "30%")
        dialog.endSoundPlayButton.click()
        self.assertLess(played[1][1], played[0][1])
        dialog.close()
        played.clear()

        def press(key, held=False):
            QApplication.sendEvent(v, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, "", held))
        press(Qt.Key.Key_Right)
        press(Qt.Key.Key_Right)
        self.assertEqual((v.index, played), (2, []))  # arriving at the last file is silent
        press(Qt.Key.Key_Right)
        self.assertEqual((v.index, len(played)), (2, 1))
        QTest.qWait(350)
        for _ in range(5):
            press(Qt.Key.Key_Right, held=True)  # held down: not again
        self.assertEqual(len(played), 1)
        QTest.qWait(350)
        press(Qt.Key.Key_Right)  # pressed anew
        self.assertEqual(len(played), 2)
        for _ in range(4):
            v.canvas.stepWanted.emit(1)  # the wheel still turning
        self.assertEqual(len(played), 2)
        press(Qt.Key.Key_Left)
        press(Qt.Key.Key_Left)
        press(Qt.Key.Key_Left)  # at once after another file was shown
        self.assertEqual((v.index, len(played)), (0, 3))
        v.close()
        self.restart()
        self.assertEqual((self.feed.end_sound.name, self.feed.end_sound.volume), ("drop", 30))

    def test_notes_open_files_in_the_viewer(self):
        page = self.window.notes
        page.set_root(self.dir / "Notes")
        page.new_note()
        clip = self.output / "b.mp4"
        self.output.mkdir(exist_ok=True)
        ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", clip)
        page.add_files([str(self.picture("a.png", prompt=json.dumps(GRAPH))), str(clip), str(self.picture("c.png"))])
        folder, files = page.note.folder, page.ui.noteFilesList
        self.click(self.ui.notesPageButton)
        files.setCurrentRow(0)
        files.itemDoubleClicked.emit(files.currentItem())
        v = self.feed.viewer
        self.assertEqual([Path(path) for path in v.paths], [folder / name for name in ("a.png", "b.mp4", "c.png")])
        for button in (v.remove_button, v.delete_button, v.undo_button):
            self.assertTrue(button.isHidden())
        with patch.object(self.feed, "add_to_gallery") as add:
            self.click(v.add_button)
        add.assert_called_once_with([str(folder / "a.png")], v.add_button)
        QTest.keyClick(v, Qt.Key.Key_P)
        self.assertIn("a red fox", v.prompt_panel.positive.toPlainText())
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(files.currentItem().data(notes_page.FILE_ROLE), "b.mp4")  # the page follows
        wait_for(lambda: v.player.position() > 0, 15)
        # removing the clip while it plays: the viewer closes first. Never the real Recycle Bin here
        moved = []

        def to_bin(path):
            moved.append(Path(path).name)
            Path(path).rename(self.dir / "in the bin.mp4")  # fails on Windows if the viewer still plays it
            return "bin"
        with patch.object(notes_page, "system_trash_usable", lambda _path: True), \
                patch.object(notes_page, "to_system_trash", to_bin), \
                patch.object(notes_page.QMessageBox, "question", lambda *a: notes_page.QMessageBox.StandardButton.Yes):
            self.click(page.ui.removeNoteFileButton)
        self.assertEqual(moved, ["b.mp4"])
        wait_for(lambda: self.feed.viewer is None)
        self.assertEqual(page.note.files, ["a.png", "c.png"])
        # a closed viewer no longer hears about files added to the Gallery; an open one shows its tick
        files.setCurrentRow(0)
        page.open_file()
        v, errors = self.feed.viewer, []
        key = self.feed.key(v.path())
        with patch.object(sys, "excepthook", lambda *error: errors.append(error)):
            self.assertTrue(v.tick.isHidden())
            self.window.gallery.filesAdded.emit("G", [(v.path(), "0001")])
            self.assertFalse(v.tick.isHidden())
        self.assertIn(key, self.feed.known)
        self.assertEqual(errors, [])
        # the Windows program, when Settings says so
        self.feed.set_open_with(feed_page.WINDOWS)
        files.setCurrentRow(1)
        opened = []
        with patch.object(notes_page.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile()).name)):
            self.click(page.ui.openNoteFileButton)
        self.assertEqual(opened, ["c.png"])
        self.assertEqual(self.boxes, [])

    def test_notes_divider(self):
        page, splitter = self.window.notes, self.window.notes.ui.notesSplitter
        page.set_root(self.dir / "Notes")
        page.new_note()
        page.add_files([str(self.picture("a.png"))])
        self.click(self.ui.notesPageButton)
        files = page.ui.noteFilesList
        wait_for(lambda: splitter.sizes()[1] == notes_page.FILES_HEIGHT)
        self.assertEqual(files.iconSize(), QSize(160, 100))  # as before the divider could be dragged
        handle, middle = splitter.handle(1), splitter.handle(1).rect().center()
        QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=middle)
        for up in (20, 20, 80):  # 120 in all: the handle moves along each time
            spot = middle - QPoint(0, up)
            QApplication.sendEvent(handle, QMouseEvent(
                                              QEvent.Type.MouseMove, QPointF(spot), QPointF(handle.mapToGlobal(spot)),
                                              Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                              Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=middle)
        dragged = splitter.sizes()[1]
        self.assertEqual(dragged, notes_page.FILES_HEIGHT + 120)
        self.assertEqual(files.iconSize().height(), 100 + 120)  # the thumbnails grew with it
        self.assertEqual(page.save()["notes_files_height"], dragged)
        # a much smaller window and back: the thumbnails keep their height
        size = self.ui.size()
        self.ui.resize(size.width(), 500)
        QTest.qWait(50)
        self.assertGreaterEqual(page.ui.noteTextEdit.height(), 80)
        self.ui.resize(size)
        wait_for(lambda: splitter.sizes()[1] == dragged)
        # remembered; a damaged setting is ignored
        page.files_height = 1
        page.restore({"notes_files_height": dragged})
        self.assertEqual(splitter.sizes()[1], dragged)
        for wrong in ("300", -5, True, None):
            page.restore({"notes_files_height": wrong})
            self.assertEqual(page.files_height, dragged)

    def edit_shown(self):
        """Turn the picture the viewer shows. Returns the viewer."""
        v = self.feed.viewer
        v.edit_button.setChecked(True)
        self.click(v.panel.right_button)
        return v

    def test_edit_from_the_gallery_makes_a_version(self):
        ui, page = self.ui, self.window.gallery
        root = self.make_gallery()
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            page.add([str(self.picture("a.png", prompt=json.dumps(GRAPH)))])
            self.gallery_idle()
        self.click(ui.galleryPageButton)
        ui.galleryList.setCurrentRow(0)
        media, versions = root / "0001" / "a.png", root / "0001" / "versions"
        original = media.read_bytes()
        self.feed.set_save_choice(ask=True, mode=viewer_module.SAVE_ORIGINAL)  # never over a kept copy, whatever is chosen
        page.open_item()
        v = self.edit_shown()
        self.assertTrue(v.panel.gallery_button.isHidden())
        with patch.object(v, "ask_where", side_effect=AssertionError("asked")):
            QTest.keyClick(v, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
        made = versions / "a_edit.png"
        self.assertIn("a new version", v.panel.status.text())
        self.assertEqual(QImage(str(made)).text("prompt"), json.dumps(GRAPH))  # ComfyUI's text comes along
        self.assertEqual(media.read_bytes(), original)
        self.assertEqual([edit["path"] for edit in page.gallery.load()["items"][0]["edits"]], ["versions/a_edit.png"])
        self.assertEqual(ui.galleryVersionsList.count(), 2)  # shown at once
        # Save as: anywhere but in a gallery or a note
        for target, works in ((media, False), (versions / "b.png", False), (self.dir / "copy.png", True)):
            with patch.object(viewer_module.QFileDialog, "getSaveFileName", lambda *a: (str(target), "")):
                self.click(v.panel.save_as_button)
            self.assertEqual("Not saved" in v.panel.status.text(), not works)
            self.assertEqual(target.is_file(), works or target == media)
        self.assertEqual(media.read_bytes(), original)
        # unsaved changes: Cancel also stops Rename and Remove in the Gallery
        self.click(v.panel.right_button)
        stay = viewer_module.QMessageBox.StandardButton
        with patch.object(viewer_module.QMessageBox, "question", lambda *a: stay.Cancel), \
                patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("new", True)), \
                patch.object(page, "confirm", lambda *a: True):
            self.click(ui.galleryRenameFileButton)
            self.click(ui.galleryRemoveButton)
        self.assertTrue(media.is_file())
        self.assertIs(self.feed.viewer, v)
        # another gallery folder is shown meanwhile: the version still goes to its own item
        self.make_gallery("Other")
        self.click(v.panel.save_button)
        self.assertTrue((versions / "a_edit_2.png").is_file())
        self.assertEqual(len(Gallery(root).load()["items"][0]["edits"]), 2)
        self.assertFalse((self.dir / "Other" / "0001").exists())
        v.close()
        self.assertEqual(self.boxes, [])

    def test_edit_from_a_note_adds_a_file(self):
        page = self.window.notes
        page.set_root(self.dir / "Notes")
        page.new_note()
        page.add_files([str(self.picture("a.png")), str(self.picture("c.png"))])
        note = page.note.folder
        self.click(self.ui.notesPageButton)
        page.ui.noteFilesList.setCurrentRow(0)
        original = (note / "a.png").read_bytes()
        self.feed.set_save_choice(ask=True, mode=viewer_module.SAVE_ORIGINAL)
        page.open_file()
        v = self.edit_shown()
        self.assertFalse(v.panel.gallery_button.isHidden())
        page.ui.noteTextEdit.setPlainText("typed just before")  # not written yet: it must not be lost
        self.click(v.panel.save_button)
        self.assertIn("a new file in this note", v.panel.status.text())
        self.assertEqual(page.note.files, ["a.png", "c.png", "a_edit.png"])
        self.assertTrue(page.note.thumb("a_edit.png").is_file())
        self.assertEqual((note / "a.png").read_bytes(), original)
        self.assertEqual(page.ui.noteTextEdit.toPlainText(), "typed just before")
        # another note is shown meanwhile: the file still goes to its own note, and the other one stays shown
        page.new_note()
        other = page.note.folder
        self.click(v.panel.right_button)
        self.click(v.panel.save_button)
        self.assertEqual((page.note.folder, page.note.files), (other, []))
        first = notes_page.notes.load(note)
        self.assertEqual((first.files, first.text), (["a.png", "c.png", "a_edit.png", "a_edit_2.png"], "typed just before"))
        v.close()
        self.assertEqual(self.boxes, [])

    def test_viewer_keys_window(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        self.select("fox.png")
        self.feed.open_viewer()
        v = self.feed.viewer

        def shown():
            """The texts in the open window, or None when it is closed."""
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            found = v.findChild(viewer_keys.KeysWindow)
            return found and [label.text() for label in found.findChildren(QLabel)]
        self.click(v.keys_button)
        texts = shown()
        # every key the viewer knows is in the list, whatever is added later
        names = {Qt.Key.Key_Right: "→", Qt.Key.Key_Left: "←", Qt.Key.Key_PageDown: "Page Down", Qt.Key.Key_PageUp: "Page Up",
                 Qt.Key.Key_Plus: "+", Qt.Key.Key_Equal: "+", Qt.Key.Key_Minus: "−", Qt.Key.Key_Delete: "Delete"}
        listed = [key for text in texts for key in text.split("  ")]
        for key in v.keys:
            self.assertIn(names.get(key) or QKeySequence(key).toString(), listed)
        for close in (Qt.Key.Key_Escape, Qt.Key.Key_Question, Qt.Key.Key_F1):
            QTest.keyClick(v.findChild(viewer_keys.KeysWindow), close)
            self.assertIsNone(shown())
            self.assertTrue(v.isVisible())  # only the list closes
            QTest.keyClick(v, Qt.Key.Key_F1)
            self.assertTrue(shown())
        for label in v.findChild(viewer_keys.KeysWindow).findChildren(QLabel):
            if label.wordWrap():  # no text is cut off
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())
        self.assertTrue(any("deleted file" in text for text in texts))
        v.close()
        # files of the Gallery and the notes: nothing is deleted there, so those keys aren't listed
        window = viewer_keys.KeysWindow(self.ui, kept=True)
        texts = [label.text() for label in window.findChildren(QLabel)]
        self.assertFalse(any("deleted file" in text for text in texts) or "Delete" in texts)
        window.close()

    def test_viewer_top_bar_can_be_hidden(self):
        def move():
            where = QPointF(60, 50)
            QApplication.sendEvent(v.canvas, QMouseEvent(
                QEvent.Type.MouseMove, where, QPointF(v.canvas.mapToGlobal(where.toPoint())),
                Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
        self.picture("a.png")
        self.open_feed()
        self.watch(self.output)
        self.select("a.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertTrue(v.top.isVisible())
        self.click(v.hide_bar_button)
        self.assertFalse(v.top.isVisible() or v.show_bar_button.isVisible())
        self.assertFalse(self.feed.save()["viewer_top_bar"])
        move()
        self.assertTrue(v.show_bar_button.isVisible())
        v.show_bar_timer.timeout.emit()  # the mouse rests: the arrow goes away
        self.assertFalse(v.show_bar_button.isVisible())
        v.close()
        self.feed.open_viewer()  # it is remembered for the next viewer
        v = self.feed.viewer
        self.assertFalse(v.top.isVisible())
        move()
        self.click(v.show_bar_button)
        self.assertTrue(v.top.isVisible() and self.feed.save()["viewer_top_bar"])
        self.assertFalse(v.show_bar_button.isVisible())

    def test_search(self):
        self.picture("hill.png", age=40)  # found by its name only
        self.picture("a.png", age=30, prompt=json.dumps(GRAPH))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:d=1", "-pix_fmt", "yuv420p", self.output / "b.mp4")
        self.open_feed()
        self.watch(self.output)
        f, page = self.f, self.feed
        everything = self.names()
        self.select("a.png")
        positive = f.feedPositiveView.toPlainText()
        word = positive.split()[0].strip(",.")
        marked = lambda: [mark.cursor.selectedText().casefold() for mark in f.feedPositiveView.extraSelections()]
        self.click(self.ui.topSearchButton)
        self.assertFalse(f.feedFindBar.isHidden())
        # All files: only those with the word in their prompts are shown, read in the background
        f.feedFindEdit.setText(word)
        self.assertTrue(page.spinner.isVisible())  # still reading
        self.assertIn("to read", f.feedFindCount.text())
        wait_for(lambda: page.read_task is None and not page.unread())
        wait_for(lambda: not page.spinner.isVisible())
        wait_for(lambda: self.names() == ["a.png"])
        f.feedList.setCurrentRow(-1)
        f.feedList.clearSelection()
        page.show_search_count()
        self.assertEqual(f.feedFindCount.text(), "1 found")  # nothing selected: not "No matches"
        self.select("a.png")
        self.assertIn(word.casefold(), marked())
        self.assertFalse(f.feedImagesCheck.isEnabled())
        f.feedFindEdit.setText("hill")
        self.assertIn("hill.png", self.names())
        f.feedFindEdit.setText("nothing like it")
        self.assertEqual((self.names(), f.feedEmptyLabel.text()), ([], "No files found"))
        # Videos: the picture with the word is left out
        f.feedFindScopeCombo.setCurrentIndex(2)
        f.feedFindScopeCombo.activated.emit(2)
        f.feedFindEdit.setText(word)
        self.assertNotIn("a.png", self.names())
        # This file: the whole list, and only the selected one's matches
        self.click(f.feedFindThisButton)
        self.assertEqual(self.names(), everything)
        self.select("a.png")
        self.assertIn(word.casefold(), marked())
        self.assertTrue(f.feedFindCount.text().startswith("Match 1 of"))
        QTest.keyClick(f.feedFindEdit, Qt.Key.Key_Escape)
        self.assertEqual((f.feedFindBar.isHidden(), marked(), self.names()), (True, [], everything))
        self.assertTrue(f.feedImagesCheck.isEnabled())

    def test_search_remembers_what_was_read_only_when_asked(self):
        self.picture("a.png", age=30, prompt=json.dumps(GRAPH))
        self.picture("b.png", age=20)
        self.open_feed()
        self.watch(self.output)
        saved = self.state_file.with_suffix(".searchtexts.json")

        def search():
            self.click(self.ui.topSearchButton)
            self.f.feedFindEdit.setText("fox")
            wait_for(lambda: self.feed.read_task is None and not self.feed.unread() and self.names() == ["a.png"])

        def reopen():
            self.restart()
            self.open_feed()
        self.assertFalse(self.feed.texts.remember)  # off from the start
        search()
        reopen()
        self.assertFalse(saved.exists())
        self.assertEqual(self.feed.texts.known, {})
        # turned on in Settings: written when Kexvyn closes, and not read again
        self.window.show_app_settings()
        box = self.window.settings_dialog.rememberSearchCheck
        box.setChecked(True)
        search()
        reopen()
        self.assertTrue(saved.exists() and self.feed.texts.remember)
        with patch.object(feed_page, "searchable", lambda path: self.fail("read again")):
            search()
        # a deleted file is forgotten
        (self.output / "b.png").unlink()
        self.feed.rescan()
        self.restart()
        self.assertEqual([Path(key).name for key in self.feed.texts.known], ["a.png"])
        # a folder that can't be reached keeps what was read
        self.output.rename(self.output.with_name("away"))
        self.open_feed()
        self.restart()
        self.assertEqual(len(self.feed.texts.known), 1)
        # turned off: the file is deleted
        self.window.show_app_settings()
        box = self.window.settings_dialog.rememberSearchCheck
        self.assertTrue(box.isChecked())
        box.setChecked(False)
        self.assertFalse(saved.exists())

    def test_search_waits_for_the_typing_with_many_files(self):
        self.picture("a.png", age=30, prompt=json.dumps(GRAPH))
        self.picture("b.png", age=20)
        self.open_feed()
        self.watch(self.output)
        with patch.object(feed_page, "TYPING_MANY", 2):
            self.click(self.ui.topSearchButton)
            self.f.feedFindEdit.setText("fox")
            self.assertEqual(len(self.names()), 2)  # not yet
            wait_for(lambda: self.names() == ["a.png"])
            self.click(self.ui.topSearchButton)  # closing doesn't wait
            self.assertEqual(len(self.names()), 2)

    def test_sorting(self):
        self.picture("b.png", age=30)
        self.picture("C.png", age=20)
        big = QImage(600, 600, QImage.Format.Format_RGB32)
        big.fill(QColor("#336699"))
        self.assertTrue(big.save(str(self.output / "a.bmp")))  # much the largest, and the newest
        self.open_feed()
        self.watch(self.output)

        def pick(text):
            combo = self.f.feedSortCombo
            at = combo.findText(text)
            combo.setCurrentIndex(at)
            combo.activated.emit(at)
            return self.names()
        self.assertEqual(self.f.feedSortCombo.currentText(), "Newest")
        self.assertEqual(self.names(), ["a.bmp", "C.png", "b.png"])
        self.assertEqual(pick("Oldest"), ["b.png", "C.png", "a.bmp"])
        self.assertEqual(pick("Name A–Z"), ["a.bmp", "b.png", "C.png"])
        self.assertEqual(pick("Name Z–A"), ["C.png", "b.png", "a.bmp"])
        self.assertEqual(pick("Largest file")[0], "a.bmp")
        self.assertEqual(pick("Smallest file")[-1], "a.bmp")
        with patch.object(feed_page, "MOST_SHOWN", 2):  # sorted first, then cut
            self.assertEqual(pick("Oldest"), ["b.png", "C.png"])
            self.assertEqual(self.f.feedCountLabel.text(), "The first 2 of 3 files")
        self.restart()
        self.open_feed()
        self.assertEqual(self.f.feedSortCombo.currentText(), "Newest")  # not remembered

    def test_viewer_prompt_panel(self):
        self.picture("a.png", age=30)  # no prompt
        self.picture("b.png", age=20, prompt=json.dumps(GRAPH))
        self.open_feed()
        self.watch(self.output)
        self.select("b.png")
        positive, negative = self.f.feedPositiveView.toPlainText(), self.f.feedNegativeView.toPlainText()
        self.assertTrue(positive and negative)
        self.feed.open_viewer()
        v = self.feed.viewer
        panel = v.prompt_panel
        self.assertFalse(panel.isVisible())  # closed at first
        QTest.keyClick(v, Qt.Key.Key_P)
        self.assertTrue(panel.isVisible() and v.prompt_button.isChecked())
        self.assertEqual((panel.positive.toPlainText(), panel.negative.toPlainText()), (positive, negative))
        self.copied = []  # never the real clipboard
        clipboard = type("Clipboard", (), {"setText": lambda _self, text: self.copied.append(text)})()
        later = []  # "Copied" is shown for a moment: the test ends that moment itself, however slow the computer is
        with patch.object(widgets.QGuiApplication, "clipboard", lambda: clipboard), \
                patch.object(widgets.QTimer, "singleShot", lambda *args: later.append(args[-1])):
            self.click(panel.copy_positive)
            self.click(panel.copy_negative)
        self.assertEqual(self.copied, [positive, negative])
        self.assertEqual((panel.copy_positive.text(), panel.copy_negative.text()), ("Copied", "Copied"))
        for action in later:
            action()
        self.assertEqual((panel.copy_positive.text(), panel.copy_negative.text()), ("", ""))
        # the line between the prompts: the closed Settings bar stays, and an opened one hides the line
        line, high = panel.divider, panel.positive.height()
        line.set_share(0.3)
        line.moved.emit()
        QTest.qWait(50)
        self.assertLess(panel.positive.height(), high)
        self.assertEqual(self.feed.save()["viewer_prompt_split"], 0.3)
        self.assertTrue(line.isVisible())
        panel.open_settings(True)
        self.assertEqual(panel.settings.y(), min(panel.settings.y(), panel.copy_negative.y() - 4))
        self.assertFalse(line.isVisible())
        panel.open_settings(False)
        self.assertTrue(line.isVisible())
        # it stays open on the next file, and its keys are still the viewer's after a click in the text
        QTest.mouseClick(panel.positive.viewport(), Qt.MouseButton.LeftButton)
        QTest.keyClick(panel.positive, Qt.Key.Key_Right)
        self.assertEqual(v.name.text(), "a.png")
        self.assertTrue(panel.isVisible())
        self.assertEqual((panel.positive.toPlainText(), panel.copy_positive.isEnabled()), ("", False))
        QTest.keyClick(panel.positive, Qt.Key.Key_Left)
        self.assertEqual((panel.positive.toPlainText(), panel.copy_positive.isEnabled()), (positive, True))
        # Settings: hidden at first; the arrow opens them over the negative prompt
        sheet = panel.settings
        self.assertFalse(sheet.view.isVisible() or sheet.copy.isVisible())
        self.assertLessEqual(panel.negative.geometry().bottom(), sheet.y())  # nothing is covered
        self.click(sheet.header)
        self.assertTrue(sheet.view.isVisible())
        self.assertLessEqual(sheet.y(), panel.copy_negative.y())
        self.assertEqual(sheet.geometry().bottom(), panel.rect().bottom())
        self.assertIn("Model", sheet.view.toPlainText())
        picture = panel.grab().toImage()  # solid: the positive prompt doesn't show through beside the arrow
        ratio = picture.devicePixelRatio()
        self.assertEqual(picture.pixelColor(round(40 * ratio), round((sheet.y() + 20) * ratio)),
                         picture.pixelColor(round(4 * ratio), round(60 * ratio)))
        with patch.object(widgets.QGuiApplication, "clipboard", lambda: clipboard):
            self.click(sheet.copy)
        self.assertIn("Model: ", self.copied[-1])
        # a long list goes over the positive prompt too, but never outside the panel
        rows = [(f"Setting {number}", "value") for number in range(200)]
        panel.show_prompt(positive, negative, rows[:3])
        low = sheet.y()
        panel.show_prompt(positive, negative, rows)
        self.assertLess(sheet.y(), low)
        self.assertEqual(sheet.y(), 0)
        QTest.keyClick(sheet.view, Qt.Key.Key_Right)  # the next file; open there too
        self.assertEqual((sheet.view.toPlainText(), sheet.view.placeholderText()), ("", "No settings found in this file"))
        self.assertFalse(sheet.copy.isEnabled())
        QTest.keyClick(v, Qt.Key.Key_Left)
        self.click(sheet.header)  # hidden again
        self.assertFalse(sheet.view.isVisible())
        self.click(sheet.header)
        # beside the Edit panel, and remembered
        self.click(v.edit_button)
        self.assertTrue(panel.isVisible() and v.panel_area.isVisible())
        v.close()
        self.window.save_state()
        self.restart()
        self.open_feed()
        self.select("b.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertTrue(v.prompt_panel.isVisible() and v.prompt_panel.settings.view.isVisible())
        self.assertEqual(v.prompt_panel.positive.toPlainText(), positive)
        self.assertIsNot(v.focusWidget(), v.prompt_panel.positive)  # not as if it was clicked
        QTest.keyClick(v, Qt.Key.Key_P)
        self.assertFalse(v.prompt_panel.isVisible())
        v.close()

    def test_shapes_are_read_from_the_file(self):
        def save(name, width, height, turned=False):
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(QColor("#336699"))
            writer = QImageWriter(str(self.output / name))
            if turned:
                writer.setTransformation(QImageIOHandler.Transformation.TransformationRotate90)
            self.assertTrue(writer.write(image))
            return self.output / name
        self.assertEqual(shapes.quick(save("a.png", 300, 200)), 1.5)
        self.assertEqual(shapes.quick(save("b.webp", 200, 400)), 0.5)
        self.assertEqual(shapes.quick(save("c.jpg", 300, 200)), 1.5)
        self.assertAlmostEqual(shapes.quick(save("d.jpg", 300, 200, turned=True)), 2 / 3)  # as a phone saves it
        clip, turned, sound = (self.output / name for name in ("clip.mp4", "turned.mp4", "sound.mp4"))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x320:d=1", "-pix_fmt", "yuv420p", clip)
        ffmpeg("-display_rotation", "90", "-i", clip, "-c", "copy", turned)
        ffmpeg("-f", "lavfi", "-i", "sine=d=1", "-i", clip, "-map", "0", "-map", "1", sound)  # the sound comes first
        self.assertEqual([shapes.quick(path) for path in (clip, turned, sound)], [2, 0.5, 2])
        self.assertEqual([shapes.slow(path) for path in (clip, turned, sound)], [2, 0.5, 2])
        other = self.output / "clip.mkv"
        ffmpeg("-i", clip, "-c", "copy", other)
        self.assertEqual((shapes.quick(other), shapes.slow(other)), (None, 2))  # only FFprobe knows these
        half = self.output / "half.mp4"
        half.write_bytes(clip.read_bytes()[:500])  # still being written
        self.assertEqual((shapes.quick(half), shapes.slow(half)), (None, None))

    def test_list_does_not_move_while_thumbnails_load(self):
        for number in range(40):
            width, height = ((200, 300), (300, 200), (200, 200), (100, 200))[number % 4]
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(QColor("#336699"))
            image.save(str(self.output / f"{number:02}.png"))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x320:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        ffmpeg("-i", self.output / "clip.mp4", "-c", "copy", self.output / "clip.mkv")
        held = []
        for at_once in (0.1, -1):  # the shapes read at once, and all of them in the background
            with patch.object(feed_page, "SHAPE_TIME", at_once):
                self.open_feed()
                feed, view = self.feed, self.f.feedList
                make = feed.maker.want
                feed.maker.want = held.append  # no thumbnails yet
                self.watch(self.output)
                wait_for(lambda: feed.shape_task is None and not feed.shapes_quick and not feed.shapes_slow)
            QApplication.processEvents()
            places = [view.visualItemRect(view.item(i)) for i in range(view.count())]
            wide = {view.item(i).text(): round(places[i].width() - 12) for i in range(view.count())}
            self.assertEqual((wide["00.png"], wide["01.png"], wide["02.png"], wide["clip.mp4"], wide["clip.mkv"]),
                             (100, 210, 140, 280, 280))  # 140 high, and as wide as the picture is
            moved = []
            view.verticalScrollBar().rangeChanged.connect(lambda *_: moved.append(1))
            make(held[-1])
            self.assertEqual(len(held[-1]), 42)
            self.thumbs_made()
            QTest.qWait(250)
            self.assertEqual(moved, [])
            self.assertEqual([view.visualItemRect(view.item(i)) for i in range(view.count())], places)
            # remembered: nothing is read again after a restart
            self.restart()
            with patch.object(shapes, "quick", side_effect=AssertionError), \
                    patch.object(shapes, "slow", side_effect=AssertionError):
                self.open_feed()
                wait_for(lambda: self.f.feedList.count() == 42)
                self.assertIsNone(self.feed.shape_task)
            # start over without them
            self.f.feedFolderList.setCurrentRow(1)
            self.click(self.f.feedRemoveFolderButton)
            self.window.shut_down()
            self.ui.close()
            self.state_file.with_suffix(".shapes.json").unlink()
            self.open_window()

    def test_rows_are_right_while_shapes_are_still_read(self):
        """A folder that is slow to read: the files already known are laid out right, before the rest is known."""
        for number in range(40):
            image = QImage(200, 300, QImage.Format.Format_RGB32)
            image.fill(QColor("#336699"))
            path = self.output / f"{number:02}.png"
            image.save(str(path))
            os.utime(path, (time.time() - number,) * 2)
        quick, read, go_on = shapes.quick, [], threading.Event()
        self.addCleanup(go_on.set)  # so nothing waits for it if the test fails

        def slowly(path):
            read.append(path)
            if len(read) > 10:  # the rest waits until the test has looked, however busy the computer is
                go_on.wait(30)
            else:
                time.sleep(0.1)
            return quick(path)
        self.open_feed()
        feed, view = self.feed, self.f.feedList
        self.f.feedNamesCheck.setChecked(False)
        feed.set_size(300)

        def widths():
            return {view.visualItemRect(view.item(i)).width() for i in range(view.count())}
        with patch.object(shapes, "quick", slowly), patch.object(feed_page, "SHAPE_TIME", -1), \
                patch.object(feed_page, "SHAPE_BATCH", 0.2), \
                patch.object(feed.maker, "want", lambda _files: None):  # no thumbnails: they tell the shapes too
            self.watch(self.output)
            self.assertEqual(view.count(), 40)
            wait_for(lambda: widths() == {200})  # also the ones not read yet: they are guessed
            self.assertTrue(feed.shape_task and feed.shapes_quick)  # still reading
            go_on.set()
            wait_for(lambda: feed.shape_task is None and not feed.shapes_quick, 15)
        self.assertEqual(widths(), {200})
        # the list was hidden while it was empty: its files are the right size at once all the same
        self.f.feedVideosCheck.setChecked(True)
        self.assertFalse(view.isVisible())
        self.f.feedVideosCheck.setChecked(False)
        self.assertEqual({view.item(i).sizeHint().width() for i in range(view.count())}, {200})

    def test_viewer_name_is_in_the_window_title(self):
        self.picture("a.png", age=20)
        self.picture("b.png", age=10)
        self.open_feed()
        self.watch(self.output)
        self.select("b.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertEqual((v.windowTitle(), v.name.isVisible()), ("b.png – Kexvyn", False))
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(v.windowTitle(), "a.png – Kexvyn")
        QTest.keyClick(v, Qt.Key.Key_F)  # full screen has no title: the name is in the top bar
        wait_for(v.name.isVisible)
        self.assertEqual(v.name.text(), "a.png")
        QTest.keyClick(v, Qt.Key.Key_Escape)
        wait_for(lambda: not v.name.isVisible())
        v.close()

    def test_viewer_shows_size_and_zoom(self):
        def save(name, width, height, age):
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(QColor("#336699"))
            image.save(str(self.output / name))
            os.utime(self.output / name, (time.time() - age,) * 2)
        save("small.png", 200, 100, 10)
        save("large.png", 4000, 2000, 20)
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        self.open_feed()
        self.watch(self.output)
        self.select("large.png")
        self.feed.open_viewer()
        v, canvas = self.feed.viewer, self.feed.viewer.canvas

        def shown():
            QApplication.processEvents()
            return v.size_label.text()

        def percent():
            return int(shown().split("·")[1].strip(" %"))

        def key(which):
            QTest.keyClick(v, which)
        self.assertTrue(shown().startswith("4000 × 2000"))
        fitted = percent()
        self.assertAlmostEqual(fitted, min(canvas.width() / 40, canvas.height() / 20), delta=1)
        v.resize(v.width() - 300, v.height() - 200)
        self.assertLess(percent(), fitted)  # fitted to a smaller window
        key(Qt.Key.Key_1)
        self.assertEqual(shown(), "4000 × 2000  ·  100%")
        self.assertEqual(canvas.picture_rect().size().toSize(), QSize(4000, 2000))
        self.wheel(canvas, 120, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(percent(), 125)
        # editing works on a smaller copy, but the size and the zoom are still the real picture's
        key(Qt.Key.Key_0)
        self.click(v.edit_button)
        self.assertEqual(canvas.image.width(), 2048)
        self.assertTrue(shown().startswith("4000 × 2000"))
        key(Qt.Key.Key_1)
        self.assertEqual(percent(), 100)
        self.assertAlmostEqual(canvas.picture_rect().width(), 4000, delta=0.5)
        v.panel.set_brush("heal")
        canvas.strokeStarted.emit(QPointF(1000, 500))
        canvas.strokeMoved.emit(QPointF(1020, 500))
        self.assertEqual(shown(), "4000 × 2000  ·  100%")  # also while painting
        canvas.strokeEnded.emit()
        self.assertEqual(shown(), "4000 × 2000  ·  100%")
        v.panel.set_brush(None)
        v.edit = None  # nothing to save
        v.edit_button.click()  # done editing: the real picture again, looking just as large
        self.assertEqual((canvas.image.width(), percent()), (4000, 100))
        v.edit_button.click()
        v.panel.turnWanted.emit(1)
        self.assertTrue(shown().startswith("2000 × 4000"))
        v.edit.crop((0.1, 0.1, 0.333, 0.5))
        v.show_edit()
        self.assertTrue(shown().startswith("666 × 2000"))
        full = v.edit.full()
        self.assertEqual(v.edit.full_size(), full.size())  # what is shown is what Save makes
        v.edit = None
        v.edit_button.click()
        # a picture smaller than the window: 1 makes it smaller, and dragging still drags the file out
        v.go(v.paths.index(str(self.output / "small.png")))
        fitted = percent()
        self.assertGreater(fitted, 100)
        key(Qt.Key.Key_1)
        self.assertEqual(shown(), "200 × 100  ·  100%")
        self.assertFalse(canvas.zoomed_in())
        key(Qt.Key.Key_Minus)
        self.assertEqual(percent(), 100)  # not smaller than its real size
        for _ in range(12):
            key(Qt.Key.Key_Plus)
            if percent() == fitted:
                break
        self.assertIsNone(canvas.zoom)  # stops at fitted on the way up
        key(Qt.Key.Key_Plus)
        self.assertTrue(canvas.zoomed_in())
        key(Qt.Key.Key_Minus)
        self.assertEqual(percent(), fitted)
        # a clip: its own size, not its thumbnail's
        v.go(v.paths.index(str(self.output / "clip.mp4")))
        self.assertEqual(v.size_label.text(), "")
        wait_for(lambda: v.size_label.text().startswith("640 × 360"), 15)
        key(Qt.Key.Key_1)
        wait_for(lambda: percent() == 100)
        v.close()

    def test_adding_starts_with_the_category_used_last(self):
        """+ Gallery on the Feed and in the viewer: the category and subcategories last saved in, for each gallery folder."""
        for name in "abcdefg":
            self.picture(f"{name}.png")
        self.make_gallery("Pets")
        self.open_feed()
        self.watch(self.output)
        self.select("a.png")
        self.feed.open_viewer()
        v, page, offered = self.feed.viewer, self.window.gallery, []

        def add(name, answer=None):
            """What the window starts with. answer: what is chosen in it, or None for Cancel."""
            def ask(dialog):
                ui = dialog.ui
                offered.append(tuple(c.currentText() for c in (ui.categoryCombo, ui.subcategoryCombo, ui.subsubcategoryCombo)))
                return answer and (answer, None)
            with patch.object(gallery_page.AddDialog, "ask", ask):
                self.feed.add_to_gallery([str(self.output / f"{name}.png")], v.add_button)
            self.gallery_idle()
            return offered[-1]
        none = (gallery.NO_CATEGORY, "", "")
        self.assertEqual(add("a", ("Animals", "Foxes", "Red")), none)
        page.view = gallery_page.ALL  # the Gallery page shows something else
        self.assertEqual(add("b"), ("Animals", "Foxes", "Red"))
        self.assertEqual(add("b", ("Cars", "", "")), ("Animals", "Foxes", "Red"))  # Cancel changed nothing
        page.view = ("Animals", "", "")
        self.assertEqual(add("c", none), ("Cars", "", ""))
        page.view = ("Animals", "", "")
        self.assertEqual(add("d"), none)
        # the viewer's own button, the Feed's, and its right-click menu
        asked = []

        def choose(menu):
            next(action for action in menu.actions() if action.text().startswith("Add to gallery")).trigger()
        with patch.object(page, "add", lambda *_, **how: asked.append(how["use_last"])), patch.object(self.feed, "show_menu", choose):
            v.add_to_gallery()
            self.click(self.f.feedAddButton)
            row = self.f.feedList.currentItem()
            self.feed.file_menu(self.f.feedList.visualItemRect(row).center())
        self.assertEqual(asked, [True, True, True])
        # off in Settings: the category that the Gallery page shows
        self.window.show_app_settings()
        box = self.window.settings_dialog.lastCategoryCheck
        self.assertTrue(box.isChecked())
        box.click()
        page.view = ("Animals", "", "")
        self.assertEqual(add("d"), ("Animals", "", ""))
        kept = page.save()
        self.assertEqual((kept["gallery_start_with_last"], list(kept["gallery_last_places"].values())), (False, [list(none)]))
        # parts that are gone, another gallery folder, and damaged settings
        root = str(page.gallery.root)
        for place, expected in ((["animals", "foxes", "gone"], ("animals", "foxes", "")), (["Animals", "gone", "Red"], ("Animals", "", "")),
                                (["gone", "Foxes", "Red"], None), (["", "", ""], gallery_page.ALL)):
            page.last_places = {root: place}
            self.assertEqual(page.last_place(), expected)
        page.last_places = {"C:/another": ["Animals", "", ""]}
        self.assertIsNone(page.last_place())
        page.restore({"gallery_last_places": {root: ["Animals", 1, ""], "x": "y", "z": ["Cars", "", ""]}, "gallery_start_with_last": "no"})
        self.assertEqual((page.last_places, page.start_with_last), ({"z": ["Cars", "", ""]}, False))

    def test_viewer_gallery_buttons(self):
        root = self.make_gallery("Pets")
        self.picture("cat.png")
        self.open_feed()
        self.watch(self.output)
        self.select("cat.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertTrue(v.tick.isHidden())
        self.assertFalse(v.remove_button.isEnabled())
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Animals", "", ""), None)):
            self.click(v.add_button)
        self.gallery_idle()
        self.assertEqual([item["file"] for item in Gallery(root).load()["items"]], ["cat.png"])
        self.assertFalse(v.tick.isHidden())  # it has the green tick now
        self.assertTrue(v.remove_button.isEnabled())
        with patch.object(self.window.gallery, "confirm", lambda *a: True):
            self.click(v.remove_button)
        self.gallery_idle()
        self.assertEqual(Gallery(root).load()["items"], [])
        self.assertTrue(v.tick.isHidden())
        self.assertTrue((self.output / "cat.png").is_file())  # your own file is not touched
        v.close()

    def open_editor(self, name, prompt=None):
        """The viewer on one picture, with Edit on."""
        self.picture(name, prompt=prompt)
        self.open_feed()
        self.watch(self.output)
        self.select(name)
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertTrue(v.edit_button.isVisible())  # pictures can be edited
        self.click(v.edit_button)
        self.assertTrue(v.panel.isVisible())
        return v

    def test_viewer_edit_colour_turn_and_save(self):
        v = self.open_editor("fox.png", prompt="a red fox in snow")
        original = (self.output / "fox.png").read_bytes()
        panel, canvas = v.panel, v.canvas
        self.assertFalse(panel.save_button.isEnabled())  # nothing to save yet
        panel.sliders["brightness"].setValue(40)
        panel.sliders["brightness"].setValue(60)  # one drag of a slider is one step to undo
        self.assertEqual(panel.values["brightness"].text(), "+60")
        self.assertGreater(canvas.image.pixelColor(5, 5).lightness(), QColor("#336699").lightness())
        self.click(panel.right_button)
        self.assertEqual((canvas.image.width(), canvas.image.height()), (200, 300))  # turned
        QTest.keyClick(v, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # undo the turn
        self.assertEqual(canvas.image.width(), 300)
        self.click(panel.undo_button)  # undo the brightness
        self.assertEqual(panel.sliders["brightness"].value(), 0)  # the slider follows
        self.assertFalse(panel.undo_button.isEnabled())
        QTest.keyClick(v, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.click(panel.redo_button)
        self.assertEqual(panel.sliders["brightness"].value(), 60)
        self.assertEqual(canvas.image.width(), 200)
        self.click(panel.flip_h_button)
        self.click(panel.save_button)
        saved = self.output / "fox_edit.png"
        self.assertTrue(saved.is_file())
        self.assertIn("fox_edit.png", panel.status.text())
        picture = QImage(str(saved))
        self.assertEqual((picture.width(), picture.height()), (200, 300))
        self.assertEqual(picture.text("prompt"), "a red fox in snow")  # ComfyUI's text comes along
        self.assertEqual((self.output / "fox.png").read_bytes(), original)  # the original is never changed
        self.assertFalse(panel.save_button.isEnabled())  # saved
        self.click(panel.reset_button)  # back to the original, and saved again: a second file
        self.assertEqual(canvas.image.width(), 300)
        self.click(panel.save_button)
        self.assertTrue((self.output / "fox_edit_2.png").is_file())
        v.close()

    def test_viewer_crop(self):
        v = self.open_editor("fox.png")
        panel, canvas = v.panel, v.canvas
        panel.shape_combo.setCurrentText("1:1")
        self.click(panel.crop_button)
        self.assertTrue(canvas.cropping())
        self.assertTrue(panel.apply_button.isVisible())
        self.assertFalse(panel.right_button.isEnabled())  # one thing at a time
        box = QRectF(canvas.crop_box)  # a copy: the box itself moves
        self.assertAlmostEqual(box.width(), box.height())  # the chosen shape
        self.drag(canvas)  # the middle of the box moves it, and it stays square
        self.assertNotEqual(canvas.crop_box.topLeft(), box.topLeft())
        self.assertAlmostEqual(canvas.crop_box.width(), canvas.crop_box.height())
        QTest.keyClick(v, Qt.Key.Key_Right)  # no other file while cropping
        QTest.keyClick(v, Qt.Key.Key_Escape)  # Esc: no crop, and the viewer stays open
        self.assertFalse(canvas.cropping())
        self.assertEqual(canvas.image.width(), 300)
        self.assertFalse(panel.save_button.isEnabled())
        self.click(panel.crop_button)
        QTest.keyClick(v, Qt.Key.Key_Return)  # Enter crops
        self.assertFalse(canvas.cropping())
        self.assertEqual(canvas.image.width(), canvas.image.height())
        self.assertLess(canvas.image.width(), 200)
        self.click(panel.save_button)
        picture = QImage(str(self.output / "fox_edit.png"))
        self.assertEqual(picture.width(), picture.height())
        v.close()

    def test_viewer_save_as(self):
        v = self.open_editor("fox.png", prompt="a red fox in snow")
        panel = v.panel
        other = self.output / "elsewhere"
        other.mkdir()
        asked = []

        def choose(target):
            def dialog(parent, title, suggested, kinds, kind):
                asked.append((Path(suggested), kind))
                return str(target), kind
            return dialog

        self.click(panel.right_button)
        with patch.object(viewer_module.QFileDialog, "getSaveFileName", lambda *a: ("", "")):
            self.click(panel.save_as_button)  # Cancel: nothing saved
        self.assertFalse(list(self.output.glob("fox_*")))
        with patch.object(viewer_module.QFileDialog, "getSaveFileName", choose(other / "turned.jpg")):
            self.click(panel.save_as_button)
        self.assertEqual(asked[0], (self.output / "fox_edit.png", "PNG picture (*.png)"))  # suggested beside it
        picture = QImage(str(other / "turned.jpg"))
        self.assertEqual((picture.width(), picture.height()), (200, 300))
        self.assertTrue((other / "turned.jpg").read_bytes().startswith(b"\xff\xd8"))  # really a JPG
        self.assertIn("turned.jpg", panel.status.text())
        self.assertFalse(panel.save_button.isEnabled())  # saved
        with patch.object(viewer_module.QFileDialog, "getSaveFileName", choose(self.output / "fox.png")):
            QTest.keyClick(v, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        picture = QImage(str(self.output / "fox.png"))  # the original, replaced because you picked it
        self.assertEqual(picture.width(), 200)
        self.assertEqual(picture.text("prompt"), "a red fox in snow")  # its ComfyUI text kept
        self.assertFalse(list(self.output.glob("*.saving")))  # no half-written file left behind
        v.close()

    def test_viewer_save_to_gallery(self):
        root = self.make_gallery("Pets")
        v = self.open_editor("fox.png", prompt="a red fox in snow")
        panel = v.panel
        self.assertFalse(panel.gallery_button.isEnabled())  # nothing changed yet
        self.click(panel.left_button)
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Animals", "", ""), None)):
            self.click(panel.gallery_button)
        self.gallery_idle()
        self.assertTrue((self.output / "fox_edit.png").is_file())  # saved beside the original first
        items = Gallery(root).load()["items"]
        self.assertEqual([item["file"] for item in items], ["fox_edit.png"])  # then added
        self.assertEqual(items[0]["category"], "Animals")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: None):  # Cancel in the popup
            self.click(panel.gallery_button)  # already saved: no second file
        self.assertFalse((self.output / "fox_edit_2.png").exists())
        self.assertEqual(v.name.text(), "fox.png")  # still on the picture
        v.close()

    def striped(self, name):
        """A picture of thin black and white stripes, so a blur shows."""
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        for x in range(300):
            colour = QColor("white") if x // 2 % 2 else QColor("black")
            for y in range(200):
                image.setPixelColor(x, y, colour)
        self.assertTrue(image.save(str(self.output / name)))

    def mouse(self, widget, button, points, modifiers=Qt.KeyboardModifier.NoModifier):
        """Press a mouse button at the first point, move through the others, and let go at the last."""
        last = len(points) - 1
        for at, point in enumerate(points):
            kind = QEvent.Type.MouseButtonPress if at == 0 else QEvent.Type.MouseMove
            QApplication.sendEvent(widget, QMouseEvent(kind, point, widget.mapToGlobal(point), button, button,
                                                       modifiers))
        QApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseButtonRelease, points[last],
                                                   widget.mapToGlobal(points[last]), button, Qt.MouseButton.NoButton,
                                                   modifiers))
        QApplication.processEvents()

    @staticmethod
    def spread(image, x0, x1, y):
        """How far apart the darkest and lightest pixels are along a line: small once softened."""
        values = [image.pixelColor(x, y).red() for x in range(x0, x1)]
        return max(values) - min(values)

    def test_viewer_soften_brush(self):
        self.striped("stripes.png")
        self.open_feed()
        self.watch(self.output)
        self.select("stripes.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.click(v.edit_button)
        panel, canvas = v.panel, v.canvas
        self.assertIsNone(canvas.brush)
        self.click(panel.brush_buttons["soften"])
        self.assertEqual(canvas.brush, panel.size_slider.value())  # the outline is as big as the brush
        QTest.keyClick(v, Qt.Key.Key_BracketRight)  # ] makes it bigger
        self.assertGreater(panel.size_slider.value(), 40)
        panel.strength_slider.setValue(100)
        rect = canvas.picture_rect()
        y = rect.top() + rect.height() / 2
        line = [QPointF(rect.left() + rect.width() * part / 20, y) for part in range(4, 17)]
        self.mouse(canvas, Qt.MouseButton.LeftButton, line)  # one stroke across the middle
        self.assertLess(self.spread(canvas.image, 120, 180, 100), 60)  # softened under the stroke
        self.assertGreater(self.spread(canvas.image, 120, 180, 5), 200)  # untouched above it
        self.assertEqual(v.edit.at, 1)  # one stroke, one step to undo
        self.assertFalse(v.isFullScreen())
        QTest.keyClick(v, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertGreater(self.spread(canvas.image, 120, 180, 100), 200)  # undone
        QTest.keyClick(v, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        self.click(panel.save_button)
        saved = QImage(str(self.output / "stripes_edit.png"))
        self.assertLess(self.spread(saved, 120, 180, 100), 60)  # the saved picture has the stroke too
        self.assertGreater(self.spread(saved, 120, 180, 5), 200)
        canvas.zoom_by(3)  # zoomed in, the right button looks around and paints nothing
        before = QPointF(canvas.offset)
        self.mouse(canvas, Qt.MouseButton.RightButton, [QPointF(200, 200), QPointF(260, 240)])
        self.assertNotEqual(canvas.offset, before)
        self.assertEqual(v.edit.at, 1)
        QTest.keyClick(v, Qt.Key.Key_Escape)  # Esc puts the brush away, and the viewer stays open
        self.assertIsNone(panel.brush())
        self.assertIsNone(canvas.brush)
        self.assertIs(self.feed.viewer, v)
        v.close()

    def test_viewer_smudge_brush(self):
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        QPainter(image).fillRect(0, 0, 100, 200, QColor("black"))  # black on the left, white on the right
        self.assertTrue(image.save(str(self.output / "half.png")))
        self.open_feed()
        self.watch(self.output)
        self.select("half.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.click(v.edit_button)
        panel, canvas = v.panel, v.canvas
        self.click(panel.brush_buttons["smudge"])
        self.assertFalse(panel.brush_buttons["soften"].isChecked())  # one brush at a time
        panel.strength_slider.setValue(100)
        rect = canvas.picture_rect()
        y = rect.top() + rect.height() / 2
        start = rect.left() + rect.width() * 60 / 300  # in the black, dragged into the white
        line = [QPointF(start + rect.width() * step / 300, y) for step in range(0, 81, 4)]
        self.mouse(canvas, Qt.MouseButton.LeftButton, line)
        self.assertLess(canvas.image.pixelColor(115, 100).red(), 200)  # black pushed into the white
        self.assertEqual(canvas.image.pixelColor(115, 10).red(), 255)  # away from the stroke: still white
        self.click(panel.save_button)
        saved = QImage(str(self.output / "half_edit.png"))
        self.assertLess(saved.pixelColor(115, 100).red(), 200)  # saved with the smudge
        v.close()

    def test_viewer_clone_brush(self):
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        image.fill(QColor("white"))
        painter = QPainter(image)
        painter.fillRect(0, 0, 100, 200, QColor("black"))  # black on the left, white on the right
        painter.end()
        self.assertTrue(image.save(str(self.output / "half.png")))
        self.open_feed()
        self.watch(self.output)
        self.select("half.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.click(v.edit_button)
        panel, canvas = v.panel, v.canvas
        self.click(panel.brush_buttons["clone"])
        self.assertIn("Alt-click", panel.status.text())  # it says what to do first
        panel.strength_slider.setValue(100)
        rect = canvas.picture_rect()

        def at(x, y):  # a point on the screen, from the picture's own pixels
            return QPointF(rect.left() + rect.width() * x / 300, rect.top() + rect.height() * y / 200)

        self.mouse(canvas, Qt.MouseButton.LeftButton, [at(200, 50), at(240, 50)])  # no spot picked yet: nothing
        self.assertEqual(v.edit.at, 0)
        self.mouse(canvas, Qt.MouseButton.LeftButton, [at(50, 100)], Qt.KeyboardModifier.AltModifier)  # copy from the black
        self.assertIsNotNone(canvas.clone_mark())  # the spot is marked
        self.assertEqual(v.edit.at, 0)  # picking a spot paints nothing
        self.mouse(canvas, Qt.MouseButton.LeftButton, [at(200, 100), at(230, 100)])
        self.assertLess(canvas.image.pixelColor(215, 100).red(), 40)  # the black copied over the white
        self.assertEqual(canvas.image.pixelColor(215, 20).red(), 255)
        self.mouse(canvas, Qt.MouseButton.LeftButton, [at(200, 150), at(230, 150)])  # the next stroke: same distance
        self.assertLess(canvas.image.pixelColor(215, 150).red(), 40)
        self.assertEqual(v.edit.at, 2)
        self.click(panel.save_button)
        saved = QImage(str(self.output / "half_edit.png"))
        self.assertLess(saved.pixelColor(215, 100).red(), 40)
        self.click(panel.right_button)  # after turning, the spot picked is forgotten
        self.assertIsNone(canvas.clone_mark())
        self.click(panel.undo_button)  # nothing unsaved, so closing asks nothing
        v.close()

    def test_viewer_spot_heal_brush(self):
        image = QImage(300, 200, QImage.Format.Format_RGB32)
        for x in range(300):  # grey with a fine grain
            for y in range(200):
                grey = 120 + (x * 7 + y * 13) % 17
                image.setPixelColor(x, y, QColor(grey, grey, grey))
        painter = QPainter(image)
        painter.setBrush(QColor("black"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(150, 100), 6, 6)  # a spot
        painter.end()
        self.assertTrue(image.save(str(self.output / "spot.png")))
        self.open_feed()
        self.watch(self.output)
        self.select("spot.png")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.click(v.edit_button)
        panel, canvas = v.panel, v.canvas
        self.click(panel.brush_buttons["heal"])
        panel.strength_slider.setValue(100)
        rect = canvas.picture_rect()
        panel.size_slider.setValue(round(24 * canvas.scale()))  # a brush 24 picture pixels across
        middle = QPointF(rect.left() + rect.width() / 2, rect.top() + rect.height() / 2)
        self.mouse(canvas, Qt.MouseButton.LeftButton, [middle - QPointF(2, 0), middle + QPointF(2, 0)])
        self.assertIsNone(canvas.marked)  # the red area goes once it is healed
        self.assertGreater(canvas.image.pixelColor(150, 100).red(), 100)  # the spot is gone
        self.assertEqual(canvas.image.pixelColor(150, 20), image.pixelColor(150, 20))  # nothing else changed
        self.assertEqual(v.edit.at, 1)
        self.click(panel.save_button)
        self.assertGreater(QImage(str(self.output / "spot_edit.png")).pixelColor(150, 100).red(), 100)
        v.close()

    def test_viewer_save_question_and_setting(self):
        v = self.open_editor("fox.png", prompt="a red fox in snow")
        panel = v.panel
        self.assertTrue(self.feed.save_ask)  # it asks, at first
        self.click(panel.right_button)
        self.answer = None  # Cancel: nothing saved
        self.click(panel.save_button)
        self.assertEqual(len(self.asked), 1)
        self.assertFalse((self.output / "fox_edit.png").exists())
        self.assertTrue(panel.save_button.isEnabled())
        self.answer = (viewer_module.SAVE_ORIGINAL, False)  # over the original
        QTest.keyClick(v, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)  # Ctrl+S asks too
        self.assertEqual(len(self.asked), 2)
        picture = QImage(str(self.output / "fox.png"))
        self.assertEqual(picture.width(), 200)  # the original is the turned picture now
        self.assertEqual(picture.text("prompt"), "a red fox in snow")
        self.assertFalse((self.output / "fox_edit.png").exists())
        self.assertIn("fox.png", panel.status.text())
        self.click(panel.flip_h_button)
        self.answer = (viewer_module.SAVE_NEW, True)  # a new file, and don't ask again
        self.click(panel.save_button)
        self.assertTrue((self.output / "fox_edit.png").is_file())
        self.assertFalse(self.feed.save_ask)
        self.click(panel.flip_h_button)
        self.click(panel.save_button)  # no question now: a new file again
        self.assertEqual(len(self.asked), 3)
        self.assertTrue((self.output / "fox_edit_2.png").is_file())
        v.close()
        wait_for(lambda: self.feed.viewer is None, 5)

        self.window.show_app_settings()  # Settings shows the choice and can bring the question back
        dialog = self.window.settings_dialog
        self.assertFalse(dialog.feedSaveAskCheck.isChecked())
        self.assertEqual(dialog.saveModeCombo.currentData(), viewer_module.SAVE_NEW)
        pick_choice(dialog.saveModeCombo, viewer_module.SAVE_ORIGINAL)
        dialog.feedSaveAskCheck.setChecked(True)
        self.assertTrue(self.feed.save_ask)
        self.assertEqual(self.feed.save_mode, viewer_module.SAVE_ORIGINAL)
        dialog.feedSaveAskCheck.setChecked(False)
        dialog.close()
        self.restart()  # remembered
        self.assertFalse(self.window.feed.save_ask)
        self.assertEqual(self.window.feed.save_mode, viewer_module.SAVE_ORIGINAL)

    # ----- Delete
    def use_bin(self):
        """A pretend Recycle Bin, laid out like Windows' own. Like the real one it refuses a file that is open."""
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.questions, self.yes = [], True

        def to_bin(path):
            where = self.bin / f"$R{len(list(self.bin.iterdir()))}{Path(path).suffix}"
            try:
                Path(path).rename(where)
            except OSError:
                return None
            return str(where)
        for where, name, fake in ((gallery, "to_system_trash", to_bin), (gallery, "system_trash_usable", lambda path: True),
                                  (feed_page.FeedPage, "sure", lambda _feed, text: self.questions.append(text) or self.yes)):
            p = patch.object(where, name, fake)
            p.start()
            self.addCleanup(p.stop)

    def three_files(self):
        self.use_bin()
        paths = [self.picture(f"{name}.png", age=age, prompt=name) for name, age in (("a", 0), ("b", 10), ("c", 20))]
        self.open_feed()
        self.watch(self.output)
        self.assertEqual(self.names(), ["a.png", "b.png", "c.png"])
        return paths

    def test_delete_and_undo(self):
        a, b, c = self.three_files()
        before = b.read_bytes()
        self.assertTrue(self.f.feedUndoButton.isHidden())
        self.select("b.png")
        self.f.feedList.setFocus()
        QTest.keyClick(self.f.feedList, Qt.Key.Key_Delete)
        self.assertEqual(self.questions, [])  # one file isn't asked about
        self.assertFalse(b.exists())
        self.assertEqual(len(list(self.bin.iterdir())), 1)
        self.assertEqual(self.names(), ["a.png", "c.png"])
        self.assertEqual(self.feed.chosen(), [str(c)])  # the next file is selected
        self.assertIn("Moved b.png to the", self.f.feedStatus.text())
        self.click(self.f.feedUndoButton)
        self.assertEqual(b.read_bytes(), before)
        self.assertEqual(self.names(), ["a.png", "b.png", "c.png"])  # in its old place: its date is kept
        self.assertEqual(self.feed.chosen(), [str(b)])
        self.assertTrue(self.f.feedUndoButton.isHidden())

        self.select("a.png", "c.png")
        self.yes = False  # several are asked about: Cancel
        self.click(self.f.feedDeleteButton)
        self.assertIn("Delete 2 files?", self.questions[0])
        self.assertEqual(len(self.names()), 3)
        self.yes = True
        self.click(self.f.feedDeleteButton)
        self.assertEqual(self.names(), ["b.png"])
        self.click(self.f.feedDeleteButton)
        self.assertEqual(self.names(), [])
        self.picture("b.png", prompt="a new one")  # meanwhile ComfyUI made another with that name
        self.click(self.f.feedUndoButton)
        self.assertEqual((self.output / "b_2.png").read_bytes(), before)  # beside it, nothing overwritten
        self.assertEqual(QImage(str(b)).text("prompt"), "a new one")
        self.click(self.f.feedUndoButton)  # and the delete before that
        self.assertTrue(a.is_file() and c.is_file())
        self.assertEqual(self.boxes, [])

    def test_messages_float_over_the_list(self):
        self.three_files()
        box, card, message = self.f.feedMessage, self.f.feedListCard, self.feed.message
        self.feed.say("")
        self.assertTrue(box.isHidden())
        before = self.f.feedAddButton.mapTo(self.ui, QPoint(0, 0))
        self.feed.say("Added 1 file to Pets.")
        QTest.qWait(30)
        self.assertEqual(self.f.feedAddButton.mapTo(self.ui, QPoint(0, 0)), before)  # nothing moves
        self.assertTrue(box.isVisible() and card.rect().contains(box.geometry()))
        self.assertTrue(self.f.feedUndoButton.isHidden())
        self.assertEqual((message.timer.isActive(), message.timer.interval()), (True, 5000))
        one_line = box.height()
        message.timer.timeout.emit()  # the time is up
        self.assertTrue(box.isHidden())
        self.feed.say("Not a short one at all. " * 20)
        self.assertGreater(box.height(), one_line)
        self.assertTrue(card.rect().contains(box.geometry()))
        self.feed.say("Adding…", busy=True)  # until the next message
        self.assertTrue(box.isVisible() and not message.timer.isActive())
        # after Delete it has Undo, and stays longer; not while the mouse is on it
        self.select("a.png")
        self.click(self.f.feedDeleteButton)
        self.assertFalse(self.f.feedUndoButton.isHidden())
        self.assertEqual(message.timer.interval(), 10_000)
        QApplication.sendEvent(box, QEvent(QEvent.Type.Enter))
        self.assertFalse(message.timer.isActive())
        QApplication.sendEvent(box, QEvent(QEvent.Type.Leave))
        wait_for(message.timer.isActive)
        message.timer.timeout.emit()
        self.f.feedList.setFocus()
        QTest.keyClick(self.f.feedList, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # still works
        self.assertEqual(self.names(), ["a.png", "b.png", "c.png"])
        # one that comes while another page is open waits until it has been seen
        self.click(self.ui.videoPageButton)
        self.feed.say("1 clip saved")
        self.assertFalse(message.timer.isActive())
        self.open_feed()
        wait_for(message.timer.isActive)
        self.assertTrue(box.isVisible())

    def test_comfyui_settings_on_the_feed(self):
        self.three_files()
        sheet, card = self.feed.sheet, self.f.feedDetailCard
        rows = [["Model", "dreamy"], ["Seed", "1234567890"]]
        with patch.object(feed_page.comfy, "read_all", lambda _path: ("a red fox", "blurry", rows, {})):
            self.select("a.png")
            self.feed.show_details()
        QTest.qWait(50)
        self.assertTrue(sheet.isVisible() and not sheet.view.isVisible())  # a closed bar, unless chosen otherwise
        self.assertGreater(sheet.y(), self.f.feedNegativeView.geometry().bottom())
        self.assertLess(sheet.geometry().bottom(), self.f.feedGalleryTitle.y())
        self.click(sheet.header)
        self.assertIn("1234567890", sheet.view.toPlainText())
        self.assertGreaterEqual(sheet.y(), self.f.feedPositiveCopy.y() - 4)
        self.assertLess(sheet.geometry().bottom(), self.f.feedGalleryTitle.y())  # the gallery folder stays in sight
        self.window.pick_feed_settings("show")
        QTest.qWait(30)
        self.assertTrue(self.f.feedSettingsView.isVisible() and sheet.isHidden())
        self.assertIn("1234567890", self.f.feedSettingsView.toPlainText())
        self.assertTrue(self.f.feedCopySettingsButton.isEnabled())
        self.assertTrue(card.rect().contains(self.f.feedAddButton.geometry()))
        self.window.pick_feed_settings("hide")
        self.assertTrue(self.f.feedSettingsView.isHidden() and self.f.feedSettingsLabel.isHidden() and sheet.isHidden())
        self.window.save_state()
        self.restart()
        self.assertEqual(self.feed.settings_mode, "hide")
        self.window.show_app_settings()
        self.assertEqual(self.window.settings_dialog.feedSettingsCombo.currentData(), "hide")
        self.window.pick_feed_settings("expand")
        self.window.save_state()
        self.restart()
        self.assertTrue(self.feed.sheet.opened and not self.feed.sheet.isHidden())  # left open before

    def test_delete_never_loses_a_file(self):
        a, b, c = self.three_files()
        self.select("a.png")
        with patch.object(gallery, "system_trash_usable", lambda path: False):  # a network drive: no Recycle Bin
            self.click(self.f.feedDeleteButton)
        self.assertTrue(a.is_file())
        self.assertIn("has no", self.boxes.pop())
        with patch.object(gallery, "to_system_trash", lambda path: None), patch.object(gallery.time, "sleep"):
            self.click(self.f.feedDeleteButton)  # refused
        self.assertTrue(a.is_file())
        self.assertIn("could not be moved", self.boxes.pop())
        self.assertEqual(len(self.names()), 3)
        self.assertTrue(self.f.feedUndoButton.isHidden())
        # Undo after the Recycle Bin was emptied says so
        self.click(self.f.feedDeleteButton)
        next(self.bin.iterdir()).unlink()
        self.click(self.f.feedUndoButton)
        self.assertIn("no longer in the", self.boxes.pop())

    def test_delete_leaves_gallery_and_notes_alone(self):
        a, b, c = self.three_files()
        root = self.make_gallery()
        box = gallery.Gallery(root)
        copy = box.media({"id": box.add(a), "file": a.name})
        self.assertTrue(copy.is_file())
        note = self.output / "0001"
        note.mkdir()
        (note / "note.json").write_text("{}")
        noted = self.picture("noted.png", folder=note)
        self.open_feed()
        self.select("a.png")
        self.click(self.f.feedDeleteButton)
        self.assertFalse(a.exists())
        self.assertTrue(copy.is_file())  # the gallery's copy is another file
        self.watch(root)  # even when the gallery itself is watched
        for path, home in ((copy, "a gallery"), (noted, "a note")):
            self.feed.delete_files([str(path)])
            self.assertTrue(path.is_file())
            self.assertIn(f"belongs to {home}", self.boxes.pop())

    def test_delete_in_the_viewer(self):
        a, b, c = self.three_files()
        clip = self.output / "clip.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=2", clip)
        os.utime(clip, (a.stat().st_mtime - 5,) * 2)  # second in the list
        self.feed.rescan()
        self.assertEqual(self.names(), ["a.png", "clip.mp4", "b.png", "c.png"])
        self.select("clip.mp4")
        self.feed.open_viewer()
        v = self.feed.viewer
        self.assertTrue(v.undo_button.isHidden())
        wait_for(lambda: not v.canvas.image.isNull() and v.player.position() > 0)
        QTest.keyClick(v, Qt.Key.Key_Delete)  # while it plays: the viewer lets go of it first
        self.assertEqual(self.boxes, [])
        self.assertFalse(clip.exists())
        self.assertEqual((v.name.text(), v.count.text()), ("b.png", "2 / 3"))  # on to the next file
        self.assertEqual(self.feed.chosen(), [str(b)])
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.click(v.delete_button)  # the last one: back to the one before
        self.assertEqual((v.name.text(), v.count.text()), ("b.png", "2 / 2"))
        QTest.keyClick(v, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((v.name.text(), v.count.text()), ("c.png", "3 / 3"))
        self.click(v.undo_button)
        self.assertEqual((v.name.text(), v.count.text()), ("clip.mp4", "2 / 4"))
        self.assertEqual([Path(path).name for path in v.paths], self.names())
        self.assertTrue(v.undo_button.isHidden())
        # with unsaved changes it asks first, and Cancel keeps the file
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.click(v.edit_button)
        self.click(v.panel.flip_h_button)
        with patch.object(viewer_module.QMessageBox, "question", lambda *a: viewer_module.QMessageBox.StandardButton.Cancel):
            self.click(v.delete_button)
        self.assertTrue(b.is_file() and v.edit.unsaved())
        with patch.object(viewer_module.QMessageBox, "question", lambda *a: viewer_module.QMessageBox.StandardButton.Discard):
            self.click(v.delete_button)
        self.assertFalse(b.exists())
        self.assertEqual(v.name.text(), "c.png")
        # a file that can't be deleted is shown again; deleting all of them leaves an empty viewer
        with patch.object(gallery, "system_trash_usable", lambda path: False):
            self.click(v.delete_button)
        self.assertEqual((v.name.text(), len(self.boxes)), ("c.png", 1))
        for _file in range(3):
            self.click(v.delete_button)
        self.assertEqual((v.paths, v.name.text()), ([], ""))
        self.assertFalse(v.delete_button.isEnabled() or v.edit_button.isEnabled())
        self.click(v.undo_button)
        self.assertEqual((v.name.text(), v.count.text()), ("a.png", "1 / 1"))
        v.close()

    def test_several_viewers_are_all_looked_after(self):
        a, b, c = self.three_files()
        self.feed.show_viewer([str(a), str(b), str(c)], 1)
        first = self.feed.viewer
        second = self.feed.new_viewer([str(b), str(c)], 0)  # both show b
        self.assertEqual(self.feed.viewers, [first, second])
        self.assertIs(self.feed.viewer, second)  # the one in front
        # Cancel in one of them: the file stays, and both still show it
        self.click(second.edit_button)
        self.click(second.panel.flip_h_button)
        with patch.object(viewer_module.QMessageBox, "question", lambda *a: viewer_module.QMessageBox.StandardButton.Cancel):
            self.feed.delete_files([str(b)])
        self.assertTrue(b.is_file() and second.edit.unsaved())
        self.assertEqual((first.shown, second.shown), (str(b), str(b)))
        with patch.object(viewer_module.QMessageBox, "question", lambda *a: viewer_module.QMessageBox.StandardButton.Discard):
            self.feed.delete_files([str(b)])
        self.assertFalse(b.exists())
        self.assertEqual((first.name.text(), second.name.text()), ("c.png", "c.png"))
        self.feed.undo_delete()  # each gets it back where it had it
        self.assertEqual((first.count.text(), second.count.text()), ("2 / 3", "1 / 2"))
        self.assertEqual((first.name.text(), second.name.text()), ("b.png", "b.png"))
        # a viewer that never had the file doesn't get it on Undo
        other = self.feed.new_viewer([str(c)], 0)
        self.feed.delete_files([str(a)])
        self.feed.undo_delete()
        self.assertEqual(other.paths, [str(c)])
        self.assertEqual(len(first.paths), 3)
        other.close()
        wait_for(lambda: self.feed.viewers == [first, second])
        behind = self.feed.viewers[0]
        self.feed.show_viewer([str(c)], 0)  # "the same window" takes the place of the one in front only
        self.assertIs(self.feed.viewers[0], behind)
        self.assertEqual(len(self.feed.viewers), 2)
        for viewer in list(self.feed.viewers):
            viewer.close()
        self.assertEqual(self.feed.viewers, [])
        self.assertIsNone(self.feed.viewer)

    def test_the_page_can_keep_its_selection_while_browsing(self):
        a, b, c = self.three_files()
        files = [str(a), str(b), str(c)]
        self.assertEqual(self.feed.viewer_follow, "each")  # as before this setting
        self.window.show_app_settings()
        combo = self.window.settings_dialog.viewerFollowCombo
        self.assertEqual(combo.currentText(), "Select each file")

        def pick(value):
            combo.setCurrentIndex(combo.findData(value))
            combo.activated.emit(combo.currentIndex())
        pick("stay")
        self.window.settings_dialog.accept()
        self.feed.select_only(str(b))
        self.feed.show_viewer(files, files.index(str(b)))
        v = self.feed.viewer
        for key in (Qt.Key.Key_Home, Qt.Key.Key_Right, Qt.Key.Key_End):
            QTest.keyClick(v, key)
            self.assertEqual(self.feed.chosen(), [str(b)])
        self.assertEqual(v.path(), files[-1])
        with patch.object(self.feed, "add_to_gallery") as add:  # the viewer's buttons are about its own file
            self.click(v.add_button)
        add.assert_called_once_with([files[-1]], v.add_button)
        pick("each")  # with the viewer open: the page goes to its file at once
        self.assertEqual(self.feed.chosen(), [files[-1]])
        QTest.keyClick(v, Qt.Key.Key_Home)
        self.assertEqual(self.feed.chosen(), [files[0]])
        pick("stay")
        self.assertEqual(self.feed.chosen(), [files[0]])
        v.close()

        # a note's files, which are followed in another way
        page = self.window.notes
        page.set_root(self.dir / "Notes")
        page.new_note()
        page.add_files(files)
        self.click(self.ui.notesPageButton)
        view = page.ui.noteFilesList
        view.setCurrentRow(0)
        view.itemDoubleClicked.emit(view.currentItem())
        v = self.feed.viewer
        QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual((v.index, view.currentRow()), (1, 0))
        v.close()
        self.restart()
        self.assertEqual(self.feed.viewer_follow, "stay")  # remembered

    def test_the_page_keeps_the_gallery_item_while_browsing(self):
        page, view = self.window.gallery, self.ui.galleryList
        self.make_gallery()
        for name in ("a.png", "b.png", "c.png"):
            page.gallery.add(str(self.picture(name)), "Animals")
        self.click(self.ui.galleryPageButton)
        page.refresh()
        self.assertEqual(view.count(), 3)
        for follow, row in (("stay", 0), ("each", 1)):
            self.feed.set_viewer_follow(follow)
            view.setCurrentRow(0)
            page.open_item()
            v = self.feed.viewer
            QTest.keyClick(v, Qt.Key.Key_Right)
            self.assertEqual((v.index, view.currentRow()), (1, row), follow)
            v.close()

    def test_opening_with_a_viewer_already_open(self):
        a, b, c = self.three_files()
        files = [str(a), str(b), str(c)]
        self.assertEqual(self.feed.viewer_again, "same")  # as before this setting
        self.window.show_app_settings()
        combo = self.window.settings_dialog.viewerAgainCombo
        combo.setCurrentIndex(combo.findData("another"))
        combo.activated.emit(combo.currentIndex())
        self.window.settings_dialog.accept()
        self.feed.show_viewer(files, 0)
        first = self.feed.viewer
        self.feed.show_viewer(files, 1)
        second = self.feed.viewer
        self.assertEqual(self.feed.viewers, [first, second])
        self.assertNotEqual(first.pos(), second.pos())  # a little to the side
        self.feed.show_viewer(files, 0)  # already in one: that one comes forward
        self.assertEqual(self.feed.viewers, [second, first])
        self.assertEqual(self.feed.chosen(), [str(a)])  # the page is about the one in front
        # the same picture is never edited in two
        self.click(first.edit_button)
        self.feed.came_forward(second)
        QTest.keyClick(second, Qt.Key.Key_Left)
        self.assertEqual(second.name.text(), "a.png")
        self.click(second.edit_button)
        self.assertIsNone(second.edit)
        self.assertFalse(second.edit_button.isChecked())
        self.assertIs(self.feed.viewer, first)
        # Ask each time
        self.feed.set_viewer_again("ask")
        for answer, count in ((None, 2), ("another", 3), ("same", 3)):
            with patch.object(self.feed, "ask_again", lambda: answer):
                self.feed.show_viewer(files, {None: 2, "another": 1, "same": 2}[answer])
            self.assertEqual(len(self.feed.viewers), count, answer)
        for viewer in list(self.feed.viewers):
            viewer.close()
        self.assertEqual(self.feed.viewers, [])
        self.restart()
        self.assertEqual(self.feed.viewer_again, "ask")  # remembered

    def test_the_same_window_stays_and_changes_file(self):
        a, b, c = self.three_files()
        self.feed.show_viewer([str(a), str(b)], 0)
        viewer = self.feed.viewer
        tip = viewer.panel.save_button.toolTip()
        viewer.move(40, 50)
        where = viewer.pos()
        self.click(viewer.edit_button)
        self.click(viewer.panel.flip_h_button)
        asked = []
        for answer, shown in (("Cancel", "a.png"), ("Discard", "c.png")):
            button = getattr(viewer_module.QMessageBox.StandardButton, answer)
            with patch.object(viewer_module.QMessageBox, "question", lambda *args: asked.append(1) or button):
                self.feed.show_viewer([str(c)], 0)
            self.assertEqual(viewer.name.text(), shown)
        self.assertEqual(len(asked), 2)  # once each time
        self.assertEqual(self.feed.viewers, [viewer])
        self.assertEqual((viewer.pos(), viewer.count.text(), viewer.isVisible()), (where, "1 / 1", True))
        self.assertIsNone(viewer.edit)
        self.assertFalse(viewer.edit_button.isChecked())
        # the Gallery's and the notes' files have fewer buttons, the Feed's have them all
        kept = viewer_module.Kept(lambda path: None, lambda path: ("", "", []), lambda *args: None, "a new file", can_add=False)
        self.feed.open_kept([str(a)], 0, kept)
        self.assertTrue(viewer.delete_button.isHidden() and viewer.add_button.isHidden())
        self.assertNotEqual(viewer.panel.save_button.toolTip(), tip)
        self.feed.show_viewer([str(b)], 0)
        self.assertFalse(viewer.delete_button.isHidden() or viewer.add_button.isHidden())
        self.assertEqual(viewer.panel.save_button.toolTip(), tip)
        viewer.close()

    def test_only_the_viewer_in_front_is_heard(self):
        for name in ("one.mp4", "two.mp4"):
            ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=3", "-f", "lavfi", "-i", "sine=d=3", "-shortest",
                   self.output / name)
        self.feed.viewer_sound = True
        self.feed.show_viewer([str(self.output / "one.mp4")], 0)
        first = self.feed.viewer
        second = self.feed.new_viewer([str(self.output / "two.mp4")], 0)
        self.assertEqual((first.player.audioOutput(), second.player.audioOutput()), (None, second.audio))
        self.feed.came_forward(first)
        self.assertEqual((first.player.audioOutput(), second.player.audioOutput()), (first.audio, None))
        first.close()
        self.assertIs(second.player.audioOutput(), second.audio)
        second.close()

    def test_all_open_viewers_can_be_heard(self):
        for name in ("one.mp4", "two.mp4"):
            ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=3", "-f", "lavfi", "-i", "sine=d=3", "-shortest",
                   self.output / name)
        self.feed.viewer_sound = True
        self.feed.show_viewer([str(self.output / "one.mp4")], 0)
        first = self.feed.viewer
        second = self.feed.new_viewer([str(self.output / "two.mp4")], 0)
        heard = lambda: [viewer.player.audioOutput() is not None for viewer in (first, second)]  # noqa: E731
        self.assertEqual(heard(), [False, True])  # at first only the one in front, as before this setting
        self.window.show_app_settings()
        combo = self.window.settings_dialog.viewerHeardCombo
        self.assertEqual(combo.currentData(), "front")
        pick_choice(combo, "all")
        self.assertEqual(heard(), [True, True])  # at once
        wait_for(lambda: first.player.hasAudio() and second.player.hasAudio())
        first.toggle_sound()  # only this one falls silent
        self.assertEqual(heard(), [False, True])
        self.feed.came_forward(first)
        self.feed.came_forward(second)
        self.assertEqual(heard(), [False, True])  # and stays so
        first.toggle_sound()
        self.assertEqual(heard(), [True, True])
        pick_choice(combo, "front")
        self.assertEqual(heard(), [False, True])
        pick_choice(combo, "all")
        first.close()
        second.close()
        self.restart()
        self.assertEqual(self.feed.viewer_heard, "all")  # remembered

    def test_kexvyn_can_come_in_front_of_the_viewers(self):
        a, b, _c = self.three_files()
        first = self.feed.new_viewer([str(a)], 0)
        second = self.feed.new_viewer([str(b)], 0)
        for viewer in (first, second):
            self.assertIsNone(viewer.parent())  # Windows keeps a window with a parent in front of it
            self.assertEqual(viewer.styleSheet(), self.ui.styleSheet())
        self.window.theme_mode = "light" if self.window.theme_mode != "light" else "dark"
        self.window.apply_theme()  # the look follows Kexvyn's in every viewer
        for viewer in (first, second):
            self.assertEqual(viewer.styleSheet(), self.ui.styleSheet())
        # a question opens over the viewer the user is in
        with patch.object(widgets.QApplication, "activeWindow", lambda: second):
            self.assertIs(widgets.over(self.ui), second)
        with patch.object(widgets.QApplication, "activeWindow", lambda: self.ui):
            self.assertIs(widgets.over(self.ui), self.ui)
        # they close with Kexvyn; Cancel at unsaved changes keeps Kexvyn open too
        with patch.object(second, "leave_ok", lambda: False):
            self.assertFalse(self.ui.close())
        self.assertTrue(self.ui.isVisible() and second.isVisible())
        self.assertTrue(self.ui.close())
        self.assertEqual(self.feed.viewers, [])

    def test_ask_before_delete_setting(self):
        a, b, c = self.three_files()
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertFalse(dialog.feedDeleteAskCheck.isChecked())  # off at first
        dialog.feedDeleteAskCheck.setChecked(True)
        self.yes = False
        self.select("a.png")
        self.click(self.f.feedDeleteButton)
        self.assertIn("Delete a.png?", self.questions[0])
        self.assertTrue(a.is_file())
        self.restart()
        self.assertTrue(self.window.feed.delete_ask)  # remembered

    def test_viewer_asks_before_losing_changes(self):
        self.picture("cat.png", age=10)  # the next file
        v = self.open_editor("fox.png")
        self.assertEqual(v.name.text(), "fox.png")
        v.panel.sliders["warmth"].setValue(30)
        Box = viewer_module.QMessageBox
        with patch.object(Box, "question", lambda *a: Box.StandardButton.Cancel):
            QTest.keyClick(v, Qt.Key.Key_Right)
            self.assertEqual(v.name.text(), "fox.png")  # Cancel: still here, changes kept
            v.close()
            self.assertIs(self.feed.viewer, v)  # still open
        self.assertEqual(v.panel.sliders["warmth"].value(), 30)
        with patch.object(Box, "question", lambda *a: Box.StandardButton.Save):
            QTest.keyClick(v, Qt.Key.Key_Right)
        self.assertEqual(v.name.text(), "cat.png")
        self.assertTrue((self.output / "fox_edit.png").is_file())  # Save: saved, then moved on
        self.assertFalse(v.edit_button.isChecked() or v.panel_area.isVisible())  # the panel closes on another file
        QTest.keyClick(v, Qt.Key.Key_Home)
        QTest.keyClick(v, Qt.Key.Key_End)
        self.assertFalse(v.edit_button.isChecked() or v.panel_area.isVisible())  # and stays closed
        self.click(v.edit_button)  # until Edit is clicked again
        self.assertTrue(v.panel_area.isVisible())
        self.assertEqual((v.name.text(), v.panel.sliders["warmth"].value()), ("cat.png", 0))  # a fresh start
        v.panel.sliders["warmth"].setValue(30)
        with patch.object(Box, "question", lambda *a: Box.StandardButton.Discard):
            v.close()
        wait_for(lambda: self.feed.viewer is None, 5)
        self.assertFalse((self.output / "cat_edit.png").exists())  # Don't save: nothing written

    def test_auto_fix_stretches_the_colours(self):
        from kexvyn import photo_edit
        image = QImage(256, 10, QImage.Format.Format_RGB32)
        for x in range(256):  # a grey ramp from 60 to 190
            grey = 60 + x * 130 // 255
            for y in range(10):
                image.setPixelColor(x, y, QColor(grey, grey, grey))
        edit = photo_edit.PhotoEdit("ramp.png", image)
        edit.auto_fix()
        fixed = edit.preview()
        self.assertLess(fixed.pixelColor(0, 0).red(), 5)  # the darkest is black now
        self.assertGreater(fixed.pixelColor(255, 0).red(), 250)  # and the brightest white
        flat = QImage(50, 50, QImage.Format.Format_RGB32)
        flat.fill(QColor("#404040"))
        edit = photo_edit.PhotoEdit("flat.png", flat)
        edit.auto_fix()  # a picture of one colour stays about the same, not black
        self.assertAlmostEqual(edit.preview().pixelColor(5, 5).red(), 0x40, delta=8)

    def test_how_large_the_viewer_opens(self):
        """Settings: as Kexvyn's window (at first), maximized, around the picture, or as it was last."""
        image = QImage(1500, 900, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        image.save(str(self.output / "wide.png"))
        image.scaled(1200, 4000).save(str(self.output / "tall.png"))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1400x800:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        self.open_feed()
        self.watch(self.output)

        def choose(name, value):
            self.window.show_app_settings()
            pick_choice(getattr(self.window.settings_dialog, name), value)

        def view(name):
            self.select(name)
            self.feed.open_viewer()
            QApplication.processEvents()
            return self.feed.viewer

        def close():
            self.feed.viewer.close()
            wait_for(lambda: self.feed.viewer is None, 5)
        v = view("wide.png")
        self.assertEqual(v.size(), self.ui.size())
        v.resize(1300, 700)
        close()
        choose("viewerSizeCombo", viewer_module.SIZE_LAST)
        v = view("wide.png")
        self.assertEqual((v.width(), v.height()), (1300, 700))
        v.resize(1350, 750)
        self.restart()  # closed together with Kexvyn: still remembered
        self.open_feed()
        self.thumbs_made()
        v = view("wide.png")
        self.assertEqual((v.width(), v.height()), (1350, 750))
        v.toggle_full_screen()
        close()  # full screen isn't what Last used opens with
        self.assertFalse(view("wide.png").isFullScreen())
        close()
        choose("viewerSizeCombo", viewer_module.SIZE_MAXIMIZED)
        self.assertTrue(view("wide.png").isMaximized())
        close()
        choose("viewerSizeCombo", viewer_module.SIZE_PICTURE)
        v = view("wide.png")
        self.assertEqual((v.canvas.width(), v.canvas.height()), (1500, 900))  # its real size
        close()
        v = view("tall.png")  # taller than the screen: as large as there is room for
        screen = v.screen().availableGeometry()
        self.assertTrue(screen.contains(v.geometry()))
        self.assertGreater(v.height(), screen.height() * 0.9)
        close()
        v = view("clip.mp4")  # a clip's size is known when its first frame comes
        wait_for(lambda: not v.fit_wanted, 15)
        QApplication.processEvents()
        self.assertEqual((v.canvas.width(), v.canvas.height()), (1400, 800))
        close()

    def test_viewer_opens_at_a_place_on_the_screen(self):
        image = QImage(600, 400, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        self.output.mkdir(exist_ok=True)
        image.save(str(self.output / "small.png"))
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=600x400:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        self.open_feed()
        self.watch(self.output)
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.viewerSideCombo.currentData(), viewer_module.SIDE_CENTER)  # unless something else is chosen

        def opened(name, side):
            """Where the viewer is, frame included: (left, right, the space above it less the space below it)."""
            pick_choice(dialog.viewerSideCombo, side)
            self.select(name)
            self.feed.open_viewer()
            v = self.feed.viewer
            if name == "clip.mp4":
                wait_for(lambda: not v.fit_wanted, 15)  # placed when its first frame has told its size
            QApplication.processEvents()
            place = v.x(), v.x() + v.width() + 16, v.y() - screen.top() - (screen.bottom() - v.y() - v.height() - 40)
            middles.append(v.geometry().center())
            v.close()
            wait_for(lambda: self.feed.viewer is None, 5)
            return place
        screen, middles = self.ui.screen().availableGeometry(), []
        self.ui.move(screen.left() + 150, screen.top() + 10)
        for size in (viewer_module.SIZE_PICTURE, viewer_module.SIZE_WINDOW):
            pick_choice(dialog.viewerSizeCombo, size)
            for name in ("small.png", "clip.mp4") if size == viewer_module.SIZE_PICTURE else ("small.png",):
                left, right, uneven = opened(name, viewer_module.SIDE_LEFT)
                self.assertEqual(left, screen.left())
                self.assertAlmostEqual(uneven, 0, delta=3)  # halfway up, wherever Kexvyn is
                left, right, uneven = opened(name, viewer_module.SIDE_RIGHT)
                self.assertEqual(right, screen.right() + 1)
                self.assertAlmostEqual(uneven, 0, delta=3)
                left, right, uneven = opened(name, viewer_module.SIDE_CENTER)
                self.assertAlmostEqual(left - screen.left(), screen.right() + 1 - right, delta=1)
                self.assertAlmostEqual(uneven, 0, delta=3)
                opened(name, viewer_module.SIDE_KEXVYN)
                self.assertAlmostEqual(middles[-1].x(), self.ui.geometry().center().x(), delta=3)
        # grey when the size decides the place
        for size, can in ((viewer_module.SIZE_MAXIMIZED, False), (viewer_module.SIZE_LAST, False),
                          (viewer_module.SIZE_PICTURE, True)):
            pick_choice(dialog.viewerSizeCombo, size)
            self.assertEqual(dialog.viewerSideCombo.isEnabled(), can)
        pick_choice(dialog.viewerSideCombo, viewer_module.SIDE_RIGHT)
        self.window.save_state()
        self.restart()  # remembered
        self.assertEqual(self.feed.viewer_side, viewer_module.SIDE_RIGHT)
        self.window.show_app_settings()
        self.assertEqual(self.window.settings_dialog.viewerSideCombo.currentData(), viewer_module.SIDE_RIGHT)

    def test_double_click_choice_in_settings(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.openWithCombo.currentData(), feed_page.VIEWER)
        pick_choice(dialog.openWithCombo, feed_page.WINDOWS)
        dialog.accept()
        self.select("fox.png")
        opened = []
        with patch.object(feed_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            QTest.mouseDClick(self.f.feedPreview, Qt.MouseButton.LeftButton)
        self.assertEqual([Path(path) for path in opened], [self.output / "fox.png"])
        self.assertIsNone(self.feed.viewer)
        self.window.save_state()
        self.restart()  # remembered
        self.assertEqual(self.feed.open_with, feed_page.WINDOWS)
        self.window.show_app_settings()
        self.assertEqual(self.window.settings_dialog.openWithCombo.currentData(), feed_page.WINDOWS)

    def wheel(self, widget, turned, modifiers=Qt.KeyboardModifier.NoModifier):
        middle = QPointF(widget.width() / 2, widget.height() / 2)
        event = QWheelEvent(middle, widget.mapToGlobal(middle), QPoint(0, 0), QPoint(0, turned),
                            Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, event)
        QApplication.processEvents()

    def drag(self, widget):
        """Press the left button in the middle of the widget and move it 40 pixels."""
        start = QPointF(widget.width() / 2, widget.height() / 2)
        for kind, where, buttons in ((QEvent.Type.MouseButtonPress, start, Qt.MouseButton.LeftButton),
                                     (QEvent.Type.MouseMove, start + QPointF(40, 30), Qt.MouseButton.LeftButton),
                                     (QEvent.Type.MouseButtonRelease, start + QPointF(40, 30), Qt.MouseButton.NoButton)):
            QApplication.sendEvent(widget, QMouseEvent(kind, where, widget.mapToGlobal(where), Qt.MouseButton.LeftButton,
                                                       buttons, Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()

    def test_quick_clip(self):
        ui, f = self.ui, self.f
        clip = self.output / "fox.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", clip)
        self.picture("still.png", age=10)
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        # a preset: a clip without logo or text, with its own name ending, saved in its own folder
        out = self.dir / "quick"
        ui.useLogoCheck.setChecked(False)
        ui.useTextCheck.setChecked(False)
        ui.suffixEdit.setText("_quick")
        ui.outputFolderEdit.setText(str(out))
        ui.marginSlider.setValue(70)
        self.window.presets = [{"name": "Quick", "settings": self.window.preset_settings(), "gallery": False}]
        # the page afterwards: other settings, which Quick-Clip must not change
        ui.suffixEdit.setText("_page")
        ui.outputFolderEdit.setText("")
        ui.marginSlider.setValue(20)
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("")
        self.select("still.png")
        self.assertFalse(f.feedQuickClipButton.isEnabled())  # pictures alone: Quick-Clip is for clips
        self.select("fox.mp4", "still.png")
        self.assertTrue(f.feedQuickClipButton.isEnabled())
        self.window.when_done = "folder"  # as chosen in Settings: the folder opens when it is done
        with patch.object(kexvyn_app, "show_in_folder") as shown, \
                patch.object(kexvyn_app.QFileDialog, "getSaveFileName", lambda _w, _t, suggested, _k: (suggested, "")):
            self.window.quick_clip([str(path) for path in self.feed.chosen()], self.window.presets[0])
            wait_for(lambda: self.window.quick is None, 120)
        self.assertEqual(Path(shown.call_args.args[0]).name, "fox_quick.mp4")
        self.assertEqual([path.name for path in out.iterdir()], ["fox_quick.mp4"])
        self.assertIn("1 clip saved with “Quick”. 1 picture was left out", f.feedStatus.text())
        self.assertEqual((ui.suffixEdit.text(), ui.outputFolderEdit.text(), ui.marginSlider.value(),
                          ui.useTextCheck.isChecked(), ui.captionEdit.toPlainText()), ("_page", "", 20, True, ""))
        self.assertEqual(self.boxes, [])
        # several clips: one question, for the folder; a name already there is never written over
        second = self.output / "owl.mp4"
        shutil.copyfile(clip, second)
        with patch.object(kexvyn_app, "show_in_folder"), \
                patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: a[2]):
            self.window.quick_clip([str(clip), str(second)], self.window.presets[0])
            wait_for(lambda: self.window.quick is None, 120)
        self.assertEqual(sorted(path.name for path in out.iterdir()),
                         ["fox_quick.mp4", "fox_quick_2.mp4", "owl_quick.mp4"])
        # a preset that can't be used says why, and saves nothing
        self.assertTrue(f.feedProgress.isHidden())  # the message that it is done has no bar
        broken = {"name": "Broken", "settings": {"use_logo": True, "logo_path": str(self.dir / "gone.png")},
                  "gallery": False}
        self.window.quick_clip([str(clip)], broken)
        self.assertIsNone(self.window.quick)
        self.assertIn("The logo of “Broken” was not found", self.boxes[0])
        self.assertEqual(self.window.logo_slots, [""] * 5)  # the page's logo slots are as they were
        # with no presets, the menu says where to make one
        self.window.presets = []
        with patch.object(kexvyn_app.MainWindow, "show_menu", lambda _window, menu, *a: self.boxes.append(
                [action.text() for action in menu.actions()])):
            self.click(f.feedQuickClipButton)
        self.assertEqual(self.boxes[-1], ["Make a preset on the Video page first", "Go to the Video page"])

    def test_quick_clip_progress_bar(self):
        f, card = self.f, self.f.feedListCard
        self.open_feed()
        self.assertTrue(f.feedMessage.isHidden() and f.feedProgress.isHidden())
        places = set()
        for percent in (0, 7, 40, 100):
            self.window.quick_clip_progress("Quick", percent)
            QTest.qWait(20)
            self.assertTrue(f.feedMessage.isVisible() and f.feedProgress.isVisible())
            self.assertEqual((f.feedProgress.value(), f.feedStatus.text()), (percent, f"Quick-Clip with “Quick”: {percent}%"))
            places.add(f.feedMessage.geometry().getRect())
        self.assertEqual(len(places), 1)  # it stands still while the numbers change
        # a narrow list, and a long name: still inside the card, and the bar isn't pressed flat
        for width, name in ((260, "Quick"), (260, "A preset with quite a long name " * 2)):
            card.resize(width, card.height())
            self.window.quick_clip_progress(name, 50)
            QTest.qWait(20)
            self.assertTrue(card.rect().contains(f.feedMessage.geometry()), f.feedMessage.geometry())
            self.assertTrue(f.feedMessage.rect().contains(f.feedProgress.geometry()), f.feedProgress.geometry())
            self.assertEqual(f.feedProgress.height(), 10)
        # another message has no bar, and the next step of the clip brings it back
        self.feed.say("Added 1 file")
        self.assertTrue(f.feedMessage.isVisible() and f.feedProgress.isHidden())
        self.window.quick_clip_progress("Quick", 60)
        self.assertTrue(f.feedProgress.isVisible())

    def right_click(self, name, choose=None):
        """Right-click this file. Gives the rows of the menu ("-" is a line); choose: a row to click, or (menu, its row)."""
        view, rows = self.f.feedList, []
        item = next(view.item(i) for i in range(view.count()) if view.item(i).text().removeprefix("✓ ") == name)

        def answer(_page, menu):
            rows.extend("-" if action.isSeparator() else action.text() for action in menu.actions())
            for text in ([choose] if isinstance(choose, str) else choose or []):
                action = next(action for action in menu.actions() if action.text() == text)
                menu = action.menu() or action.trigger()
        with patch.object(feed_page.FeedPage, "show_menu", answer):
            view.customContextMenuRequested.emit(view.visualItemRect(item).center())
        QApplication.processEvents()
        return rows

    def test_a_watched_folder_has_a_name_of_its_own(self):
        other = self.dir / "other"
        other.mkdir()
        self.picture("one.png", folder=self.output / "day")
        self.open_feed()
        self.watch(self.output)
        self.watch(other)
        view, own = self.f.feedFolderList, self.output.name
        shown = lambda: [view.item(i).text() for i in range(view.count())]  # noqa: E731
        rows = []

        def menu(row, choose=None):
            def answer(_page, menu):
                rows[:] = [action.text().split("\t")[0] for action in menu.actions() if not action.isSeparator()]
                if choose:
                    next(action for action in menu.actions() if action.text().split("\t")[0] == choose).trigger()
            rows.clear()
            with patch.object(feed_page.FeedPage, "show_menu", answer):
                view.customContextMenuRequested.emit(view.visualItemRect(view.item(row)).center())
            QApplication.processEvents()
            return list(rows)

        def typed(name, accepted=True):
            return patch.object(feed_page.QInputDialog, "getText", lambda *a, **k: (name, accepted))
        self.assertEqual(menu(0), [])  # All folders
        self.assertEqual(menu(1), ["Rename…", "Open folder", "Include subfolders", "Notifications…", "Stop watching"])
        with typed("  My renders "):
            menu(1, "Rename…")
        self.assertEqual(shown(), ["All folders", "My renders", other.name])
        self.assertEqual((view.currentRow(), view.item(1).toolTip()), (1, str(self.output)))  # still chosen, with its path
        self.assertTrue(self.output.is_dir())  # the folder itself is as it was
        wait_for(lambda: self.f.feedList.count() == 1)
        self.select("one.png")
        self.assertTrue(self.f.feedMeta.text().startswith("My renders / day"), self.f.feedMeta.text())
        self.restart()
        self.open_feed()
        view = self.f.feedFolderList
        self.assertEqual(shown(), ["All folders", "My renders", other.name])
        view.setCurrentRow(1)
        with typed("Other", accepted=False):
            QTest.keyClick(view, Qt.Key.Key_F2)
        self.assertEqual(shown()[1], "My renders")
        with typed(""):  # no name: its own again
            QTest.keyClick(view, Qt.Key.Key_F2)
        self.assertEqual((shown()[1], self.feed.folder_names), (own, {}))
        with typed("Again"):
            QTest.keyClick(view, Qt.Key.Key_F2)
        self.assertEqual(menu(1, f"Use its own name, {own}")[1], f"Use its own name, {own}")
        self.assertEqual(shown()[1], own)
        with typed("Gone soon"):
            QTest.keyClick(view, Qt.Key.Key_F2)
        menu(1, "Stop watching")
        self.assertEqual((shown(), self.feed.folder_names), (["All folders", other.name], {}))
        self.assertIn("Stopped watching Gone soon", self.f.feedStatus.text())

    def test_a_file_still_being_written_gets_its_thumbnail_later(self):
        """Read too early, or while another program holds it: looked at again until its thumbnail is there."""
        self.picture("old.png", age=60)
        whole = self.picture("source.png", folder=self.dir).read_bytes()
        self.open_feed()
        self.watch(self.output)
        feed, real = self.feed, feed_page.make_thumb
        key = lambda name: feed_page.file_key(self.output / name)  # noqa: E731

        def has_thumb(name):
            row, thumb = feed.rows.get(key(name)), feed.thumbs.get(key(name))
            return bool(row and thumb and thumb[0] == row.data(feed_page.CHANGED_ROLE) == (self.output / name).stat().st_mtime)
        with patch.object(feed_page, "AGAIN", (0.3, 0.3, 0.3)):
            with open(self.output / "slow.png", "wb") as file:
                file.write(whole[:len(whole) // 2])
                file.flush()
                wait_for(lambda: key("slow.png") in feed.failed, 15)
                file.write(whole[len(whole) // 2:])
            wait_for(lambda: has_thumb("slow.png"), 15)  # no other file came to start a new look at the folder
            # finished, but it can't be read the first two times
            tries = []

            def held(path, *rest):
                tries.append(Path(path).name)
                return QImage() if tries.count("held.png") < 3 and Path(path).name == "held.png" else real(path, *rest)
            with patch.object(feed_page, "make_thumb", held):
                (self.output / "held.png").write_bytes(whole)
                wait_for(lambda: has_thumb("held.png"), 15)
            # one that is really broken is left alone after the last try
            tries.clear()
            with patch.object(feed_page, "make_thumb", lambda path, *_: (tries.append(path), QImage())[1]):
                (self.output / "broken.png").write_bytes(b"not a picture")
                wait_for(lambda: len(tries) > 3 and not feed.again_timer.isActive(), 30)
                self.assertEqual(len(tries), 4)
                QTest.qWait(700)
                self.assertEqual(len(tries), 4)
        # a thumbnail of how the file was before doesn't take the place of the newer one
        feed.thumb_made(str(self.output / "held.png"), feed_page.SmallPicture(QImage(10, 10, QImage.Format.Format_RGB32)), 1.0, 320)
        self.assertTrue(has_thumb("held.png"))

    def test_a_folder_without_its_subfolders(self):
        """Include subfolders in a watched folder's menu: on as always, and off for that folder alone."""
        other = self.dir / "other"
        for folder, name in ((self.output, "a"), (other, "b")):
            (folder / "day").mkdir(parents=True)
            self.picture(f"{name}.png", folder=folder, age=60)
            self.picture(f"{name}_day.png", folder=folder / "day", age=90)
        self.open_feed()
        self.watch(self.output)
        self.watch(other)
        view = self.f.feedFolderList

        def click(row):
            """Click Include subfolders in this folder's menu. Gives whether it had a check before."""
            before = []

            def answer(_page, menu):
                action = next(action for action in menu.actions() if action.text() == "Include subfolders")
                before.append(action.isChecked())
                action.trigger()
            with patch.object(feed_page.FeedPage, "show_menu", answer):
                self.feed.folder_menu(view.visualItemRect(view.item(row)).center())
            return before[0]
        watched = lambda: {Path(folder).relative_to(self.dir).as_posix() for folder in self.feed.watcher.directories()}  # noqa: E731
        view.setCurrentRow(0)
        self.assertEqual(set(self.names()), {"a.png", "a_day.png", "b.png", "b_day.png"})
        out = self.output.relative_to(self.dir).as_posix()
        self.assertEqual(watched(), {out, out + "/day", "other", "other/day"})
        self.assertTrue(click(1))
        self.assertEqual(self.names(), ["a.png"])  # it is chosen, as a right-click does
        self.assertIn("Without the subfolders of", self.f.feedStatus.text())
        self.assertIn("Without its subfolders", view.item(1).toolTip())
        view.setCurrentRow(0)
        self.assertEqual(set(self.names()), {"a.png", "b.png", "b_day.png"})  # the other folder still has them
        self.assertEqual(watched(), {out, "other", "other/day"})
        self.picture("new.png")  # its own files still show up by themselves
        wait_for(lambda: "new.png" in self.names(), 15)
        # remembered, and on again
        self.restart()
        self.open_feed()
        view = self.f.feedFolderList
        view.setCurrentRow(0)
        self.assertEqual(set(self.names()), {"a.png", "new.png", "b.png", "b_day.png"})
        self.assertFalse(click(1))
        self.assertEqual(set(self.names()), {"a.png", "new.png", "a_day.png"})
        self.assertEqual((self.feed.alone, view.item(1).toolTip()), ([], str(self.output)))
        # no longer watched: forgotten too
        click(1)
        self.feed.remove_folder()
        self.assertEqual(self.feed.alone, [])

    def test_a_new_folder_asks_about_its_subfolders(self):
        plain = self.dir / "plain"
        for folder in (self.output / "day", plain / ".hidden"):
            folder.mkdir(parents=True)
        self.picture("own.png")
        self.picture("day.png", folder=self.output / "day")
        self.open_feed()
        asked, press = [], ""

        def run(box):
            asked.append(box.text())
            next(button for button in box.buttons() if button.text().replace("&", "") == press).click()

        def add(folder):
            with patch.object(feed_page.QFileDialog, "getExistingDirectory", lambda *a: str(folder)), \
                    patch.object(feed_page.QMessageBox, "exec", run):
                self.click(self.f.feedAddFolderButton)
        press = "Cancel"  # nothing is added
        add(self.output)
        self.assertEqual((len(asked), self.feed.folders), (1, []))
        self.assertIn(f"“{self.output.name}” has subfolders", asked[0])
        press = "Only this folder"
        add(self.output)
        self.assertEqual((self.names(), self.feed.alone), (["own.png"], [str(self.output)]))
        add(self.output)  # it is there already: not asked, and not changed
        self.assertEqual((len(asked), self.feed.folders, self.feed.alone), (2, [str(self.output)], [str(self.output)]))
        self.feed.remove_folder()
        press = "Include subfolders"
        add(self.output)
        self.assertEqual((set(self.names()), self.feed.alone), ({"own.png", "day.png"}, []))
        add(plain)  # no subfolders that would be shown: nothing to ask
        self.assertEqual((len(asked), self.feed.folders), (3, [str(self.output), str(plain)]))

    def test_two_pictures_are_compared(self):
        self.picture("one.png", prompt=json.dumps(GRAPH))
        self.picture("two.png", age=10)
        self.picture("three.png", age=20)
        self.open_feed()
        self.watch(self.output)
        self.assertNotIn("Compare", self.right_click("one.png"))  # one alone
        self.select("one.png", "two.png", "three.png")
        self.assertNotIn("Compare", self.right_click("one.png"))
        self.select("one.png", "two.png")
        self.assertIn("Compare", self.right_click("one.png", choose="Compare"))
        window, = self.feed.compares
        self.assertTrue(window.isVisible())
        self.assertEqual([picture.name for picture in window.pictures], ["one.png", "two.png"])
        window.differences_button.click()
        self.assertIn("Seed", window.text.toPlainText())
        before = window.styleSheet()
        self.window.theme_mode = "Light"  # it follows light and dark mode
        self.window.apply_theme()
        self.assertNotEqual(window.styleSheet(), before)
        self.window.theme_mode = "Dark"
        self.window.apply_theme()
        self.window.ui.close()  # and closes with Kexvyn
        self.assertEqual(self.feed.compares, [])

    def test_right_click_menu(self):
        self.make_gallery("Cats")
        fox = self.picture("fox.png", prompt=json.dumps(GRAPH))
        self.picture("owl.png", age=10)
        clip = self.output / "bee.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=25:d=1", clip)
        os.utime(clip, (time.time() - 20,) * 2)
        self.window.presets = [{"name": "Quick", "settings": self.window.preset_settings(), "gallery": False}]
        self.open_feed()
        self.watch(self.output)
        # a file that isn't selected is selected first; with a prompt in it, that can be copied
        self.select("owl.png")
        rows = self.right_click("fox.png", "Copy positive prompt")
        self.assertEqual(self.feed.chosen(), [str(fox)])
        self.assertEqual(rows, ["View", "Show in folder", "Copy path", "-", "Add to gallery", "Add to item…", "Add to note…",
                                "Add to storyboard", "Save as prompt", "-", "Copy positive prompt", "Copy negative prompt", "Share", "-", "Delete"])
        self.assertEqual(QApplication.clipboard().text(), self.f.feedPositiveView.toPlainText())
        self.right_click("fox.png", "Copy path")
        self.assertEqual(QApplication.clipboard().text(), f'"{fox}"')
        # what doesn't fit the file is left out
        rows = self.right_click("owl.png")
        self.assertNotIn("Copy positive prompt", rows)
        self.assertNotIn("Quick-Clip", rows)
        self.assertIn("Add to storyboard", self.right_click("bee.mp4"))  # as a finished clip
        # Generate again: only with Connect to ComfyUI on, and a workflow in the file
        self.feed.comfy_on = True
        self.assertNotIn("Generate again…", self.right_click("owl.png"))
        self.right_click("fox.png")
        with patch.object(feed_page.FeedPage, "can_generate", lambda page: True):
            self.assertIn("Generate again…", self.right_click("fox.png"))
        # the menus inside it: Quick-Clip's presets, and Share
        asked = []
        with patch.object(self.window, "quick_clip", lambda paths, preset, _window, _item: asked.append((paths, preset["name"]))):
            self.right_click("bee.mp4", ["Quick-Clip", "Quick"])
        self.assertEqual(asked, [([str(clip)], "Quick")])
        with patch.object(self.window.share, "copy", lambda paths, *a: asked.append(paths)):
            self.right_click("fox.png", ["Share", "Copy"])
        self.assertEqual(asked[-1], [str(fox)])
        # View opens it as a double-click does
        with patch.object(feed_page.FeedPage, "open_viewer", lambda page: asked.append(page.current())):
            self.right_click("fox.png", "View")
        self.assertEqual(asked[-1], str(fox))
        # Remove from gallery is there once the file is in one
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            self.right_click("fox.png", "Add to gallery")
            self.gallery_idle()
        self.assertIn("Remove from gallery", self.right_click("fox.png"))
        # on one of several selected files, all stay selected, and the rows say how many
        self.select("fox.png", "owl.png", "bee.mp4")
        with patch.object(feed_page.FeedPage, "sure", lambda page, text: asked.append(text)):
            rows = self.right_click("owl.png", "Delete 3 files")
        self.assertEqual(rows, ["Add 3 files to gallery", "Remove 1 file from gallery", "Add to item…", "Add to note…",
                                "Add 2 images to storyboard", "Save as prompt", "-", "Copy 3 paths", "Quick-Clip (1 clip)", "Share", "-", "Delete 3 files"])
        self.right_click("owl.png", "Copy 3 paths")
        self.assertEqual(QApplication.clipboard().text(), "\n".join(f'"{path}"' for path in self.feed.chosen()))
        self.assertEqual(QApplication.clipboard().text().count("\n"), 2)  # a line for each
        self.assertEqual(len(self.feed.chosen()), 3)
        self.assertIn("Delete 3 files?", asked[-1])  # it asks; the answer was no
        self.assertTrue(fox.is_file())
        # between the files there is no menu
        with patch.object(feed_page.FeedPage, "show_menu", lambda *a: self.fail("a menu without a file")):
            self.f.feedList.customContextMenuRequested.emit(self.f.feedList.viewport().rect().bottomRight())

    def test_badges_show_image_or_clip(self):
        self.picture("white.png", color="#ffffff")
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        icon = self.icon(0).pixmap(QSize(210, 140)).toImage()
        ratio = icon.devicePixelRatio()
        # the picture is 3:2 and fills its place; the badge is in its top right corner
        self.assertAlmostEqual(icon.width() / icon.height(), 1.5, delta=0.02)
        corner = icon.pixelColor(icon.width() - round(8 * ratio), round(16 * ratio))  # inside the badge, beside its mark
        self.assertLess(corner.lightness(), 140)  # dark badge on the white picture
        self.assertEqual(icon.pixelColor(icon.width() // 2, icon.height() // 2).name(), "#ffffff")  # the middle is the picture

    def test_add_to_another_gallery_folder(self):
        cats = self.make_gallery("Cats")
        dogs = self.make_gallery("Dogs")
        self.picture("dog.png")
        self.open_feed()
        self.watch(self.output)
        self.assertEqual([self.f.feedGalleryCombo.itemText(i) for i in range(self.f.feedGalleryCombo.count())],
                         ["Cats", "Dogs"])
        index = self.f.feedGalleryCombo.findText("Dogs")
        self.f.feedGalleryCombo.setCurrentIndex(index)
        self.f.feedGalleryCombo.activated.emit(index)
        self.assertEqual(self.window.gallery.gallery.root, dogs)  # the Gallery page shows the same folder
        self.select("dog.png")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            self.click(self.f.feedAddButton)
        self.gallery_idle()
        self.assertEqual(len(Gallery(dogs).load()["items"]), 1)
        self.assertEqual(Gallery(cats).load()["items"], [])

    def test_folders_and_choices_are_remembered(self):
        a, b = self.dir / "a", self.dir / "b"
        self.picture("in a.png", folder=a, age=20)
        self.picture("in b.png", folder=b, age=10)
        self.open_feed()
        self.watch(a)
        self.watch(b)
        self.watch(a)  # already watched: not twice
        rows = [self.f.feedFolderList.item(i).text() for i in range(self.f.feedFolderList.count())]
        self.assertEqual(rows, ["All folders", "a", "b"])
        self.f.feedFolderList.setCurrentRow(0)
        self.assertEqual(self.names(), ["in b.png", "in a.png"])
        self.f.feedFolderList.setCurrentRow(2)
        self.assertEqual(self.names(), ["in b.png"])
        self.f.feedSizeSlider.setValue(200)
        self.f.feedVideosCheck.setChecked(True)
        self.window.save_state()
        self.restart()
        self.assertEqual(self.feed.folders, [str(a), str(b)])
        self.assertEqual((self.f.feedSizeSlider.value(), self.f.feedVideosCheck.isChecked()), (200, True))
        self.assertFalse(any(getattr(self.f, name).isChecked() for name in feed_page.SIZES))  # 200 is none of the three
        # Remove stops watching; nothing is deleted
        self.f.feedVideosCheck.setChecked(False)
        self.open_feed()
        self.f.feedFolderList.setCurrentRow(1)
        self.click(self.f.feedRemoveFolderButton)
        self.assertEqual(self.feed.folders, [str(b)])
        self.assertEqual(self.f.feedStatus.text(), "Stopped watching a. Nothing was deleted.")
        self.assertTrue((a / "in a.png").is_file())
        self.assertEqual(self.names(), ["in b.png"])

    def two_colour_picture(self, name):
        """Red on top, blue below, a green strip on the left: shows a thumbnail is the right way round."""
        image = QImage(600, 400, QImage.Format.Format_RGB32)
        image.fill(QColor("#ff0000"))
        painter = QPainter(image)
        painter.fillRect(0, 200, 600, 200, QColor("#0000ff"))
        painter.fillRect(0, 0, 100, 400, QColor("#00ff00"))
        painter.end()
        path = self.output / name
        self.assertTrue(image.save(str(path)))
        return path

    def assert_right_way_round(self, thumb):
        self.assertEqual(thumb.size().toTuple(), (320, 213))
        right = thumb.width() - 5
        for (x, y), want in (((right, 5), (255, 0, 0)), ((right, thumb.height() - 5), (0, 0, 255)),
                             ((3, thumb.height() // 2), (0, 255, 0))):
            got = thumb.pixelColor(x, y)
            self.assertTrue(all(abs(a - b) <= 3 for a, b in zip(got.getRgb()[:3], want)), (x, y, got.name()))

    @unittest.skipUnless(win_thumbs.AVAILABLE, "Windows only")
    def test_windows_thumbnails(self):
        win_thumbs.start_thread()
        self.addCleanup(win_thumbs.end_thread)
        for name in ("colours.png", "colours.jpg"):
            path = self.two_colour_picture(name)
            self.assertTrue(win_thumbs.thumbnail(path, 320, cached_only=True).isNull())  # new: Windows has none yet
            self.assert_right_way_round(win_thumbs.thumbnail(path, 320))  # Windows makes one and keeps it
            self.assert_right_way_round(win_thumbs.thumbnail(path, 320, cached_only=True))
        clip = self.output / "clip.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=480x640:d=1", "-pix_fmt", "yuv420p", clip)
        self.assertEqual(win_thumbs.thumbnail(clip, 320).height(), 320)  # clips too, without FFmpeg
        self.assertTrue(win_thumbs.thumbnail(self.output / "missing.png", 320).isNull())
        (self.output / "notes.txt").write_text("not a picture")
        self.assertTrue(win_thumbs.thumbnail(self.output / "notes.txt", 320).isNull())  # its icon is not wanted

    def test_files_in_view_get_their_thumbnails_first(self):
        """After scrolling far down, they don't wait for everything above them."""
        for number in range(120):
            self.picture(f"{number:03}.png", age=number)
        real, made, go_on, lock = feed_page.make_thumb, [], threading.Event(), threading.Lock()
        self.addCleanup(go_on.set)

        def slowly(path, *more):
            go_on.wait(30)  # nothing is made until the list has been scrolled
            with lock:
                made.append(path)
            return real(path, *more)
        self.open_feed()
        view = self.f.feedList
        with patch.object(feed_page, "make_thumb", slowly):
            self.watch(self.output)
            QTest.qWait(300)
            view.verticalScrollBar().setValue(view.verticalScrollBar().maximum())
            QTest.qWait(300)  # the Feed looks at what is in view shortly after scrolling
            go_on.set()
            self.thumbs_made()
        seen = view.viewport().rect()
        in_view = {item.data(feed_page.PATH_ROLE) for item in map(view.item, range(view.count()))
                   if view.visualItemRect(item).intersects(seen)}
        self.assertTrue(3 < len(in_view) < 60, len(in_view))
        started = feed_page.ThumbMaker.AT_ONCE  # these were begun before the scrolling
        self.assertTrue(in_view <= set(made[:started + len(in_view)]))
        self.assertEqual(sorted(made), sorted(set(made)))  # each only once
        self.assertEqual(len(made), 120)

    def test_thumbnails_take_little_memory(self):
        """The Feed keeps one for every file it has shown."""
        image = QImage(320, 180, QImage.Format.Format_RGB32)
        for x in range(320):
            for y in range(180):
                image.setPixelColor(x, y, QColor(x * 255 // 319, y * 255 // 179, (x + y) % 90))
        image.setText("workflow", "a long workflow " * 20000)  # as ComfyUI writes in its PNGs
        small = feed_page.SmallPicture(image)
        self.assertLess(len(small.data), 30_000)  # 230,400 for its pixels alone
        again = small.image()
        self.assertEqual((again.width(), again.height(), again.textKeys()), (small.width, small.height, []))
        self.assertEqual((small.width, small.height), (320, 180))
        for x, y in ((5, 5), (160, 90), (310, 170)):
            for found, real in zip(again.pixelColor(x, y).getRgb()[:2], image.pixelColor(x, y).getRgb()[:2]):
                self.assertLess(abs(found - real), 12)
        # see-through stays see-through, also in a picture with a list of colours; grey works; and one that can't be read
        clear = QImage(40, 30, QImage.Format.Format_ARGB32)
        clear.fill(QColor(255, 0, 0, 100))
        listed = QImage(40, 30, QImage.Format.Format_Indexed8)
        listed.setColorTable([QColor(0, 0, 255, 0).rgba(), QColor(0, 255, 0).rgba()])
        listed.fill(0)
        listed.setPixel(20, 20, 1)
        grey = QImage(40, 30, QImage.Format.Format_Grayscale8)
        grey.fill(120)
        self.assertEqual(feed_page.SmallPicture(clear).image().pixelColor(5, 5).getRgb(), (255, 0, 0, 100))
        found = feed_page.SmallPicture(listed).image()
        self.assertEqual((found.pixelColor(5, 5).alpha(), found.pixelColor(20, 20).getRgb()), (0, (0, 255, 0, 255)))
        self.assertLess(abs(feed_page.SmallPicture(grey).image().pixelColor(5, 5).red() - 120), 3)
        self.assertEqual(feed_page.SmallPicture(QImage()).data, b"")
        self.assertTrue(feed_page.SmallPicture(QImage()).image().isNull())

    def test_own_thumbnails_when_windows_has_none(self):
        path = self.two_colour_picture("colours.png")
        with patch.object(win_thumbs, "thumbnail", lambda *a, **k: QImage()):  # as on Mac and Linux
            self.assert_right_way_round(feed_page.make_thumb(path, str(self.dir)))
            self.open_feed()
            self.watch(self.output)
            self.thumbs_made()
        self.assertIn(feed_page.file_key(path), self.feed.thumbs)

    def test_size_slider_redraws_when_it_stops(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        drawn = []
        with patch.object(feed_page.FeedPage, "fill_list", lambda page: drawn.append(1)):
            for value in range(150, 260, 10):  # dragging
                self.f.feedSizeSlider.setValue(value)
                QApplication.processEvents()
            self.assertIn("250 px", self.f.feedSizeSlider.toolTip())  # the number follows at once
            self.assertEqual(drawn, [])
            wait_for(lambda: drawn)
            QTest.qWait(300)
        self.assertEqual(len(drawn), 1)  # once, when it stopped
        self.assertEqual(self.f.feedList.iconSize().width(), 250)

    def test_filenames_on_and_off(self):
        """Each file is only as wide as its picture; without filenames they sit closer together."""
        for number in range(12):
            path = self.picture(f"a rather long file name {number}.png")
            image = QImage(200, 300, QImage.Format.Format_RGB32)  # portrait, as many ComfyUI pictures are
            image.fill(QColor("#336699"))
            image.save(str(path))
            when = time.time() - number
            os.utime(path, (when, when))
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        view, spacing = self.f.feedList, self.f.feedSpacingSlider

        def place(row):
            QApplication.processEvents()
            return view.visualItemRect(view.item(row))

        def gap():
            return place(1).left() - place(0).right() - 1

        def step():  # from one file to the next
            return place(1).left() - place(0).left()
        self.assertTrue(self.f.feedNamesCheck.isChecked())
        name = view.item(0).text()
        self.f.feedSizeSlider.setValue(200)
        self.feed.resize_thumbs(200)
        self.assertEqual(place(0).size(), QSize(133 + 12, 200 + 34))  # 2:3, no empty space beside it
        self.f.feedSizeSlider.setValue(140)
        self.feed.resize_thumbs(140)
        self.assertEqual(place(0).size(), QSize(100 + 12, 140 + 34))  # small: still room to read a name
        before = step()
        view.item(0).setSelected(True)
        self.click(self.f.feedNamesCheck)
        self.assertEqual((place(0).width(), place(0).height()), (93, 140))  # 2:3, at the Medium size
        self.assertLess(step(), before)
        self.assertTrue(view.item(0).isSelected())
        self.assertIn(name, view.item(0).toolTip())  # the name shows when the mouse is held over it
        # the space between the files
        for wanted in (0, 25, 40):
            spacing.setValue(wanted)
            self.assertEqual(gap(), wanted)
            self.assertIn(f"{wanted} px", spacing.toolTip())
        # the tick of a file in a gallery is on the picture instead of in front of the name
        corner = place(0).topLeft() + QPoint(7, 16)
        shot = view.viewport().grab().toImage()
        view.item(0).setData(feed_page.ADDED_ROLE, True)
        self.assertNotEqual(view.viewport().grab().toImage().pixelColor(corner), shot.pixelColor(corner))
        # both are remembered; the shapes are used as soon as the thumbnails are made
        self.restart()
        self.open_feed()
        view, spacing = self.f.feedList, self.f.feedSpacingSlider
        self.assertEqual((self.f.feedNamesCheck.isChecked(), spacing.value()), (False, 40))
        wait_for(lambda: self.f.feedList.count() == 12)
        self.thumbs_made()
        wait_for(lambda: not self.feed.place_timer.isActive())
        self.assertEqual((place(11).width(), gap()), (93, 40))
        self.f.feedNamesCheck.setChecked(True)
        self.assertEqual((place(0).size(), gap()), (QSize(100 + 12, 140 + 34), 40))

    def test_large_files_in_view_are_sharp(self):
        """Larger than its thumbnail, a file in view is read again at that size; the others aren't."""
        stripes = QImage(800, 1200, QImage.Format.Format_RGB32)
        stripes.fill(QColor("#000000"))
        painter = QPainter(stripes)
        for x in range(0, 800, 4):  # fine stripes, gone in the small thumbnail
            painter.fillRect(x, 0, 2, 1200, QColor("#ffffff"))
        painter.end()
        for number in range(30):
            path = self.output / f"{number:02}.png"
            stripes.save(str(path))
            os.utime(path, (time.time() - number,) * 2)
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=1280x720:d=1", "-pix_fmt", "yuv420p", self.output / "clip.mp4")
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        self.f.feedNamesCheck.setChecked(False)
        feed, view = self.feed, self.f.feedList

        def sharp(row):
            item = view.item(row)
            path, changed = item.data(feed_page.PATH_ROLE), item.data(feed_page.CHANGED_ROLE)
            return feed.icon_key(path, changed, feed.picture_size(path, changed), True) in feed.icons

        def contrast(row):
            shot = self.icon(row).pixmap(view.iconSize()).toImage()
            light = [shot.pixelColor(x, shot.height() // 2).lightness() for x in range(100, 200)]
            return max(light) - min(light)
        QTest.qWait(300)
        self.assertFalse(any(sharp(row) for row in range(view.count())))  # Medium: the thumbnails are sharp enough
        self.f.feedSizeSlider.setValue(600)  # the largest
        self.assertEqual(self.f.feedSizeSlider.maximum(), 600)
        wait_for(lambda: view.iconSize().height() == 600)
        wait_for(lambda: not feed.place_timer.isActive())
        self.assertLess(view.visualItemRect(view.item(0)).right(), view.viewport().width())  # a wide clip fits
        self.ui.resize(2300, 1300)  # room for several large files
        wait_for(lambda: view.visualItemRect(view.item(0)).size() == QSize(1067, 600))  # now at its full height
        soft = contrast(1)
        wait_for(lambda: sharp(0) and sharp(1), 20)  # the first is the clip
        self.assertGreater(contrast(1), soft + 40)
        self.assertFalse(sharp(view.count() - 1))  # far below: not read
        view.scrollToBottom()
        wait_for(lambda: sharp(view.count() - 1), 20)
        # never more memory than allowed: the files not seen for longest are dropped
        room = 14_000_000  # more than the files in view take (about 8 MB), less than all seen so far
        self.assertGreater(feed.icons_size, room)
        with patch.object(feed_page, "ICON_ROOM", room):
            view.scrollToTop()
            view.item(2).setSelected(True)
            self.f.feedSizeSlider.setValue(500)  # memory is freed when files are drawn: a new size draws them again
            wait_for(lambda: view.iconSize().height() == 500)
            wait_for(lambda: feed.icons_size <= room and sharp(0) and sharp(1), 20)
        self.assertEqual(feed.icons_size, sum(size for _icon, size in feed.icons.values()))

    def test_size_buttons(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)

        def size():
            """The size in use, and which of Small, Medium and Large is blue."""
            slider = self.f.feedSizeSlider
            self.assertTrue(slider.isVisible())
            self.assertEqual(slider.value(), self.f.feedList.iconSize().height())
            self.assertIn(f"{slider.value()} px", slider.toolTip())
            return slider.value(), [name for name in feed_page.SIZES if getattr(self.f, name).isChecked()]
        self.assertEqual(size(), (140, ["feedMediumButton"]))
        self.click(self.f.feedLargeButton)
        self.assertEqual(size(), (220, ["feedLargeButton"]))  # at once
        self.click(self.f.feedLargeButton)  # again: it stays chosen
        self.assertEqual(size(), (220, ["feedLargeButton"]))
        self.click(self.f.feedSmallButton)
        self.assertEqual(size(), (100, ["feedSmallButton"]))
        self.f.feedSizeSlider.setValue(457)
        wait_for(lambda: self.f.feedList.iconSize().height() == 457)
        self.assertEqual(size(), (457, []))
        self.restart()
        self.open_feed()
        self.assertEqual(size(), (457, []))
        self.click(self.f.feedLargeButton)
        self.restart()
        self.open_feed()
        self.assertEqual(size(), (220, ["feedLargeButton"]))

    def test_the_row_above_the_files(self):
        """Sort, how many files, Filenames, space, the size buttons, the size slider and Spacing, on one row."""
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        f, wide_space = self.f, {}
        row = [f.feedSortCombo, f.feedCountLabel, f.feedNamesCheck, f.feedSmallButton, f.feedMediumButton,
               f.feedLargeButton, f.feedSizeSlider, f.feedSpacingTitle, f.feedSpacingSlider]
        for width in (1700, 1280, 1100):  # also from a wide window to the smallest
            self.ui.resize(width, 760)
            QTest.qWait(100)
            self.assertEqual(self.ui.width(), width)
            for count in ("1 file", "20345 files", "The first 3000 of 20345 files"):
                self.feed.count_text = count
                self.feed.fit_row()
                QTest.qWait(50)
                self.assertEqual(self.ui.width(), width)
                shown = [part for part in row if part.isVisible()]
                for part, following in zip(shown, shown[1:]):
                    self.assertLess(part.geometry().right(), following.x(), (width, count, following.objectName()))
                self.assertLess(shown[-1].geometry().right(), f.feedListCard.width() - 13)
                for part in shown:
                    if part not in (f.feedSizeSlider, f.feedSpacingSlider):
                        self.assertGreaterEqual(part.width(), part.sizeHint().width(), (width, count, part.objectName()))
                if width > 1100 and count != "The first 3000 of 20345 files" or width == 1700:
                    self.assertEqual((f.feedCountLabel.text(), f.feedSpacingTitle.isVisible()), (count, True))
                elif f.feedCountLabel.text() != count:
                    self.assertEqual(f.feedCountLabel.toolTip(), count)  # cut short: whole when the mouse is over it
            self.feed.count_text = "1 file"
            self.feed.fit_row()
            QTest.qWait(50)
            wide_space[width] = f.feedSmallButton.x() - f.feedNamesCheck.geometry().right()
        self.assertGreater(wide_space[1700], wide_space[1280])
        self.assertGreater(wide_space[1280], wide_space[1100])

    def test_opening_stays_quick(self):
        """Waiting files share one drawn placeholder, and the green ticks don't rebuild the grid."""
        self.make_gallery("Pets")
        for i in range(3):
            self.picture(f"p{i}.png", age=i)
        with patch.object(feed_page.ThumbMaker, "want", lambda maker, files: None):  # no thumbnails yet
            self.open_feed()
            self.watch(self.output)
            icons = {self.icon(i).cacheKey() for i in range(3)}
            self.assertEqual(len(icons), 1)  # one placeholder, drawn once
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            self.window.gallery.add([str(self.output / "p1.png")])
        self.gallery_idle()
        self.window.save_state()
        self.restart()
        built = []
        real = feed_page.FeedPage.fill_list
        with patch.object(feed_page.FeedPage, "fill_list", lambda page: (built.append(1), real(page))):
            self.open_feed()
            wait_for(lambda: self.names() == ["p0.png", "✓ p1.png", "p2.png"])
        self.assertEqual(len(built), 1)  # built once; the tick was added to its row

    def test_the_tick_of_a_selected_file_is_bright_in_light_mode(self):
        self.window.pick_theme("Light")
        self.addCleanup(self.window.pick_theme, "Dark")
        self.picture("a.png")
        self.open_feed()
        self.watch(self.output)
        self.f.feedList.item(0).setData(feed_page.ADDED_ROLE, True)
        inks = []
        real = feed_page.icons.pixmap
        with patch.object(feed_page.icons, "pixmap", lambda name, ink, size: inks.append((name, ink)) or real(name, ink, size)):
            for select in (False, True):
                self.f.feedList.item(0).setSelected(select)
                inks.clear()
                self.f.feedList.viewport().grab()
                self.assertIn(("check", feed_page.GREEN if select else "#15803d"), inks)

    def test_a_file_that_cannot_be_read(self):
        (self.output / "broken.png").write_bytes(b"not a picture")
        self.picture("fine.png", age=30)
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        self.assertIn(feed_page.file_key(self.output / "broken.png"), self.feed.failed)
        self.select("broken.png")
        self.assertEqual(self.f.feedPreview.text(), "This file can't be shown")
        self.assertEqual(self.boxes, [])


if __name__ == "__main__":
    unittest.main()
