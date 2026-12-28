"""Share copy: the copy has no prompt, workflow or other hidden data, and looks exactly like the original."""
import json
import os
import struct
import subprocess
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QColorSpace, QImage, QImageReader, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QLineEdit, QPushButton, QWidget

from kexvyn import app as kexvyn_app
import sys
sys.path.insert(0, str(Path(__file__).parent))
import quiet  # noqa: E402,F401  the tests make no sound
from kexvyn import comfy, exiftool, feed_page, gallery, gallery_page, logo_controls, share, text_controls, thumbnail, video, websites
from kexvyn import viewer as viewer_module

SECRET = "SECRET"  # in every hidden note of the sample files: none may be left
GRAPH = json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": SECRET + " fox " + "long prompt " * 17_000}}})  # words: one endless word takes Qt half a minute to show


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def ffmpeg(*args):
    subprocess.run([video.FFMPEG, "-y", "-v", "error", *map(str, args)], check=True, stdin=subprocess.DEVNULL)


def frames(path):
    """A checksum of every picture and sound sample, decoded."""
    return subprocess.run([video.FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v", "-map", "0:a?", "-f", "streamhash",
                           "-"], capture_output=True, text=True, check=True).stdout


class ShareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if cls.app.style().objectName().lower() != "fusion":  # again, with windows open, it takes forever
            cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.out = self.dir / "Shared å"
        self.out.mkdir()

    def picture(self, name):
        image = QImage(90, 60, QImage.Format.Format_RGB32)
        for x in range(90):
            for y in range(60):
                image.setPixel(x, y, (x * 2) << 16 | (y * 4) << 8 | (x * y) % 256)
        image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.AdobeRgb))
        path = self.dir / name
        self.assertTrue(image.save(str(path)))
        return path

    def png(self, name="fox å.png"):
        """A PNG as ComfyUI saves it, with its workflow in every kind of text block, and more after the end."""
        path = self.picture(name)
        data = path.read_bytes()
        at, end = data.index(b"IDAT") - 4, data.index(b"IEND") - 4
        secret = SECRET.encode()
        path.write_bytes(data[:at] + chunk(b"tEXt", b"prompt\0" + GRAPH.encode())
                         + chunk(b"zTXt", b"workflow\0\0" + zlib.compress(GRAPH.encode()))
                         + chunk(b"iTXt", b"parameters\0\0\0\0\0" + secret) + chunk(b"caBX", secret)
                         + data[at:end] + chunk(b"tEXt", b"late\0" + secret) + data[end:] + secret)
        return path

    def clip(self, name, *codec):
        path = self.dir / name
        tags = self.dir / "tags.txt"  # in a file: the workflow is longer than a command may be
        escaped = GRAPH.replace("\\", "\\\\").replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
        tags.write_text(f";FFMETADATA1\ntitle={SECRET}\nprompt={escaped}\n[CHAPTER]\nTIMEBASE=1/1\nSTART=0\nEND=1\n"
                        f"title={SECRET}\n", encoding="utf-8")
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=1", "-f", "lavfi", "-i", "sine=duration=1", "-i", tags,
               "-map", "0:v", "-map", "1:a", "-map_metadata", "2", "-metadata:s:v", f"title={SECRET}",
               "-metadata:s:a", f"handler_name={SECRET}", *codec, path)
        return path

    def copy(self, src):
        return share.clean_copy(src, self.out / share.copy_name(src))

    def check_clean(self, path):
        data = path.read_bytes()
        self.assertFalse(SECRET.encode() in data)  # not assertNotIn: it would print the whole file
        self.assertFalse(b"class_type" in data)
        self.assertEqual(comfy.read(str(path))[:2], ("", ""))

    def test_png(self):
        src = self.png()
        before = src.read_bytes()
        copy = self.copy(src)
        self.assertEqual(copy.name, "fox å_share.png")
        self.check_clean(copy)
        self.assertEqual({kind for kind, _ in share.png_chunks(copy.read_bytes())} - set(share.PNG_PICTURE), set())
        one, two = QImage(str(src)), QImage(str(copy))
        self.assertEqual(one, two)
        self.assertEqual(one.colorSpace(), two.colorSpace())
        self.assertEqual(src.read_bytes(), before)  # the original is never changed
        self.assertEqual(list(self.out.glob("*part*")), [])

    @unittest.skipUnless(exiftool.EXIFTOOL, "needs ExifTool")
    def test_jpeg_and_webp(self):
        for name in ("a å.jpg", "b.webp"):
            with self.subTest(name):
                src = self.picture(name)
                listing = self.dir / "args.txt"
                tags = ["Artist", "Make", "UserComment", "ImageDescription", "XMP-dc:Title"]
                listing.write_text("\n".join([*(f"-{tag}={SECRET}" for tag in tags), "-Orientation#=6", "-GPSLatitude=59.1",
                                              "-GPSLatitudeRef=N", "-overwrite_original", str(src)]), encoding="utf-8")
                subprocess.run([exiftool.EXIFTOOL, "-q", "-charset", "filename=UTF8", "-@", str(listing)], check=True)
                self.assertIn(SECRET.encode(), src.read_bytes())
                copy = self.copy(src)
                self.check_clean(copy)
                said = exiftool.read_all(copy)
                self.assertNotIn("GPS", said)
                self.assertIn("Rotate 90", said)  # which way up it is stays
                one, two = QImageReader(str(src)), QImageReader(str(copy))
                self.assertEqual(one.transformation(), two.transformation())
                one, two = one.read(), two.read()
                self.assertEqual(one, two)
                self.assertEqual(one.colorSpace(), two.colorSpace())

    def test_clips(self):
        kinds = {"h264.mp4": ("-c:v", "libx264", "-c:a", "aac", "-movflags", "+use_metadata_tags"),
                 "hevc.mov": ("-c:v", "libx265", "-x265-params", "log-level=none", "-c:a", "aac", "-movflags", "+use_metadata_tags"),
                 "h264.mkv": ("-c:v", "libx264", "-c:a", "aac"),
                 "vp9.webm": ("-c:v", "libvpx-vp9", "-deadline", "realtime", "-c:a", "libopus")}
        for name, codec in kinds.items():
            with self.subTest(name):
                src = self.clip(name, *codec)
                self.assertIn(SECRET.encode(), src.read_bytes())
                copy = self.copy(src)
                self.check_clean(copy)
                self.assertFalse(b"x264 - core" in copy.read_bytes())
                left = {tag: value for tag, value in video.read_tags(copy).items() if "DURATION" not in tag.upper()}
                self.assertIn(left, ({}, {"encoder": "Lavf"}))  # MKV and WebM must name a program: FFmpeg's, no version
                self.assertEqual(frames(copy), frames(src))  # the same pictures and sound, to the last bit

    def test_a_broken_file_leaves_nothing_behind(self):
        for name in ("broken.png", "broken.mp4"):
            src = self.dir / name
            src.write_bytes(b"\x89PNG\r\n\x1a\nnot really")
            with self.assertRaises(RuntimeError):
                self.copy(src)
        self.assertEqual(list(self.out.iterdir()), [])


