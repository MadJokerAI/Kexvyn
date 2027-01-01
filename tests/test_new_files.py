"""The Feed's notifications about new files, with real folders and files. No sound is played and no message is shown."""
import json
import os
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))  # so test_app is found however the tests are started
from test_app import ffmpeg, pick_choice, wait_for  # also draws windows off-screen

from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from kexvyn import app as kexvyn_app
from kexvyn import feed_page, new_files, notify_window, sounds
from kexvyn.new_files import Choice


class NewFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.output, self.other = self.dir / "output", self.dir / "other"
        for folder in (self.output, self.other):
            folder.mkdir()
        self.played, self.messages = [], []
        self.enterContext(patch.object(sounds.Notice, "play", lambda _self, *what: self.played.append(what[:2])))
        self.enterContext(patch.object(new_files.NewFiles, "show_message", lambda _self, *what: self.messages.append(what)))
        for name, value in (("LOOK_PAUSE", 100), ("QUIET_PICTURE", 0.3), ("QUIET_CLIP", 0.6), ("GAP", 0.5), ("RETRY", 300)):
            self.enterContext(patch.object(new_files, name, value))
        self.state_file = self.dir / "state.json"
        self.state_file.write_text(json.dumps({"feed_folders": [str(self.output), str(self.other)]}), encoding="utf-8")
        self.picture("old.png")
        self.open_window()

    def open_window(self):
        self.window = kexvyn_app.MainWindow(self.state_file)
        self.addCleanup(self.window.shut_down)
        self.feed, self.new = self.window.feed, self.window.feed.new_files
        self.window.ui.show()
        self.window.open_start_page()

    def picture(self, name, folder=None):
        path = (folder or self.output) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        image = QImage(60, 40, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        self.assertTrue(image.save(str(path)))
        return path

    def turn_on(self, folder=None, **choice):
        folder = str(folder or self.output)
        self.new.set_choice(folder, Choice(True, **choice))
        wait_for(lambda: folder in self.new.known and self.new.task is None and not self.new.look_timer.isActive())

    def quiet(self, seconds=1.6):
        """Nothing is told for a while."""
        before = len(self.played), len(self.messages)
        QTest.qWait(int(seconds * 1000))
        self.assertEqual((len(self.played), len(self.messages)), before, self.messages)

    def test_only_the_folders_that_have_it(self):
        """Also while another page is shown, and never about files that were there already."""
        self.assertEqual(self.window.page_name(), "video")
        self.turn_on(sound="drop", volume=35)
        self.picture("no.png", self.other)
        self.quiet()
        self.assertEqual(self.played, [])
        self.picture("new.png")
        wait_for(lambda: self.played)
        self.assertEqual((self.played, self.messages), ([("drop", 35)], [("New picture in output", "new.png")]))
        # several together, one of them in a new subfolder: one sound
        for number in range(5):
            self.picture(f"{number}.png")
        self.picture("sub/5.png")
        wait_for(lambda: len(self.messages) == 2)
        self.quiet()
        self.assertEqual(len(self.played), 2)
        self.assertEqual(self.messages[1][0], "6 new files in output")
        self.assertTrue(self.messages[1][1].endswith("\nand 3 more"))
        self.picture("sub/6.png")  # that subfolder is watched by now
        wait_for(lambda: len(self.messages) == 3)
        # no sound, or no message
        self.turn_on(sound=sounds.OFF)
        (self.output / "notes.txt").write_text("not for the Feed", encoding="utf-8")
        self.quiet()
        self.new.set_choice(str(self.output), Choice(True, message=False))
        self.picture("sound only.png")
        wait_for(lambda: len(self.played) == 4)
        self.assertEqual(len(self.messages), 3)
        self.new.set_choice(str(self.output), Choice(False))
        self.picture("off.png")
        self.quiet()
        self.assertEqual((self.new.watcher.directories(), self.new.known), ([], {}))

    def test_a_clip_is_told_about_when_it_is_finished(self):
        done = self.dir / "done.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=blue:s=160x120:r=10:d=1", "-pix_fmt", "yuv420p", done)
        data = done.read_bytes()
        self.assertTrue(new_files.is_whole(done))
        self.turn_on()
        part = self.output / "clip.mp4"
        with open(part, "wb") as file:  # its table of contents (moov) is at the end, as ComfyUI's are at first
            file.write(data[:data.index(b"moov")])
            file.flush()
            self.quiet(2)
            self.assertFalse(new_files.is_whole(part))
            file.write(data[data.index(b"moov"):])
        wait_for(lambda: self.played)
        self.assertEqual(self.messages, [("New clip in output", "clip.mp4")])
        # damaged ones and strange sizes: not whole, and it ends
        for text in (b"", b"\0\0\0\0free", b"\0\0\0\x08free" * 3, b"\0\0\0\x01free" + b"\0" * 8, b"\0\0\xff\xffmoov"):
            part.write_bytes(text)
            self.assertFalse(new_files.is_whole(part), text)
        self.assertFalse(new_files.is_whole(self.dir / "gone.mp4"))

    def test_folders_that_change(self):
        """Files that are only looked at from now on aren't new: of subfolders, and of a drive that is back."""
        self.picture("sub/old.png")
        self.feed.include_subfolders(str(self.output), False)
        self.turn_on()
        self.picture("sub/not looked at.png")
        self.quiet()
        self.feed.include_subfolders(str(self.output), True)
        self.quiet()
        self.turn_on(self.other)
        self.picture("seen.png", self.other)
        wait_for(lambda: self.played)
        shutil.copytree(self.other, self.dir / "kept")
        shutil.rmtree(self.other)
        self.quiet(1)
        (self.dir / "kept").rename(self.other)
        self.quiet()
        self.picture("after.png", self.other)
        wait_for(lambda: len(self.played) == 2)
        # a watched folder inside another one: told once, by the nearest
        inside = self.output / "sub"
        self.feed.folders.append(str(inside))
        self.turn_on(inside, sound="bump")
        self.played.clear()
        self.picture("sub/one.png")
        wait_for(lambda: self.played)
        self.quiet()
        self.assertEqual(self.played, [("bump", 60)])
        # no longer watched
        self.feed.show_folders(select=str(inside))
        self.feed.remove_folder()
        self.assertNotIn(str(inside), self.new.choices)

    def test_kept_and_damaged_settings(self):
        self.turn_on(sound="My bell.wav", volume=20, message=False)
        self.window.shut_down()
        self.picture("while closed.png")
        self.open_window()
        self.assertEqual(self.new.choice(str(self.output)), Choice(True, "My bell.wav", 20, False))
        self.assertEqual(self.new.choice(str(self.other)), Choice())
        self.quiet()  # what came while Kexvyn was closed
        row = self.feed.ui.feedFolderList.item(1)
        self.assertTrue(row.toolTip().endswith("\nNotifies about new files: My bell"))
        self.assertNotIn("Notifies", self.feed.ui.feedFolderList.item(2).toolTip())
        self.new.restore([1])
        self.new.restore({"C:/not watched": {"on": True}, str(self.output): "x", str(self.other): {"on": 1, "volume": 900, "sound": None}})
        self.assertEqual(self.new.choices, {str(self.output): Choice(), str(self.other): Choice(volume=100)})

    def test_not_when_only_the_viewer_is_open(self):
        self.new.set_choice(str(self.output), Choice(True))
        self.new.started = False
        self.new.refresh()
        self.assertEqual((self.new.folders_on(), self.new.known), ([], {}))

    def test_click_the_message(self):
        self.assertEqual(self.window.page_name(), "video")
        self.new.openWanted.emit("")
        self.assertEqual(self.window.page_name(), "video")
        self.new.openWanted.emit(str(self.other))
        self.assertEqual((self.window.page_name(), self.feed.chosen_folder()), ("feed", str(self.other)))

    def test_the_window(self):
        folder = self.new.sounds_folder
        self.assertEqual(folder, self.dir / "state.sounds")
        song = self.dir / "My song.mp3"
        ffmpeg("-f", "lavfi", "-i", "sine=440:d=14", song)
        w = notify_window.NotifyWindow(self.feed.ui, "Output", Choice(), folder)
        self.addCleanup(w.deleteLater)
        self.assertFalse(w.sound_combo.isEnabled() or w.play_button.isEnabled() or w.message_check.isEnabled())
        self.assertEqual(w.choice(), Choice())
        w.on_check.setChecked(True)
        self.assertEqual((w.sound(), w.remove_button.isEnabled()), ("chime", False))
        pick_choice(w.sound_combo, sounds.OFF)
        self.assertEqual((w.play_button.isEnabled(), w.save_button.isEnabled()), (False, True))
        w.message_check.setChecked(False)
        self.assertFalse(w.save_button.isEnabled())  # neither a sound nor a message
        with patch.object(notify_window.QFileDialog, "getOpenFileName", lambda *_: (str(song), "")):
            w.add_button.click()
            w.add_button.click()
        self.assertEqual(sounds.own_sounds(folder), ["My song.wav", "My song_2.wav"])
        self.assertEqual((w.sound(), w.sound_combo.currentText(), self.played[-1]), ("My song_2.wav", "My song_2", ("My song_2.wav", 60)))
        with wave.open(str(folder / "My song.wav")) as file:
            self.assertAlmostEqual(file.getnframes() / file.getframerate(), sounds.LONGEST, delta=0.1)
        self.assertEqual(w.choice(), Choice(True, "My song_2.wav", 60, False))
        said = []
        bad = self.dir / "bad.mp3"
        bad.write_text("no sound", encoding="utf-8")
        with patch.object(notify_window.QFileDialog, "getOpenFileName", lambda *_: (str(bad), "")), \
                patch.object(QMessageBox, "warning", lambda *what: said.append(what[2])):
            w.add_button.click()
        self.assertIn("No sound could be read", said[0])
        for answer, left in ((QMessageBox.StandardButton.No, 2), (QMessageBox.StandardButton.Yes, 1)):
            with patch.object(QMessageBox, "question", lambda *_, answer=answer: answer):
                w.remove_button.click()
            self.assertEqual(len(os.listdir(folder)), left)
        self.assertEqual((w.sound(), song.is_file()), ("chime", True))

    def test_from_the_menu(self):
        def save(window):
            window.on_check.setChecked(True)
            return notify_window.NotifyWindow.DialogCode.Accepted
        with patch.object(feed_page.NotifyWindow, "exec", save):
            self.feed.ask_notifications(str(self.output))
        self.assertTrue(self.new.choice(str(self.output)).on)
        self.assertIn("Chime and message", self.feed.ui.feedFolderList.item(1).toolTip())
        with patch.object(feed_page.NotifyWindow, "exec", lambda _w: notify_window.NotifyWindow.DialogCode.Rejected):
            self.feed.ask_notifications(str(self.other))
        self.assertFalse(self.new.choice(str(self.other)).on)


class NoticeTest(unittest.TestCase):
    def test_which_file_is_played(self):
        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            (Path(folder) / "bell.wav").write_bytes((sounds.ASSETS / "done.wav").read_bytes())
            notice, heard = sounds.Notice(), []
            with patch.object(sounds.QSoundEffect, "play", lambda effect: heard.append(Path(effect.source().toLocalFile()).name)):
                for sound in ("bell.wav", "gone.wav", "../x.wav", "done", "tap", sounds.OFF):
                    notice.play(sound, 50, folder)
                notice.play("bell.wav", 50, None)
            notice.stop()
            sounds.remove_own(folder, "bell.wav")  # also right after it was played
            self.assertEqual(sounds.own_sounds(folder), [])
        self.assertEqual(heard, ["bell.wav", "end_chime.wav", "end_chime.wav", "done.wav", "end_tap.wav", "end_chime.wav"])
        for name in sounds.NOTICES:
            self.assertTrue((sounds.ASSETS / "done.wav" if name == "done" else sounds.file_of(name)).is_file())


if __name__ == "__main__":
    unittest.main()
