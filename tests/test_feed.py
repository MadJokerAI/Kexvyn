"""The Feed page, with real folders and files:  py -m unittest tests.test_feed"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))  # so test_app is found however the tests are started
import test_app  # noqa: E402  draws windows off-screen, as all the tests do; also gives ffmpeg() and wait_for()
from test_app import ffmpeg, wait_for

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from kexvyn import app as kexvyn_app
from kexvyn import feed_page, gallery, gallery_page
from kexvyn.gallery import Gallery

GRAPH = test_app.AppTest.GRAPH  # a ComfyUI prompt: "a red fox, {snow}", negative "blurry"


class FeedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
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

    def watch(self, folder):
        with patch.object(feed_page.QFileDialog, "getExistingDirectory", lambda *a: str(folder)):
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
            self.click(self.ui.galleryFolderButton)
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
        self.assertEqual(self.f.feedCountLabel.text(), "3 files  ·  newest first")
        self.thumbs_made()
        self.assertEqual(len(self.feed.thumbs), 3)  # the clip's too, from one of its frames
        thumb = self.feed.thumbs[feed_page.file_key(self.output / "new.png")][1]
        self.assertEqual(thumb.pixelColor(10, 10).name(), "#336699")
        # Images or Videos only
        self.f.feedVideosCheck.setChecked(True)
        self.assertEqual(self.names(), ["clip.mp4"])
        self.f.feedImagesCheck.setChecked(True)  # both: everything
        self.assertEqual(len(self.names()), 3)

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
        QTest.qWait(feed_page.SCAN_PAUSE + 300)
        self.assertTrue(self.feed.dirty)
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
        self.assertEqual(self.f.feedAddButton.text(), "Add 2 files to Gallery")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: ("Animals", "", None)):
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

    def test_remove_from_gallery(self):
        pets = self.make_gallery("Pets")
        birds = self.make_gallery("Birds")
        self.picture("cat.png", age=30)
        self.picture("dog.png", age=20)
        self.picture("bird.png", age=10)
        self.open_feed()
        self.watch(self.output)
        button = self.f.feedRemoveButton
        self.assertEqual((button.text(), button.isEnabled()), ("Remove from gallery", False))
        self.assertTrue(self.f.feedTitleTick.isHidden())
        for name, folder in (("cat.png", "Pets"), ("dog.png", "Pets"), ("bird.png", "Birds")):
            index = self.f.feedGalleryCombo.findText(folder)
            self.f.feedGalleryCombo.setCurrentIndex(index)
            self.f.feedGalleryCombo.activated.emit(index)
            self.select(name)
            with patch.object(gallery_page.AddDialog, "ask", lambda dialog: ("", "", None)):
                self.click(self.f.feedAddButton)
            self.gallery_idle()
        self.assertEqual(self.names(), ["✓ bird.png", "✓ dog.png", "✓ cat.png"])
        # the button names the gallery of what is selected, and the tick shows in front of the title
        self.select("dog.png")
        self.assertEqual((button.text(), button.isEnabled()), ("Remove from Pets", True))
        self.assertFalse(self.f.feedTitleTick.isHidden())
        self.select("dog.png", "bird.png")
        self.assertEqual(button.text(), "Remove from galleries")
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
        self.assertEqual((button.text(), button.isEnabled()), ("Remove from gallery", False))  # dog.png is still selected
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

    def test_double_click_the_preview_opens_the_file(self):
        self.picture("fox.png")
        self.open_feed()
        self.watch(self.output)
        opened = []
        with patch.object(feed_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            QTest.mouseDClick(self.f.feedPreview, Qt.MouseButton.LeftButton)
            self.assertEqual(opened, [])  # nothing chosen yet
            self.select("fox.png")
            QTest.mouseDClick(self.f.feedPreview, Qt.MouseButton.LeftButton)
        self.assertEqual([Path(path) for path in opened], [self.output / "fox.png"])

    def test_badges_show_image_or_clip(self):
        self.picture("white.png", color="#ffffff")
        self.open_feed()
        self.watch(self.output)
        self.thumbs_made()
        icon = self.f.feedList.item(0).icon().pixmap(self.f.feedList.iconSize()).toImage()
        ratio = icon.devicePixelRatio()
        # the picture is 3:2, so it sits in the middle of the square; the badge is in its top right corner
        side = icon.width()
        top = side // 2 - round(side / 3)
        corner = icon.pixelColor(side - round(8 * ratio), top + round(16 * ratio))  # inside the badge, beside its mark
        self.assertLess(corner.lightness(), 140)  # dark badge on the white picture
        self.assertEqual(icon.pixelColor(side // 2, side // 2).name(), "#ffffff")  # the middle is the picture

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
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: ("", "", None)):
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
        # Remove stops watching; nothing is deleted
        self.f.feedVideosCheck.setChecked(False)
        self.open_feed()
        self.f.feedFolderList.setCurrentRow(1)
        self.click(self.f.feedRemoveFolderButton)
        self.assertEqual(self.feed.folders, [str(b)])
        self.assertEqual(self.f.feedStatus.text(), "Stopped watching a. Nothing was deleted.")
        self.assertTrue((a / "in a.png").is_file())
        self.assertEqual(self.names(), ["in b.png"])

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