class ShareButtonsTest(ShareTest):
    """The buttons on the Feed, in the viewer and in the Gallery, and the folder."""
    test_png = test_jpeg_and_webp = test_clips = test_a_broken_file_leaves_nothing_behind = None

    def setUp(self):
        super().setUp()
        # off-screen, Python crashes while it closes when files are still on the (pretend) clipboard; real Windows doesn't
        self.addCleanup(QApplication.clipboard().clear)
        self.boxes = []
        for module in (kexvyn_app, gallery_page, feed_page, share):
            p = patch.object(module.QMessageBox, "warning", lambda *a: self.boxes.append(a[2]))
            p.start()
            self.addCleanup(p.stop)
        for name, fake in (("to_system_trash", lambda folder: None), ("system_trash_usable", lambda path: False)):
            p = patch.object(gallery, name, fake)  # never the real Recycle Bin
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(share, "COPIES", self.dir / "copies")
        p.start()
        self.addCleanup(p.stop)
        self.name, self.suggested = "", ""  # the Save as window: the name typed ("" keeps the suggestion, None cancels)

        def save_as(_parent, _title, suggested, _kinds):
            self.suggested = suggested
            return ("" if self.name is None else str(self.out / (self.name or Path(suggested).name))), ""
        for name, fake in (("getSaveFileName", save_as), ("getExistingDirectory", lambda *_args: str(self.out))):
            p = patch.object(share.QFileDialog, name, fake)
            p.start()
            self.addCleanup(p.stop)
        self.output = self.dir / "output"
        self.output.mkdir()
        for number in (1, 2):
            self.png(f"output/fox{number}.png")
        self.open_window({"feed_folders": [str(self.output)]})

    def open_window(self, state=None):
        path = self.dir / "state.json"  # never the real one
        if state:
            path.write_text(json.dumps(state), encoding="utf-8")
        self.window = kexvyn_app.MainWindow(path)
        self.addCleanup(self.window.shut_down)
        self.feed = self.window.feed
        self.window.ui.show()
        self.window.ui.feedPageButton.click()
        self.wait(lambda: self.feed.ui.feedList.count() == 2)

    def wait(self, condition):
        end = time.monotonic() + 20
        while not condition():
            self.assertLess(time.monotonic(), end, "timed out")
            QTest.qWait(20)

    def wait_for_picture(self, name):
        """Until it can be read: for a moment after it gets its name, Windows may not open it yet."""
        self.wait(lambda: not QImage(str(self.out / name)).isNull())

    def share(self, button, choice="Save a copy…", keep=None):
        """Open the Share menu and choose something in it."""
        button.click()
        menu = self.window.share.menu
        self.assertTrue(menu.isVisible())
        if keep is not None:
            menu.findChild(QCheckBox).setChecked(keep)
            self.assertTrue(menu.isVisible())  # ticking doesn't close it
        action = next(action for action in menu.actions() if action.text() == choice)
        menu.close()
        action.trigger()

    def menu_rows(self):
        self.feed.ui.feedShareButton.click()
        menu = self.window.share.menu
        rows = [action.text() for action in menu.actions() if action.text()]
        menu.close()
        return rows

    def test_email_and_websites_copy_and_then_open(self):
        opened = []
        self.enterContext(patch.object(share.QDesktopServices, "openUrl",
                                       lambda url: opened.append((url.toString(), [p.name for p in self.on_clipboard()]))))
        button = self.feed.ui.feedShareButton
        self.feed.select_only(str(self.output / "fox1.png"))
        self.assertEqual(self.menu_rows(), ["Save a copy…", "Copy", "E-mail…", "Add a website…"])
        self.share(button, "E-mail…")
        self.wait(lambda: opened)
        self.assertEqual(opened, [("mailto:", ["fox1_share.png"])])  # opened once the copy is on the clipboard
        self.check_clean(self.on_clipboard()[0])
        with patch.object(websites, "ask", lambda *_: {"name": "One", "address": "https://one.test/up"}):
            self.share(button, "Add a website…")
        self.assertEqual(self.menu_rows(), ["Save a copy…", "Copy", "E-mail…", "One"])
        self.window.share.set_websites(self.window.share.websites + [{"name": "A & B", "address": "http://two.test"}])
        self.assertEqual(self.menu_rows(), ["Save a copy…", "Copy", "E-mail…", "One", "A && B", "Open all"])
        opened.clear()
        self.share(button, "Open all")
        self.wait(lambda: len(opened) == 2)
        self.assertEqual([address for address, _files in opened], ["https://one.test/up", "http://two.test"])
        opened.clear()
        self.share(button, "A && B")
        self.wait(lambda: opened)
        self.assertEqual([address for address, _files in opened], ["http://two.test"])
        opened.clear()
        with patch.object(share, "clean_copy", side_effect=OSError("no")):
            self.share(button, "One")
            self.wait(lambda: self.boxes)
        self.assertEqual(opened, [])  # no copy, nothing to paste: not opened
        self.window.save_state()
        self.window.shut_down()
        self.open_window()
        self.assertEqual([site["name"] for site in self.window.share.websites], ["One", "A & B"])

    def test_websites_in_settings(self):
        self.window.ui.appSettingsButton.click()
        dialog = self.window.settings_dialog
        answers = [{"name": name, "address": f"https://{name}.test"} for name in ("a", "b", "c")]
        with patch.object(websites, "ask", lambda *_: answers.pop(0)):
            dialog.websiteAddButton.click()
            dialog.websiteAddButton.click()
            dialog.websiteList.setCurrentRow(0)
            dialog.websiteChangeButton.click()
        names = lambda: [site["name"] for site in self.window.share.websites]
        self.assertEqual(names(), ["c", "b"])
        dialog.websiteDownButton.click()
        self.assertEqual(names(), ["b", "c"])
        dialog.websiteRemoveButton.click()
        self.assertEqual(names(), ["b"])
        with patch.object(websites, "ask", lambda *_: None):  # Cancel
            dialog.websiteAddButton.click()
        self.assertEqual(names(), ["b"])

    def test_the_website_window(self):
        def answer(name, address, button):
            def fill():
                dialog = QApplication.activeModalWidget()
                fields = [dialog.findChild(QLineEdit, field) for field in ("nameEdit", "addressEdit")]
                seen.append([field.text() for field in fields])
                for field, text in zip(fields, (name, address)):
                    field.setText(text)
                save = dialog.findChild(QPushButton, "saveButton")
                seen.append(save.isEnabled())
                if button == "saveButton" and not save.isEnabled():
                    button_name = "cancelButton"
                else:
                    button_name = button
                dialog.findChild(QPushButton, button_name).click()
            QTimer.singleShot(0, fill)
        seen = []
        answer(" Site ", "site.test", "saveButton")
        site = websites.ask(self.window.ui)
        self.assertEqual(site, {"name": "Site", "address": "https://site.test"})
        answer("Site", "not an address", "saveButton")
        self.assertIsNone(websites.ask(self.window.ui, site))
        self.assertEqual(seen, [["", ""], True, ["Site", "https://site.test"], False])
        answer("Other", "other.test", "cancelButton")
        self.assertIsNone(websites.ask(self.window.ui))

    def test_web_addresses(self):
        for typed, kept in (("example.com", "https://example.com"), (" http://a.test/x?y=1 ", "http://a.test/x?y=1"),
                            ("localhost:8188", "https://localhost:8188")):
            self.assertEqual(websites.fix_address(typed), kept)
        for typed in ("", "two words.com", "file:///C:/x", "ftp://a.test", "mailto:a@b.test", "javascript:alert(1)", "https://"):
            self.assertEqual(websites.fix_address(typed), "", typed)
        good = {"name": "A", "address": "a.test"}
        self.assertEqual(websites.tidy([good, {"name": "", "address": "b.test"}, {"name": "C"}, 5]),
                         [{"name": "A", "address": "https://a.test"}])
        self.assertEqual(websites.tidy(None), [])

    def on_clipboard(self):
        return [Path(url.toLocalFile()) for url in QApplication.clipboard().mimeData().urls()]

    def test_copy_puts_clean_files_on_the_clipboard(self):
        QApplication.clipboard().clear()
        status = self.feed.ui.feedStatus
        self.feed.select_only(str(self.output / "fox1.png"))
        self.share(self.feed.ui.feedShareButton, "Copy")
        self.wait(lambda: status.text() == "Copied fox1_share.png, without hidden data. Paste with Ctrl+V.")
        [copy] = self.on_clipboard()
        self.assertEqual(copy.name, "fox1_share.png")
        self.check_clean(copy)
        self.assertEqual((self.window.share.folder, self.copies()), ("", []))  # nothing saved anywhere else
        self.feed.ui.feedList.selectAll()
        self.share(self.feed.ui.feedShareButton, "Copy")
        self.wait(lambda: status.text() == "Copied 2 clean copies. Paste with Ctrl+V.")
        self.assertEqual(sorted(path.name for path in self.on_clipboard()), ["fox1_share.png", "fox2_share.png"])
        self.assertTrue(copy.is_file())  # the earlier one may still be pasted...
        os.utime(copy.parent, (time.time() - share.DAY - 60,) * 2)
        share.clipboard_folder()
        self.assertFalse(copy.exists())  # ...for a day
        self.assertTrue(all(path.is_file() for path in self.on_clipboard()))
        self.window.shut_down()
        self.assertTrue(all(path.is_file() for path in self.on_clipboard()))  # also after Kexvyn is closed

    def test_keep_the_prompt(self):
        button, status, original = self.feed.ui.feedShareButton, self.feed.ui.feedStatus, self.output / "fox1.png"
        self.feed.select_only(str(original))
        self.assertFalse(self.window.share.keep)  # off at first
        self.share(button, "Copy", keep=True)
        self.wait(lambda: status.text().startswith("Copied fox1_share.png, with its prompt and workflow"))
        self.assertEqual(self.on_clipboard()[0].read_bytes(), original.read_bytes())
        self.share(button)  # still on, for the next one
        self.wait(lambda: status.text().startswith("Saved fox1_share.png"))
        self.assertEqual((self.out / "fox1_share.png").read_bytes(), original.read_bytes())
        self.name = "clean.png"
        self.share(button, keep=False)
        self.wait(lambda: status.text().startswith("Saved clean.png"))
        self.check_clean(self.out / "clean.png")
        self.window.share.keep = True
        self.window.shut_down()
        self.open_window()
        self.assertFalse(self.window.share.keep)  # off again the next time Kexvyn starts

    def test_closing_the_menu_does_nothing(self):
        self.feed.select_only(str(self.output / "fox1.png"))
        self.feed.open_viewer()
        viewer = self.feed.viewer
        viewer.edit_button.click()
        viewer.changed(viewer.edit.turn, 1)
        with patch.object(viewer_module.Viewer, "ask_where") as asked:
            viewer.share_button.click()
            self.window.share.menu.close()
            QTest.qWait(50)
            asked.assert_not_called()  # an edited picture is only saved once something is chosen
        self.assertEqual((viewer.share_button.property("iconName"), self.copies(), self.window.share.tasks), ("share", [], []))
        with patch.object(viewer_module.Viewer, "ask_where", lambda _viewer: (viewer_module.SAVE_NEW, False)):
            self.share(viewer.share_button, "Copy")
            self.assertEqual(viewer.share_button.text(), "…")
            self.wait(lambda: viewer.share_button.property("iconName") == "check")
        self.assertEqual(self.on_clipboard()[0].name, "fox1_edit_share.png")
        viewer.close()

    def copies(self):
        return sorted(path.name for path in self.out.glob("*_share*") if "part" not in path.name)

    def test_one_file_is_saved_as(self):
        button, status = self.feed.ui.feedShareButton, self.feed.ui.feedStatus
        self.assertFalse(button.isEnabled())
        self.feed.select_only(str(self.output / "fox1.png"))
        self.name = None  # Cancel: nothing happens
        self.share(button)
        self.assertEqual((self.window.share.folder, self.copies(), status.text()), ("", [], ""))
        self.name = "my picture.png"
        self.share(button)
        self.wait(lambda: status.text().startswith("Saved my picture.png"))
        self.assertEqual(Path(self.suggested).name, "fox1_share.png")
        self.check_clean(self.out / "my picture.png")
        self.name = "another"  # typed without its ending
        self.share(button)
        self.wait(lambda: status.text().startswith("Saved another.png"))
        self.assertEqual(Path(self.suggested).parent, self.out)  # opens where the last copy went
        self.window.shut_down()
        self.open_window()
        self.assertEqual(Path(self.window.share.folder), self.out)  # also next time
        self.assertEqual(self.boxes, [])

    def test_several_files_go_in_a_folder(self):
        button = self.feed.ui.feedShareButton
        self.feed.ui.feedList.selectAll()
        self.assertTrue(button.toolTip().startswith("Share 2 files"))
        self.share(button)
        self.wait(lambda: self.feed.ui.feedStatus.text().startswith("Saved 2"))
        self.assertEqual(self.copies(), ["fox1_share.png", "fox2_share.png"])
        for name in self.copies():
            self.check_clean(self.out / name)
        self.share(button)  # again: the earlier copies are kept
        self.wait(lambda: len(self.copies()) == 4)

    def test_where_it_can_not_save(self):
        self.feed.select_only(str(self.output / "fox1.png"))
        before = (self.output / "fox1.png").read_bytes()
        real = share.clean_copy
        with patch.object(share, "clean_copy", side_effect=PermissionError(13, "Permission denied")):  # such as C:/
            self.share(self.feed.ui.feedShareButton)
            self.wait(lambda: self.boxes)
        self.assertIn("not allowed to save in", self.boxes.pop())
        self.assertEqual(self.window.share.folder, "")  # not remembered
        with self.assertRaises(ValueError):  # never over the original
            real(self.output / "fox1.png", self.output / "fox1.png")
        self.assertEqual((self.output / "fox1.png").read_bytes(), before)
        (self.dir / "gallery.json").write_text("{}")  # a gallery folder itself is fine, as the Desktop can be one...
        self.share(self.feed.ui.feedShareButton)
        self.wait(lambda: self.copies() == ["fox1_share.png"])
        (self.out / "info.json").write_text("{}")  # ...but not the folder of one of its items
        self.share(self.feed.ui.feedShareButton)
        self.assertIn("belongs to an item", self.boxes[0])
        self.assertEqual(self.copies(), ["fox1_share.png"])

    def test_a_file_that_fails_is_named(self):
        self.window.share.folder = str(self.out)
        (self.output / "fox1.png").write_bytes(b"broken")
        self.feed.ui.feedList.selectAll()
        self.share(self.feed.ui.feedShareButton)
        self.wait(lambda: self.boxes)
        self.assertIn("fox1.png", self.boxes[0])
        self.assertEqual(self.copies(), ["fox2_share.png"])

    def test_viewer(self):
        self.window.share.folder = str(self.out)
        self.feed.select_only(str(self.output / "fox1.png"))
        self.feed.open_viewer()
        viewer = self.feed.viewer
        self.share(viewer.share_button)
        self.assertEqual(viewer.share_button.text(), "…")
        self.wait(lambda: viewer.share_button.property("iconName") == "check")  # a tick, and then its own icon again
        self.assertEqual(viewer.share_button.text(), "")
        self.wait(lambda: viewer.share_button.property("iconName") == "share")
        self.assertEqual(self.copies(), ["fox1_share.png"])
        # while editing, it is the edited picture: saved first, as Save does
        viewer.edit_button.click()
        viewer.changed(viewer.edit.turn, 1)
        with patch.object(viewer_module.Viewer, "ask_where", lambda _viewer: (viewer_module.SAVE_NEW, False)):
            self.share(viewer.share_button)
        self.wait(lambda: "fox1_edit_share.png" in self.copies())
        self.check_clean(self.out / "fox1_edit_share.png")
        image = QImage(str(self.out / "fox1_edit_share.png"))
        self.assertEqual((image.width(), image.height()), (60, 90))
        viewer.close()

    def open_item(self, path):
        """The Gallery with this file as its only item, selected."""
        root = self.dir / "gallery"
        root.mkdir()
        page, ui = self.window.gallery, self.window.ui
        box = gallery.Gallery(root)
        box.add(path, "", "")
        page.folders, page.gallery = [str(root)], box
        ui.galleryPageButton.click()
        page.refresh()
        ui.galleryList.setCurrentRow(0)
        return ui

    def thumb_window(self, use):
        """Do this with the thumbnail window when it opens, instead of waiting for a click."""
        def run(dialog):
            window = next(w for w in opened if w.ui is dialog)
            if window.clip:
                self.wait(lambda: window.task is None and not window.timer.isActive())
            dialog.show()
            answer = use(window)
            return thumbnail.QDialog.DialogCode.Accepted if answer else thumbnail.QDialog.DialogCode.Rejected
        opened, first = [], thumbnail.ThumbnailWindow.__init__

        def init(window, *args, **named):
            first(window, *args, **named)
            opened.append(window)
        for p in (patch.object(thumbnail.QDialog, "exec", run), patch.object(thumbnail.ThumbnailWindow, "__init__", init)):
            p.start()
            self.addCleanup(p.stop)
        return opened

    def tick_thumbnail(self, on):
        self.window.ui.galleryShareButton.click()
        menu = self.window.share.menu
        box = next(box for box in menu.findChildren(QCheckBox) if box.text() == "With a thumbnail")
        box.setChecked(on)
        self.assertTrue(menu.isVisible())
        menu.close()

    def test_a_clip_is_saved_with_its_thumbnail(self):
        ui = self.open_item(self.clip("fox.mp4"))
        opened = self.thumb_window(lambda window: True)
        self.share(ui.galleryShareButton)  # off at first: as before
        self.wait(lambda: ui.galleryStatus.text().startswith("Saved fox_share.mp4 in"))
        self.assertEqual((opened, [p.name for p in self.out.iterdir()]), ([], ["fox_share.mp4"]))
        (self.out / "fox_share.mp4").unlink()
        self.tick_thumbnail(True)

        frames_seen = []

        def use(window):
            slider, button = window.ui.frameSlider, window.ui.continueButton
            self.assertTrue(button.isEnabled())
            self.assertIn("160 × 120", window.ui.sizeLabel.text())
            for value in (0, 7):
                slider.setValue(value)
                self.assertFalse(button.isEnabled())  # not the frame of another moment
                self.wait(button.isEnabled)
                frames_seen.append(window.image)
            return True
        self.thumb_window(use)
        self.share(ui.galleryShareButton)
        self.wait(lambda: "fox_share.mp4 and its thumbnail" in ui.galleryStatus.text())
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["fox_share.mp4", "fox_share_thumbnail.png"])
        self.check_clean(self.out / "fox_share.mp4")
        saved = QImage(str(self.out / "fox_share_thumbnail.png"))
        self.assertEqual((saved.width(), saved.height()), (160, 120))
        self.assertNotEqual(frames_seen[0], frames_seen[1])
        self.assertEqual(saved.convertToFormat(QImage.Format.Format_RGB32), frames_seen[1])
        # one that is there is never overwritten, and it can be a JPEG. Both choices are remembered
        self.thumb_window(lambda window: window.ui.kindCombo.setCurrentText("JPEG") or True)
        (self.out / "fox_share_thumbnail.jpg").write_bytes(b"mine")
        self.name = "fox_share.mp4"  # the same name again, instead of the fox_share_2.mp4 it suggests
        self.share(ui.galleryShareButton)
        self.wait_for_picture("fox_share_thumbnail_2.jpg")
        self.assertEqual((self.out / "fox_share_thumbnail.jpg").read_bytes(), b"mine")
        self.assertEqual(QImageReader(str(self.out / "fox_share_thumbnail_2.jpg")).size().toTuple(), (160, 120))
        self.wait(lambda: not self.window.share.tasks[-1].isRunning())
        self.window.save_state()
        self.window.share.thumbnail, self.window.share.thumbnail_kind = False, "PNG"
        self.window.restore_state()
        self.assertEqual((self.window.share.thumbnail, self.window.share.thumbnail_kind), (True, "JPEG"))

    def test_the_thumbnail_of_a_picture_has_no_prompt(self):
        ui = self.open_item(self.png("fox.png"))
        self.tick_thumbnail(True)

        def use(window):
            self.assertTrue(window.ui.framePicker.isHidden())
            return True
        self.thumb_window(use)
        self.share(ui.galleryShareButton, "Copy")
        self.wait(lambda: ui.galleryStatus.text().startswith("Copied"))
        made = self.on_clipboard()
        self.assertEqual([p.name for p in made], ["fox_share.png", "fox_share_thumbnail.png"])
        for path in made:
            self.check_clean(path)
        self.assertEqual(QImage(str(made[1])).pixelColor(40, 30), QImage(str(made[0])).pixelColor(40, 30))
        self.assertEqual(QImage(str(made[1])).size(), QImage(str(made[0])).size())
        # also when the copy keeps its prompt
        self.window.share.keep = True
        self.share(ui.galleryShareButton)
        self.wait_for_picture("fox_share_thumbnail.png")
        self.check_clean(self.out / "fox_share_thumbnail.png")
        self.assertIn(SECRET.encode(), (self.out / "fox_share.png").read_bytes())

    def test_cancel_in_the_thumbnail_window_saves_nothing(self):
        ui = self.open_item(self.clip("fox.mp4"))
        self.tick_thumbnail(True)
        self.thumb_window(lambda window: False)
        for choice in ("Save a copy…", "Copy"):
            self.share(ui.galleryShareButton, choice)
        self.assertEqual((self.suggested, list(self.out.iterdir()), self.window.share.tasks), ("", [], []))
        # and Cancel where it asks for the name
        self.thumb_window(lambda window: True)
        self.name = None
        self.share(ui.galleryShareButton)
        self.assertEqual((list(self.out.iterdir()), self.window.share.tasks), ([], []))
        # the Feed doesn't offer it
        ui.feedPageButton.click()
        self.feed.ui.feedList.setCurrentRow(0)
        self.feed.ui.feedShareButton.click()
        self.assertEqual([box.text() for box in self.window.share.menu.findChildren(QCheckBox)], ["Keep the prompt and workflow"])
        self.window.share.menu.close()

    def test_text_on_the_thumbnail(self):
        ui = self.open_item(self.png("fox.png"))
        page_text = (ui.useTextCheck.isChecked(), ui.captionEdit.toPlainText(), ui.textSizeSlider.value())
        self.tick_thumbnail(True)
        plain = []

        def use(window):
            box = window.ui
            plain.append(window.image)
            self.assertFalse(box.captionEdit.isEnabled())  # no text the first time
            box.useTextCheck.click()
            box.captionEdit.setPlainText("Hi")
            box.textSizeSlider.setValue(40)
            box.textBoxSizeSlider.setValue(30)
            box.textAngleSlider.setValue(10)
            window.text.colors["box_color"] = "#ff0000"
            box.textPos_tl.click()
            self.assertTrue(box.textMarginSlider.isEnabled())
            return True
        self.thumb_window(use)
        self.share(ui.galleryShareButton)
        self.wait_for_picture("fox_share_thumbnail.png")
        self.check_clean(self.out / "fox_share_thumbnail.png")
        saved = QImage(str(self.out / "fox_share_thumbnail.png"))
        self.assertEqual(saved.size(), plain[0].size())
        self.assertNotEqual(saved.convertToFormat(plain[0].format()), plain[0])
        w, h = saved.width(), saved.height()
        self.assertEqual(saved.pixelColor(w - 2, h - 2), plain[0].pixelColor(w - 2, h - 2))  # only where the text is
        # the Video page has its own text
        self.assertEqual((ui.useTextCheck.isChecked(), ui.captionEdit.toPlainText(), ui.textSizeSlider.value()), page_text)

        # the next time it is as it was, also after a restart. Cancel remembers nothing
        self.window.save_state()
        self.window.share.thumbnail_settings = {}
        self.window.restore_state()
        kept = dict(self.window.share.thumbnail_settings)

        def look(window):
            self.assertTrue(window.ui.useTextCheck.isChecked())
            self.assertEqual((window.ui.captionEdit.toPlainText(), window.ui.textAngleSlider.value(), window.text.position,
                              window.ui.boxColorButton.text()), ("Hi", 10, "tl", "#ff0000"))
            window.ui.captionEdit.setPlainText("something else")
            return False
        self.thumb_window(look)
        self.share(ui.galleryShareButton)
        self.assertEqual(self.window.share.thumbnail_settings, kept)

    def test_two_images_cut_in_half_or_from_corner_to_corner(self):
        def striped(*colors):  # upright stripes, 20 wide
            image = QImage(20 * len(colors), 60, QImage.Format.Format_RGB32)
            for x in range(image.width()):
                for y in range(60):
                    image.setPixelColor(x, y, QColor(colors[x // 20]))
            return image

        def at(image, *spots):
            return [image.pixelColor(*spot).name() for spot in spots]
        red, blue, green, white = "#ff0000", "#0000ff", "#00ff00", "#ffffff"
        first, second = striped(red, blue, red, blue), striped(green, white, green, white)
        for parts, wanted in (((0, 1), [red, blue, green, white]), ((0.5, 0.5), [blue, red, white, green])):
            half = thumbnail.half_and_half(first, second, *parts)
            self.assertEqual((half.size(), at(half, (5, 30), (25, 30), (45, 30), (65, 30))), (first.size(), wanted))
        odd = thumbnail.half_and_half(first.copy(0, 0, 79, 60), second.copy(0, 0, 79, 60), 1, 1)
        self.assertEqual((odd.width(), at(odd, (0, 5), (38, 5), (40, 5), (78, 5))), (79, [red, blue, green, white]))

        first, second = striped(red, red, red, red), striped(green, green, green, green)
        corners = ((1, 1), (78, 1), (1, 58), (78, 58), (40, 30))
        cut = thumbnail.corner_to_corner(first, second)
        self.assertEqual((cut.size(), cut.format()), (first.size(), first.format()))
        self.assertEqual(at(cut, corners[0], corners[3], (76, 0), (0, 56), (79, 3), (4, 59)), [red, green, red, red, green, green])
        self.assertEqual(at(thumbnail.corner_to_corner(first, second, 0.3), *corners), [red, green, green, green, green])
        self.assertEqual(at(thumbnail.corner_to_corner(first, second, 0.7), *corners), [red, red, red, green, red])
        other = thumbnail.corner_to_corner(first, second, 0.3, True)
        self.assertEqual(at(other, *corners), [green, green, red, green, green])
        self.assertEqual(at(thumbnail.corner_to_corner(first, second, 0.7, True), *corners), [red, green, red, red, red])
        # a clip that is see-through stays so
        clear = QImage(80, 60, QImage.Format.Format_ARGB32)
        clear.fill(0)
        see = thumbnail.corner_to_corner(clear, second.convertToFormat(QImage.Format.Format_ARGB32))
        self.assertEqual((see.pixelColor(1, 1).alpha(), see.pixelColor(78, 58).alpha()), (0, 255))

    def test_the_line_between_two_images(self):
        def plain(color, w=160, h=90):
            image = QImage(w, h, QImage.Format.Format_RGB32)
            image.fill(color)
            return image
        red, green, white = "#ff0000", "#00ff00", "#ffffff"
        first, second = plain(red), plain(green)
        # upright and level are reached with whole degrees: every row, or every column, is the same
        across = [thumbnail.corner_to_corner(first, second, angle=angle) for angle in range(-90, 91)]
        rows = [i - 90 for i, image in enumerate(across) if all(image.copy(0, y, 160, 1) == image.copy(0, 0, 160, 1) for y in (44, 89))]
        columns = [i - 90 for i, image in enumerate(across) if all(image.copy(x, 0, 1, 90) == image.copy(0, 0, 1, 90) for x in (80, 159))]
        self.assertEqual((rows, columns), ([-61], [29]))
        self.assertEqual([across[rows[0] + 90].pixelColor(x, 9).name() for x in (0, 79, 80, 159)], [red, red, green, green])
        self.assertEqual([across[columns[0] + 90].pixelColor(9, y).name() for y in (0, 44, 45, 89)], [red, red, green, green])
        # the names follow the turn
        for other, angle, wanted in ((False, 0, ("Top left image", "Bottom right image")), (True, 0, ("Bottom left image", "Top right image")),
                                     (False, -61, ("Left image", "Right image")), (False, 29, ("Top image", "Bottom image")),
                                     (False, 60, ("Top right image", "Bottom left image"))):
            self.assertEqual(thumbnail.side_names(*thumbnail.cut_direction(160, 90, other, angle)), wanted)
        # each image's side is where its name says, with the cut in the middle, at every angle
        for angle, image in zip(range(-90, 91), across):
            x, y = thumbnail.cut_direction(160, 90, False, angle)
            self.assertEqual([image.pixelColor(round(80 + s * x * 30), round(45 + s * y * 30)).name() for s in (-1, 1)], [red, green], angle)
        # the line: 10% of 90 pixels is 9, on both layouts
        line = (white, 10)
        upright = thumbnail.corner_to_corner(first, second, angle=-61, line=line)
        half = thumbnail.half_and_half(first, second, line=line)
        for image in (upright, half):
            for y in (0, 89):
                self.assertEqual([image.pixelColor(x, y).name() for x in (74, 76, 80, 83, 85)], [red, white, white, white, green])
        slanting = thumbnail.corner_to_corner(first, second, line=line)
        self.assertEqual([slanting.pixelColor(*spot).name() for spot in ((159, 0), (80, 45), (0, 89), (60, 40), (100, 50))],
                         [white, white, white, red, green])
        # the thinnest line is still a pixel, and 0 is none
        thin = thumbnail.half_and_half(first, second, line=(white, 0.1))
        self.assertNotEqual(thin, thumbnail.half_and_half(first, second))
        self.assertEqual(thumbnail.half_and_half(first, second, line=(white, 0)), thumbnail.half_and_half(first, second))

    def test_a_thumbnail_with_two_images(self):
        ui = self.open_item(self.clip("fox.mp4"))
        self.tick_thumbnail(True)
        shown = []

        def shows(window):
            box = window.ui
            return [name for name in ("layoutPicker", "framePicker", "partPicker", "secondPicker", "secondPartPicker", "cutPicker",
                                      "turnPicker", "linePicker")
                    if not getattr(box, name).isHidden()]

        def use(window):
            box = window.ui
            ready = box.continueButton.isEnabled
            self.assertEqual(shows(window), ["layoutPicker", "framePicker"])
            self.assertIsNone(window.frames[1])  # not taken before it is needed
            box.layoutCombo.setCurrentText("Half and half")
            self.assertFalse(ready())  # the second image isn't there yet
            self.assertEqual(shows(window), ["layoutPicker", "framePicker", "partPicker", "secondPicker", "secondPartPicker",
                                             "linePicker"])
            self.assertEqual((box.frameLabel.text(), box.secondLabel.text()), ("Left image", "Right image"))
            box.frameSlider.setValue(1)
            box.secondSlider.setValue(8)
            self.wait(ready)
            one, two = (frame[1] for frame in window.frames)
            self.assertNotEqual(one, two)
            box.partSlider.setValue(0)
            box.secondPartSlider.setValue(100)
            self.assertEqual(window.image, thumbnail.half_and_half(one, two, 0, 1))
            self.assertEqual((box.partValue.text(), box.secondPartValue.text(), box.cutValue.text()), ("0%", "100%", "Middle"))
            box.layoutCombo.setCurrentText("Corner to corner")
            self.assertTrue(ready())  # both frames are there already
            self.assertEqual(shows(window), ["layoutPicker", "framePicker", "secondPicker", "cutPicker", "turnPicker", "linePicker"])
            self.assertEqual(window.image, thumbnail.corner_to_corner(one, two))
            box.cutSlider.setValue(60)
            box.cornersButton.click()
            self.assertEqual(window.image, thumbnail.corner_to_corner(one, two, 0.6, True))
            self.assertEqual((box.frameLabel.text(), box.secondLabel.text()), ("Bottom left image", "Top right image"))
            # turned, with a line. The other corners start without a turn
            box.turnSlider.setValue(20)
            self.assertEqual(box.turnValue.text(), "20°")
            self.assertEqual(window.image, thumbnail.corner_to_corner(one, two, 0.6, True, 20))
            box.cornersButton.click()
            box.cornersButton.click()
            self.assertEqual((box.turnSlider.value(), window.other_corners), (0, True))
            self.assertEqual(box.lineValue.text(), "No line")
            for picked, wanted in (("#ff8800", "#ff8800"), ("", "#ff8800")):  # and the color window cancelled
                with patch.object(thumbnail.QColorDialog, "getColor", lambda *_args: QColor(picked) if picked else QColor()):
                    box.lineColorButton.click()
                self.assertEqual((box.lineColorButton.text(), box.lineValue.text()), (wanted, "1.0%"))
            box.lineSlider.setValue(25)
            box.layoutCombo.setCurrentText("Half and half")
            self.assertEqual(window.image, thumbnail.half_and_half(one, two, 0, 1, ("#ff8800", 2.5)))
            box.layoutCombo.setCurrentText("Corner to corner")
            box.turnSlider.setValue(-15)
            self.assertEqual(window.image, thumbnail.corner_to_corner(one, two, 0.6, True, -15, ("#ff8800", 2.5)))
            shown.append(window.image)
            return True
        # it belongs to Kexvyn's window, also when something small is active that goes away meanwhile
        small = QWidget()
        with patch.object(QApplication, "activeWindow", lambda *_args: small):
            opened = self.thumb_window(lambda window: self.assertIs(window.ui.parent(), self.window.ui) or use(window))
            self.share(ui.galleryShareButton)
        self.assertEqual(len(opened), 1)
        self.wait_for_picture("fox_share_thumbnail.png")
        saved = QImage(str(self.out / "fox_share_thumbnail.png"))
        self.assertEqual(saved.size().toTuple(), (160, 120))
        self.assertEqual(saved.convertToFormat(shown[0].format()), shown[0])
        self.check_clean(self.out / "fox_share_thumbnail.png")
        # the layout is remembered, also after a restart, and a picture has no use for it
        self.window.save_state()
        kept, self.window.share.thumbnail_settings = self.window.share.thumbnail_settings["layout"], {}
        self.window.restore_state()
        self.assertEqual(self.window.share.thumbnail_settings["layout"], kept)
        self.assertEqual(kept, {"layout": "corner", "other_corners": True, "part": 0, "second_part": 100, "cut": 60,
                                "angle": -15, "line_width": 25, "line_color": "#ff8800"})

        def look(window):
            self.assertEqual((window.ui.layoutCombo.currentText(), window.ui.cutSlider.value(), window.other_corners),
                             ("Corner to corner", 60, True))
            self.assertLess(window.ui.frameSlider.value(), window.ui.secondSlider.value())
            self.assertTrue(window.ui.continueButton.isEnabled())
            return False
        self.thumb_window(look)
        self.share(ui.galleryShareButton)
        window = thumbnail.ThumbnailWindow(self.window.ui, self.png("cat.png"), layout=kept)
        self.assertEqual((shows(window), window.image.size()), ([], QImage(str(self.dir / "cat.png")).size()))
        self.assertTrue(window.ui.continueButton.isEnabled())
        window.restore_layout({"layout": "round", "cut": 500, "part": "x", "other_corners": 1, "line_color": "orange", "angle": 1.5})
        self.assertEqual(window.save_layout(), dict(kept, cut=90, other_corners=False))
        with patch.object(thumbnail.QDialog, "exec", lambda dialog: thumbnail.QDialog.DialogCode.Rejected):
            self.assertIsNone(window.ask())

    def test_a_logo_on_the_thumbnail(self):
        def logo_file(name, color):
            image = QImage(40, 20, QImage.Format.Format_ARGB32)
            image.fill(QColor(color))
            image.save(str(self.dir / name))
            return str(self.dir / name)
        red, blue = logo_file("red.png", "#ff0000"), logo_file("blue.png", "#0000ff")
        window, ui = self.window, self.open_item(self.png("fox.png"))
        window.logo_slots = [red, "", str(self.dir / "gone.png"), "", ""]
        window.show_logo()
        page = (window.logo_slot, ui.useLogoCheck.isChecked(), ui.sizeSlider.value(), window.motions["logo"].save())
        self.tick_thumbnail(True)
        shown = []

        def choose(path):
            return patch.object(logo_controls.QFileDialog, "getOpenFileName", lambda *_args: (path, ""))

        def use(thumb):
            box, preview = thumb.ui, thumb.ui.preview
            self.assertFalse(box.useLogoCheck.isChecked())  # no logo the first time
            self.assertFalse(box.logoSizeSlider.isEnabled())
            self.assertEqual(preview.layers(), {})
            box.useLogoCheck.click()
            self.assertEqual((box.logoLabel.text(), list(preview.layers())), ("red.png", ["logo"]))
            box.logoSlot3Button.click()
            self.assertEqual((box.logoLabel.text(), list(preview.layers())), ("Logo not found: gone.png", []))
            box.logoSlot2Button.click()
            self.assertEqual((box.logoLabel.text(), box.deleteLogoButton.isEnabled()), ("No logo in this slot", False))
            with choose(str(self.dir / "nothing.png")), patch.object(logo_controls.QMessageBox, "warning") as warning:
                box.loadLogoButton.click()
                warning.assert_called_once()
            with choose(blue):
                box.loadLogoButton.click()
            self.assertEqual((thumb.logo.slots[1], box.logoLabel.text()), (blue, "blue.png"))
            box.deleteLogoButton.click()
            self.assertEqual(thumb.logo.slots[1], "")
            box.undoLogoButton.click()
            self.assertEqual(thumb.logo.slots[1], blue)
            self.assertEqual(window.logo_slots[1], "")  # the Logo tab gets it with Continue
            box.logoSizeSlider.setValue(50)
            box.logoMarginSlider.setValue(0)
            box.logoPos_tr.click()
            # the logo is dragged, also while the text is there
            box.useTextCheck.setChecked(True)
            box.captionEdit.setPlainText("Hi")
            preview.placePicked.emit("logo", "start")
            self.assertEqual(preview.active, "logo")
            preview.placeDragged.emit("logo", "start", (0.1, 0.2))
            self.assertEqual((thumb.logo.position, thumb.text.position), ((0.1, 0.2), "bc"))
            self.assertFalse(box.logoMarginSlider.isEnabled())
            box.useTextCheck.setChecked(False)
            box.logoPos_tr.click()
            shown.append(thumb.image)
            return True
        self.thumb_window(use)
        self.share(ui.galleryShareButton)
        self.wait_for_picture("fox_share_thumbnail.png")
        saved, plain = QImage(str(self.out / "fox_share_thumbnail.png")), shown[0]
        w, h = saved.width(), saved.height()
        # half as wide as the picture and half as high as that, in the top right corner
        for spot in ((w - 2, 1), (w // 2 + 2, 1), (w - 2, w // 4 - 2)):
            self.assertEqual(saved.pixelColor(*spot).name(), "#0000ff")
        for spot in ((w // 2 - 2, 1), (w - 2, w // 4 + 2), (1, h - 2)):
            self.assertEqual(saved.pixelColor(*spot), plain.pixelColor(*spot))
        # the Logo tab has the new logo, with Undo, and its own settings are as they were
        self.assertEqual(window.logo_slots, [red, blue, str(self.dir / "gone.png"), "", ""])
        self.assertEqual((window.logo_slot, ui.useLogoCheck.isChecked(), ui.sizeSlider.value(), window.motions["logo"].save()), page)
        # remembered, also after a restart. Cancel leaves the logos alone
        window.save_state()
        kept, window.share.thumbnail_settings = window.share.thumbnail_settings, {}
        window.restore_state()
        self.assertEqual(window.share.thumbnail_settings["logo"], kept["logo"])

        def look(thumb):
            box = thumb.ui
            self.assertEqual((box.useLogoCheck.isChecked(), box.logoLabel.text(), box.logoSizeSlider.value(), thumb.logo.position),
                             (True, "blue.png", 50, "tr"))
            box.deleteLogoButton.click()
            thumb.logo.restore({"use_logo": 1, "slot": 9, "position": "up", "size": "big", "opacity": 500})
            self.assertEqual(thumb.logo.save(), dict(kept["logo"], use_logo=False, opacity=100))
            return False
        self.thumb_window(look)
        self.share(ui.galleryShareButton)
        self.assertEqual(window.logo_slots[1], blue)
        window.undo_logo()
        self.assertEqual(window.logo_slots[1], "")

    def test_the_thumbnails_logo_can_be_see_through_and_turned(self):
        plain, logo = QImage(200, 100, QImage.Format.Format_RGB32), QImage(400, 100, QImage.Format.Format_ARGB32)
        plain.fill("#000000")
        logo.fill(QColor("#ffffff"))
        settings = video.Settings(use_logo=True, logo_dims=(400, 100), size_pct=40, opacity=50, motion=video.Motion(position="c", angle=90))
        made = thumbnail.with_layers(plain, settings, logo)  # 80 x 20, on its side
        self.assertAlmostEqual(made.pixelColor(100, 50).red(), 128, delta=2)
        self.assertEqual([made.pixelColor(*spot).red() > 100 for spot in ((100, 13), (100, 87), (80, 50), (120, 50), (100, 5))],
                         [True, True, False, False, False])
        self.assertIs(thumbnail.with_layers(plain, settings, QImage()), plain)

    def test_the_thumbnails_logo_and_text_turn_around_their_middle(self):
        logo = self.dir / "logo.png"
        self.picture("logo.png")
        window = thumbnail.ThumbnailWindow(self.window.ui, self.png("fox.png"), slots=[str(logo), "", "", "", ""],
                                           text={"use_text": True, "caption": "Hi", "text_size": 40, "text_box_size": 20},
                                           logo={"use_logo": True, "size": 30})
        ui, preview = window.ui, window.ui.preview

        def middle(name):
            layer = preview.layers()[name]
            x, y, w, h = layer.box()
            return x + w / 2, y + h / 2
        for name, slider, controls in (("logo", ui.logoAngleSlider, window.logo), ("text", ui.textAngleSlider, window.text)):
            for where in ("tl", "br", "c", (0.3, 0.4)):
                controls.set_position(where)
                slider.setValue(0)
                x, y = middle(name)
                for angle in range(-180, 181, 15):
                    slider.setValue(angle)
                    now = middle(name)
                    self.assertAlmostEqual(now[0], x, delta=1, msg=(name, where, angle))
                    self.assertAlmostEqual(now[1], y, delta=1, msg=(name, where, angle))
            # dragged while it is turned: it follows the mouse, and doesn't jump
            slider.setValue(40)
            ui.show()
            start = preview.places(name)["start"].center()
            preview.set_active(name)
            QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start.toPoint())
            for step in (QPointF(0, 0), QPointF(20, 15)):
                spot = QPointF(start.toPoint()) + step
                QApplication.sendEvent(preview, QMouseEvent(QMouseEvent.Type.MouseMove, spot, preview.mapToGlobal(spot), Qt.MouseButton.NoButton,
                                                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
                found = preview.places(name)["start"].center() - start - step
                self.assertLessEqual(max(abs(found.x()), abs(found.y())), 2 * preview.scale(), (name, step))  # rounding
            QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=start.toPoint())
        # the Logo and Text tabs place the turned picture, as before
        layer = video.Layer(200, 100, 40, 10, video.Motion(position="tl", angle=90), 6)
        self.assertEqual((layer.box(), layer.place_of(0.1, 0.2)), ((6, 6, 10, 40), (0.1, 0.2)))
        with patch.object(thumbnail.QDialog, "exec", lambda dialog: thumbnail.QDialog.DialogCode.Rejected):
            self.assertIsNone(window.ask())

    def test_the_thumbnails_text_without_a_shape(self):
        window = thumbnail.ThumbnailWindow(self.window.ui, self.png("fox.png"), text={"use_text": True, "caption": "Hi", "text_bend": 60})
        ui, combo = window.ui, window.ui.textShapeCombo
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ["Disabled", "Bend", "Wave", "3D"])
        self.assertEqual((combo.currentText(), window.text.settings().text.bend), ("Bend", 60))
        bent = thumbnail.with_layers(window.image, window.layers())
        combo.setCurrentText("Disabled")
        self.assertEqual((window.text.settings().text.bend, ui.textBendSlider.isEnabled(), ui.textBendValue.text()), (0, False, "Off"))
        self.assertNotEqual(thumbnail.with_layers(window.image, window.layers()), bent)
        kept = window.text.save()
        self.assertEqual((kept["text_shape"], kept["text_bend"]), ("none", 60))
        for name, shape in (("Wave", "wave"), ("3D", "3d"), ("Bend", "bend")):  # its strength comes back
            combo.setCurrentText(name)
            text = window.text.settings().text
            self.assertEqual((text.shape, text.bend, ui.textBendSlider.isEnabled()), (shape, 60, True))
        window.text.restore(kept)
        self.assertEqual(combo.currentText(), "Disabled")
        with patch.object(thumbnail.QDialog, "exec", lambda dialog: thumbnail.QDialog.DialogCode.Rejected):
            self.assertIsNone(window.ask())

    def test_the_thumbnails_text_is_dragged_and_saved_where_it_shows(self):
        window = thumbnail.ThumbnailWindow(self.window.ui, self.png("fox.png"))
        ui, preview = window.ui, window.ui.preview
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("Hi")
        ui.textAngleSlider.setValue(90)
        ui.show()
        start = preview.places("text")["start"].center().toPoint()
        QTest.mousePress(preview, Qt.MouseButton.LeftButton, pos=start)
        move = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(start) - QPointF(0, 60), preview.mapToGlobal(QPointF(start) - QPointF(0, 60)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(preview, move)
        QTest.mouseRelease(preview, Qt.MouseButton.LeftButton, pos=start)
        self.assertIsInstance(window.text.position, tuple)
        self.assertFalse(ui.textMarginSlider.isEnabled())
        self.assertFalse(any(button.isChecked() for button in window.text.positions.values()))
        # what changed in the picture lies inside the box the preview shows, and fills it
        settings, plain = window.text.settings(), window.image
        drawn = thumbnail.with_layers(plain, settings)
        x, y, w, h = video.text_layer(settings, plain.width(), plain.height()).box()
        spots = [(i, j) for i in range(plain.width()) for j in range(plain.height()) if drawn.pixel(i, j) != plain.pixel(i, j)]
        left, top = min(i for i, _j in spots), min(j for _i, j in spots)
        right, bottom = max(i for i, _j in spots) + 1, max(j for _i, j in spots) + 1
        for found, wanted in ((left, max(0, x)), (top, max(0, y)), (right, min(plain.width(), x + w)), (bottom, min(plain.height(), y + h))):
            self.assertAlmostEqual(found, wanted, delta=2)
        # settings that can't be used are left out
        window.text.restore({"caption": 5, "text_size": "big", "text_angle": 999, "text_position": [3, "x"], "box_color": "red",
                             "text_shape": "round", "text_font": "No such font", "use_text": "yes"})
        self.assertEqual((ui.useTextCheck.isChecked(), ui.captionEdit.toPlainText(), ui.textAngleSlider.value()), (False, "", 180))
        self.assertIsInstance(window.text.position, tuple)
        with patch.object(text_controls.QColorDialog, "getColor", lambda *_args: QColor("#00ff00")):
            ui.useTextCheck.setChecked(True)
            ui.textColorButton.click()
        self.assertEqual((ui.textColorButton.text(), window.text.settings().text.color), ("#00ff00", "#00ff00"))
        with patch.object(thumbnail.QDialog, "exec", lambda dialog: thumbnail.QDialog.DialogCode.Rejected):
            self.assertIsNone(window.ask())

    def test_a_damaged_file_has_no_thumbnail(self):
        for name in ("broken.mp4", "broken.png"):
            path = self.dir / name
            path.write_bytes(b"nothing")
            window = thumbnail.ThumbnailWindow(self.window.ui, path)
            self.assertFalse(window.ui.continueButton.isEnabled())
            with patch.object(thumbnail.QDialog, "exec", lambda dialog: thumbnail.QDialog.DialogCode.Accepted):
                self.assertIsNone(window.ask())

    def test_gallery(self):
        root = self.dir / "gallery"
        root.mkdir()
        page, ui = self.window.gallery, self.window.ui
        self.window.share.folder = str(self.out)
        box = gallery.Gallery(root)
        box.add(self.output / "fox1.png", "", "")
        page.folders, page.gallery = [str(root)], box
        ui.galleryPageButton.click()
        page.refresh()
        self.assertFalse(ui.galleryShareButton.isEnabled())
        ui.galleryList.setCurrentRow(0)
        self.share(ui.galleryShareButton)
        self.wait(lambda: ui.galleryStatus.text().startswith("Saved fox1_share.png"))
        self.check_clean(self.out / "fox1_share.png")
        self.assertIn(SECRET.encode(), box.media(page.current()).read_bytes())  # the gallery's copy keeps its workflow


if __name__ == "__main__":
    unittest.main()
