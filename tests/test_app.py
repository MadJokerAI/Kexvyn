"""Runs real exports and drives the real window:  py -m unittest discover tests"""
import base64
import itertools
import json
import zipfile
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def draw_off_screen():
    """Windows are drawn in memory, so the tests never take the focus from what you are doing.
    KEXVYN_TEST_VISIBLE=1 shows them instead. The pretend screen is large, as a real one is,
    and Qt is told where the system's fonts are."""
    if os.environ.get("KEXVYN_TEST_VISIBLE") or os.environ.get("QT_QPA_PLATFORM"):
        return
    screen = {"name": "Test", "x": 0, "y": 0, "width": 2560, "height": 1440, "logicalDpiX": 96, "logicalDpiY": 96}
    config = Path(tempfile.gettempdir()) / "kexvyn-test-screen.json"
    config.write_text(json.dumps({"synchronousWindowSystemEvents": False, "windowFrameMargins": False,
                                  "screens": [screen]}), encoding="utf-8")
    try:  # Qt splits its settings at ":", so the file is named without the drive letter
        where = Path(os.path.relpath(config)).as_posix()
    except ValueError:  # on another drive: the default screen is smaller, which a few tests notice
        where = ""
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={where}" if where and ":" not in where else "offscreen"
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    if sys.platform == "win32" and fonts.is_dir():
        os.environ.setdefault("QT_QPA_FONTDIR", str(fonts))


draw_off_screen()
sys.path.insert(0, str(Path(__file__).parent))
import quiet  # noqa: E402,F401  the tests make no sound

from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtCore import QEvent, QMimeData, QModelIndex, QPoint, QPointF, QSize, Qt, QTimer, QUrl, QVariantAnimation
from PySide6.QtGui import QColor, QDragEnterEvent, QDragLeaveEvent, QDropEvent, QFont, QIcon, QImage, QKeySequence, QMouseEvent, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractButton, QApplication, QComboBox, QDialog, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QScrollArea, QSlider, QStyle, QStyleOptionComboBox, QWidget)

from kexvyn import audio_track, audio_library, audio_page, category_list, feed_page, merge_preview, page_order, project_bar, projects, projects_page, storyboards, storyboard_window, storyboards_page
from kexvyn import app as kexvyn_app
from kexvyn import viewer as viewer_module
from kexvyn import __version__, exiftool, gallery, gallery_page, icons, images, menus, notes, theme, updates, video, widgets
from kexvyn import merge as merging
from kexvyn import prompts as kexvyn_prompts
from kexvyn import dividers, drag_label, lossless, marks, moving_logo, shapes, sound_line, subcategory_window
from kexvyn.color import LUMA, Grade, apply
from kexvyn.gallery import Gallery, place_of
from kexvyn.add_window import ItemWindow
from kexvyn.text import TextStyle, render, wrap

# How small it must be possible to make the window. Letters are wider on Linux and Mac, so it may be a little larger there
SMALLEST = (1100, 700) if sys.platform == "win32" else (1200, 710)


# moving_logo()'s animation as a WebP file: not every FFmpeg can make one (the one on GitHub's Mac can't)
MOVING_WEBP = base64.b64decode(
    "UklGRsYAAABXRUJQVlA4WAoAAAACAAAAxwAAYwAAQU5JTQYAAAD/////AABBTk1GLgAAAAAAAAAAAMcAAGMAAMgAAAJWUDhMFQAA"
    "AC/HwBgABxDtj/4HABTp/3+J6H8qHABBTk1GLgAAAAAAAAAAAMcAAGMAAMgAAABWUDhMFQAAAC/HwBgAB1D/iP4HABTp/3+J6H8q"
    "HABBTk1GLgAAAAAAAAAAAMcAAGMAAMgAAABWUDhMFQAAAC/HwBgABxBR//4HABTp/3+J6H8qHAA=")


def ffmpeg(*args):
    subprocess.run([video.FFMPEG, "-y", "-v", "error", *map(str, args)], check=True)


def wait_for(condition, seconds=30):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        QTest.qWait(20)


def pick_choice(combo, value):
    """Pick a choice of a dropdown, as the user does. A grey choice can't be picked."""
    row = combo.findData(value)
    assert combo.isEnabled() and combo.model().item(row).isEnabled(), f"{combo.objectName()}: {value} can't be picked"
    combo.setCurrentIndex(row)
    combo.activated.emit(row)


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.logo = self.dir / "logo å.png"
        image = QImage(200, 100, QImage.Format.Format_ARGB32)
        image.fill(QColor("#ff0000"))
        image.save(str(self.logo))
        self.boxes = []
        self.enterContext(patch.object(project_bar.ProjectBar, "unsaved_dialog",  # a test that expects it answers it
                                       lambda _bar, why: self.boxes.append(why) or "cancel"))
        for kind in ("information", "warning", "critical"):
            p = patch.object(kexvyn_app.QMessageBox, kind, lambda *a: self.boxes.append(a[2]))
            p.start()
            self.addCleanup(p.stop)
        self.copied = []  # never the real clipboard
        clipboard = type("Clipboard", (), {"setText": lambda _self, text: self.copied.append(text)})()
        p = patch.object(widgets.QGuiApplication, "clipboard", lambda: clipboard)
        p.start()
        self.addCleanup(p.stop)
        # the first-time question of Notes, Projects and Prompts is answered "Later", so it never waits for a click
        for page in (kexvyn_app.NotesPage, project_bar.ProjectBar, kexvyn_app.PromptsPage, audio_page.AudioPage,
                     storyboards_page.StoryboardsPage):
            self.enterContext(patch.object(page, "where_dialog", lambda _page, _place: "later"))
        self.bin = self.dir / "bin"  # never the real Recycle Bin; laid out like Windows' own
        self.bin.mkdir()

        def to_bin(folder):
            number = len(list(self.bin.glob("$R*"))) + 1
            where = self.bin / f"$RTEST{number:02d}"
            try:
                Path(folder).rename(where)
            except PermissionError:  # still open: the real one says None too, and is asked again
                return None
            (self.bin / f"$ITEST{number:02d}").write_text(str(folder))
            return str(where)
        for name, fake in (("to_system_trash", to_bin), ("system_trash_usable", lambda path: True)):
            p = patch.object(gallery, name, fake)
            p.start()
            self.addCleanup(p.stop)
        self.state_file = self.dir / "state.json"  # never the real one
        self.open_window()

    def open_window(self):
        self.window = kexvyn_app.MainWindow(self.state_file)
        self.addCleanup(self.window.shut_down)
        self.ui = self.window.ui
        self.addCleanup(self.ui.hide)  # or the next test's keys can go to this window
        self.window.audio.setMuted(True)
        self.window.music_audio.setMuted(True)
        # most Gallery tests count from the first item saved; test_gallery_sorting looks at the real start, Newest
        self.sort_at_start = self.ui.gallerySortCombo.currentText()
        self.sort_gallery("Oldest")
        self.ui.show()

    def restart(self):
        self.window.shut_down()
        self.ui.close()
        self.open_window()

    def folder_link(self, link, real):
        if sys.platform == "win32":  # a junction: a symbolic link needs special rights on Windows
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], check=True, capture_output=True)
        else:
            link.symlink_to(real)
        self.addCleanup(link.rmdir if sys.platform == "win32" else link.unlink)  # only the link goes

    def delete_clip(self, path):
        """A clip just shown is held by the player a moment longer. Kexvyn itself waits for that too, in trash_file()."""
        def deleted():
            try:
                Path(path).unlink()
            except PermissionError:
                return False
            return True
        wait_for(deleted)

    def clip(self, name="clip.mp4", size="640x360", seconds=2, audio=True, extra=()):
        path = self.dir / name
        sound = ["-f", "lavfi", "-i", f"sine=duration={seconds}", "-shortest"] if audio else []
        ffmpeg("-f", "lavfi", "-i", f"color=c=blue:s={size}:r=25:d={seconds}", *sound, *extra, path)
        return path

    def click(self, button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    def add(self, *paths):
        with patch.object(kexvyn_app.QFileDialog, "getOpenFileNames", lambda *a: ([p.as_posix() for p in paths], "")):
            self.click(self.ui.addVideoButton)

    def add_logo(self):
        with patch.object(kexvyn_app.QFileDialog, "getOpenFileName", lambda *a: (str(self.logo), "")):
            self.click(self.ui.loadLogoButton)

    def export(self, seconds=300):  # up to 5 minutes: RIFE without a graphics card (as on GitHub's computers) is slow
        self.click(self.ui.startButton)
        wait_for(lambda: self.window.worker is None, seconds)

    def saved(self):
        marks = [self.ui.fileList.item(i).data(widgets.MARK_ROLE) for i in range(self.ui.fileList.count())]
        return [Path(mark[1]) for mark in marks if mark and mark[0] == "saved"]

    def frame(self, path):
        out = self.dir / "frame.png"
        ffmpeg("-ss", "0.5", "-i", path, "-frames:v", "1", out)
        return QImage(str(out))

    def check_logo(self, image, box):
        """Red just inside the logo's corners, blue just outside."""
        x, y, w, h = box
        for px, py in ((x + 4, y + 4), (x + w - 5, y + h - 5)):
            color = image.pixelColor(px, py)
            self.assertGreater(color.red(), color.blue() + 100, f"inside {px},{py} {color.name()}")
        for px, py in ((x - 5, y + h // 2), (x + w + 4, y + h // 2)):
            if 0 <= px < image.width():
                color = image.pixelColor(px, py)
                self.assertGreater(color.blue(), color.red() + 100, f"outside {px},{py} {color.name()}")

    def test_export_puts_logo_in_every_position(self):
        self.add(self.clip())
        self.add_logo()
        for code in kexvyn_app.POSITIONS:
            with self.subTest(code):
                self.click(self.window.motions["logo"].positions[code])
                self.export()
                self.assertEqual(self.boxes, [])
                self.assertEqual(self.ui.statusLabel.text(), "Completed")
                out, = self.saved()
                self.assertEqual(out.name, "clip_logo.mp4")
                self.check_logo(self.frame(out), video.logo_layer(self.window.settings(), 640, 360).box())
                self.assertEqual(video.probe(out)["audio_codec"], "aac")

    def test_saved_video_keeps_the_key_frames(self):
        """Windows takes a clip's thumbnail from a key frame, so a saved copy has them where the original has."""
        src = self.clip("keys.mp4", seconds=6, extra=("-sc_threshold", "0", "-g", "1000", "-force_key_frames", "0,2.4,4"))
        self.assertEqual([round(t, 2) for t in video.key_times(src)], [0, 2.4, 4])
        for smooth in ("Off", "2x"):
            out = self.dir / f"saved {smooth}.mp4"
            video.Exporter().export(src, out, video.Settings(use_logo=False, smooth=smooth, smooth_engine="FFmpeg"))
            found = video.key_times(out)
            for moment in (0, 2.4, 4):
                self.assertTrue(any(abs(t - moment) < 0.05 for t in found), (smooth, moment, found))
            self.assertLess(len(found), 7, smooth)
        # a merged video has no single original: a key frame every 2 seconds
        out = self.dir / "joined.mp4"
        video.Exporter().export(src, out, video.Settings(use_logo=False), metadata_from=src)
        self.assertEqual([round(t) for t in video.key_times(out)], [0, 2, 4])
        # a video with only key frames doesn't get them all: the file would be several times larger
        src = self.clip("all.mp4", seconds=2, extra=("-g", "1"))
        self.assertLessEqual(len(video.key_times(src)), 5)

    def test_preview_matches_export(self):
        self.add(self.clip())
        self.add_logo()
        preview = self.ui.preview
        wait_for(lambda: not preview.frame.isNull())
        self.ui.sizeSlider.setValue(40)
        self.click(self.ui.pos_tc)
        ratio = preview.devicePixelRatioF()
        shot = preview.grab().toImage()
        rect = preview.places("logo")["start"]
        box = [round(v * ratio) for v in (rect.x(), rect.y(), rect.width(), rect.height())]
        self.check_logo(shot, box)

    def test_rotated_anamorphic_odd_and_silent(self):
        turned = self.dir / "turned.mp4"
        ffmpeg("-display_rotation", "90", "-i", self.clip("flat.mp4"), "-c", "copy", turned)
        wide = self.clip("wide.mp4", "720x576", extra=("-vf", "setsar=64/45"))
        odd = self.clip("odd.mkv", "641x361", audio=False, extra=("-pix_fmt", "yuv444p"))
        self.add_logo()
        for path, size in ((turned, (360, 640)), (wide, (1024, 576)), (odd, (640, 360))):
            with self.subTest(path.name):
                self.click(self.ui.clearButton)
                self.add(path)
                self.assertEqual(self.ui.preview.video_size, size)
                wait_for(lambda: not self.ui.preview.frame.isNull())
                frame = self.ui.preview.frame
                if path == turned:
                    self.assertLess(frame.width(), frame.height())
                self.export()
                self.assertEqual(self.boxes, [])
                image = self.frame(self.saved()[0])
                self.assertEqual((image.width(), image.height()), size)
                self.check_logo(image, video.logo_layer(self.window.settings(), *size).box())

    def test_cancel_keeps_earlier_export_and_leaves_nothing_behind(self):
        self.add(self.clip("long.mp4", "1920x1080", 120))
        self.add_logo()
        earlier = self.dir / "long_logo.mp4"
        earlier.write_bytes(b"earlier")
        self.click(self.ui.startButton)
        self.assertTrue(self.ui.cancelButton.isVisible())  # only there while saving
        wait_for(lambda: self.window.progress.fraction > 0)
        self.assertFalse(self.ui.startButton.isEnabled())
        self.assertRegex(self.ui.startButton.text(), r"^Saving \d+%$")  # the button fills up as it goes
        self.assertIn("qlineargradient", self.ui.startButton.styleSheet())
        self.click(self.ui.cancelButton)
        wait_for(lambda: self.window.worker is None, 5)
        self.assertEqual(self.ui.statusLabel.text(), "Cancelled")
        self.assertEqual((self.ui.startButton.text(), self.ui.startButton.styleSheet()), ("Start", ""))
        self.assertTrue(self.ui.cancelButton.isHidden())
        self.assertEqual(earlier.read_bytes(), b"earlier")
        self.assertEqual(list(self.dir.glob("*part*")), [])
        self.assertTrue(self.ui.startButton.isEnabled())

    def test_bad_file_is_reported_and_the_rest_continue(self):
        bad = self.dir / "bad.mp4"
        bad.write_bytes(b"not a video")
        self.add(bad, self.clip())
        self.add_logo()
        self.export()
        self.assertEqual([p.name for p in self.saved()], ["clip_logo.mp4"])
        self.assertEqual(len(self.boxes), 1)
        self.assertIn("bad.mp4", self.boxes[0])

    def test_sources_are_never_overwritten(self):
        first, second = self.clip("a.mp4"), self.clip("a_logo.mp4")
        third = self.clip("a.mkv")
        before = [p.read_bytes() for p in (first, second, third)]
        self.add(first, second, third)
        self.add_logo()
        self.export()
        self.assertEqual([p.read_bytes() for p in (first, second, third)], before)
        self.assertEqual([p.name for p in self.saved()], ["a_logo_2.mp4", "a_logo_logo.mp4", "a_logo_3.mp4"])

    def loudness(self, path):
        r = subprocess.run([video.FFMPEG, "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                           capture_output=True, text=True)
        return [float(re.search(rf"{kind}_volume: (\S+) dB", r.stderr).group(1)) for kind in ("mean", "max")]

    def test_volume_is_applied(self):
        self.ui.useLogoCheck.setChecked(False)
        source = self.clip()
        self.add(source)
        before = self.loudness(source)[0]
        for button, change in (("volume50Button", -6), ("volume100Button", 0), ("volume200Button", 6)):
            with self.subTest(button):
                self.click(getattr(self.ui, button))
                self.export()
                self.assertAlmostEqual(self.loudness(self.saved()[0])[0] - before, change, delta=0.5)

    def test_loud_sound_does_not_clip(self):
        self.ui.useLogoCheck.setChecked(False)
        self.add(self.clip(extra=("-af", "volume=7")))
        self.ui.volumeSlider.setValue(300)
        self.export()
        self.assertLess(self.loudness(self.saved()[0])[1], 0)

    def test_sound_can_be_removed(self):
        self.ui.useLogoCheck.setChecked(False)
        self.add(self.clip())
        for control in (self.ui.volume0Button.click, lambda: self.ui.volumeSlider.setValue(150)):
            control()
            self.ui.muteCheck.setChecked(self.ui.volumeSlider.value() == 150)
            self.export()
            self.assertIsNone(video.probe(self.saved()[0])["audio_codec"])

    def test_preview_volume_follows_the_slider(self):
        for percent, level in ((50, 0.5), (0, 0), (300, 1), (100, 1)):
            self.ui.volumeSlider.setValue(percent)
            self.assertAlmostEqual(self.window.audio.volume(), level, places=3)
        self.ui.muteCheck.setChecked(True)
        self.assertEqual(self.window.audio.volume(), 0)

    # ----- added audio (Audio tab)
    def music(self, name="music å.wav", seconds=10):
        path = self.dir / name
        ffmpeg("-f", "lavfi", "-i", f"sine=frequency=880:duration={seconds}", path)
        return path

    def add_music(self, path):
        with patch.object(kexvyn_app.QFileDialog, "getOpenFileName", lambda *a: (str(path), "")):
            self.click(self.ui.addMusicButton)

    def loudness_between(self, path, start, end):
        """Mean loudness in dB of the sound from start to end seconds (-91 is silence)."""
        r = subprocess.run([video.FFMPEG, "-ss", f"{start}", "-t", f"{end - start}", "-i", str(path),
                            "-af", "volumedetect", "-vn", "-f", "null", "-"], capture_output=True, text=True)
        return float(re.search(r"mean_volume: (\S+) dB", r.stderr).group(1))

    def test_added_audio_plays_where_chosen(self):
        ui = self.ui
        ui.useLogoCheck.setChecked(False)
        self.add(self.clip(seconds=4, audio=False))
        wait_for(lambda: self.window.player.duration() > 0)
        for slider in (ui.musicVolumeSlider, ui.musicStartSlider, ui.musicLengthSlider):
            self.assertFalse(slider.isEnabled())  # nothing added yet
        self.assertEqual(ui.musicFileLabel.text(), "No audio added")
        self.add_music(self.music())
        self.assertEqual(ui.musicFileLabel.text(), "music å.wav")
        self.assertTrue(ui.musicLengthSlider.isEnabled())
        self.assertEqual(ui.musicLengthSlider.maximum(), 40)  # the sliders reach to the end of the 4 s clip
        self.assertEqual(ui.musicLengthValue.text(), "To the end")
        ui.musicStartSlider.setValue(10)
        ui.musicLengthSlider.setValue(20)
        self.assertEqual((ui.musicStartValue.text(), ui.musicLengthValue.text()), ("1.0 s", "2.0 s"))
        self.assertIn("Plays from 1.0 s to 3.0 s of this video (4.0 s long)", ui.musicTimeHint.text())
        self.export()
        out = self.saved()[0]
        info = video.probe(out)
        self.assertEqual(info["audio_codec"], "aac")
        self.assertAlmostEqual(info["duration"], 4, delta=0.15)
        self.assertLess(self.loudness_between(out, 0, 0.9), -60)  # silent before it starts
        self.assertGreater(self.loudness_between(out, 1.6, 2.4), -30)  # heard in the middle
        self.assertLess(self.loudness_between(out, 3.2, 3.9), -60)  # and silent after it ends

    def test_added_audio_is_mixed_with_the_clip_sound(self):
        ui = self.ui
        ui.useLogoCheck.setChecked(False)
        source = self.clip(seconds=3)
        self.add(source)
        wait_for(lambda: self.window.player.duration() > 0)
        alone = self.loudness(source)[0]
        self.add_music(self.music(seconds=1))
        self.assertIn("The audio file is only 1.0 s long", ui.musicTimeHint.text())
        ui.musicVolumeSlider.setValue(200)
        self.assertEqual(ui.musicVolumeValue.text(), "200%  (+6.0 dB)")
        self.export()
        out = self.saved()[0]
        self.assertGreater(self.loudness_between(out, 0.2, 0.8), alone + 2)  # both together
        self.assertAlmostEqual(self.loudness_between(out, 1.5, 2.8), alone, delta=1)  # the clip's own after it
        self.assertLess(self.loudness(out)[1], 0)  # the limiter stops clipping
        # with the clip's own sound removed, only the added audio is left
        ui.muteCheck.setChecked(True)
        self.export()
        out = self.saved()[0]
        self.assertEqual(video.probe(out)["audio_codec"], "aac")
        self.assertLess(self.loudness_between(out, 1.5, 2.8), -60)
        # removed again: the video is saved as before
        ui.muteCheck.setChecked(False)
        self.click(ui.removeMusicButton)
        self.assertEqual((self.window.settings().music, ui.musicFileLabel.text()), ("", "No audio added"))
        self.assertFalse(ui.removeMusicButton.isEnabled())

    def test_added_audio_can_be_turned_off(self):
        ui = self.ui
        ui.useLogoCheck.setChecked(False)
        self.assertFalse(ui.musicOnCheck.isEnabled())  # nothing added yet
        self.add(self.clip(seconds=2, audio=False))
        wait_for(lambda: self.window.player.duration() > 0)
        music = self.music()
        self.add_music(music)
        ui.musicOnCheck.setChecked(False)
        # still there, but left out
        self.assertEqual((self.window.settings().music, ui.musicFileLabel.text()), ("", "music å.wav"))
        self.assertTrue(ui.removeMusicButton.isEnabled() and ui.musicOnCheck.isEnabled())
        self.assertFalse(ui.musicVolumeSlider.isEnabled())
        self.assertIn("Turned off", ui.musicTimeHint.text())
        self.export()
        self.assertIsNone(video.probe(self.saved()[0]).get("audio_codec"))  # a clip without sound stays so
        self.window.save_state()
        self.restart()
        self.assertFalse(self.ui.musicOnCheck.isChecked())
        self.ui.musicOnCheck.setChecked(True)
        self.assertEqual(self.window.settings().music, str(music))

    def test_added_audio_must_be_sound(self):
        self.add_music(self.logo)
        self.assertEqual(len(self.boxes), 1)
        self.assertIn("can't be used as audio", self.boxes[0])
        self.assertEqual(self.window.settings().music, "")

    def test_added_audio_survives_a_restart(self):
        ui = self.ui
        music = self.music()
        self.add_music(music)
        ui.musicVolumeSlider.setValue(70)
        ui.musicStartSlider.setValue(5)
        self.window.save_state()
        self.restart()
        s = self.window.settings()
        self.assertEqual((s.music, s.music_volume, s.music_start, s.music_length), (str(music), 70, 0.5, 0.0))
        # a length that isn't "to the end" is kept in seconds, whatever the slider's reach
        self.ui.musicLengthSlider.setValue(25)
        self.window.save_state()
        self.restart()
        self.assertEqual(self.window.settings().music_length, 2.5)
        # a file that is gone is said, and saving tells why it stops
        music.unlink()
        self.window.save_state()
        self.restart()
        self.assertEqual(self.ui.musicFileLabel.text(), "Not found: music å.wav")
        self.assertEqual(self.boxes, [])

    def test_merge_edit_uses_the_timeline_and_not_the_audio_tab(self):
        ui = self.ui
        a, _b, _c = self.merge_clips()
        self.window.set_music(str(self.music()))
        self.assertTrue(ui.addMusicButton.isHidden() and ui.musicVolumeSlider.isHidden())
        self.assertIn("on the timeline", ui.musicTimeHint.text())
        self.assertEqual(self.window.settings().music, "")
        ui.muteCheck.setChecked(True)  # without the clips' own sound, nothing is left to hear
        self.export()
        out = self.dir / "a_logo.mp4"
        self.assertNotIn("Audio:", subprocess.run([video.FFMPEG, "-hide_banner", "-i", str(out)], capture_output=True,
                                                  text=True, errors="replace").stderr)
        self.click(ui.saveEachButton)
        self.assertFalse(ui.addMusicButton.isHidden())
        self.assertNotEqual(self.window.settings().music, "")

    def test_one_single_clip_can_be_edited(self):
        window = self.window
        self.click(self.ui.mergeIntoOneButton)
        self.add(self.clip("only.mp4", seconds=2, audio=False))
        self.ui.useLogoCheck.setChecked(False)
        wait_for(lambda: window.facts_task is None and len(window.clip_facts) == 1)
        self.assertIn("1 clip · 0:02", self.ui.mergeSummaryLabel.text())
        self.assertTrue(self.ui.previewTransitionsButton.isEnabled())
        window.add_audio([str(self.music())], at=0.0)
        out = self.dir / "merged.mp4"
        merging.Merger().merge(window.ticked(), out, window.settings(), window.merge_options(), pieces=window.pieces())
        self.assertAlmostEqual(video.probe(out)["duration"], 2.0, delta=0.15)
        self.assertGreater(self.loudness_between(out, 0.5, 1.5), -40)

    def test_an_old_projects_audio_becomes_a_block(self):
        window = self.window
        a, b, c = self.merge_clips()
        song = str(self.music())
        content = window.project_data()
        self.assertEqual((content["music"], [k for k in content["settings"] if k.startswith("music")]), ("", []))
        content["music"] = song
        content["settings"] |= {"music_start": 10, "music_length": 0, "music_volume": 60, "music_on": True}
        window.use_project(content)
        (block,) = window.audio_blocks
        length = video.audio_length(song)
        self.assertEqual((block.file, block.at, block.start), (song, 1.0, 0.0))
        self.assertAlmostEqual(block.length, min(length, 4.0), delta=0.1)  # the video is 5 s, and it starts at 1 s
        self.assertEqual([level for _at, level in block.line], [60, 60, 0])
        self.assertEqual(window.music_file, "")  # the Audio tab is left as it was
        window.use_project(content | {"settings": content["settings"] | {"music_on": False, "music_length": 15}})
        (block,) = window.audio_blocks
        self.assertEqual(([level for _at, level in block.line], block.length), ([0, 0, 0], 1.5))
        saved = window.project_data()
        self.assertEqual((saved["music"], len(saved["audio"])), ("", 1))

    def test_audio_on_the_timeline_is_heard_where_it_is(self):
        ui, window = self.ui, self.window
        self.merge_clips()
        tone = self.dir / "tone.wav"
        subprocess.run([video.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        str(tone)], check=True, stdin=subprocess.DEVNULL, creationflags=video.NO_WINDOW)
        wait_for(lambda: None not in [clip.seconds for clip in window.timeline.strip.clips])
        ui.muteCheck.setChecked(True)  # only the timeline's audio is left
        self.assertFalse(ui.addAudioButton.isHidden())
        window.add_audio([str(tone)], at=1.0)
        block = window.audio_blocks[0]
        self.assertEqual((block.at, round(block.length, 1)), (1.0, 1.0))
        out = self.dir / "merged.mp4"
        merging.Merger().merge(window.ticked(), out, window.settings(), window.merge_options(), pieces=window.pieces())
        silent, heard = self.loudness_between(out, 0.1, 0.9), self.loudness_between(out, 1.1, 1.9)
        self.assertLess(silent, -60)
        self.assertGreater(heard, -30)
        # half as loud is about 6 dB less
        window.change_audio_sound(block.number, ((0.0, 50), (block.length, 50)))
        merging.Merger().merge(window.ticked(), out, window.settings(), window.merge_options(), pieces=window.pieces())
        self.assertAlmostEqual(heard - self.loudness_between(out, 1.1, 1.9), 6, delta=1)
        # two blocks can't overlap: the second goes after the first
        window.add_audio([str(tone)], at=1.0)
        first, second = window.audio_blocks
        self.assertEqual(second.at, first.end)
        window.move_audio(second.number, 1.5)
        self.assertGreaterEqual(window.audio_blocks[1].at, first.end)
        window.move_audio(second.number, 0.0)
        self.assertEqual(window.audio_blocks[1].at, 0.0)
        window.trim_audio(second.number, "start", 0.4)
        trimmed = window.audio_blocks[1]
        self.assertEqual((round(trimmed.at, 2), round(trimmed.start, 2), round(trimmed.length, 2)), (0.4, 0.4, 0.6))
        window.trim_audio(second.number, "end", 5)  # no further than the next block
        self.assertLessEqual(window.audio_blocks[1].end, first.at + 0.001)
        window.undo_pieces()  # the trim (at the next block, so the other trim changed nothing)
        self.assertEqual(window.audio_blocks[1], replace(second, at=0.0))
        # the Audio tab's audio isn't used with it
        window.set_music(str(tone))
        self.assertEqual((window.settings().music, ui.musicOnCheck.isHidden()), ("", True))
        # a project keeps it
        content = window.project_data()
        kept = window.audio_blocks
        window.delete_audio(first.number)
        window.delete_audio(second.number)
        self.assertEqual((window.audio_blocks, window.settings().music), ((), ""))  # never the Audio tab's
        folder = projects.save(self.dir / "Projects", "Sound", content, copies=True)
        saved = projects.load(folder)
        self.assertEqual([Path(b["file"]).parent.name for b in saved.content["audio"]], ["files", "files"])
        window.use_project(saved.content)
        self.assertEqual([(b.at, b.length, b.line) for b in window.audio_blocks], [(b.at, b.length, b.line) for b in kept])
        window.clear_videos()
        self.assertEqual(window.audio_blocks, ())

    def test_audio_row_on_the_timeline(self):
        window = self.window
        self.merge_clips()
        tone = self.dir / "tone.wav"
        subprocess.run([video.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        str(tone)], check=True, stdin=subprocess.DEVNULL, creationflags=video.NO_WINDOW)
        strip = window.timeline.strip
        wait_for(lambda: None not in [clip.seconds for clip in strip.clips])
        for seconds in (0.0, 0.5, 1.5, strip.total, strip.total + 2):
            self.assertAlmostEqual(strip.t_of(strip.x_of(seconds)), seconds, delta=0.05)
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(tone))])
        args = (Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        point = QPointF(strip.x_of(2.0), strip.audio_top() + 5)
        QApplication.sendEvent(strip, QDragEnterEvent(point.toPoint(), *args))
        QApplication.sendEvent(strip, QDropEvent(point, *args))
        self.assertAlmostEqual(window.audio_blocks[0].at, 2.0, delta=0.05)
        wait_for(lambda: strip.peaks)  # the shape of its sound, read in the background
        (shape,) = strip.peaks.values()
        self.assertEqual((len(shape), max(shape) > 0.1), (20, True))
        # drag it to the left with the mouse
        rect = strip.audio_rects[0]
        start = rect.center().toPoint()
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start)
        self.assertEqual(window.selected_audio, window.audio_blocks[0].number)
        move = QPoint(round(strip.x_of(0.5) - rect.left()), 0)
        QApplication.sendEvent(strip, QMouseEvent(QEvent.Type.MouseMove, QPointF(start + move), QPointF(start + move),
                               Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=start + move)
        self.assertAlmostEqual(window.audio_blocks[0].at, 0.5, delta=0.1)
        window.delete_piece()  # the Delete key: the chosen block, not a clip
        self.assertEqual((window.audio_blocks, self.ui.fileList.count()), ((), 3))
        window.undo_pieces()
        self.assertEqual(len(window.audio_blocks), 1)

    def test_split_copy_and_play_the_timeline_audio(self):
        window = self.window
        self.merge_clips()
        tone = self.dir / "tone.wav"
        subprocess.run([video.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4",
                        str(tone)], check=True, stdin=subprocess.DEVNULL, creationflags=video.NO_WINDOW)
        strip = window.timeline.strip
        wait_for(lambda: None not in [clip.seconds for clip in strip.clips] and window.player.duration() > 0)
        window.add_audio([str(tone)], at=0.0)
        whole = window.audio_blocks[0]
        window.still_ms = 1000
        window.show_still()
        wait_for(lambda: window.playhead_seconds() > 0.5)
        at = window.playhead_seconds()
        window.split_piece()  # S, or the scissors: the chosen block, not the clip
        first, second = window.audio_blocks
        self.assertEqual((self.ui.fileList.count(), second.at, second.start), (3, at, at))
        self.assertAlmostEqual(first.length + second.length, whole.length, places=6)
        window.copy_piece()  # Ctrl+C, then Ctrl+V
        window.paste()
        third = window.audio_blocks[2]
        self.assertEqual((third.start, third.length, self.ui.fileList.count()), (second.start, second.length, 3))
        self.assertGreaterEqual(third.at, second.end - 0.001)
        for _ in range(2):
            window.undo_pieces()
        self.assertEqual(window.audio_blocks, (whole,))
        # it is heard with Play, at the place in its file that the moment asks for
        window.change_audio_sound(whole.number, ((0.0, 40), (whole.length, 40)))
        player = window.block_player
        wait_for(lambda: not window.loading and window.player.duration() > 0)  # Undo loads the clip again
        window.play_from_handle()
        wait_for(lambda: player.playbackState() == player.PlaybackState.PlayingState)
        self.assertEqual(Path(player.source().toLocalFile()), tone)
        self.assertAlmostEqual(window.block_audio.volume(), 0.4, places=2)
        window.space_pressed()  # paused: the audio waits too
        self.assertNotEqual(player.playbackState(), player.PlaybackState.PlayingState)
        window.space_pressed()
        wait_for(lambda: player.playbackState() == player.PlaybackState.PlayingState)
        window.stop_playback()
        self.assertTrue(player.source().isEmpty())  # the file is let go of
        # Play all goes on into the next clip
        window.play_all()
        second_clip = window.ticked()[1]
        wait_for(lambda: window.current_key() == second_clip and player.playbackState() == player.PlaybackState.PlayingState)
        self.assertAlmostEqual(player.position() / 1000, window.clip_starts[second_clip] + window.player.position() / 1000,
                               delta=0.5)
        window.stop_playback()

    def test_preview_plays_the_added_audio(self):
        self.add(self.clip(seconds=2))
        wait_for(lambda: self.ui.previewButton.isEnabled())
        self.add_music(self.music())
        self.ui.musicStartSlider.setValue(5)
        self.ui.musicVolumeSlider.setValue(50)
        self.assertAlmostEqual(self.window.music_audio.volume(), 0.5, places=3)
        self.click(self.ui.previewButton)
        self.assertTrue(self.window.music_start_timer.isActive())
        self.assertEqual(self.window.music_start_timer.interval(), 500)
        self.assertAlmostEqual(self.window.music_stop_timer.interval(), 2000, delta=100)  # to the end of the clip
        self.click(self.ui.previewButton)  # Stop
        self.assertFalse(self.window.music_start_timer.isActive())
        self.assertFalse(self.window.music_stop_timer.isActive())
        self.assertTrue(self.window.music_player.source().isEmpty())  # the file is let go of again

    def stays(self, milliseconds=300):
        """The player's place, after making sure it stays there that long."""
        QTest.qWait(100)  # what was already on its way
        place = self.window.player.position()
        QTest.qWait(milliseconds)
        self.assertEqual(self.window.player.position(), place)
        return place

    def test_space_pauses_the_clip(self):
        ui, window, player = self.ui, self.window, self.window.player
        self.add(self.clip(seconds=4))
        wait_for(lambda: ui.previewButton.isEnabled())
        self.add_music(self.music())
        ui.musicStartSlider.setValue(20)

        def space(widget=ui.fileList):
            QTest.keyClick(widget, Qt.Key.Key_Space)
        space()  # nothing plays: play, and the clip in the list stays ticked
        self.assertTrue(window.playing)
        self.assertEqual(ui.fileList.item(0).checkState(), Qt.CheckState.Checked)
        wait_for(lambda: player.position() > 600)
        space(ui.previewButton)  # also when the Play button was clicked last
        self.assertTrue(window.playing and window.paused)
        self.assertEqual(ui.previewButton.toolTip(), "Stop. Space goes on from here")
        place = self.stays()
        self.assertGreater(place, 500)
        self.assertFalse(window.music_start_timer.isActive() or window.music_stop_timer.isActive())  # the music waits too
        space()
        self.assertFalse(window.paused)
        self.assertLess(window.music_start_timer.remainingTime(), 1500)  # only what was left of its 2 seconds
        self.assertGreater(window.music_start_timer.remainingTime(), 500)
        wait_for(lambda: player.position() > place + 200)
        self.assertLess(player.position(), place + 1500)  # it went on, not from the start
        # with the music playing: that is paused and goes on too
        wait_for(lambda: player.position() > 2300)
        self.assertEqual(window.music_start_timer.remainingTime(), -1)
        space()
        self.stays()
        self.assertFalse(window.music_stop_timer.isActive())
        space()
        self.assertTrue(window.music_stop_timer.isActive())
        # Stop while paused: back to the still, and Space plays from the start
        space()
        self.click(ui.previewButton)
        self.assertFalse(window.playing or window.paused)
        self.assertTrue(window.music_player.source().isEmpty())
        wait_for(lambda: abs(player.position() - window.still_ms) < 80)
        space()
        wait_for(lambda: player.position() < 300)
        window.stop_playback()
        # a text box keeps its space, and on the other pages the key is as it was
        ui.settingsTabs.setCurrentWidget(ui.textTab)
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("")
        ui.captionEdit.setFocus()
        space(ui.captionEdit)
        self.assertEqual((ui.captionEdit.toPlainText(), window.playing), (" ", False))
        self.click(ui.galleryPageButton)
        self.assertFalse(window.space_key.isEnabled())
        self.click(ui.imagesPageButton)
        self.assertFalse(window.space_key.isEnabled())
        self.click(ui.videoPageButton)
        self.assertTrue(window.space_key.isEnabled())
        self.assertEqual(self.boxes, [])

    def test_space_pauses_play_all(self):
        ui, window, player = self.ui, self.window, self.window.player
        a, b, c = self.merge_clips()
        wait_for(lambda: ui.previewButton.isEnabled())
        self.click(ui.playAllButton)
        wait_for(lambda: window.current_key() == b and window.playing and player.position() > 400, 15)
        QTest.keyClick(window.timeline, Qt.Key.Key_Space)
        self.stays()
        self.assertTrue(window.paused and window.playing_all)
        QTest.keyClick(window.timeline, Qt.Key.Key_Space)  # goes on, and then to the next clip
        wait_for(lambda: window.current_key() == c and window.playing and player.position() > 400, 15)
        # an arrow key while paused: one frame on from there
        QTest.keyClick(window.timeline, Qt.Key.Key_Space)
        place = self.stays()
        window.nudge_playhead(1, False)
        self.assertFalse(window.playing or window.paused or window.playing_all)
        self.assertAlmostEqual(window.still_ms, place + 40, delta=15)

    def test_folder_name_ending_and_quality(self):
        self.ui.useLogoCheck.setChecked(False)
        self.add(self.clip(extra=("-vf", "noise=alls=40:allf=t")))
        target = self.dir / "new folder" / "å"
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(target)):
            self.click(self.ui.browseFolderButton)
        self.ui.suffixEdit.clear()
        QTest.keyClicks(self.ui.suffixEdit, "_a/b:c")
        self.assertEqual(self.ui.suffixEdit.text(), "_abc")
        self.assertIn("filename_abc.mp4", self.ui.suffixExample.text())
        sizes = []
        for button in self.window.quality_buttons.values():  # Maximum first
            self.click(button)
            button.click()
            self.export()
            self.assertEqual(self.saved(), [target / "clip_abc.mp4"])
            sizes.append(self.saved()[0].stat().st_size)
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(len(set(sizes)), 4)

    def test_quality_information(self):
        ui = self.ui
        ui.settingsTabs.setCurrentWidget(ui.motionTab)
        self.assertFalse(ui.qualityInfoButton.icon().isNull())
        self.click(ui.qualityInfoButton)
        info = self.window.quality_dialog
        self.assertTrue(info.isVisible() and not info.isModal())  # it can stay open beside the settings
        text = info.qualityInfoText.toPlainText()
        for button in (*self.window.quality_buttons.values(), ui.smooth2xButton, ui.smooth4xButton, ui.smooth60Button):
            self.assertIn(button.text(), text)
        for name, crf in video.QUALITY.items():  # the numbers are the ones used
            self.assertRegex(text, rf"{name} (is )?{crf}\b")
        for crf, rate in ((12, "320k"), (18, "192k")):
            self.assertEqual(video.sound_rate(crf), rate)
            self.assertIn(rate.replace("k", " kbit/s"), text)
        self.click(info.closeButton)
        self.assertFalse(info.isVisible())
        self.click(ui.qualityInfoButton)
        self.assertIs(self.window.quality_dialog, info)
        info.close()

    def test_lossless_merge(self):
        ui, window = self.ui, self.window
        ui.useLogoCheck.setChecked(False)
        silent = ("-an",)  # one clip without sound, and one whose sound is longer than its picture
        for name, sound in (("a.mp4", ()), ("it's b.mp4", silent), ("c.mp4", ("-af", "apad=pad_dur=0.3"))):
            ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=1", "-f", "lavfi", "-i", "sine=d=1", "-pix_fmt", "yuv420p",
                   *sound, self.dir / name)
        files = [self.dir / name for name in ("a.mp4", "it's b.mp4", "c.mp4")]
        self.click(ui.mergeIntoOneButton)
        self.add(*files)
        wait_for(lambda: window.facts_task is None and len(window.clip_facts) == 3)
        seen = []

        def merge(tick=None, button="mergeButton"):
            def answer(dialog):
                seen.append((dialog.losslessCheck.isEnabled(), dialog.losslessCheck.isChecked(), dialog.losslessHint.text()))
                dialog.originalButton.click()
                if tick is not None:
                    dialog.losslessCheck.setChecked(tick)
                getattr(dialog, button).click()
            with patch.object(QDialog, "exec", answer):
                self.export()
            return seen[-1]

        def frames(path):
            out = subprocess.run([video.FFMPEG, "-v", "error", "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"],
                                 capture_output=True, text=True).stdout
            return [line.split(",")[-1].strip() for line in out.splitlines() if not line.startswith("#")]
        possible, ticked, hint = merge(button="cancelButton")
        self.assertEqual((possible, ticked), (False, False))  # it starts with fades
        self.assertIn("Set every transition to Cut.", hint)
        for number in range(2):
            window.set_cut(number, transition="Cut")
        self.assertEqual(merge(button="cancelButton")[:2], (True, False))  # possible, and off until it is chosen
        ui.volumeSlider.setValue(50)  # changed sound is no hindrance
        merge(tick=True)
        self.assertEqual((self.boxes, ui.statusLabel.text()), ([], "Completed"))
        merged = self.saved()[0]
        self.assertEqual(frames(merged), sum(map(frames, files), []))  # every frame is exactly the original's
        facts, info = lossless.facts(merged), video.probe(merged)
        self.assertTrue(facts["even"] and facts["whole"])
        self.assertEqual((facts["frames"], round(info["duration"], 2), info["audio_codec"]), (72, 3.0, "aac"))
        loud = [float(re.search(r"max_volume: (\S+)", subprocess.run(
            [video.FFMPEG, "-hide_banner", "-ss", str(at), "-t", "0.6", "-i", str(merged), "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True).stderr).group(1)) for at in (0.2, 1.2, 2.2)]
        self.assertTrue(loud[1] < -60 < -40 < loud[0] and abs(loud[0] - loud[2]) < 1, loud)  # each clip's own sound, in place
        # the choice is remembered, also past a merge where it isn't possible
        ui.useColorCheck.setChecked(True)
        ui.saturationSlider.setValue(ui.saturationSlider.value() + 20)
        ui.smooth2xButton.click()
        possible, ticked, hint = merge()
        self.assertEqual((possible, ticked), (False, False))
        self.assertIn("Turn off Color and Smooth motion.", hint)
        self.assertNotEqual(frames(self.saved()[0]), frames(files[0]) * 3)
        ui.useColorCheck.setChecked(False)
        ui.smoothOffButton.click()
        self.assertEqual(merge(button="cancelButton")[:2], (True, True))
        window.save_state()
        self.restart()
        self.assertTrue(self.window.merge_lossless)

    def test_why_a_merge_cannot_be_lossless(self):
        def make(name, *extra, size="320x180", rate=24):
            ffmpeg("-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d=1", "-pix_fmt", "yuv420p", *extra, self.dir / name)
            return str(self.dir / name)
        plain, s = make("plain.mp4"), video.Settings(use_logo=False)
        cut, fade = merging.Cut("Cut"), merging.Cut("Fade")

        def why(other, cuts=(cut,), settings=s, span=(None, None)):
            return lossless.problem([(plain, None, None), (other, *span)], cuts, settings)
        self.assertEqual(why(make("same.mp4")), "")
        self.assertEqual(why(plain), "")  # the same clip twice
        self.assertIn("Cut", why(plain, (fade,)))
        self.assertIn("split or trimmed", why(plain, span=(0.2, 0.5)))
        self.assertIn("Turn off Logo.", why(plain, settings=video.Settings()))
        self.assertIn("different sizes: large.mp4 is 640 × 360, and the first clip 320 × 180", why(make("large.mp4", size="640x360")))
        self.assertIn("different frame rates: fast.mp4 has 30", why(make("fast.mp4", rate=30)))
        self.assertIn("not an H.264", why(make("other.mp4", "-c:v", "mpeg4")))
        self.assertIn("same video settings", why(make("settings.mp4", "-crf", "30", "-profile:v", "baseline")))
        self.assertIn("uneven", why(make("uneven.mp4", "-vf", "select='not(eq(n,7))'", "-fps_mode", "vfr")))
        broken = self.dir / "broken.mp4"
        broken.write_bytes(b"no video")
        self.assertIn("broken.mp4 could not be read", why(str(broken)))
        # asked to anyway: said, and nothing is saved
        out = self.dir / "out.mp4"
        with self.assertRaisesRegex(RuntimeError, "without quality loss. Set every transition to Cut."):
            merging.Merger().merge([plain, str(self.dir / "same.mp4")], out, s, merging.MergeOptions(lossless=True))
        self.assertFalse(out.exists())

    def test_maximum_quality(self):
        ui = self.ui
        self.assertTrue(ui.qualityHighButton.isChecked())  # High until another one is picked, and recommended
        self.assertIn("High (Recommended for most users)", ui.qualityHint.text())
        ui.useLogoCheck.setChecked(False)
        for name in ("a.mp4", "b.mp4"):
            ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=3", "-f", "lavfi", "-i", "sine=d=3",
                   "-pix_fmt", "yuv420p", "-crf", "1", "-c:a", "aac", str(self.dir / name))
        self.enterContext(patch.object(kexvyn_app.MainWindow, "ask_where_to_merge", lambda _window, _chosen, _s: ""))
        self.click(ui.mergeIntoOneButton)
        self.add(self.dir / "a.mp4", self.dir / "b.mp4")
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 2)
        ran, run = [], video.Exporter._run
        self.enterContext(patch.object(video.Exporter, "_run",
                                       lambda exporter, cmd, *rest: ran.append(cmd) or run(exporter, cmd, *rest)))
        # how close the brightness is to the original, in the first second: before the clips fade into each other.
        # (Not the color: a transition softens the very sharp color edges of this test picture, at any quality.)
        psnr = {}
        for name, between, sound in (("High", "8", "192k"), ("Maximum", "4", "320k")):
            ran.clear()
            self.window.quality_buttons[name].click()
            self.export()
            self.assertEqual((self.boxes, ui.statusLabel.text()), ([], "Completed"))
            values = [cmd[cmd.index("-crf") + 1] for cmd in ran if "-crf" in cmd]
            self.assertEqual((set(values[:-1]), values[-1]), ({between}, str(video.QUALITY[name])))
            self.assertIn(sound, ran[-1])
            found = subprocess.run([video.FFMPEG, "-hide_banner", "-i", str(self.saved()[0]), "-i", str(self.dir / "a.mp4"),
                                    "-lavfi", "[0:v]trim=end_frame=25[a];[1:v]trim=end_frame=25[b];[a][b]psnr",
                                    "-f", "null", "-"], capture_output=True, text=True)
            psnr[name] = float(re.search(r"PSNR y:([\d.]+)", found.stderr).group(1))
        self.assertGreater(psnr["Maximum"], psnr["High"] + 3)  # decibels
        self.window.save_state()
        self.restart()
        self.assertTrue(self.ui.qualityMaximumButton.isChecked())
        self.assertEqual(self.window.settings().crf, 12)

    def test_unusable_folder_is_explained(self):
        self.ui.useLogoCheck.setChecked(False)
        clip = self.clip()
        self.add(clip)
        for folder in ("videos", str(clip)):
            self.ui.outputFolderEdit.setText(folder)
            self.click(self.ui.startButton)
            self.assertIsNone(self.window.worker)
        self.assertEqual([b.split(":")[0] for b in self.boxes], ["Can't save to this folder"] * 2)

    def test_notes_page(self):
        ui, notes_page = self.ui, self.window.notes
        self.click(ui.notesPageButton)
        self.assertIs(ui.pages.currentWidget(), notes_page.ui)
        folder = self.dir / "notes å"
        notes_page.chosen = str(folder)
        notes_page.shown()
        self.click(notes_page.ui.newNoteButton)
        notes_page.ui.noteTitleEdit.setText("An idea")
        notes_page.ui.noteTitleEdit.textEdited.emit("An idea")
        self.click(ui.videoPageButton)  # leaving the page saves what was typed
        self.assertEqual([n.title for n in notes.load_all(folder)], ["An idea"])
        self.window.save_state()
        self.restart()
        self.assertEqual(self.window.notes.root(), folder)
        # a picture dropped on the page is added to the note
        self.click(self.ui.notesPageButton)
        self.window.drop([str(self.logo)])
        wait_for(lambda: self.window.notes.note is not None and self.window.notes.note.files)
        self.assertEqual(self.window.notes.note.files, [self.logo.name])
        self.assertEqual(self.ui.fileList.count(), 0)  # not added to the Video list

    def test_holding_a_file_over_a_page_button_opens_the_page(self):
        ui, mime = self.ui, QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.logo))])
        enter = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(ui.feedPageButton, enter)
        self.assertTrue(enter.isAccepted())
        self.assertIs(ui.pages.currentWidget(), ui.videoPage)  # not straight away
        wait_for(lambda: ui.pages.currentWidget() is self.window.feed.ui)
        # let go on the Notes & Ideas button: that page opens and the file goes into a new note
        self.window.notes.chosen = str(self.dir / "notes")
        QApplication.sendEvent(ui.notesPageButton, QDragEnterEvent(  # Qt only takes a drop after the drag came in
            QPoint(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        drop = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                          Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(ui.notesPageButton, drop)
        self.assertIs(ui.pages.currentWidget(), self.window.notes.ui)
        wait_for(lambda: self.window.notes.note is not None and self.window.notes.note.files)
        self.assertEqual(self.window.notes.note.files, [self.logo.name])

    def test_text_shape_choice(self):
        ui = self.ui
        ui.useTextCheck.setChecked(True)
        self.assertEqual(ui.textShapeCombo.currentText(), "Bend")  # as before there was a choice
        ui.textBendSlider.setValue(40)
        self.assertEqual(ui.textBendValue.text(), "Arch 40%")
        ui.textShapeCombo.setCurrentText("Wave")
        self.assertEqual(ui.textBendValue.text(), "Up first 40%")
        ui.textBendSlider.setValue(-25)
        self.assertEqual(ui.textBendValue.text(), "Down first 25%")
        ui.textShapeCombo.setCurrentText("3D")
        self.assertEqual(ui.textBendValue.text(), "Depth 25% left")
        ui.textShapeCombo.setCurrentText("Wave")
        self.assertEqual((self.window.settings().text.shape, self.window.settings().text.bend), ("wave", -25))
        self.window.save_state()
        self.restart()
        self.assertEqual(self.ui.textShapeCombo.currentText(), "Wave")  # remembered
        self.assertEqual(self.window.settings().text.shape, "wave")
        # settings saved before there was a Shape choice open as Bend
        self.window.apply_page_state({"text_bend": 30})
        self.assertEqual((self.ui.textShapeCombo.currentText(), self.ui.textBendValue.text()), ("Bend", "Arch 30%"))

    def preset_choices(self):
        combo = self.ui.presetCombo
        return [combo.itemText(i) for i in range(combo.count())]

    def pick_preset_choice(self, text, typed=None, answer=True):
        """Choose an entry of the Preset dropdown, as a click on it does; typed answers the name question."""
        combo = self.ui.presetCombo
        index = self.preset_choices().index(text)
        yes = kexvyn_app.QMessageBox.StandardButton.Yes if answer else kexvyn_app.QMessageBox.StandardButton.No
        with patch.object(kexvyn_app.QInputDialog, "getText", lambda *a, **k: (typed or "", typed is not None)), \
                patch.object(kexvyn_app.QMessageBox, "question", lambda *a: yes):
            combo.setCurrentIndex(index)
            combo.activated.emit(index)

    def test_presets(self):
        ui = self.ui
        self.assertEqual(self.preset_choices(), ["Preset…", "Save current settings as new preset…"])
        self.add_logo()
        ui.sizeSlider.setValue(33)
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("Hello")
        self.pick_preset_choice("Save current settings as new preset…", typed="Instagram + logo")
        self.assertEqual(ui.presetCombo.currentText(), "Instagram + logo")
        self.assertIn("Update “Instagram + logo” with the current settings", self.preset_choices())
        # a second one, with other settings; the same name again is refused
        ui.sizeSlider.setValue(10)
        ui.useLogoCheck.setChecked(False)
        with patch.object(kexvyn_app.QMessageBox, "warning", lambda *a: self.boxes.append(a[2])):
            asked = iter(["instagram + LOGO", "Clean"])
            with patch.object(kexvyn_app.QInputDialog, "getText", lambda *a, **k: (next(asked), True)):
                index = self.preset_choices().index("Save current settings as new preset…")
                ui.presetCombo.activated.emit(index)
        self.assertIn("There is already a preset called “Instagram + logo”.", self.boxes)
        # picking a preset sets every tab from it
        self.pick_preset_choice("Instagram + logo")
        self.assertEqual((ui.sizeSlider.value(), ui.useLogoCheck.isChecked(), ui.captionEdit.toPlainText()),
                         (33, True, "Hello"))
        self.assertEqual(self.window.logo_slots[self.window.logo_slot], str(self.logo))
        self.pick_preset_choice("Clean")
        self.assertEqual((ui.sizeSlider.value(), ui.useLogoCheck.isChecked()), (10, False))
        # update, rename, the Gallery tick and delete
        ui.sizeSlider.setValue(20)
        self.pick_preset_choice("Update “Clean” with the current settings")
        self.pick_preset_choice("Rename “Clean”…", typed="Clean 20")
        self.pick_preset_choice("Quick-Clip adds “Clean 20” clips to the Gallery")
        self.assertEqual(self.window.presets[1]["settings"]["size"], 20)
        self.assertEqual((self.window.presets[1]["name"], self.window.presets[1]["gallery"]), ("Clean 20", True))
        self.window.save_state()
        self.restart()  # remembered
        ui = self.ui
        self.assertEqual(self.preset_choices()[:3], ["Clean 20", "Instagram + logo", "Clean 20"])
        self.pick_preset_choice("Delete “Clean 20”…", answer=False)
        self.assertEqual(len(self.window.presets), 2)
        self.pick_preset_choice("Delete “Clean 20”…")
        self.assertEqual(self.preset_choices(), ["Preset…", "Instagram + logo", "", "Save current settings as new preset…"])
        self.assertEqual(ui.sizeSlider.value(), 20)  # the page's settings stay
        # in Single / Batch and Merge / Edit, which share the settings; the Image page has its own
        self.click(ui.mergeIntoOneButton)
        self.assertTrue(ui.presetCombo.isVisible())
        self.pick_preset_choice("Instagram + logo")
        self.assertEqual(ui.sizeSlider.value(), 33)
        self.click(ui.imagesPageButton)
        self.assertEqual(self.preset_choices(), ["Preset…", "Save current settings as new preset…"])
        self.click(ui.videoPageButton)
        self.click(ui.saveEachButton)
        self.assertTrue(ui.presetCombo.isVisible())
        ui.sizeSlider.setValue(20)
        # a preset from the settings file that can't be used is left out; a setting it lacks stays as it is
        self.window.apply_page_state({"size": 44})
        self.assertEqual(kexvyn_app.presets.tidy([{"name": ""}, "x", {"name": "Old", "settings": {"size": 5}}]),
                         [{"name": "Old", "settings": {"size": 5}, "gallery": False}])
        self.window.use_preset({"name": "Old", "settings": {"size": 5}, "gallery": False})
        self.assertEqual((ui.sizeSlider.value(), ui.captionEdit.toPlainText()), (5, "Hello"))

    def start_with_preset(self, answer):
        """Click Start or Merge. Returns the lines of each window about changed settings, answered with this button."""
        seen = []

        def show(dialog):
            labels = [label.toolTip() or label.text() for label in dialog.changesInside.findChildren(QLabel)]
            seen.append([tuple(labels[i:i + 3]) for i in range(3, len(labels), 3)])
            seen_names.append(dialog.presetLabel.text())
            getattr(dialog, answer).click()
            return dialog.result()
        seen_names = self.preset_names_seen = []
        with patch.object(kexvyn_app.QDialog, "exec", show):
            self.click(self.ui.startButton)
            wait_for(lambda: self.window.worker is None)
        return seen

    def test_start_shows_what_differs_from_the_preset(self):
        ui, new = self.ui, "Save current settings as new preset…"
        self.add(self.clip(seconds=1))
        self.add_logo()
        ui.sizeSlider.setValue(33)
        ui.sizeSlider.setValue(34)  # without a preset nothing is asked
        self.assertEqual(self.start_with_preset("cancelButton"), [])
        self.assertEqual(len(self.saved()), 1)
        self.pick_preset_choice(new, typed="Insta")
        self.assertEqual(self.start_with_preset("cancelButton"), [])  # nothing changed
        # changed: they are listed, and Cancel saves nothing
        ui.sizeSlider.setValue(20)
        self.click(ui.pos_tl)
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("Hello\nyou")
        ui.brightnessSlider.setValue(40)  # Adjust colors is off, so this does nothing
        files = sorted(self.dir.iterdir())
        self.assertEqual(self.start_with_preset("cancelButton"), [[
            ("Logo: Size", "34%", "20%"), ("Logo: Position", "Bottom right", "Top left"),
            ("Text: Add a text box", "Off", "On"), ("Text: Text", "(empty)", "Hello\nyou")]])
        self.assertEqual(self.preset_names_seen, ["Insta"])
        self.assertEqual((sorted(self.dir.glob("*.mp4")), self.saved()), ([f for f in files if f.suffix == ".mp4"], []))
        self.assertEqual(self.window.presets[0]["settings"]["size"], 34)  # the preset stays as it was
        # Continue saves with the settings as they are now
        self.assertEqual(len(self.start_with_preset("continueButton")[0]), 4)
        self.assertEqual(len(self.saved()), 1)
        # the preset picked again after a restart: nothing differs, also with places dragged by hand
        self.window.motions["logo"].set_place("start", (0.25, 0.5))
        self.pick_preset_choice("Update “Insta” with the current settings")
        self.window.save_state()
        self.restart()
        self.assertEqual(self.window.preset_changes(), [])
        self.window.motions["logo"].set_place("start", (0.3, 0.5))
        self.assertEqual(self.window.preset_changes(), [("Logo", "Position", "Dragged to 25%, 50%", "Dragged to 30%, 50%")])

    def test_merge_and_images_show_what_differs_from_the_preset(self):
        ui, new = self.ui, "Save current settings as new preset…"
        ui.useLogoCheck.setChecked(False)
        self.pick_preset_choice(new, typed="Plain")
        self.click(ui.mergeIntoOneButton)
        self.add(self.clip("a.mp4", seconds=1), self.clip("b.mp4", seconds=1))
        ui.qualitySmallButton.click()
        ui.outputFolderEdit.setText(str(self.dir))  # Merge asks where instead
        with patch.object(self.window, "ask_where_to_merge", side_effect=lambda *a: asked.append(a)):
            asked = []
            self.assertEqual(self.start_with_preset("cancelButton"),
                             [[("Quality & Motion: Quality", "High", "Small file")]])
            self.assertEqual(asked, [])
            self.start_with_preset("continueButton")
            self.assertEqual(len(asked), 1)  # and then where to save it, as before
        # the Image page looks at its own preset
        self.click(ui.imagesPageButton)
        ui.useLogoCheck.setChecked(False)
        self.assertEqual(self.window.preset_changes(), [])
        self.pick_preset_choice(new, typed="Web")
        ui.imageSizeCombo.setCurrentIndex(5)
        ui.imageFormatPngButton.click()
        self.assertEqual(self.window.preset_changes(), [("Format & Size", "Format", "Same as original", "PNG"),
                                                        ("Format & Size", "Size", "Keep the size", "1080 px")])

    def test_what_counts_as_a_change_from_a_preset(self):
        ui, changes = self.ui, kexvyn_app.presets.changes
        # every setting a preset holds has a name for the list, so a new setting isn't forgotten
        for page in (ui.videoPageButton, ui.imagesPageButton):
            self.click(page)
            now = self.window.preset_settings()
            self.assertEqual(set(now) - set(kexvyn_app.presets.SETTINGS) - set(kexvyn_app.presets.NOT_COMPARED), set())
            self.assertEqual(changes(json.loads(json.dumps(now)), now), [])
        self.click(ui.videoPageButton)
        now = self.window.preset_settings() | {"music": "C:/a/song.mp3", "use_logo": True}
        # damaged or missing in the preset: not compared, as picking the preset doesn't set it either
        self.assertEqual(changes({"size": "big", "position": None, "opacity": True}, now), [])
        self.assertEqual(changes({"size": 5}, now), [("Logo", "Size", "5%", "18%")])
        # two files with the same name are told apart by their folders
        self.assertEqual(changes({"music": "C:/b/song.mp3"}, now), [("Audio", "Added audio", "C:/b/song.mp3", "C:/a/song.mp3")])
        # a preset from before there were shapes
        self.assertEqual(changes({"size": 18}, now | {"use_text": True, "text_shape": "wave"}),
                         [("Text", "Shape", "Bend", "Wave")])
        # audio set to start later than a short clip lasts isn't a change the user made
        self.window.presets = [{"name": "Late", "settings": {"music_start": 9999, "music_length": 9999}, "gallery": False}]
        self.window.preset_name = "Late"
        self.window.music_file = "C:/a/song.mp3"
        ui.musicStartSlider.setValue(ui.musicStartSlider.maximum())
        self.assertEqual(self.window.preset_changes(), [])

    def test_image_presets(self):
        """The Image page has presets of its own, and the Video page's stay exactly as they were."""
        ui, new = self.ui, "Save current settings as new preset…"
        ui.sizeSlider.setValue(33)
        self.pick_preset_choice(new, typed="Web")
        before = json.dumps(self.window.presets)
        self.assertNotIn("image_size", self.window.presets[0]["settings"])
        self.click(ui.imagesPageButton)
        self.assertTrue(ui.presetCombo.isVisible())
        self.assertIn("The Video page has its own", ui.presetCombo.toolTip())
        ui.sizeSlider.setValue(12)
        ui.imageSizeCombo.setCurrentIndex(2)
        ui.imageFormatPngButton.click()
        ui.metadataRemoveButton.click()
        self.pick_preset_choice(new, typed="Web")  # the same name as one of the Video page's
        kept = self.window.image_presets[0]["settings"]
        self.assertEqual((kept["size"], kept["image_format"]), (12, "PNG"))
        for name in ("volume", "music", "smooth", "quality", "merge_cuts"):
            self.assertNotIn(name, kept)
        self.assertFalse([text for text in self.preset_choices() if "Quick-Clip" in text])
        # other settings, and back with the preset
        ui.sizeSlider.setValue(50)
        ui.imageSizeCombo.setCurrentIndex(0)
        ui.imageFormatJpegButton.click()
        ui.metadataKeepButton.click()
        ui.presetCombo.activated.emit(1)  # “Web” in the list; row 0 only shows the name
        self.assertEqual((ui.sizeSlider.value(), ui.imageSizeCombo.currentIndex(), ui.imageFormatPngButton.isChecked(),
                          ui.metadataRemoveButton.isChecked()), (12, 2, True, True))
        # each page shows its own
        self.click(ui.videoPageButton)
        self.assertEqual((ui.presetCombo.currentText(), ui.sizeSlider.value()), ("Web", 33))
        self.assertIn("Quick-Clip adds “Web” clips to the Gallery", self.preset_choices())
        self.assertNotIn("The Video page has its own", ui.presetCombo.toolTip())
        self.click(ui.imagesPageButton)
        self.pick_preset_choice("Rename “Web”…", typed="Small PNG")
        ui.sizeSlider.setValue(14)
        self.pick_preset_choice("Update “Small PNG” with the current settings")
        self.window.metadata_start = "Keep"  # a chosen preset keeps its own choice (Remove all) at the next start
        self.click(ui.videoPageButton)
        self.restart()  # remembered
        ui = self.ui
        self.assertEqual(json.dumps(self.window.presets), before)
        self.click(ui.imagesPageButton)
        self.assertEqual(self.preset_choices()[:2], ["Small PNG", "Small PNG"])
        self.assertEqual(self.window.image_presets[0]["settings"]["size"], 14)
        self.assertTrue(ui.metadataRemoveButton.isChecked())
        self.pick_preset_choice("Delete “Small PNG”…")
        self.assertEqual(self.preset_choices(), ["Preset…", new])
        self.assertEqual(json.dumps(self.window.presets), before)

    def test_settings_survive_a_restart(self):
        self.add_logo()
        ui = self.ui
        for slider, value in ((ui.sizeSlider, 33), (ui.marginSlider, 55), (ui.opacitySlider, 60), (ui.volumeSlider, 140)):
            slider.setValue(value)
        self.click(ui.pos_tl)
        ui.qualitySmallButton.click()
        ui.muteCheck.setChecked(True)
        ui.suffixEdit.setText("_å")
        ui.outputFolderEdit.setText(str(self.dir))
        ui.resize(1100, 760)  # taller than the smallest the window allows: on Mac and Linux, with larger fonts, that is about 704
        before = self.window.settings()
        self.restart()
        after = self.window.settings()
        self.assertTrue(Path(after.logo).is_file())
        self.assertEqual(replace(after, logo=""), replace(before, logo=""))
        self.assertEqual((after.size_pct, after.motion.position, after.suffix, after.crf), (33, "tl", "_å", 26))
        self.assertEqual(self.ui.logoLabel.text(), self.logo.name)
        self.assertEqual((self.ui.width(), self.ui.height()), (1100, 760))
        self.click(self.ui.deleteLogoButton)
        self.ui.useLogoCheck.setChecked(False)
        self.restart()
        self.assertEqual(self.window.settings().logo, "")
        self.assertFalse(self.window.settings().use_logo)

    def test_settings_are_saved_without_closing(self):
        self.ui.sizeSlider.setValue(44)
        wait_for(lambda: (kexvyn_app.state.read(self.state_file) or {}).get("size") == 44, 5)

    def test_missing_logo_comes_back_when_the_file_does(self):
        self.add_logo()
        away = self.logo.rename(self.dir / "away.png")
        self.restart()
        self.assertIn("not found", self.ui.logoLabel.text())
        self.add(self.clip())
        self.click(self.ui.startButton)
        self.assertIn("Load a logo", self.boxes[0])
        away.rename(self.logo)
        self.restart()
        self.assertEqual(self.ui.logoLabel.text(), self.logo.name)

    def test_damaged_settings_come_back_from_the_backup(self):
        backup, size = Path(f"{self.state_file}.bak"), self.ui.sizeSlider
        size.setValue(33)
        self.restart()
        self.assertEqual((self.ui.sizeSlider.value(), self.window.settings_damaged), (33, ""))
        kept = backup.read_text(encoding="utf-8")
        self.assertEqual(json.loads(kept)["size"], 33)
        self.ui.sizeSlider.setValue(44)
        self.window.save_state()
        self.assertEqual(backup.read_text(encoding="utf-8"), kept)  # only at a start
        for damaged in (b"", b"\0" * 500, self.state_file.read_bytes()[:200], b"[1, 2]", b"\xff\xfe{"):
            self.window.shut_down()
            self.ui.close()
            self.state_file.write_bytes(damaged)
            self.open_window()
            self.assertEqual(self.ui.sizeSlider.value(), 33, damaged[:9])
            self.assertIn("its backup from", self.window.settings_damaged)
            self.assertEqual(self.state_file.with_suffix(".damaged.json").read_bytes(), damaged)
            self.assertEqual(backup.read_text(encoding="utf-8"), kept)
        self.restart()  # the next time all is well
        self.assertEqual((self.ui.sizeSlider.value(), self.window.settings_damaged), (33, ""))
        # both damaged, and no file: Kexvyn still starts
        self.window.shut_down()
        self.ui.close()
        backup.write_text("{", encoding="utf-8")
        self.state_file.write_text("{", encoding="utf-8")
        self.open_window()
        self.assertNotEqual(self.ui.sizeSlider.value(), 33)
        self.assertIn("no backup", self.window.settings_damaged)
        self.restart()
        self.window.shut_down()
        self.ui.close()
        self.state_file.unlink()
        self.assertTrue(backup.exists())
        self.open_window()  # to begin again, some delete the file
        self.assertEqual(self.window.settings_damaged, "")

    def test_settings_that_cannot_be_used_come_back_from_the_backup(self):
        """The file can be read, but a value in it is of a kind that stops the start."""
        backup, size = Path(f"{self.state_file}.bak"), self.ui.sizeSlider
        size.setValue(33)
        self.restart()
        kept, log = backup.read_text(encoding="utf-8"), []
        self.enterContext(patch.object(kexvyn_app.error_log, "write", log.append))
        for wrong in ({"last_page": {"x": 1}}, {"last_page": [None]}, {"share_thumbnail_kind": {"x": 1}}):
            with self.subTest(wrong):
                self.window.shut_down()
                self.ui.close()
                bad = json.dumps(json.loads(kept) | {"size": 44} | wrong)
                self.state_file.write_text(bad, encoding="utf-8")
                self.open_window()
                self.assertEqual(self.ui.sizeSlider.value(), 33)
                self.assertIn("its backup from", self.window.settings_damaged)
                self.assertEqual(backup.read_text(encoding="utf-8"), kept)  # the bad file didn't take its place
                self.assertEqual(self.state_file.with_suffix(".damaged.json").read_text(encoding="utf-8"), bad)
                self.assertTrue(any("Traceback" in text for text in log))
        # the backup can't be used either: the first settings
        self.window.shut_down()
        self.ui.close()
        backup.write_text(bad, encoding="utf-8")
        self.state_file.write_text(bad, encoding="utf-8")
        self.open_window()
        self.assertIn("no backup that can be used", self.window.settings_damaged)
        self.restart()  # and the next time all is well
        self.assertEqual(self.window.settings_damaged, "")

    def test_damaged_settings_fall_back_to_defaults(self):
        defaults = self.window.settings()
        for text in ("{", "[]", "", '{"size": "big", "volume": null, "position": 4, "use_logo": 1, "quality": [], "end": [2, "x"], "area": [0, 0, NaN, 1], "move": 3, "text_color": "red", "caption": 5, "text_font": "No such font", "text_position": [1], "finish": {},'
                                    ' "suffix": "a/b", "folder": 3, "logo": false, "logo_slots": [1], "logo_slot": 9, "window": "\u00e5"}'):
            with self.subTest(text):
                self.window.shut_down()
                self.state_file.write_text(text, encoding="utf-8")
                self.open_window()
                self.assertEqual(self.window.settings(), defaults)

    def red_box(self, image):
        """Edges of the red logo on the blue video."""
        found = [(x, y) for y in range(0, image.height()) for x in range(0, image.width())
                 if (c := image.pixelColor(x, y)).red() > 128 and c.blue() < 128]
        xs, ys = [p[0] for p in found], [p[1] for p in found]
        return min(xs), min(ys), max(xs) + 1, max(ys) + 1

    def frames(self, path, numbers):
        pattern = self.dir / "f%d.png"
        ffmpeg("-i", path, "-vf", "select=" + "+".join(f"eq(n\\,{n})" for n in numbers), "-fps_mode", "passthrough", pattern)
        return [QImage(str(self.dir / f"f{i + 1}.png")) for i in range(len(numbers))]

    def preview_image(self, time):
        """What the preview draws, at the size of the video."""
        preview = self.ui.preview
        blue = QImage(320, 180, QImage.Format.Format_RGB32)
        blue.fill(QColor("#0000ff"))
        preview.set_frame(blue, time)
        shot = preview.grab(preview.video_rect().toRect()).toImage()
        return shot.scaled(320, 180, mode=Qt.TransformationMode.SmoothTransformation)

    def test_every_movement_matches_between_preview_and_export(self):
        self.add(self.clip(size="320x180", seconds=3))
        self.add_logo()
        wait_for(lambda: not self.ui.preview.frame.isNull())
        self.window.motions["logo"].set_area((0.1, 0.2, 0.6, 0.7))
        numbers = (0, 10, 25, 50, 74)
        for move in video.MOVES:
            for angle in (0, 30):
                with self.subTest(move=move, angle=angle):
                    self.window.motions["logo"].set_move(move)
                    self.ui.angleSlider.setValue(angle)
                    self.export()
                    self.assertEqual(self.boxes, [])
                    boxes = []
                    for number, image in zip(numbers, self.frames(self.saved()[0], numbers)):
                        exported, shown = self.red_box(image), self.red_box(self.preview_image(number / 25))
                        boxes.append(exported)
                        for a, b in zip(exported, shown):
                            self.assertAlmostEqual(a, b, delta=3, msg=f"frame {number}: {exported} {shown}")
                    # moved: by more than the 1 pixel the encoder may blur an edge by
                    spread = max(max(box[i] for box in boxes) - min(box[i] for box in boxes) for i in range(4))
                    self.assertEqual(spread > 1, move != "Still", boxes)

    def test_slide2_fades_between_the_two_logos(self):
        self.add(self.clip(size="320x180", seconds=3))
        self.add_logo()
        self.window.motions["logo"].set_move("Slide2")
        self.export()
        image, = self.frames(self.saved()[0], [37])  # the middle of the cross-fade
        tracks = video.logo_layer(self.window.settings(), 320, 180).tracks(3)
        self.assertEqual(len(tracks), 2)
        _x, _y, w, h = video.logo_layer(self.window.settings(), 320, 180).box()
        for track in tracks:
            x, y, visible = track.at(37 / 25)
            self.assertAlmostEqual(visible, 0.5, delta=0.1)
            color = image.pixelColor(round(x + w / 2), round(y + h / 2))
            self.assertTrue(60 < color.red() < 200 and 60 < color.blue() < 200, color.name())

    def test_no_movement_makes_the_saved_video_longer(self):
        src, out = self.clip(size="320x180", seconds=2), self.dir / "out.mp4"
        frames = len(self.all_times(src))
        for move in video.MOVES:
            motion = video.Motion(move=move)
            for name, settings in (
                    ("logo", video.Settings(logo=str(self.logo), logo_dims=(200, 100), motion=motion)),
                    ("text", video.Settings(use_logo=False, use_text=True, text=TextStyle(caption="HELLO"), text_motion=motion)),
                    ("both", video.Settings(logo=str(self.logo), logo_dims=(200, 100), motion=motion, use_text=True,
                                            text=TextStyle(caption="HELLO"), text_motion=motion))):
                with self.subTest(move=move, layer=name):
                    video.Exporter().export(src, out, settings)
                    self.assertEqual(len(self.all_times(out)), frames)
                    self.assertAlmostEqual(video.probe(out)["duration"], video.probe(src)["duration"], delta=0.05)

    def all_times(self, path):
        """When each picture of the video is shown, in seconds."""
        found = subprocess.run([video.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                                "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True).stdout
        return sorted(float(line.strip(",")) for line in found.split())

    def moving_logo(self, name):
        """Red, green and blue, each for 0.2 seconds. A WebP or a GIF file."""
        if name.endswith(".webp"):
            (self.dir / name).write_bytes(MOVING_WEBP)
            return self.dir / name
        for number, color in enumerate(("#ff0000", "#00ff00", "#0000ff")):
            image = QImage(200, 100, QImage.Format.Format_ARGB32)
            image.fill(QColor(color))
            image.save(str(self.dir / f"part{number}.png"))
        ffmpeg("-framerate", "5", "-i", str(self.dir / "part%d.png"), str(self.dir / name))
        return self.dir / name

    def colour_of(self, color):
        return max(("red", color.red()), ("green", color.green()), ("blue", color.blue()), key=lambda found: found[1])[0]

    def test_an_animated_logo_moves_in_the_preview_and_the_saved_video(self):
        ui, window, preview = self.ui, self.window, self.ui.preview
        grey = self.dir / "grey.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=#404040:s=320x180:r=25:d=2", "-pix_fmt", "yuv420p", str(grey))
        self.add(grey)
        for name in ("moving å.webp", "moving.gif"):
            self.logo = self.moving_logo(name)
            self.add_logo()
            self.click(ui.pos_c)
            wait_for(lambda: preview.logo_film is not None)
            self.assertEqual((len(preview.logo_film.images), preview.logo_film.ends), (3, [200, 400, 600]))
            for angle, move in ((0, "Still"), (90, "Still"), (0, "Slide2")):
                with self.subTest(name=name, angle=angle, move=move):
                    ui.angleSlider.setValue(angle)
                    window.motions["logo"].set_move(move)
                    self.export()
                    self.assertEqual((self.boxes, ui.statusLabel.text()), ([], "Completed"))
                    out = self.saved()[0]
                    self.assertAlmostEqual(video.probe(out)["duration"], 2, delta=0.05)
                    if move != "Still":  # it only has to work together with fading
                        continue
                    numbers = [2, 7, 12, 17, 27, 47]  # it plays more than three times in the 2 seconds
                    colors = ["red", "green", "blue", "red", "blue", "blue"]
                    colors[4:] = [("red", "green", "blue")[int(n / 25 / 0.2) % 3] for n in numbers[4:]]
                    images = self.frames(out, numbers)
                    self.assertEqual([self.colour_of(image.pixelColor(160, 90)) for image in images], colors)
                    self.assertEqual([self.colour_of(preview.logo_film.at(n / 25).pixelColor(9, 9)) for n in numbers], colors)
                    self.assertEqual(self.colour_of(self.preview_image(7 / 25).pixelColor(160, 90)), "green")
                    # stopped: the first picture
                    self.assertEqual(self.colour_of(self.preview_image(None).pixelColor(160, 90)), "red")
            ui.angleSlider.setValue(0)
            window.motions["logo"].set_move("Still")
        # one that doesn't move is used as before, also a GIF with one picture
        self.logo = self.dir / "one.gif"
        ffmpeg("-i", str(self.dir / "part1.png"), str(self.logo))
        self.add_logo()
        self.assertEqual((window.settings().logo_film, preview.logo_film), ("", None))
        self.assertIsNone(preview.logo_film)
        self.click(ui.undoLogoButton)
        wait_for(lambda: preview.logo_film is not None)
        ui.useLogoCheck.setChecked(False)  # not wanted: its pictures don't take memory
        self.assertIsNone(preview.logo_film)

    def test_an_animated_logo_goes_on_through_a_merged_video(self):
        for name in ("one.mp4", "two.mp4"):
            ffmpeg("-f", "lavfi", "-i", "color=#404040:s=320x180:r=25:d=2", "-pix_fmt", "yuv420p", str(self.dir / name))
        self.enterContext(patch.object(kexvyn_app.MainWindow, "ask_where_to_merge", lambda _window, _chosen, _s: ""))
        self.click(self.ui.mergeIntoOneButton)
        self.add(self.dir / "one.mp4", self.dir / "two.mp4")
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 2)
        self.window.pick_transition("Cut")
        self.logo = self.moving_logo("moving.webp")
        self.add_logo()
        self.click(self.ui.pos_c)
        self.export()
        self.assertEqual((self.boxes, self.ui.statusLabel.text()), ([], "Completed"))
        out = self.saved()[0]
        self.assertAlmostEqual(video.probe(out)["duration"], 4, delta=0.1)
        numbers = [2, 47, 62, 92]
        self.assertEqual([self.colour_of(image.pixelColor(160, 90)) for image in self.frames(out, numbers)],
                         [("red", "green", "blue")[int(n / 25 / 0.2) % 3] for n in numbers])

    def test_an_animated_logo_on_a_picture_is_its_first_picture(self):
        self.logo = self.moving_logo("moving.webp")
        self.add_logo()
        picture = self.dir / "sky.png"
        image = QImage(320, 180, QImage.Format.Format_RGB32)
        image.fill(QColor("#404040"))
        image.save(str(picture))
        self.click(self.ui.imagesPageButton)
        self.ui.useLogoCheck.setChecked(True)
        self.click(self.ui.pos_c)
        self.assertIsNone(self.ui.preview.logo_film)
        self.add(picture)
        self.export()
        self.assertEqual((self.boxes, self.ui.statusLabel.text()), ([], "Completed"))
        self.assertEqual(self.colour_of(QImage(str(self.saved()[0])).pixelColor(160, 90)), "red")

    def test_animated_logos_with_odd_times_and_sizes(self):
        first, long = QImage(5, 3, QImage.Format.Format_ARGB32), QImage(5, 3, QImage.Format.Format_ARGB32)
        first.fill(QColor(255, 0, 0, 100))
        long.fill(QColor("#00ff00"))
        with patch.object(moving_logo, "pictures", lambda _path: iter([(first, 40), (long, 200)])):
            self.assertEqual(moving_logo.rate_of("x"), 25)
            given = list(moving_logo.frames("x", 25, 9))
            self.assertEqual((len(given), given[0][:4], given[1][:4], given[5]), (6, bytes([0, 0, 255, 100]), bytes([0, 255, 0, 255]), given[1]))
            self.assertEqual(len(given[0]), 5 * 3 * 4)
            self.assertEqual(len(list(moving_logo.frames("x", 25, 0.1))), 2)  # a short video needs only the start
            film = moving_logo.Film("x")
            self.assertEqual([film.at(t).pixelColor(0, 0).alpha() for t in (0, 0.03, 0.05, 0.23, 0.25)], [100, 100, 255, 255, 100])
            with patch.object(moving_logo, "ROOM", 1):  # a very large one: smaller pictures, never none
                self.assertGreaterEqual(moving_logo.Film("x").images[0].width(), 1)
            self.assertEqual(moving_logo.Film("x", lambda: True).images, [])
        # cancelled while it is prepared
        exporter = video.Exporter()
        exporter.cancel()
        moving = self.moving_logo("moving.gif")
        with self.assertRaises(video.Cancelled):
            exporter._logo_film(video.Settings(logo_film=str(moving), logo_dims=(200, 100)), 2, self.dir)

    def test_rotation_turns_clockwise_and_keeps_the_size(self):
        half = QImage(str(self.logo))
        for x in range(100, 200):
            for y in range(100):
                half.setPixelColor(x, y, QColor("#00ff00"))
        half.save(str(self.logo))
        self.add(self.clip(size="320x180"))
        self.add_logo()
        self.click(self.ui.pos_c)
        self.ui.angleSlider.setValue(90)
        self.export()
        x, y, w, h = video.logo_layer(self.window.settings(), 320, 180).box()
        self.assertEqual((w, h), (29, 58))  # 58x29 before it was turned
        for image in (self.frames(self.saved()[0], [0])[0], self.preview_image(0)):
            top, bottom = image.pixelColor(x + w // 2, y + 8), image.pixelColor(x + w // 2, y + h - 8)
            self.assertGreater(top.red(), top.green() + 100)
            self.assertGreater(bottom.green(), bottom.red() + 100)

    def test_the_logo_and_the_text_turn_around_their_middle(self):
        picture = self.dir / "sky.png"
        blue = QImage(640, 360, QImage.Format.Format_RGB32)
        blue.fill(QColor("#0000ff"))
        blue.save(str(picture))
        ui, preview = self.ui, self.ui.preview
        for page, file in (("video", self.clip(size="640x360")), ("image", picture)):
            self.click(ui.videoPageButton if page == "video" else ui.imagesPageButton)
            self.add(file)
            self.add_logo()
            ui.useTextCheck.setChecked(True)
            ui.captionEdit.setPlainText("Hi")
            wait_for(lambda: not preview.frame.isNull() and preview.video_size == (640, 360))
            for name, slider in (("logo", ui.angleSlider), ("text", ui.textAngleSlider)):
                for where in ("tl", "br", "c", (0.3, 0.4)):
                    self.window.motions[name].set_place("start", where)
                    slider.setValue(0)
                    x, y, w, h = preview.layers()[name].box()
                    for angle in (-180, -90, -35, 20, 90, 145):
                        slider.setValue(angle)
                        x2, y2, w2, h2 = preview.layers()[name].box()
                        for a, b in ((x + w / 2, x2 + w2 / 2), (y + h / 2, y2 + h2 / 2)):
                            self.assertAlmostEqual(a, b, delta=1, msg=(page, name, where, angle))
                slider.setValue(0)
        # a logo close to the corner that hangs outside once it is turned: the saved picture is as the preview
        ui.useTextCheck.setChecked(False)
        ui.marginSlider.setValue(0)
        self.window.motions["logo"].set_place("start", "tl")
        ui.angleSlider.setValue(90)
        x, y, w, h = preview.layers()["logo"].box()
        self.assertLess(y, 0)
        self.export()
        self.assertEqual(self.boxes, [])
        saved = QImage(str(next(path for path in self.dir.rglob("sky_*.png"))))
        self.assertEqual((saved.width(), saved.height()), (640, 360))
        for a, b in zip(self.red_box(saved), (x, 0, x + w, y + h)):
            self.assertAlmostEqual(a, b, delta=2, msg=(self.red_box(saved), (x, y, w, h)))

    def drag_preview(self, start, end):
        preview = self.ui.preview
        left = Qt.MouseButton.LeftButton
        QTest.mousePress(preview, left, pos=start.toPoint())
        for step in (0.5, 1):
            pos = start + (end - start) * step
            event = QMouseEvent(QEvent.Type.MouseMove, pos, preview.mapToGlobal(pos), Qt.MouseButton.NoButton,
                                left, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(preview, event)
        QTest.mouseRelease(preview, left, pos=end.toPoint())

    def test_logos_can_be_dragged(self):
        self.add_logo()
        preview = self.ui.preview
        self.window.motions["logo"].set_move("Slide")
        target = preview.video_rect().center()
        self.drag_preview(preview.places("logo")["end"].center(), target)
        self.assertEqual(self.window.settings().motion.position, "br")
        self.assertIsInstance(self.window.settings().motion.end, tuple)
        self.assertLess((preview.places("logo")["end"].center() - target).manhattanLength(), 3)
        self.assertTrue(self.ui.placeEndButton.isChecked())
        self.assertFalse(any(self.window.motions["logo"].positions[c].isChecked() for c in kexvyn_app.POSITIONS))
        self.drag_preview(preview.places("logo")["end"].center(), target + QPointF(5000, 5000))
        self.assertTrue(preview.video_rect().adjusted(-1, -1, 1, 1).contains(preview.places("logo")["end"]))
        before = self.window.settings()
        self.restart()
        self.assertEqual(replace(self.window.settings(), logo=""), replace(before, logo=""))
        self.click(self.ui.placeEndButton)
        self.click(self.ui.pos_tc)
        self.assertEqual(self.window.settings().motion.end, "tc")

    def test_bounce_area_can_be_resized_and_moved(self):
        self.add_logo()
        preview = self.ui.preview
        self.window.motions["logo"].set_move("Bounce")
        self.assertFalse(self.ui.positionPicker.isEnabled())
        center = preview.video_rect().center()
        self.drag_preview(preview.area_rect("logo").bottomRight() - QPointF(3, 3), center)
        for value, expected in zip(self.window.motions["logo"].area, (0, 0, 0.5, 0.5)):
            self.assertAlmostEqual(value, expected, delta=0.01)
        self.drag_preview(preview.area_rect("logo").center(), center)
        for value, expected in zip(self.window.motions["logo"].area, (0.25, 0.25, 0.5, 0.5)):
            self.assertAlmostEqual(value, expected, delta=0.01)

    def add_text(self, caption="HELLO", color="#ff0000", box_color="#ff0000"):
        self.ui.useLogoCheck.setChecked(False)
        self.ui.useTextCheck.setChecked(True)
        self.ui.captionEdit.setPlainText(caption)
        for button, value in ((self.ui.textColorButton, color), (self.ui.boxColorButton, box_color)):
            with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *a, v=value: QColor(v)):
                self.click(button)

    def test_text_matches_between_preview_and_export(self):
        self.add(self.clip(size="320x180", seconds=3))
        self.ui.settingsTabs.setCurrentWidget(self.ui.textTab)
        self.add_text()
        wait_for(lambda: not self.ui.preview.frame.isNull())
        text = self.window.motions["text"]
        text.set_area((0.1, 0.2, 0.8, 0.7))
        numbers = (0, 25, 50, 74)
        for move in text.moves:
            for angle in (0, -40):
                with self.subTest(move=move, angle=angle):
                    text.set_move(move)
                    self.ui.textAngleSlider.setValue(angle)
                    self.export()
                    self.assertEqual(self.boxes, [])
                    boxes = []
                    for number, image in zip(numbers, self.frames(self.saved()[0], numbers)):
                        exported, shown = self.red_box(image), self.red_box(self.preview_image(number / 25))
                        boxes.append(exported)
                        for a, b in zip(exported, shown):
                            self.assertAlmostEqual(a, b, delta=3, msg=f"frame {number}: {exported} {shown}")
                    # moved: by more than the 1 pixel the encoder may blur an edge by
                    spread = max(max(box[i] for box in boxes) - min(box[i] for box in boxes) for i in range(4))
                    self.assertEqual(spread > 1, move != "Still", boxes)

    def test_text_shapes_match_between_preview_and_export(self):
        self.add(self.clip(size="320x180", seconds=1))
        self.ui.settingsTabs.setCurrentWidget(self.ui.textTab)
        self.add_text()
        wait_for(lambda: not self.ui.preview.frame.isNull())
        self.ui.textBendSlider.setValue(80)
        for shape in ("Bend", "Wave", "3D"):
            with self.subTest(shape=shape):
                self.ui.textShapeCombo.setCurrentText(shape)
                self.export()
                self.assertEqual(self.boxes, [])
                image, = self.frames(self.saved()[0], [5])
                exported, shown = self.red_box(image), self.red_box(self.preview_image(0.2))
                for a, b in zip(exported, shown):
                    self.assertAlmostEqual(a, b, delta=3, msg=f"{exported} {shown}")

    def test_text_effects_match_between_preview_and_export(self):
        self.add(self.clip(size="320x180", seconds=3))
        self.ui.settingsTabs.setCurrentWidget(self.ui.textTab)
        self.add_text()
        wait_for(lambda: not self.ui.preview.frame.isNull())
        ui, text = self.ui, self.window.motions["text"]
        self.assertFalse(ui.textEffectSlider.isEnabled())  # None: no length

        def red(image):
            return image.pixelColor(*middle).red()
        ui.textEffectSlider.setValue(10)
        text.set_place("start", "c")
        middle = (160, 80)  # on the red box, above or below the letters, which are red too
        numbers = (0, 5, 12, 40, 62, 74)
        for effect, faded in (("Fade in", (0, 1, 2)), ("Fade in and out", (0, 1, 2, 4, 5))):
            with self.subTest(effect=effect):
                ui.textEffectCombo.setCurrentText(effect)
                self.assertTrue(ui.textEffectSlider.isEnabled())
                self.export()
                self.assertEqual(self.boxes, [])
                for at, (number, image) in enumerate(zip(numbers, self.frames(self.saved()[0], numbers))):
                    saved, shown = red(image), red(self.preview_image(number / 25))
                    self.assertAlmostEqual(saved, shown, delta=22, msg=f"frame {number}")
                    self.assertEqual(shown < 215, at in faded, f"frame {number}: {shown}")
        ui.textEffectCombo.setCurrentText("Slide in")
        for place in ("bc", "tc", "ml", "mr"):
            for move in ("Still", "Drift"):
                with self.subTest(place=place, move=move):
                    text.set_place("start", place)
                    text.set_move(move)
                    self.export()
                    self.assertEqual(self.boxes, [])
                    first, *others = self.frames(self.saved()[0], (0, 8, 15, 40))
                    for image in (first, self.preview_image(0)):  # all of it is outside
                        self.assertRaises(ValueError, self.red_box, image)
                    for number, image in zip((8, 15, 40), others):
                        for a, b in zip(self.red_box(image), self.red_box(self.preview_image(number / 25))):
                            self.assertAlmostEqual(a, b, delta=3)

    def test_text_effect_choice(self):
        ui = self.ui
        ui.useTextCheck.setChecked(True)
        self.assertEqual(self.window.settings().text_effect, "none")  # as before there were effects
        ui.textEffectCombo.setCurrentText("Slide in")
        ui.textEffectSlider.setValue(25)
        self.assertEqual(ui.textEffectValue.text(), "2.5 s")
        state = self.window.page_state()
        self.window.save_state()
        self.restart()
        settings = self.window.settings()
        self.assertEqual((settings.text_effect, settings.text_effect_seconds), ("slide_in", 2.5))  # remembered
        # a preset or project from before there were effects, or from a newer Kexvyn with others
        self.window.apply_page_state({name: value for name, value in state.items() if not name.startswith("text_effect")})
        self.assertEqual(self.window.settings().text_effect, "none")
        self.window.apply_page_state(state)
        self.assertEqual(self.window.settings().text_effect, "slide_in")
        self.window.apply_page_state(state | {"text_effect": "sparkle"})
        self.assertEqual(self.window.settings().text_effect, "none")
        self.click(self.ui.imagesPageButton)
        self.assertTrue(self.ui.textEffectPicker.isHidden())  # a picture has no beginning or end

    def test_a_long_effect_fits_a_short_clip(self):
        motion = kexvyn_app.video.Motion(position="bc")
        for effect in kexvyn_app.video.EFFECTS:
            layer = kexvyn_app.video.Layer(320, 180, 100, 40, motion, 9, effect=effect, effect_seconds=5.0)
            track, = layer.tracks(1.0)
            self.assertEqual(track.at(0.5)[2], 0.5 if effect == "fade_in" else 1.0)
            self.assertEqual(layer.tracks(0.0), layer.moves(0.0))  # a picture

    def test_the_text_follows_the_merged_video_in_the_preview(self):
        self.add(self.clip("one.mp4", seconds=2), self.clip("two.mp4", seconds=2))
        self.click(self.ui.mergeIntoOneButton)
        window = self.window
        wait_for(lambda: abs(window.merged_length - 3) < 0.1)  # both lengths are read; the transition takes 1 s
        self.assertAlmostEqual(window.finished_time(0.5)[0], 0.5, delta=0.01)
        self.ui.fileList.setCurrentRow(1)
        start = window.clip_starts[window.current_key()]
        self.assertAlmostEqual(start, 1, delta=0.1)
        time, length = window.finished_time(0.5)
        self.assertAlmostEqual(time, start + 0.5, delta=0.01)
        self.assertAlmostEqual(length, start + 2, delta=0.1)  # so nothing fades in again in the second clip

    def test_text_is_drawn_over_the_logo(self):
        self.add(self.clip(size="320x180"))
        self.add_logo()
        self.add_text(color="#00ff00", box_color="#00ff00")
        self.ui.useLogoCheck.setChecked(True)
        self.ui.sizeSlider.setValue(80)
        self.click(self.ui.pos_c)
        self.window.motions["text"].set_place("start", "c")
        self.export()
        image, = self.frames(self.saved()[0], [5])
        self.assertGreater(image.pixelColor(160, 90).green(), 150)
        self.assertGreater(image.pixelColor(160, 60).red(), 150)

    def test_text_wraps_inside_the_video(self):
        style = TextStyle(caption="one two three four five\n\n" + "W" * 200, size_pct=14, box_pct=20)
        for size in ((320, 180), (180, 320), (1920, 1080)):
            self.assertLessEqual(render(style, *size).width(), size[0] + 1)
        short = render(TextStyle(caption="å"), 1920, 1080)
        self.assertEqual(short.width(), round(1920 * 0.4) + 1)
        self.assertGreater(render(TextStyle(caption="å\nå"), 1920, 1080).height(), short.height())
        lines = wrap("aa bb cc\n\ndddddddd", len, 5)
        self.assertEqual(lines, ["aa bb", "cc", "", "ddddd", "ddd"])

    def test_space_inside_the_text_box(self):
        # Box size sets the whole width, so the space only widens a box whose word is wider than that
        word = TextStyle(caption="Hello", box_pct=10)
        tight, roomy = render(replace(word, padding_pct=0), 640, 1080), render(replace(word, padding_pct=150), 640, 1080)
        letters = round(1080 * word.size_pct / 100)
        self.assertEqual(roomy.width() - tight.width(), 2 * round(letters * 1.5))
        self.assertGreater(roomy.height(), tight.height())
        self.add_text()
        self.ui.textPaddingSlider.setValue(120)
        self.assertEqual(self.window.settings().text.padding_pct, 120)
        self.assertEqual(self.ui.textPaddingValue.text(), "120% of text size")

    def test_distance_from_edge_is_greyed_out_when_it_does_nothing(self):
        self.assertTrue(video.Motion(position="br").uses_edge_distance())
        self.assertFalse(video.Motion(position="c").uses_edge_distance())
        self.assertFalse(video.Motion(position=(0.2, 0.3)).uses_edge_distance())
        self.assertFalse(video.Motion(position="br", move="Bounce").uses_edge_distance())
        self.assertTrue(video.Motion(position=(0.2, 0.3), move="Slide", end="tl").uses_edge_distance())
        self.add_text()
        controls = self.window.motions["text"]
        controls.set_place("start", "bl")
        self.assertTrue(self.ui.textMarginSlider.isEnabled())
        controls.set_place("start", (0.3, 0.4))  # dragged in the preview
        self.assertFalse(self.ui.textMarginSlider.isEnabled())
        self.assertFalse(self.ui.textMarginLabel.isEnabled())
        self.assertIn("position buttons", self.ui.textMarginSlider.toolTip())
        self.assertEqual(self.ui.textMarginLabel.text(), "Distance from edge")

    def test_dragging_text_switches_to_its_tab(self):
        self.add_logo()
        self.add_text()
        self.ui.useLogoCheck.setChecked(True)
        preview = self.ui.preview
        self.assertEqual(preview.active, "logo")
        before = self.window.settings().motion
        self.drag_preview(preview.places("text")["start"].center(), preview.video_rect().center())
        self.assertIs(self.ui.settingsTabs.currentWidget(), self.ui.textTab)
        self.assertIsInstance(self.window.settings().text_motion.position, tuple)
        self.assertEqual(self.window.settings().motion, before)
        self.drag_preview(preview.places("text")["start"].center(), QPointF(-5000, -5000))
        x, y = self.window.settings().text_motion.position
        self.assertTrue(-0.25 < x < 0 and -0.25 < y < 0, (x, y))  # may hang outside, but stays grabbable
        self.window.motions["text"].set_move("Bounce")
        self.drag_preview(preview.places("logo")["start"].center(), preview.video_rect().center())
        self.assertIs(self.ui.settingsTabs.currentWidget(), self.ui.logoTab)

    def test_text_settings_survive_a_restart(self):
        self.add_text("Hej å\nline two", "#123456", "#abcdef")
        ui = self.ui
        for slider in (ui.textSizeSlider, ui.textBoxSizeSlider, ui.textMarginSlider, ui.textOpacitySlider,
                       ui.boxOpacitySlider, ui.textAngleSlider):
            slider.setValue(slider.value() - 7)
        self.window.motions["text"].set_move("Drift")
        self.window.motions["text"].set_place("start", (-0.1, 0.5))
        ui.textFontCombo.setCurrentFont(QFont(next(
            ui.textFontCombo.itemText(i) for i in range(ui.textFontCombo.count())
            if ui.textFontCombo.itemText(i) != ui.textFontCombo.currentText())))
        before = self.window.settings()
        self.restart()
        self.assertEqual(self.window.settings(), before)
        self.assertEqual(before.text.caption, "Hej å\nline two")
        self.assertEqual((before.text.color, before.text.box_color), ("#123456", "#abcdef"))

    def test_empty_text_is_explained(self):
        self.add(self.clip())
        self.add_text("  ")
        self.click(self.ui.startButton)
        self.assertIn("Type some text", self.boxes[0])
        self.assertIsNone(self.window.worker)

    PATCHES = ("#808080", "#202020", "#e0e0e0", "#b04030", "#30a050", "#3050b0", "#c0a080", "#608090")

    def color_chart(self, size, space, full_range=False):
        """Eight flat patches in a row, tagged with a colour space."""
        w, h = size
        chart = QImage(w, h, QImage.Format.Format_RGB32)
        painter = QPainter(chart)
        for i, color in enumerate(self.PATCHES):
            painter.fillRect(i * w // 8, 0, w // 8 + 1, h, QColor(color))
        painter.end()
        chart.save(str(self.dir / "chart.png"))
        path = self.dir / f"chart{w}{space}{full_range}.mp4"
        out_range = "pc" if full_range else "tv"
        ffmpeg("-loop", "1", "-t", "1", "-r", "25", "-i", self.dir / "chart.png", "-vf",
               f"scale=out_color_matrix={space}:out_range={out_range},format=yuv420p", "-colorspace", space,
               "-color_range", out_range, "-crf", "4", path)
        return path

    def patches(self, image):
        return [image.pixelColor(image.width() * (2 * i + 1) // 16, image.height() // 2) for i in range(8)]

    def test_colors_match_between_preview_and_export(self):
        self.ui.useLogoCheck.setChecked(False)
        self.ui.useColorCheck.setChecked(True)
        sliders = self.window.color_sliders
        looks = ({"brightness": 40}, {"brightness": -60}, {"contrast": 150}, {"contrast": 40}, {"saturation": 0},
                 {"saturation": 170}, {"warmth": 80}, {"warmth": -80},
                 {"brightness": 15, "contrast": 120, "saturation": 130, "warmth": 30})
        for chart in (self.color_chart((1280, 720), "bt709"), self.color_chart((640, 480), "smpte170m"),
                      self.color_chart((1280, 720), "bt709", full_range=True)):
            self.click(self.ui.clearButton)
            self.add(chart)
            original = self.frame(chart)
            for look in looks:
                with self.subTest(chart=chart.name, look=look):
                    self.window.reset_colors()
                    for name, value in look.items():
                        sliders[name].setValue(value)
                    self.export()
                    self.assertEqual(self.boxes, [])
                    preview = self.ui.preview
                    preview.set_frame(original, 0.0)
                    shown = self.patches(preview.grab(preview.video_rect().toRect()).toImage())
                    exported = self.patches(self.frame(self.saved()[0]))
                    for patch_color, a, b in zip(self.PATCHES, shown, exported):
                        for x, y in zip(a.getRgb(), b.getRgb()):
                            self.assertAlmostEqual(x, y, delta=6, msg=f"{patch_color}: {a.name()} {b.name()}")

    def test_color_directions(self):
        gray = QImage(8, 8, QImage.Format.Format_RGB32)
        gray.fill(QColor("#906050"))
        luma = LUMA["bt709"]

        def look(**values):
            return apply(gray, Grade(**values), luma).pixelColor(4, 4)
        for a, b in zip(look().getRgb(), gray.pixelColor(4, 4).getRgb()):
            self.assertAlmostEqual(a, b, delta=1)
        self.assertGreater(look(brightness=30).lightness(), gray.pixelColor(4, 4).lightness())
        self.assertGreater(look(warmth=50).red(), 0x90)
        self.assertLess(look(warmth=50).blue(), 0x50)
        self.assertEqual(look(saturation=0).saturation(), 0)

    def test_colors_leave_the_logo_alone_and_are_remembered(self):
        self.add(self.clip(size="320x180"))
        self.add_logo()
        self.ui.useColorCheck.setChecked(True)
        self.ui.saturationSlider.setValue(0)
        self.ui.warmthSlider.setValue(-10)
        self.assertEqual(self.ui.warmthValue.text(), "Cool 10")
        self.export()
        image, = self.frames(self.saved()[0], [5])
        x, y, w, h = video.logo_layer(self.window.settings(), 320, 180).box()
        self.assertGreater(image.pixelColor(x + w // 2, y + h // 2).red(), 200)
        self.assertLess(image.pixelColor(20, 20).saturation(), 160)
        before = self.window.settings()
        self.restart()
        self.assertEqual(self.window.settings().grade, before.grade)
        self.assertTrue(self.window.settings().use_color)
        self.click(self.ui.settingsTabs)
        self.ui.resetColorsButton.click()
        self.assertTrue(self.window.settings().grade.neutral)

    TAGS = {"title": "Old", "artist": "Someone", "location": "+59.3293+018.0686/",
            "creation_time": "2020-01-02T03:04:05Z"}

    def tagged_clip(self, name="tagged.mp4", custom=False, audio=True):
        chapters = self.dir / "chapters.txt"
        chapters.write_text(";FFMETADATA1\n[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=900\ntitle=Secret chapter\n")
        tags = self.TAGS | ({"prompt": "a cat", "com.apple.quicktime.make": "Apple"} if custom else {})
        path = self.dir / name
        ffmpeg("-i", self.clip("untagged.mp4", "320x180", audio=audio), "-i", chapters, "-map", "0", "-map_chapters", "1",
               "-c", "copy", *(a for k, v in tags.items() for a in ("-metadata", f"{k}={v}")),
               *(("-movflags", "use_metadata_tags") if custom else ()), path)
        return path

    def export_tags(self, source):
        self.ui.useLogoCheck.setChecked(False)
        self.click(self.ui.clearButton)
        self.add(source)
        self.export()
        self.assertEqual(self.boxes, [])
        tags = video.probe(self.saved()[0])["tags"]
        # a creation date is stored for each stream as well
        return {name: value for name, value in tags.items() if not name.endswith(": creation_time")}

    def test_metadata_is_kept(self):
        source = self.tagged_clip()
        tags = self.export_tags(source)
        for name, value in self.TAGS.items():
            self.assertTrue(tags[name].startswith(value.rstrip("Z")), (name, tags))
        self.assertRegex(self.ui.metadataView.toPlainText(), r"(?i)title\s*: Old")  # FFmpeg's list or ExifTool's
        tags = self.export_tags(self.tagged_clip("custom.mp4", custom=True))
        self.assertEqual((tags["prompt"], tags["com.apple.quicktime.make"], tags["title"]), ("a cat", "Apple", "Old"))

    def test_metadata_is_removed(self):
        self.ui.metadataRemoveButton.click()
        for source in (self.tagged_clip(), self.tagged_clip("custom.mp4", custom=True),
                       self.tagged_clip("silent.mp4", audio=False)):
            for volume in (100, 50):  # copied and re-encoded sound
                with self.subTest(source=source.name, volume=volume):
                    self.ui.volumeSlider.setValue(volume)
                    self.assertEqual(self.export_tags(source), {})
                    data = self.saved()[0].read_bytes()
                    for trace in (b"Someone", b"59.3293", b"a cat", b"Apple", b"Secret chapter", b"x264", b"Lavf"):
                        self.assertFalse(trace in data, trace)
                    if volume == 50:
                        self.assertFalse(b"Lavc" in data)

    def test_metadata_is_replaced(self):
        ui = self.ui
        ui.metadataReplaceButton.click()
        ui.metaTitleEdit.setText("Ny titel å = 1")
        source = self.tagged_clip()
        self.assertEqual(self.export_tags(source),
                         {"title": "Ny titel å = 1", "creation_time": "2020-01-02T03:04:05.000000Z"})
        ui.metaOwnDateCheck.setChecked(False)
        self.assertEqual(self.export_tags(source), {"title": "Ny titel å = 1"})
        ui.metaDateEdit.setText("2026-12-31 18:30")
        self.assertEqual(self.export_tags(source)["creation_time"], "2026-12-31T18:30:00.000000Z")
        ui.metaExtraEdit.setPlainText("genre=Travel\n\nmy tag = x=y")
        tags = self.export_tags(source)
        self.assertEqual((tags["genre"], tags["my tag"], tags["title"]), ("Travel", "x=y", "Ny titel å = 1"))
        before = self.window.metadata()
        self.restart()
        self.assertEqual(self.window.metadata(), before)

    def test_unusable_metadata_is_explained(self):
        self.ui.useLogoCheck.setChecked(False)
        self.add(self.clip())
        self.ui.metadataReplaceButton.click()
        self.ui.metaExtraEdit.setPlainText("no equals sign")
        self.click(self.ui.startButton)
        self.ui.metaExtraEdit.clear()
        self.ui.metaOwnDateCheck.setChecked(False)
        for date in ("31/12/2026", "2026-02-30"):
            self.ui.metaDateEdit.setText(date)
            self.click(self.ui.startButton)
        self.assertIsNone(self.window.worker)
        self.assertEqual(len(self.boxes), 3)
        self.assertIn("no equals sign", self.boxes[0])
        self.assertIn("creation date", self.boxes[1])

    def other_logo(self, name, color):
        image = QImage(60, 60, QImage.Format.Format_ARGB32)
        image.fill(QColor(color))
        image.save(str(self.dir / name))
        return str(self.dir / name)

    def test_logo_slots(self):
        ui, window = self.ui, self.window
        self.add_logo()
        green = self.other_logo("green.png", "#00ff00")
        self.click(ui.logoSlot3Button)
        self.assertEqual((window.settings().logo, ui.logoLabel.text()), ("", "No logo in this slot"))
        self.assertFalse(ui.deleteLogoButton.isEnabled())
        self.assertTrue(window.set_logo(green))
        self.assertEqual(window.settings().logo_dims, (60, 60))
        self.click(ui.logoSlot1Button)
        self.assertEqual(window.settings().logo_dims, (200, 100))
        self.assertFalse(ui.logoSlot3Button.icon().isNull())
        self.click(ui.logoSlot3Button)
        self.restart()
        ui, window = self.ui, self.window
        self.assertTrue(ui.logoSlot3Button.isChecked())
        self.assertEqual(window.settings().logo_dims, (60, 60))
        self.add(self.clip(size="320x180"))
        self.export()
        image, = self.frames(self.saved()[0], [5])
        x, y, w, h = video.logo_layer(window.settings(), 320, 180).box()
        self.assertGreater(image.pixelColor(x + w // 2, y + h // 2).green(), 180)
        Path(green).unlink()
        self.restart()
        self.assertEqual(self.ui.logoSlot3Button.text(), "?")
        self.assertIn("not found", self.ui.logoLabel.text())
        self.click(self.ui.logoSlot1Button)
        self.assertEqual(self.ui.logoLabel.text(), self.logo.name)

    def test_logo_undo(self):
        ui, window = self.ui, self.window
        self.assertFalse(ui.undoLogoButton.isEnabled())
        self.add_logo()
        window.set_logo(self.other_logo("green.png", "#00ff00"))
        self.click(ui.deleteLogoButton)
        self.assertEqual(window.settings().logo, "")
        self.click(ui.logoSlot4Button)
        sizes = []
        while ui.undoLogoButton.isEnabled():
            self.click(ui.undoLogoButton)
            sizes.append(window.settings().logo_dims)
        self.assertEqual(sizes, [(60, 60), (200, 100), (0, 0)])
        self.assertTrue(ui.logoSlot1Button.isChecked())

    def test_logo_saved_before_slots_is_kept(self):
        self.window.shut_down()
        self.state_file.write_text(kexvyn_app.state.json.dumps({"logo": str(self.logo)}), encoding="utf-8")
        self.open_window()
        self.assertEqual(self.ui.logoLabel.text(), self.logo.name)

    def test_a_bad_image_leaves_the_logo_alone(self):
        self.add_logo()
        self.logo = self.dir / "bad.png"
        self.logo.write_bytes(b"no")
        self.add_logo()
        self.assertIn("Could not open", self.boxes[0])
        self.assertEqual(self.window.settings().logo_dims, (200, 100))

    # an image-to-video workflow, where one node carries both prompts
    GRAPH = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "video\\\\wan <2>.safetensors"}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox, {snow}", "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry", "clip": ["1", 1]}},
        "4": {"class_type": "WanImageToVideo", "inputs": {"positive": ["2", 0], "negative": ["3", 0],
                                                         "width": 832, "height": 480}},
        "5": {"class_type": "LoraLoader", "inputs": {"lora_name": "style.safetensors", "strength_model": 0.8}},
        "6": {"class_type": "KSampler", "inputs": {"seed": 1234567890123, "steps": 20, "cfg": 3.5, "denoise": 1.0,
                                                  "sampler_name": "euler", "scheduler": "simple",
                                                  "positive": ["4", 0], "negative": ["4", 1]}}}
    WORKFLOW = {"last_node_id": 9, "nodes": [
        {"type": "CLIPTextEncode", "title": "Prompt", "widgets_values": ["a blue bird"]},
        {"type": "CLIPTextEncode", "title": "Negative", "widgets_values": ["ugly"]},
        {"type": "KSampler", "widgets_values": [42, "fixed", 12, 2, "euler", "simple", 1]}]}

    def drop(self, *paths):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        rest = Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        enter = QDragEnterEvent(QPoint(50, 50), *rest)
        QApplication.sendEvent(self.ui, enter)
        self.assertTrue(enter.isAccepted())
        QApplication.sendEvent(self.ui, QDropEvent(QPointF(50, 50), *rest))

    def read_prompts(self, path):
        self.click(self.ui.metadataPageButton)
        self.drop(path)
        wait_for(lambda: self.ui.positiveView.toPlainText() != "Reading…")
        return (self.ui.positiveView.toPlainText(), self.ui.negativeView.toPlainText(),
                self.ui.promptSettingsView.toPlainText())

    def picture(self, name, **text):
        image = QImage(60, 60, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        for key, value in text.items():
            image.setText(key, value)
        self.assertTrue(image.save(str(self.dir / name)))
        return self.dir / name

    def test_prompts_are_read(self):
        graph, workflow = json.dumps(self.GRAPH), json.dumps(self.WORKFLOW)
        files = [self.picture("comfy.png", prompt=graph, workflow=workflow)]
        for name, tags in (("native.mp4", {"prompt": graph, "workflow": workflow}),
                           ("helper.mp4", {"comment": json.dumps({"prompt": graph, "workflow": self.WORKFLOW})}),
                           ("helper.webm", {"comment": json.dumps({"prompt": graph})})):
            codec = ("-c:v", "libvpx", "-an") if name.endswith("webm") else ("-c", "copy")
            ffmpeg("-i", self.clip("plain.mp4", "320x180"), *codec, *(a for k, v in tags.items() for a in ("-metadata", f"{k}={v}")),
                   *(("-movflags", "use_metadata_tags") if name.endswith("mp4") else ()), self.dir / name)
            files.append(self.dir / name)
        # ComfyUI puts it among a WebP picture's camera details, and some tools use two bytes per letter
        webp, jpeg = self.picture("plain.webp"), self.picture("plain.jpg")
        webp.write_bytes(webp.read_bytes() + b"EXIF\0\0workflow:" + workflow.encode() + b"\0prompt:" + graph.encode() + b"\0")
        jpeg.write_bytes(jpeg.read_bytes() + b"UNICODE\0" + graph.encode("utf-16-le"))
        for file in [*files, webp, jpeg]:
            with self.subTest(file=file.name):
                positive, negative, settings = self.read_prompts(file)
                self.assertEqual((positive, negative), ("a red fox, {snow}", "blurry"))
                for part in ("wan <2>.safetensors", "style.safetensors", "0.8", "1234567890123", "euler", "3.5",
                             "simple · 20 steps · denoise 1", "832 × 480"):
                    self.assertIn(part, settings)

    def test_prompts_from_a_workflow_only(self):
        positive, negative, settings = self.read_prompts(self.picture("flow.png", workflow=json.dumps(self.WORKFLOW)))
        self.assertEqual((positive, negative), ("a blue bird", "ugly"))
        self.assertIn("42", settings)

    def test_files_without_prompts(self):
        broken = self.dir / "broken.mp4"
        broken.write_bytes(b'{"1": {"inputs": {' * 2000)
        for file in (self.picture("plain.png"), self.clip()):
            for text in self.read_prompts(file):
                self.assertIn("found in this file", text)
        for file in (broken, self.dir / "gone.png"):
            self.assertIn("could not be read", self.read_prompts(file)[0])

    def test_only_the_last_file_is_shown(self):
        self.click(self.ui.metadataPageButton)
        self.drop(self.clip())
        self.drop(self.picture("comfy.png", prompt=json.dumps(self.GRAPH)))
        wait_for(lambda: all(thread.isFinished() for thread in self.window.prompt_threads))
        QTest.qWait(100)
        self.assertEqual(self.ui.positiveView.toPlainText(), "a red fox, {snow}")
        self.assertEqual(self.ui.promptFileLabel.text(), "comfy.png")

    def answer_picture_window(self, button, asked):
        """Answer "What is this picture for?" by clicking one of its buttons."""
        def run(dialog):
            asked.append((dialog.questionLabel.text(), dialog.nameLabel.text(), dialog.imagesButton.isEnabled()))
            dialog.findChild(QPushButton, button).click()
            return 0
        return patch.object(QDialog, "exec", run)

    def drop_and_answer(self, button, *paths):
        asked = []
        with self.answer_picture_window(button, asked):
            self.drop(*paths)
            QTest.qWait(50)  # the window opens just after the drop
        return asked

    def test_drop_on_the_video_page(self):
        ui = self.ui
        video_file, image = self.clip(), self.picture("new logo.png")
        ui.useLogoCheck.setChecked(False)
        ui.settingsTabs.setCurrentWidget(ui.textTab)
        asked = self.drop_and_answer("slot3Button", video_file, image)
        self.assertEqual(asked, [("What is this picture for?", "new logo.png", True)])
        self.assertEqual(ui.fileList.count(), 1)  # the video went straight in
        self.assertEqual((self.window.logo_slot, ui.logoLabel.text()), (2, "new logo.png"))
        self.assertTrue(ui.useLogoCheck.isChecked())
        self.assertIs(ui.settingsTabs.currentWidget(), ui.logoTab)
        self.click(ui.undoLogoButton)  # the slot's old logo comes back
        self.assertEqual(self.window.logo_slots[2], "")
        self.assertEqual(self.drop_and_answer("slot3Button", video_file), [])  # a video alone: no question
        self.assertEqual(ui.fileList.count(), 1)
        self.drop_and_answer("cancelButton", self.logo)
        self.assertEqual(self.window.logo_slots[2], "")

        two = self.picture("two.png")
        asked = self.drop_and_answer("imagesButton", image, two)
        self.assertEqual(asked, [("What are these pictures for?", "2 pictures, starting with new logo.png", True)])
        self.assertTrue(ui.imagesPageButton.isChecked())
        self.assertEqual([ui.fileList.item(i).text() for i in range(ui.fileList.count())], ["new logo.png", "two.png"])
        self.assertEqual(ui.fileList.currentItem().text(), "new logo.png")
        self.click(ui.videoPageButton)
        self.assertEqual([ui.fileList.item(i).text() for i in range(ui.fileList.count())], ["clip.mp4"])

    def test_lists_say_what_to_drop(self):
        ui = self.ui
        self.assertEqual(self.window.remove_buttons.hint, "Drop videos or logos here")
        self.click(ui.imagesPageButton)
        self.assertEqual(self.window.remove_buttons.hint, "Drop images here")
        shot = ui.fileList.grab().toImage()  # the hint is drawn in the empty list
        self.assertTrue(any(shot.pixelColor(x, shot.height() // 2).lightness() > 100 for x in range(shot.width())))

    def test_saved_files_are_marked_in_the_list(self):
        ui = self.ui
        a, b = self.clip("a.mp4", seconds=1), self.clip("b.mp4", seconds=1)
        self.add(a, b)
        ui.useLogoCheck.setChecked(False)
        ui.fileList.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.export()
        first, second = ui.fileList.item(0), ui.fileList.item(1)
        dst = self.dir / "a_logo.mp4"
        self.assertEqual((first.data(widgets.MARK_ROLE), second.data(widgets.MARK_ROLE)), (("saved", str(dst)), None))
        self.assertTrue(dst.is_file() and first.toolTip().startswith(f"Saved as {dst}"))
        with patch.object(kexvyn_app.QDesktopServices, "openUrl") as opened:
            ui.fileList.itemDoubleClicked.emit(first)
            ui.fileList.itemDoubleClicked.emit(second)  # not saved: nothing happens
        self.assertEqual([call.args[0].toLocalFile() for call in opened.call_args_list], [dst.as_posix()])
        with patch.object(gallery_page.subprocess, "Popen") as popen, \
                patch.object(gallery_page.QDesktopServices, "openUrl") as opened:
            self.window.show_in_folder(str(dst))
        if sys.platform == "win32":  # each system has its own way to show a file in its folder
            self.assertEqual(popen.call_args.args[0], f'explorer /select,"{dst.resolve()}"')
        elif sys.platform == "darwin":
            self.assertEqual(popen.call_args.args[0], ["open", "-R", str(dst)])
        else:
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), dst.parent)
        self.click(ui.imagesPageButton)
        self.click(ui.videoPageButton)
        self.assertEqual(ui.fileList.item(0).data(widgets.MARK_ROLE), ("saved", str(dst)))  # kept per page
        ui.sizeSlider.setValue(ui.sizeSlider.value() + 1)  # no longer how it was saved
        self.assertIsNone(ui.fileList.item(0).data(widgets.MARK_ROLE))
        self.assertEqual(Path(ui.fileList.item(0).toolTip()), a)

        ui.fileList.item(1).setCheckState(Qt.CheckState.Checked)
        real = video.Exporter.export

        def export(exporter, src, *args, **kwargs):
            if Path(src).name == "b.mp4":
                raise RuntimeError("The disk is full.")
            return real(exporter, src, *args, **kwargs)
        with patch.object(video.Exporter, "export", export), \
                patch.object(kexvyn_app.QMessageBox, "warning") as warned:
            self.export()
        self.assertEqual(ui.fileList.item(1).data(widgets.MARK_ROLE), ("failed", "The disk is full."))
        self.assertEqual(ui.fileList.item(0).data(widgets.MARK_ROLE)[0], "saved")
        self.assertIn("b.mp4: The disk is full.", warned.call_args.args[2])
        self.assertFalse(hasattr(ui, "savedList"))

    def test_drop_on_the_images_page(self):
        self.click(self.ui.imagesPageButton)
        logo_before = self.ui.logoLabel.text()
        photo, video_file = self.photo(), self.clip()
        folder = self.dir / "Pictures"
        folder.mkdir()
        for name in ("b.png", "A.webp", "notes.txt"):
            self.picture(name).rename(folder / name) if name != "notes.txt" else (folder / name).write_text("x")
        (folder / "inside").mkdir()
        self.picture("deeper.png").rename(folder / "inside" / "deeper.png")
        self.drop(photo, video_file, folder)  # on the Logo tab: pictures go in the list, not to the logo
        names = [self.ui.fileList.item(i).text() for i in range(self.ui.fileList.count())]
        self.assertEqual(names, ["photo.jpg", "A.webp", "b.png"])  # no video, text or subfolder
        self.assertEqual(self.ui.logoLabel.text(), logo_before)
        self.assertEqual(self.ui.preview.video_size, (300, 200))  # the first is shown
        self.drop(photo)
        self.assertEqual(self.ui.fileList.count(), 3)  # already listed
        self.click(self.ui.videoPageButton)
        asked = self.drop_and_answer("cancelButton", folder)
        self.assertEqual(asked, [("What are these pictures for?", "2 pictures, starting with A.webp", True)])
        self.assertEqual(self.ui.fileList.count(), 0)  # pictures are not videos

    def folder_choices(self):
        combo = self.ui.galleryFolderCombo
        return [combo.itemText(i) for i in range(combo.count())]

    def pick_folder_choice(self, text):
        """Choose an entry of the gallery folder dropdown, as a click on it does."""
        combo = self.ui.galleryFolderCombo
        index = self.folder_choices().index(text)
        combo.setCurrentIndex(index)
        combo.activated.emit(index)
        self.gallery_idle()

    def test_several_gallery_folders(self):
        ui = self.ui
        self.click(ui.galleryPageButton)
        self.assertEqual(self.folder_choices(), ["Add folder…"])
        # cancelled: nothing changes. Then a folder is picked
        with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: ""):
            self.pick_folder_choice("Add folder…")
        self.assertEqual(self.folder_choices(), ["Add folder…"])
        first = self.dir / "First"
        first.mkdir()
        with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(first)):
            self.pick_folder_choice("Add folder…")
        self.assertEqual(ui.galleryFolderCombo.toolTip(), str(first))
        with patch.object(gallery_page.QMessageBox, "question", lambda *a: gallery_page.QMessageBox.StandardButton.Yes):
            self.pick_folder_choice("Remove “First” from the list…")
        cats = self.open_gallery("Cats")
        self.gallery_add(self.logo)
        self.assertEqual(len(self.rows()), 1)
        dogs = self.open_gallery("Dogs")
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.folder_choices(), ["Cats", "Dogs", "", "Add folder…", "Rebuild “Dogs”…", "Remove “Dogs” from the list…"])
        self.assertEqual(ui.galleryFolderCombo.currentText(), "Dogs")
        self.assertEqual(ui.galleryFolderCombo.toolTip(), str(dogs))
        # switching shows the other folder's gallery
        self.pick_folder_choice("Cats")
        self.assertEqual((len(self.rows()), ui.galleryFolderCombo.toolTip()), (1, str(cats)))
        self.assertEqual(self.folder_choices()[-1], "Remove “Cats” from the list…")
        # adding a folder that is already there only switches to it
        self.open_gallery("Dogs")
        self.assertEqual(self.folder_choices()[:2], ["Cats", "Dogs"])
        self.assertEqual(len(self.window.gallery.folders), 2)
        # the list and the folder shown are remembered
        self.pick_folder_choice("Cats")
        self.window.save_state()
        self.restart()
        self.assertEqual(self.folder_choices()[:2], ["Cats", "Dogs"])
        self.assertEqual(self.ui.galleryFolderCombo.currentText(), "Cats")
        # taking a folder off the list asks first, and deletes nothing
        answers = []
        with patch.object(gallery_page.QMessageBox, "question",
                          lambda *a: answers.append(a[2]) or gallery_page.QMessageBox.StandardButton.No):
            self.pick_folder_choice("Remove “Cats” from the list…")
        self.assertIn("Nothing is deleted", answers[0])
        self.assertEqual((self.folder_choices()[:2], self.ui.galleryFolderCombo.currentText()), (["Cats", "Dogs"], "Cats"))
        with patch.object(gallery_page.QMessageBox, "question", lambda *a: gallery_page.QMessageBox.StandardButton.Yes):
            self.pick_folder_choice("Remove “Cats” from the list…")
        self.assertEqual(self.folder_choices(), ["Dogs", "", "Add folder…", "Rebuild “Dogs”…", "Remove “Dogs” from the list…"])
        self.assertEqual(self.ui.galleryFolderCombo.toolTip(), str(dogs))  # the next one is shown
        self.assertTrue(any(cats.iterdir()))  # its files stay
        with patch.object(gallery_page.QMessageBox, "question", lambda *a: gallery_page.QMessageBox.StandardButton.Yes):
            self.pick_folder_choice("Remove “Dogs” from the list…")
        self.assertEqual((self.folder_choices(), self.ui.galleryFolderCombo.toolTip()), (["Add folder…"], "No folder chosen"))
        self.assertFalse(self.window.gallery.add_file_action.isEnabled())
        self.assertFalse(self.window.gallery.add_folder_action.isEnabled())

    def test_resolution_and_seconds_of_a_file(self):
        clip, picture = self.dir / "facts.mp4", self.dir / "facts.png"
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=322x242:r=10:d=2.9", "-pix_fmt", "yuv444p", clip)
        QImage(321, 201, QImage.Format.Format_RGB32).save(str(picture))
        self.assertEqual(shapes.facts(picture), "321 × 201")
        self.assertEqual(shapes.facts(clip), "322 × 242   ·   2 s")
        self.assertEqual(shapes.facts(self.dir / "gone.mp4"), "")

    def test_the_resolution_on_the_thumbnails(self):
        facts, clip = self.window.overlay, self.dir / "shot.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:r=10:d=2", "-pix_fmt", "yuv420p", clip)
        picture = self.dir / "shot.png"
        QImage(321, 201, QImage.Format.Format_RGB32).save(str(picture))
        self.assertEqual(facts.text(picture), "321 × 201")
        facts.text(clip)  # a clip is read in the background
        wait_for(lambda: facts.text(clip) == "320 × 240   ·   2 s")
        # the choices in Settings, remembered
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertTrue(dialog.overlayCheck.isChecked())
        dialog.overlayCheck.setChecked(False)
        self.assertFalse(dialog.overlayColourButton.isEnabled())
        dialog.overlayCheck.setChecked(True)
        pick_choice(dialog.overlaySizeCombo, 15)
        dialog.overlayCheck.setChecked(False)
        with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *a: QColor("#ffff00")):
            self.window.pick_overlay_colour()
        dialog.close()
        self.window.save_state()
        self.restart()
        self.assertEqual(self.window.overlay.look, {"on": False, "colour": "#ffff00", "size": 15})

    def test_add_folder_copies_the_files_in_a_folder(self):
        page = self.window.gallery
        self.open_gallery()
        source = self.dir / "source"
        (source / "inner").mkdir(parents=True)
        for name in ("b.png", "A.png", "inner/c.png"):
            shutil.copy2(self.logo, source / name)
        (source / "notes.txt").write_text("not a picture", encoding="utf-8")
        asked = []

        def answer(dialog):
            asked.append(dialog.ui.fileLabel.text())
            dialog.ui.categoryCombo.setCurrentText("Cats")
            return ("Cats", "", ""), None

        def pick(folder):
            with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(folder)), \
                    patch.object(gallery_page.AddDialog, "ask", answer):
                page.add_folder_action.trigger()
            self.gallery_idle()

        pick(source)
        items = page.gallery.load()["items"]
        # asked once for both files, in name order; nothing from the folder inside, and the originals stay
        self.assertEqual(asked, ["2 files"])
        self.assertEqual([(item["file"], item["category"]) for item in items], [("A.png", "Cats"), ("b.png", "Cats")])
        self.assertTrue((source / "A.png").is_file() and (source / "b.png").is_file())
        # a folder without pictures or clips says so and adds nothing
        said = []
        (self.dir / "empty").mkdir()
        with patch.object(gallery_page.QMessageBox, "information", lambda *a: said.append(a[2])):
            pick(self.dir / "empty")
        self.assertIn("no pictures or clips", said[0])
        self.assertEqual((asked, len(page.gallery.load()["items"])), (["2 files"], 2))

    def test_the_gallerys_controls_in_the_top_row(self):
        ui = self.ui
        tools = (ui.galleryFolderCombo, ui.galleryAddButton, ui.galleryModelsButton)
        self.assertTrue(all(part.isHidden() for part in tools))  # not on the Video page
        ui.galleryPageButton.click()
        self.assertFalse(any(part.isHidden() for part in tools))
        QApplication.processEvents()
        self.assertLessEqual(ui.minimumSizeHint().width(), 1100)  # still fits the smallest window
        places = [part.x() for part in (*tools, ui.topSearchButton)]
        # the page buttons are the same size on every page, also in the smallest window
        def widths():
            QApplication.processEvents()
            return [getattr(ui, name).width() for name in kexvyn_app.PAGE_BUTTONS.values()]
        ui.resize(1100, 760)
        here = widths()
        ui.videoPageButton.click()
        self.assertEqual(widths(), here)
        ui.galleryPageButton.click()
        self.assertEqual(places, sorted(places))
        # a click on Add opens its menu
        opened = []
        with patch.object(gallery_page.menus, "open_menu", lambda menu, where: opened.append(menu)):
            self.click(ui.galleryAddButton)
        self.assertEqual([action.text() for action in opened[0].actions()], ["Folder…", "File…"])
        ui.videoPageButton.click()
        self.assertTrue(all(part.isHidden() for part in tools))

    def test_gallery_folders_of_the_same_name_and_missing_ones(self):
        (self.dir / "a").mkdir()
        (self.dir / "b").mkdir()
        self.open_gallery("a/Pets")
        b = self.open_gallery("b/Pets")
        self.assertEqual(self.folder_choices()[:2], ["Pets  (a)", "Pets  (b)"])
        self.pick_folder_choice("Pets  (a)")
        shutil.rmtree(b)
        self.window.gallery.refresh()
        self.assertEqual(self.folder_choices()[:2], ["Pets  (a)", "Pets  (b)  (not found)"])
        self.pick_folder_choice("Pets  (b)  (not found)")
        self.assertTrue(self.ui.galleryFolderCombo.toolTip().startswith("Folder not found"))

    def test_gallery_folder_saved_before_the_list_is_kept(self):
        old = self.dir / "Old gallery"
        old.mkdir()
        self.window.shut_down()  # it saves its own settings as it closes
        self.ui.close()
        self.state_file.write_text(json.dumps({"gallery": str(old)}), encoding="utf-8")
        self.open_window()
        self.assertEqual(self.folder_choices(), ["Old gallery", "", "Add folder…", "Rebuild “Old gallery”…", "Remove “Old gallery” from the list…"])

    def test_search_all_gallery_folders(self):
        ui = self.ui
        cats = self.open_gallery("Cats")
        fox = self.picture("fox.png", prompt=json.dumps(self.GRAPH))  # "fox" is in its prompt
        self.gallery_add(fox, self.picture("plain.png"), category="Animals")
        dogs = self.open_gallery("Dogs")
        self.gallery_add(self.picture("plain.png"), fox)
        self.pick_folder_choice("Cats")
        self.click(ui.topSearchButton)
        self.assertFalse(ui.galleryFindFoldersButton.isChecked())  # off at first: only the folder shown
        QTest.keyClicks(ui.galleryFindEdit, "fox")
        self.assertEqual(self.rows(), ["0001"])
        self.assertEqual(ui.galleryFindCount.text(), "Match 1 of 1 · in 1 of 2 items")
        # every folder on the list, each row with its folder's name
        self.click(ui.galleryFindFoldersButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["Cats · 0001", "Dogs · 0002"])
        self.assertEqual(ui.galleryFindCount.text(), "Match 1 of 2 · in 2 of 4 items")
        self.assertFalse(ui.galleryTree.isEnabled())
        QTest.keyClick(ui.galleryFindEdit, Qt.Key.Key_Return)  # on to the other folder's match
        self.assertEqual(ui.galleryList.currentItem().text(), "Dogs · 0002")
        self.assertEqual(ui.galleryTitle.text(), "0002   fox.png   ·   in Dogs")
        self.assertIn("fox", ui.galleryPositiveView.toPlainText().casefold())
        self.assertFalse(ui.galleryList.currentItem().icon().isNull())
        # the buttons work on that folder's copy
        self.window.feed.open_with = feed_page.WINDOWS  # Open uses the Windows program, as chosen in Settings
        opened = []
        with patch.object(gallery_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            self.click(ui.galleryOpenButton)
        self.assertEqual(Path(opened[0]), dogs / "0002" / "fox.png")
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("dog fox", True)):
            self.click(ui.galleryRenameFileButton)
        self.assertTrue((dogs / "0002" / "dog fox.png").is_file())
        self.assertEqual(ui.galleryList.currentItem().text(), "Dogs · 0002")  # still selected
        with patch.object(gallery_page.GalleryPage, "confirm", lambda *a: True):
            self.click(ui.galleryRemoveButton)
        self.assertFalse((dogs / "0002").exists())
        self.assertEqual(self.rows(), ["Cats · 0001"])
        self.assertTrue((cats / "0001").is_dir())  # the shown folder is untouched
        self.click(ui.galleryUndoButton)
        self.assertTrue((dogs / "0002" / "dog fox.png").is_file())
        self.assertEqual(ui.galleryList.currentItem().text(), "Dogs · 0002")
        # nothing found anywhere
        ui.galleryFindEdit.setText("zebra")
        self.assertEqual(ui.galleryEmptyLabel.text(), "Nothing matches “zebra” in any gallery folder.")
        # the search ends: back to the folder shown, with its categories
        ui.galleryFindEdit.clear()
        self.assertEqual(self.rows(), ["0001", "0002"])
        self.assertTrue(ui.galleryTree.isEnabled())
        self.assertEqual(self.tree()[:2], ["All (2)", "Animals (2)"])
        # This file looks in one item, so All folders can't be used with it; the choice is remembered
        self.click(ui.galleryFindThisButton)
        self.assertFalse(ui.galleryFindFoldersButton.isEnabled())
        self.window.save_state()
        self.restart()
        self.assertTrue(self.ui.galleryFindFoldersButton.isChecked())

    def test_gallery_items_have_a_title_and_comments(self):
        root = self.open_gallery()
        self.gallery_add(self.picture("plain.png"))
        self.gallery_add(self.logo)
        ui, page = self.ui, self.window.gallery
        ui.galleryList.setCurrentRow(0)
        first = page.current()["id"]
        self.assertFalse(ui.galleryCommentsEdit.isVisible())  # folded away
        ui.galleryNameEdit.setText("Red fox")
        ui.galleryNameEdit.textEdited.emit("Red fox")  # setText isn't typing, so say it was
        self.click(ui.galleryCommentsButton)
        ui.galleryCommentsEdit.setPlainText("try it again with snow")
        self.assertEqual(ui.galleryCommentsButton.text(), "Comments •")
        ui.galleryList.setCurrentRow(1)  # leaving the item saves it at once
        self.assertEqual((ui.galleryNameEdit.text(), ui.galleryCommentsEdit.toPlainText()), ("", ""))
        for name in ("gallery.json", "gallery.json.bak", f"{first}/info.json"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertIn("Red fox", text, name)
            self.assertIn("with snow", text, name)
        self.assertTrue(self.rows()[0].startswith("Red fox · "), self.rows())
        ui.galleryList.setCurrentRow(0)
        self.assertEqual(ui.galleryNameEdit.text(), "Red fox")
        # found by a search, in the title and in comments that are folded away
        self.click(ui.galleryCommentsButton)
        ui.galleryList.setCurrentRow(1)
        self.click(ui.topSearchButton)
        ui.galleryFindThisButton.setChecked(False)
        for word in ("red fox", "snow"):
            ui.galleryFindEdit.setText(word)
            self.assertEqual(len(self.rows()), 1, word)
        self.assertTrue(ui.galleryCommentsEdit.isVisible())
        self.click(ui.galleryFindCloseButton)
        self.assertFalse(ui.galleryCommentsEdit.isVisible())
        # Rebuild finds them again in info.json when the list and its backup are gone
        (root / "gallery.json").unlink()
        (root / "gallery.json.bak").unlink()
        page.gallery.rebuild()
        item = next(item for item in page.gallery.load()["items"] if item["id"] == first)
        self.assertEqual((item["title"], item["comments"]), ("Red fox", "try it again with snow"))
        # emptied boxes leave nothing behind
        page.refresh()
        ui.galleryList.setCurrentRow(0)
        ui.galleryNameEdit.setText("")
        ui.galleryNameEdit.textEdited.emit("")
        ui.galleryCommentsEdit.setPlainText("")
        page.save_text_now()
        self.assertNotIn("title", (root / "gallery.json").read_text(encoding="utf-8"))
        self.assertNotIn("comments", (root / first / "info.json").read_text(encoding="utf-8"))

    def test_other_files_can_be_added_to_a_gallery_item(self):
        root = self.open_gallery()
        graph = json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "the first fox"}},
                            "2": {"class_type": "KSampler", "inputs": {"positive": ["1", 0]}}})
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor("#00ff00"))
        image.setText("prompt", graph)
        image.save(str(self.dir / "fox.png"))
        plain = self.picture("other.png")
        self.gallery_add(self.dir / "fox.png")
        ui, page = self.ui, self.window.gallery
        ui.galleryList.setCurrentRow(0)
        item = page.current()["id"]
        self.assertFalse(ui.galleryVersionsBox.isVisible())
        with patch.object(gallery_page.QFileDialog, "getOpenFileNames", lambda *a: ([str(plain), str(plain)], "")):
            self.click(ui.galleryAddFileButton)
        self.gallery_idle()
        inside = root / item / "versions"
        self.assertEqual(sorted(path.name for path in inside.iterdir()), ["other.png", "other_2.png"])
        self.assertTrue(plain.is_file())
        self.assertEqual(ui.galleryVersionsLabel.text(), "Added")
        self.assertEqual(ui.galleryVersionsList.count(), 3)
        self.assertIn("Added", ui.galleryVersionsList.item(1).text())
        self.assertIn("added other", ui.galleryTitle.text())
        # in the smallest window the strip still has room for the text under its pictures
        self.ui.resize(1100, 700)
        QTest.qWait(100)
        strip = ui.galleryVersionsList
        self.assertGreaterEqual(strip.viewport().height(), strip.item(0).sizeHint().height())
        self.assertGreaterEqual(ui.galleryVersionsBox.height(), strip.geometry().bottom())
        # its own prompt only: none here, not the item's, and no note about it
        self.assertEqual(ui.galleryPositiveView.toPlainText(), "")
        self.assertFalse(ui.galleryVersionNote.isVisible())
        # not an edit: no pencil, and not found by Edited
        self.assertEqual(page.versions_of(page.current()), [])
        ui.galleryEditedCheck.setChecked(True)
        self.assertEqual(self.rows(), [])
        ui.galleryEditedCheck.setChecked(False)
        ui.galleryList.setCurrentRow(0)
        # an edited version beside them is counted by itself
        edited = inside / "fox_edit.png"
        shutil.copy(plain, edited)
        page.gallery.add_edit(item, edited)
        page.refresh()
        self.assertEqual((ui.galleryVersionsLabel.text(), len(page.versions_of(page.current()))), ("Versions", 1))
        self.assertRegex(ui.galleryVersionFacts.text(), r"^\d+ × \d+$")  # the resolution, under the strip
        # Delete and Undo, as for a version; it is still "added" afterwards
        rows = [ui.galleryVersionsList.item(row).data(gallery_page.ROLE) for row in range(ui.galleryVersionsList.count())]
        ui.galleryVersionsList.setCurrentRow(rows.index(str(inside / "other.png")))
        with patch.object(gallery_page.GalleryPage, "confirm", lambda _page, _text, _action: True):
            self.click(ui.galleryRemoveButton)
        self.assertFalse((inside / "other.png").exists())
        self.click(ui.galleryUndoButton)
        self.assertTrue((inside / "other.png").is_file())
        self.assertTrue(page.gallery.is_added(page.current(), inside / "other.png"))
        # the viewer says which is which
        shown = []
        with patch.object(page, "open_in_viewer", lambda paths, start, kept: shown.append((paths, kept)) or True):
            page.show_in_viewer(inside / "other.png")
        paths, kept = shown[0]
        parts = {Path(path).name: kept.part_of(path) for path in paths}
        self.assertEqual(parts["fox.png"], "Original")
        self.assertEqual(parts["fox_edit.png"], "Version 1 of 1")
        self.assertEqual(sorted([parts["other.png"], parts["other_2.png"]]), ["Added 1 of 2", "Added 2 of 2"])

    def open_gallery(self, folder="gallery"):
        root = self.dir / folder
        root.mkdir(exist_ok=True)
        self.click(self.ui.galleryPageButton)
        with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(root)):
            self.window.gallery.choose_folder()
        self.gallery_idle()
        return root

    def gallery_idle(self):
        page = self.window.gallery
        wait_for(lambda: all(task.isFinished() for task in page.tasks) and not page.waiting)
        QTest.qWait(50)
        wait_for(lambda: all(task.isFinished() for task in page.tasks) and not page.waiting)

    def gallery_add(self, *paths, category="", sub="", third="", times=None):
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: ((category, sub, third), times)):
            self.window.gallery.add([str(path) for path in paths])
        self.gallery_idle()

    def rows(self):
        view = self.ui.galleryList
        return [view.item(i).text() for i in range(view.count())]

    def sort_gallery(self, text):
        combo = self.ui.gallerySortCombo
        at = combo.findText(text)
        self.assertGreaterEqual(at, 0)
        combo.setCurrentIndex(at)
        combo.activated.emit(at)

    def tree(self):
        found, stack = [], [self.ui.galleryTree.invisibleRootItem()]
        while stack:
            node = stack.pop()
            stack += reversed([node.child(i) for i in range(node.childCount())])
            if not node.text(0).startswith("Marked ("):  # always there: tested in test_gallery_marks
                found.append(node.text(0))
        return found[1:]

    def choose_category(self, text):
        node, = self.ui.galleryTree.findItems(text, Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)
        self.ui.galleryTree.setCurrentItem(node)
        self.gallery_idle()

    def name(self, text, button):
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: (text, True)):
            self.click(button)
        self.gallery_idle()

    def test_gallery_says_when_a_file_has_no_prompt(self):
        ui = self.ui
        self.open_gallery()
        views = (ui.galleryPositiveView, ui.galleryNegativeView, ui.gallerySettingsView)
        self.assertEqual([view.placeholderText() for view in views], ["", "", ""])  # nothing selected
        self.gallery_add(self.picture("plain.png"))
        ui.galleryList.setCurrentRow(0)
        self.assertEqual([view.placeholderText() for view in views], [
            "No prompt found in this file", "No negative prompt found in this file", "No settings found in this file"])
        self.assertEqual([view.toPlainText() for view in views], ["", "", ""])  # only shown, never copied or found
        self.assertFalse(ui.galleryCopyPositiveButton.isEnabled())

    def rename_in_gallery(self, name):
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: (name, True)):
            self.click(self.ui.galleryRenameFileButton)

    def test_gallery_file_can_be_renamed(self):
        ui, root = self.ui, self.open_gallery()
        picture = self.picture("fox.png", prompt=json.dumps(self.GRAPH))
        self.gallery_add(picture, category="Animals")
        ui.galleryList.setCurrentRow(0)
        asked = []
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: asked.append(k["text"]) or ("", False)):
            self.click(ui.galleryRenameFileButton)
        self.assertEqual(asked, ["fox"])  # the name without its extension
        self.rename_in_gallery("Red fox in snow")
        self.assertEqual(self.boxes, [])
        self.assertEqual(sorted(p.name for p in (root / "0001").iterdir()), ["Red fox in snow.png", "info.json", "thumb.jpg"])
        self.assertTrue(picture.is_file())  # the file it was added from keeps its name
        self.assertEqual(json.loads((root / "gallery.json").read_text("utf-8"))["items"][0]["file"], "Red fox in snow.png")
        self.assertEqual(json.loads((root / "0001/info.json").read_text("utf-8"))["file"], "Red fox in snow.png")
        self.assertEqual(ui.galleryTitle.text(), "0001   Red fox in snow.png")
        self.assertEqual(ui.galleryPositiveView.toPlainText(), "a red fox, {snow}")  # still selected, prompt kept
        self.rename_in_gallery("Red fox.PNG")  # typed with its extension: not doubled
        self.assertTrue((root / "0001/Red fox.png").is_file())
        self.rename_in_gallery("red fox")  # only capitals change
        self.assertEqual(sorted(p.name for p in (root / "0001").iterdir())[0], "info.json")
        self.assertTrue((root / "0001/red fox.png").is_file())
        for bad, says in (("a/b", "can't contain"), ("CON", "doesn't allow"),
                          ("...", "Type a name")):
            self.rename_in_gallery(bad)
            self.assertIn(says, self.boxes.pop())
        self.assertTrue((root / "0001/red fox.png").is_file())
        with self.assertRaisesRegex(ValueError, "used by the gallery itself"):  # a JPEG could clash with a thumbnail
            self.gallery_add(self.photo())
            self.window.gallery.gallery.rename_file("0002", "thumb")
        self.assertTrue((root / "0002/photo.jpg").is_file())
        self.restart()
        self.click(self.ui.galleryPageButton)
        self.gallery_idle()
        self.ui.galleryList.setCurrentRow(0)
        self.assertEqual(self.ui.galleryTitle.text(), "0001   red fox.png")

    def test_gallery_sorting(self):
        root = self.open_gallery()
        self.gallery_add(self.picture("b.png"), self.picture("C.png"), self.picture("a.png"))
        list_file = root / "gallery.json"
        data = json.loads(list_file.read_text("utf-8"))
        for item, saved in zip(data["items"], ("2026-12-03 10:00", "2026-12-01 10:00", "2026-12-01 10:00")):
            item["saved"] = saved
        data["items"][1]["title"] = "Zebra"  # C.png goes by its title
        list_file.write_text(json.dumps(data), "utf-8")
        for name, size in (("0001/b.png", 3000), ("0002/C.png", 2000), ("0003/a.png", 1000)):
            (root / name).write_bytes(b"x" * size)
        self.window.gallery.refresh()
        before = list_file.read_bytes()

        def order(text):
            self.sort_gallery(text)
            view = self.ui.galleryList
            return [int(view.item(row).data(gallery_page.ROLE)["id"]) for row in range(view.count())]
        self.assertEqual(self.sort_at_start, "Newest")
        self.assertEqual(order("Newest"), [1, 3, 2])  # 2 and 3 in the same minute: the higher number is newer
        self.assertEqual(order("Oldest"), [2, 3, 1])
        self.assertEqual(order("Name A–Z"), [3, 1, 2])
        self.assertEqual(order("Name Z–A"), [2, 1, 3])
        self.assertEqual(order("Largest file"), [1, 2, 3])
        self.assertEqual(order("Smallest file"), [3, 2, 1])
        self.assertEqual(list_file.read_bytes(), before)  # sorting changes nothing in the gallery
        self.ui.galleryList.setCurrentRow(0)
        extra = self.dir / "extra.png"
        extra.write_bytes(b"x" * 9000)
        self.window.gallery.gallery.add_files("0003", [str(extra)])
        self.window.gallery.refresh()
        self.assertEqual(order("Largest file"), [3, 1, 2])  # all the files in an item count
        self.assertEqual(self.ui.galleryList.currentItem().data(gallery_page.ROLE)["id"], "0003")  # still selected
        self.restart()
        self.assertEqual(self.sort_at_start, "Newest")  # not remembered

    def test_gallery_keeps_files_and_prompts(self):
        ui, root = self.ui, self.open_gallery()
        picture, clip = self.picture("fox.png", prompt=json.dumps(self.GRAPH)), self.clip()
        original = picture.read_bytes()
        self.gallery_add(picture, clip, category="Animals", sub="Foxes")
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.rows(), ["0001", "0002 - 2s"])
        self.assertEqual(self.tree(), ["All (2)", "Animals (2)", "Foxes (2)", "Uncategorized (0)"])
        for size in (60, 120, 300):
            ui.gallerySizeSlider.setValue(size)
            self.gallery_idle()
            first, second = (ui.galleryList.visualItemRect(ui.galleryList.item(i)) for i in (0, 1))
            self.assertFalse(first.intersects(second), (size, first, second))
            self.assertLessEqual(second.right(), ui.galleryList.viewport().width())
        ui.galleryList.setCurrentRow(0)
        self.assertEqual(ui.galleryPositiveView.toPlainText(), "a red fox, {snow}")
        self.assertEqual(ui.galleryNegativeView.toPlainText(), "blurry")
        self.assertIn("1234567890123", ui.gallerySettingsView.toPlainText())
        self.assertEqual((root / "0001/fox.png").read_bytes(), original)
        self.assertEqual(picture.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in (root / "0002").iterdir()),
                         ["clip.mp4", "info.json", "thumb.jpg", "thumb_end.jpg", "thumb_mid.jpg"])
        ui.galleryImagesCheck.setChecked(True)
        self.assertEqual((self.rows(), self.tree()), (["0001"], ["All (1)", "Animals (1)", "Foxes (1)"]))
        ui.galleryImagesCheck.setChecked(False)
        ui.gallerySizeSlider.setValue(160)
        self.restart()
        self.click(self.ui.galleryPageButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002 - 2s"])
        self.assertEqual(self.ui.gallerySizeSlider.value(), 160)

    def test_the_file_list_keeps_its_height_on_every_tab(self):
        tabs, app = self.ui.settingsTabs, QApplication.instance()
        for size in ((1100, 700), (1280, 760), (1920, 1030)):
            self.ui.resize(*size)
            heights = set()
            for index in range(tabs.count()):
                if tabs.isTabVisible(index):
                    tabs.setCurrentIndex(index)
                    app.processEvents()
                    app.processEvents()
                    heights.add((self.ui.fileList.height(), tabs.height()))
            self.assertEqual(len(heights), 1, f"{size}: {heights}")
        self.assertLessEqual(self.ui.minimumSizeHint().height(), SMALLEST[1])

    def test_wider_fonts_still_fit_the_smallest_window(self):  # as on Linux
        ui, app = self.ui, QApplication.instance()
        before = app.font()
        self.addCleanup(app.setFont, before)
        self.open_gallery()
        wide = app.font()
        for stretch in (115, 120, 125, 130):  # how wide the font is to begin with differs between computers
            wide.setStretch(stretch)
            app.setFont(wide)
            for widget in app.allWidgets():
                widget.setFont(wide)
            QTest.qWait(200)
            if ui.minimumSizeHint().width() > 1100:
                break
        self.assertGreater(ui.minimumSizeHint().width(), 1100)  # too wide as it is
        self.window.fit_page_buttons()  # as when Kexvyn starts
        self.window.fit_to_fonts()
        widest = 1230 if sys.platform == "darwin" else SMALLEST[0]  # a Mac's stretched fonts need 1201 to 1211
        ui.resize(1100, 700)
        ui.gallerySplitter.setSizes([600, 10, 600])  # the list as narrow as it goes
        QTest.qWait(100)
        self.assertLessEqual(ui.width(), widest)
        for name in ("gallerySmallButton", "galleryMediumButton", "galleryLargeButton",
                     *kexvyn_app.PAGE_BUTTONS.values()):
            button = getattr(ui, name)
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), name)
        self.click(ui.feedPageButton)  # its size buttons need room too
        QTest.qWait(100)
        self.assertLessEqual(ui.width(), widest)
        for name in ("feedSmallButton", "feedMediumButton", "feedLargeButton"):
            button = getattr(self.window.feed.ui, name)
            self.assertGreaterEqual(button.width(), button.sizeHint().width(), name)

    def test_the_saved_size_comes_back_with_wider_fonts(self):  # as on Linux
        app = QApplication.instance()
        before = app.font()
        self.addCleanup(app.setFont, before)
        wide = app.font()
        wide.setStretch(109)  # too wide as it is, but it fits once the buttons are narrower
        app.setFont(wide)
        self.restart()  # Kexvyn starts with the wide font
        self.ui.resize(SMALLEST[0], 760)
        self.restart()
        self.assertEqual((self.ui.width(), self.ui.height()), (SMALLEST[0], 760))

    def test_gallery_thumbnail_sizes(self):
        ui = self.ui
        self.open_gallery()
        self.gallery_add(self.picture("a.png"))
        slider = ui.gallerySizeSlider
        presets = ((ui.gallerySmallButton, 70), (ui.galleryMediumButton, 100), (ui.galleryLargeButton, 170))
        blue = lambda: [size for button, size in presets if button.isChecked()]  # noqa: E731
        self.assertEqual((blue(), slider.value(), slider.isVisible()), ([100], 100, True))
        heights = []
        for button, size in presets:
            self.click(button)
            self.gallery_idle()
            self.assertEqual((blue(), slider.value()), ([size], size))
            heights.append(ui.galleryList.visualItemRect(ui.galleryList.item(0)).height())
        self.assertEqual(heights, sorted(set(heights)))  # each larger than the one before
        self.click(ui.galleryLargeButton)  # again: it stays chosen
        self.assertEqual(blue(), [170])
        slider.setValue(220)
        self.assertEqual(blue(), [])  # a size of your own
        slider.setValue(70)
        self.assertEqual(blue(), [70])
        # one row, from left to right: sort, how many files, space, the buttons, the size and the spacing
        whole = [ui.gallerySortCombo, ui.galleryCountLabel, *(button for button, _size in presets), slider,
                 ui.gallerySpacingTitle, ui.gallerySpacingSlider]
        spaces = []
        for size, parts in (((1100, 700), [600, 10, 600]), ((1100, 700), [300, 500, 300]), ((1700, 900), [300, 1100, 300])):
            ui.resize(*size)
            ui.gallerySplitter.setSizes(parts)  # the first time with the list as narrow as it goes
            QTest.qWait(100)
            self.assertEqual(ui.width(), size[0])
            self.assertEqual(ui.galleryCountLabel.text(), "1 file")
            row = [part for part in whole if part.isVisible()]  # the word Spacing hides when there is no room
            for part, following in zip(row, row[1:]):
                self.assertLess(part.geometry().right(), following.x())
            self.assertLess(row[-1].geometry().right(), ui.galleryListCard.width() - 11)
            for part in row:
                if part in (slider, ui.gallerySpacingSlider):
                    continue
                self.assertGreaterEqual(part.width(), part.sizeHint().width(), part.objectName())
            self.assertLessEqual(max(abs(part.geometry().center().y() - row[0].geometry().center().y()) for part in row), 1)
            spaces.append(row[2].x() - row[1].geometry().right())
        self.assertLessEqual(spaces[0], spaces[1])  # the sliders and the word Spacing get the room first
        self.assertLess(spaces[1], spaces[2])
        self.assertIn(ui.gallerySpacingTitle, row)  # there is room in the large window
        # the space between the files
        self.gallery_add(self.picture("b.png"))
        self.assertEqual(ui.galleryCountLabel.text(), "2 files")

        def step():
            QApplication.processEvents()
            first, second = (ui.galleryList.visualItemRect(ui.galleryList.item(i)) for i in (0, 1))
            return second.left() - first.right() - 1
        ui.gallerySpacingSlider.setValue(0)
        self.assertEqual(step(), 0)
        ui.gallerySpacingSlider.setValue(30)
        self.assertEqual(step(), 30)
        self.assertIn("30 px", ui.gallerySpacingSlider.toolTip())
        # remembered
        slider.setValue(220)
        self.restart()
        self.assertEqual((self.ui.gallerySpacingSlider.value(), self.ui.galleryList.spacing()), (30, 30))
        self.assertEqual((self.ui.gallerySizeSlider.value(), self.ui.galleryMediumButton.isChecked()), (220, False))
        self.ui.gallerySizeSlider.setValue(170)
        self.restart()
        self.assertEqual((self.ui.gallerySizeSlider.value(), self.ui.galleryLargeButton.isChecked()), (170, True))
        self.assertFalse(self.ui.galleryMediumButton.isChecked())

    def test_files_dropped_on_the_details_join_the_item(self):
        ui, page = self.ui, self.window.gallery
        root = self.open_gallery()
        self.gallery_add(self.picture("a.png"))
        card, other = ui.galleryDetailCard, self.picture("other.png")
        self.assertTrue(card.acceptDrops())
        self.assertEqual([w.objectName() for w in card.findChildren(QWidget) if w.acceptDrops()], [])

        def drag(kind, mime):
            args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            point = QPointF(20, 20)
            event = {QEvent.Type.DragEnter: lambda: QDragEnterEvent(point.toPoint(), *args),
                     QEvent.Type.Drop: lambda: QDropEvent(point, *args)}[kind]()
            event.ignore()
            QApplication.sendEvent(card, event)
            return event.isAccepted()

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(other))])
        ui.galleryList.setCurrentRow(0)
        self.assertTrue(drag(QEvent.Type.DragEnter, mime))
        self.assertEqual((page.drop_mark.isHidden(), page.drop_mark.text()), (False, "Add to 0001"))
        self.assertEqual(page.drop_mark.size(), card.size())
        QApplication.sendEvent(card, QDragLeaveEvent())
        self.assertTrue(page.drop_mark.isHidden())
        drag(QEvent.Type.DragEnter, mime)
        self.assertTrue(drag(QEvent.Type.Drop, mime))
        QTest.qWait(50)
        self.gallery_idle()
        self.assertTrue(page.drop_mark.isHidden())
        self.assertEqual([p.name for p in (root / "0001" / "versions").iterdir()], ["other.png"])
        self.assertEqual(self.rows(), ["0001"])
        # an item dragged from the Gallery itself is ignored
        own = QMimeData()
        own.setUrls([QUrl.fromLocalFile(str(other))])
        own.setData(gallery_page.GALLERY_DRAG, b"1")
        self.assertFalse(drag(QEvent.Type.DragEnter, own))
        self.assertTrue(page.drop_mark.isHidden())
        # nothing selected: a new item, as anywhere else on the page
        ui.galleryList.setCurrentRow(-1)
        self.assertTrue(drag(QEvent.Type.DragEnter, mime))
        self.assertTrue(page.drop_mark.isHidden())
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            drag(QEvent.Type.Drop, mime)
            QTest.qWait(50)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002"])

    def test_files_dropped_on_an_item_in_the_list_join_it(self):
        ui, page = self.ui, self.window.gallery
        root = self.open_gallery()
        self.gallery_add(*(self.picture(f"{i}.png") for i in range(12)))
        ui.gallerySizeSlider.setValue(220)  # so there is something to scroll
        QTest.qWait(300)
        view, other = ui.galleryList, self.picture("other.png")
        area = view.viewport()
        view.setCurrentRow(0)
        view.verticalScrollBar().setValue(0)

        def drag(kind, mime, point):
            args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            event = QDropEvent(QPointF(point), *args) if kind == QEvent.Type.Drop else QDragEnterEvent(point, *args)
            event.ignore()
            QApplication.sendEvent(area, event)
            return event.isAccepted()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(other))])
        second = view.visualItemRect(view.item(1)).center()
        name = view.item(1).data(gallery_page.ROLE)["id"]
        self.assertTrue(drag(QEvent.Type.DragEnter, mime, second))
        self.assertEqual((page.item_mark.isHidden(), page.item_mark.text()), (False, f"Add to {name}"))
        self.assertEqual(page.item_mark.geometry(), view.visualItemRect(view.item(1)))
        QApplication.sendEvent(area, QDragLeaveEvent())
        self.assertTrue(page.item_mark.isHidden())
        drag(QEvent.Type.DragEnter, mime, second)
        self.assertTrue(drag(QEvent.Type.Drop, mime, second))
        QTest.qWait(50)
        self.gallery_idle()
        self.assertTrue(page.item_mark.isHidden())
        self.assertEqual([p.name for p in (root / name / "versions").iterdir()], ["other.png"])
        self.assertEqual(len(self.rows()), 12)
        self.assertEqual(page.current()["id"], name)  # selected, so the added file is seen
        # held near the bottom, the list scrolls; it stops when the files leave
        bar = view.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(0)
        drag(QEvent.Type.DragEnter, mime, QPoint(second.x(), area.height() - 5))
        QTest.qWait(200)
        self.assertGreater(bar.value(), 0)
        QApplication.sendEvent(area, QDragLeaveEvent())
        self.assertFalse(page.hold_timer.isActive())
        # an item dragged from the Gallery itself is ignored
        own = QMimeData()
        own.setUrls([QUrl.fromLocalFile(str(other))])
        own.setData(gallery_page.GALLERY_DRAG, b"1")
        self.assertFalse(drag(QEvent.Type.DragEnter, own, second))
        # between the items: a new item
        bar.setValue(bar.maximum())
        gap = next(QPoint(x, y) for y in range(area.height() - 1, 0, -3) for x in range(area.width() - 1, 0, -3)
                   if view.itemAt(QPoint(x, y)) is None)
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            drag(QEvent.Type.DragEnter, mime, gap)  # Qt only takes a drop after the drag came in
            self.assertTrue(page.item_mark.isHidden())
            self.assertTrue(drag(QEvent.Type.Drop, mime, gap))
            QTest.qWait(50)
        self.gallery_idle()
        self.assertEqual(len(self.rows()), 13)

    def test_choose_the_thumbnail_of_an_item(self):
        ui, page = self.ui, self.window.gallery
        root = self.open_gallery()
        folder, button = root / "0001", ui.galleryThumbnailButton
        sources = {}
        for name, color in (("red.png", "#ff0000"), ("green.png", "#00ff00")):
            image = QImage(300, 200, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            image.save(str(self.dir / name))
            sources[name] = self.dir / name
        self.gallery_add(sources["red.png"])
        ui.galleryList.setCurrentRow(0)
        self.assertTrue(ui.galleryVersionsBox.isHidden())  # one file: nothing to choose
        page.add_to(page.current(), [str(sources["green.png"]), str(self.clip("blue.mp4", seconds=4))])
        self.gallery_idle()
        kept = page.gallery

        def files():
            return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
                    if path.is_file() and not path.name.startswith("gallery.json") and path.parent.name != "cover"}
        before = files()

        def color():
            """The main colour of the thumbnail in the list, and how many pictures it is of."""
            item = page.current()
            image = page.picture(item).toImage()
            found = image.pixelColor(image.width() // 4, image.height() // 2)
            return max(("red", "green", "blue"), key=lambda name: getattr(found, name)()), len(kept.thumbs(item))

        def pick(name):
            strip = ui.galleryVersionsList
            strip.setCurrentRow(next(i for i in range(strip.count()) if Path(strip.item(i).data(gallery_page.ROLE)).name == name))

        def use(name):
            pick(name)
            self.assertTrue(button.isEnabled())
            self.click(button)
            self.gallery_idle()
            self.assertFalse(button.isEnabled())  # it is the thumbnail now
            self.assertEqual(page.version().name if page.version() else "red.png", name)  # still picked
        self.assertEqual(color(), ("red", 1))
        pick("red.png")
        self.assertFalse(button.isEnabled())
        # another picture, and a clip with its three frames. The user's files and the first thumbnail stay as they were
        use("green.png")
        self.assertEqual(color(), ("green", 1))
        use("blue.mp4")
        self.assertEqual(color(), ("blue", 3))
        self.assertEqual(files(), before)
        self.assertEqual([edit.get("thumbnail") for edit in page.current()["edits"]], [None, True])
        # the + To item window of the Feed shows the same one
        window = ItemWindow([str(sources["red.png"])], ui, kept.load()["items"], root)
        self.assertEqual(window.gallery.thumbs(page.current())[0].parent.name, "cover")
        window.task.wait()
        window.deleteLater()
        # the window for category and thumbnails is about the clip that is shown
        self.assertIn("thumbnails", ui.galleryFilingButton.toolTip())
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), [1.0, 2.0, 3.0]) if
                          Path(dialog.path).name == "blue.mp4" else None):
            self.click(ui.galleryFilingButton)
        self.assertEqual(page.current()["edits"][1]["thumb_at"], [1.0, 2.0, 3.0])
        self.assertEqual({k: v for k, v in files().items() if "info" not in k}, {k: v for k, v in before.items() if "info" not in k})
        # renamed, after a restart, and with its pictures lost, it is still shown
        kept.rename_edit("0001", folder / "versions" / "blue.mp4", "sea")
        self.window.save_state()
        shutil.rmtree(folder / "cover")
        self.restart()
        ui, page, button = self.ui, self.window.gallery, self.ui.galleryThumbnailButton
        kept = page.gallery
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        ui.galleryList.setCurrentRow(0)
        self.assertEqual((kept.shown(page.current()).name, color()), ("sea.mp4", ("blue", 3)))
        # deleted: the item's own file is shown; Undo brings the choice back
        pick("sea.mp4")
        with patch.object(page, "confirm", lambda *a: True):
            self.click(ui.galleryRemoveButton)
        self.gallery_idle()
        self.assertEqual(self.boxes, [])  # such as: another program is using the file
        self.assertEqual(color(), ("red", 1))
        page.undo()
        self.gallery_idle()
        self.assertEqual(color(), ("blue", 3))
        # a file no picture can be taken from: said, and the thumbnail stays
        (folder / "versions" / "green.png").write_bytes(b"damaged")
        pick("green.png")
        self.click(button)
        self.gallery_idle()
        self.assertIn("No picture could be taken from green.png", self.boxes.pop())
        self.assertEqual(color(), ("blue", 3))
        self.assertTrue(button.isEnabled())
        # back to the item's own file: nothing extra is left behind
        use("red.png")
        self.assertEqual(color(), ("red", 1))
        self.assertFalse((folder / "cover").exists())
        self.assertFalse([path for path in folder.iterdir() if path.name.startswith("new-thumbs")])

    def test_undo_does_not_give_an_item_two_thumbnails(self):
        root = self.dir / "own"
        root.mkdir()
        kept = gallery.Gallery(root)
        kept.add(self.picture("a.png"))
        one, two = kept.add_files("0001", [self.picture("b.png"), self.picture("c.png")])[0]

        def marked():
            return [Path(edit["path"]).name for edit in kept.load()["items"][0]["edits"] if edit.get("thumbnail")]
        kept.set_thumbnail("0001", one)
        removed = kept.remove_edit("0001", one)
        kept.set_thumbnail("0001", two)
        kept.restore_edit(removed)
        self.assertEqual(marked(), ["c.png"])
        removed = kept.remove_edit("0001", two)
        kept.set_thumbnail("0001", None)
        kept.restore_edit(removed)
        self.assertEqual(marked(), [])

    def test_gallery_models_and_loras(self):
        ui = self.ui
        self.open_gallery()
        flux = json.loads(json.dumps(self.GRAPH))
        flux["1"]["inputs"]["ckpt_name"] = "flux-dev.safetensors"
        flux["5"]["inputs"]["lora_name"] = "anime.safetensors"
        same_model = json.loads(json.dumps(self.GRAPH))
        same_model["5"]["inputs"]["lora_name"] = "anime.safetensors"
        self.gallery_add(self.picture("fox.png", prompt=json.dumps(self.GRAPH)),  # wan <2> + style
                         self.picture("cat.png", prompt=json.dumps(flux)),  # flux-dev + anime
                         self.picture("owl.png", prompt=json.dumps(same_model)),  # wan <2> + anime
                         self.picture("plain.png"), category="Animals")  # none

        def names(view):
            return [view.item(i).text() for i in range(view.count())]
        models, loras = ui.galleryModelsList, ui.galleryLorasList
        self.assertTrue(ui.galleryModelsPanel.isHidden())
        self.click(ui.galleryModelsButton)
        self.assertFalse(ui.galleryModelsPanel.isHidden())
        self.assertTrue(ui.galleryTree.isHidden())  # the lists take the categories' place
        self.assertEqual(names(models), ["flux-dev.safetensors  (1)", "wan <2>.safetensors  (2)"])
        self.assertEqual(names(loras), ["anime.safetensors  (2)", "style.safetensors  (1)"])
        self.assertFalse(ui.galleryModelsClearButton.isEnabled())
        # a model: only its files, and the LoRAs counted among them
        models.itemClicked.emit(models.item(1))
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0003"])
        self.assertEqual(names(loras), ["anime.safetensors  (1)", "style.safetensors  (1)"])
        self.assertTrue(models.item(1).isSelected())
        # and a LoRA too: both must have been used
        loras.itemClicked.emit(loras.item(0))
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0003"])
        self.assertEqual(names(models), ["flux-dev.safetensors  (1)", "wan <2>.safetensors  (1)"])
        loras.itemClicked.emit(loras.item(0))  # clicked again: off
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0003"])
        # the search narrows both lists; a picked name stays so it can be clicked off
        QTest.keyClicks(ui.galleryModelsSearch, "FLUX")
        self.assertEqual(names(models), ["flux-dev.safetensors  (1)", "wan <2>.safetensors  (2)"])
        self.assertEqual(names(loras), ["Nothing found"])
        ui.galleryModelsSearch.clear()
        self.click(ui.galleryModelsClearButton)  # Show all
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002", "0003", "0004"])
        # a model none of the shown files used: says so
        models.itemClicked.emit(models.item(0))
        ui.galleryVideosCheck.setChecked(True)  # videos only: there are none
        self.gallery_idle()
        self.assertEqual(self.rows(), [])
        self.assertEqual(ui.galleryEmptyLabel.text(), "No files here were made with the picked model.")
        ui.galleryVideosCheck.setChecked(False)
        # Models off: every file and the categories again
        self.click(ui.galleryModelsButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002", "0003", "0004"])
        self.assertFalse(ui.galleryTree.isHidden())
        self.assertEqual(self.tree(), ["All (4)", "Animals (4)", "Uncategorized (0)"])

    def test_gallery_file_can_be_dragged_out(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.picture("fox.png", prompt=json.dumps(self.GRAPH)))
        view = ui.galleryList
        start = view.visualItemRect(view.item(0)).center()
        dragged = []

        def drag(drag_object, *_args):
            dragged.append(drag_object.mimeData())
            return Qt.DropAction.CopyAction
        with patch.object(gallery_page.QDrag, "exec", drag):
            QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
            far = QPointF(start.x() + 40, start.y())
            QApplication.sendEvent(view.viewport(), QMouseEvent(
                QEvent.Type.MouseMove, far, view.viewport().mapToGlobal(far), Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=far.toPoint())
        data, = dragged  # one drag, with the gallery's own copy: ComfyUI reads the workflow from it
        self.assertEqual([Path(url.toLocalFile()) for url in data.urls()], [root / "0001" / "fox.png"])
        self.assertTrue(data.hasFormat(gallery_page.GALLERY_DRAG))
        # let go on the Gallery again: not added a second time
        rest = Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        enter = QDragEnterEvent(QPoint(50, 50), *rest)
        QApplication.sendEvent(self.ui, enter)
        self.assertFalse(enter.isAccepted())
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001"])
        # a click without moving is still a click
        view.setCurrentItem(None)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=start)
        self.assertEqual(view.currentRow(), 0)

    def test_dragged_out_is_the_file_the_thumbnail_shows(self):
        view, root = self.ui.galleryList, self.open_gallery()
        self.gallery_add(self.picture("fox.png"))
        page, gallery = self.window.gallery, self.window.gallery.gallery
        versions = root / "0001" / gallery_page.VERSIONS
        versions.mkdir()
        logo = versions / "fox_logo.png"
        shutil.copyfile(self.picture("other.png"), logo)
        gallery.add_edit("0001", str(logo))

        def dragged():
            page.refresh()
            self.gallery_idle()
            files = []
            with patch.object(gallery_page.QDrag, "exec", lambda drag, *_args: files.extend(drag.mimeData().urls())):
                page.drag_out(view.item(0))
            return [Path(url.toLocalFile()) for url in files]
        own = root / "0001" / "fox.png"
        self.assertEqual(dragged(), [own])  # a new version alone changes nothing
        gallery.set_thumbnail("0001", str(logo))
        self.assertEqual(dragged(), [logo])
        logo.rename(self.dir / "gone.png")
        self.assertEqual(dragged(), [own])  # that version is gone: the item's own file
        (self.dir / "gone.png").rename(logo)
        gallery.set_thumbnail("0001", None)
        self.assertEqual(dragged(), [own])

    def test_gallery_export(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.clip())
        ui.galleryList.setCurrentRow(0)
        out = self.dir / "exported"
        out.mkdir()
        self.assertTrue(ui.galleryExportButton.isEnabled())

        def export(choice, folder=out, button="exportButton", name=None):
            def run(dialog):
                dialog.findChild(QPushButton, choice).click()
                if name is not None:
                    dialog.nameEdit.setText(name)
                dialog.findChild(QPushButton, button).click()
                if dialog.isVisible():  # a name that isn't allowed: the window stays open
                    dialog.reject()
                return 0
            with patch.object(QDialog, "exec", run), \
                    patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(folder)):
                self.click(ui.galleryExportButton)
        thumbs = ["thumb.jpg", "thumb_end.jpg", "thumb_mid.jpg"]
        export("fileButton")
        export("fileButton")  # the name is taken: a new one, nothing overwritten
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["clip.mp4", "clip_2.mp4"])
        self.assertEqual((out / "clip.mp4").read_bytes(), (root / "0001" / "clip.mp4").read_bytes())
        export("allButton")
        self.assertEqual(sorted(p.name for p in (out / "clip").iterdir()), ["clip.mp4", *thumbs])  # no info.json
        export("zipButton")
        with zipfile.ZipFile(out / "clip.zip") as archive:
            self.assertEqual(sorted(archive.namelist()), ["clip.mp4", *thumbs])
        self.assertTrue(ui.galleryStatus.text().startswith("Exported to"))
        export("fileButton", button="cancelButton")  # Cancel: nothing
        self.assertEqual(len(list(out.iterdir())), 4)
        self.assertEqual(self.window.gallery.export_how, "zip")  # the last export's choice is offered next time
        export("fileButton", folder=root / "0001")  # never into the gallery folder
        self.assertIn("outside the gallery folder", self.boxes.pop())
        self.assertEqual(sorted(p.name for p in (root / "0001").iterdir()), ["clip.mp4", "info.json", *thumbs])
        # another name: for the file, inside the folder, and for the zip; the thumbnails keep theirs
        export("fileButton", name="Holiday.mp4")  # typed with its ending: not doubled
        export("allButton", name="Holiday")
        export("zipButton", name="Holiday")
        self.assertTrue((out / "Holiday.mp4").is_file())
        self.assertEqual(sorted(p.name for p in (out / "Holiday").iterdir()), ["Holiday.mp4", *thumbs])
        with zipfile.ZipFile(out / "Holiday.zip") as archive:
            self.assertEqual(sorted(archive.namelist()), ["Holiday.mp4", *thumbs])
        export("fileButton", name="")  # empty: the file's own name
        self.assertTrue((out / "clip_3.mp4").is_file())
        before = len(list(out.iterdir()))
        self.boxes.clear()
        with patch.object(gallery_page.QMessageBox, "warning", lambda *a: self.boxes.append(a[2])):
            export("fileButton", name="a:b")
            export("zipButton", name="con")
        self.assertIn("can't contain", self.boxes[0])
        self.assertIn("doesn't allow", self.boxes[1])
        self.assertEqual(len(list(out.iterdir())), before)  # nothing exported
        self.window.save_state()
        self.restart()
        self.assertEqual((Path(self.window.gallery.export_folder), self.window.gallery.export_how), (out, "file"))

    def save_from_gallery(self, where="item", folder=None, button="saveButton"):
        """Press Start with a file from the Gallery in the list, and answer where the result goes."""
        asked = []

        def ask(*args):
            asked.append(args[2])
            return str(folder) if folder is not None else ""

        def run(dialog):
            (dialog.itemButton if where == "item" else dialog.customButton).click()
            dialog.findChild(QPushButton, button).click()
            return 0
        with patch.object(QDialog, "exec", run), patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", ask):
            self.export()
        return asked

    def test_item_buttons_wrap_and_have_names(self):
        ui = self.ui
        feed = self.window.feed.ui
        for box, comfy_on in ((ui.galleryItemButtons, False), (ui.galleryItemButtons, True),
                              (feed.feedFileButtons, False), (feed.feedFileButtons, True)):
            self.window.show_generate_buttons(comfy_on)
            buttons = [button for button in box.findChildren(QPushButton) if not button.isHidden()]
            for button in buttons:  # an icon alone needs a name to point at, and for a screen reader
                if not button.text():
                    self.assertFalse(button.icon().isNull(), button.objectName())
                    self.assertTrue(button.toolTip() and button.accessibleName(), button.objectName())
            wrap = box.layout()
            one, three = wrap.heightForWidth(2000), wrap.heightForWidth(200)
            self.assertEqual(one, max(button.minimumHeight() for button in buttons))  # room enough: one row
            self.assertGreater(three, 2 * one)
            box.resize(200, three)
            wrap.setGeometry(box.rect())
            for button in buttons:  # none outside the box, and none on top of another
                self.assertTrue(box.rect().contains(button.geometry()), button.objectName())
                self.assertFalse(any(button.geometry().intersects(other.geometry())
                                     for other in buttons if other is not button), button.objectName())

    def test_version_is_in_the_title(self):
        self.assertEqual(self.ui.windowTitle(), f"Kexvyn {__version__}")

    def test_gallery_edit_in_video_and_images(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.clip())
        self.gallery_add(self.picture("fox.png"))
        self.assertEqual(self.rows(), ["0001 - 2s", "0002"])
        ui.galleryList.setCurrentRow(0)  # the clip
        self.assertTrue(ui.galleryEditButton.toolTip().startswith("Edit in Video"))
        self.assertEqual(ui.galleryEditButton.property("iconName"), "film")
        ui.galleryList.setCurrentRow(1)
        self.assertTrue(ui.galleryEditButton.toolTip().startswith("Edit in Image"))
        self.assertEqual(ui.galleryEditButton.property("iconName"), "image")
        self.click(ui.galleryEditButton)  # the picture goes to the Image page, selected
        self.assertIs(ui.pages.currentWidget(), ui.videoPage)
        self.assertEqual(self.window.mode, "image")
        self.assertTrue(ui.imagesPageButton.isChecked())
        self.assertEqual(Path(ui.fileList.currentItem().data(kexvyn_app.PATH_ROLE)), root / "0002" / "fox.png")
        self.click(ui.galleryPageButton)
        ui.galleryList.setCurrentRow(0)
        self.click(ui.galleryEditButton)  # the clip goes to the Video page
        self.assertEqual(self.window.mode, "video")
        self.assertTrue(ui.videoPageButton.isChecked())
        clip = root / "0001" / "clip.mp4"
        self.assertEqual(Path(ui.fileList.currentItem().data(kexvyn_app.PATH_ROLE)), clip)
        self.click(ui.galleryPageButton)
        self.click(ui.galleryEditButton)  # again: listed once, still selected
        self.assertEqual(ui.fileList.count(), 1)
        # saving "next to the file" asks where instead: in the item's versions folder, or a chosen folder
        self.add_logo()
        out = self.dir / "edited"
        out.mkdir()
        self.save_from_gallery(button="cancelButton")  # Cancel: nothing saved
        self.assertEqual(self.saved(), [])
        self.save_from_gallery("custom", root / "0001", button="cancelButton")  # never into the gallery
        self.assertIn("outside the gallery folder", self.boxes.pop())
        self.save_from_gallery("custom", out)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.saved(), [out / "clip_logo.mp4"])
        self.assertEqual(sorted(p.name for p in (root / "0001").iterdir()),
                         ["clip.mp4", "info.json", "thumb.jpg", "thumb_end.jpg", "thumb_mid.jpg"])
        asked = self.save_from_gallery("custom", self.dir)  # the next time it starts in the folder used last
        self.assertEqual(asked[-1], str(out))
        # in the gallery item: a versions folder there, and a new name each time, never replacing one
        self.save_from_gallery("item")
        self.save_from_gallery("item")
        self.assertEqual(sorted(p.name for p in (root / "0001" / "versions").iterdir()), ["clip_logo.mp4", "clip_logo_2.mp4"])
        self.assertEqual(self.saved(), [root / "0001" / "versions" / "clip_logo_2.mp4"])
        self.assertEqual(self.window.version_where, "item")  # offered first next time, also after a restart

    def test_gallery_edited_versions(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.clip())
        self.gallery_add(self.picture("fox.png"))
        page = self.window.gallery
        ui.galleryList.setCurrentRow(0)
        self.assertFalse(ui.galleryVersionsBox.isVisibleTo(ui.galleryPage))  # no versions yet
        plain = ui.galleryList.item(0).icon().pixmap(400, 200).toImage()
        # two saves from the gallery's copy of the clip
        self.click(ui.galleryEditButton)
        self.add_logo()
        out, other = self.dir / "edited", self.dir / "other"
        out.mkdir()
        other.mkdir()
        for folder in (out, out, other):  # saved again in the same place: still one version there
            self.save_from_gallery("custom", folder)
        self.assertEqual(self.saved(), [other / "clip_logo.mp4"])
        item = next(item for item in page.data["items"] if item["id"] == "0001")
        self.assertEqual([Path(edit["path"]) for edit in item["edits"]], [out / "clip_logo.mp4", other / "clip_logo.mp4"])
        self.assertNotIn("edits", next(item for item in page.data["items"] if item["id"] == "0002"))
        # the badge: the thumbnail is drawn with it
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        QTest.qWait(300)  # the thumbnails load a few at a time
        ui.galleryList.setCurrentRow(0)
        self.assertNotEqual(ui.galleryList.item(0).icon().pixmap(400, 200).toImage(), plain)
        # the Versions list: the original, then the newest first
        self.assertTrue(ui.galleryVersionsBox.isVisibleTo(ui.galleryPage))
        versions = ui.galleryVersionsList
        self.assertEqual(versions.count(), 3)
        self.assertTrue(versions.item(0).text().startswith("Original"))
        self.assertIn("in other", versions.item(1).toolTip())
        self.assertTrue(versions.item(1).text().startswith("clip_logo.mp4\n"))
        self.assertEqual(versions.currentRow(), 0)  # the original: the buttons work on the item
        versions.setCurrentRow(1)  # a version: now they work on it
        self.assertTrue(ui.galleryOpenButton.isEnabled())
        self.window.feed.open_with = feed_page.WINDOWS  # Open uses the Windows program, as chosen in Settings
        opened = []
        with patch.object(gallery_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())), \
                patch.object(gallery_page, "show_in_folder", lambda path: opened.append(f"folder {Path(path).name}")):
            self.click(ui.galleryOpenButton)
            self.click(ui.gallerySourceButton)
        self.assertEqual([Path(opened[0]), opened[1]], [other / "clip_logo.mp4", "folder clip_logo.mp4"])
        # a version moved away: shown as not found, and can't be opened
        (out / "clip_logo.mp4").unlink()
        ui.galleryList.setCurrentRow(1)
        ui.galleryList.setCurrentRow(0)
        self.assertIn("not found", versions.item(2).text())
        versions.setCurrentRow(2)
        self.assertFalse(ui.galleryOpenButton.isEnabled())
        self.assertTrue(ui.galleryRemoveButton.isEnabled())  # a missing one can still be taken off the list
        # the Edited filter: only items with versions, remembered
        self.assertEqual(len(self.rows()), 2)
        ui.galleryEditedCheck.setChecked(True)
        self.assertEqual(self.rows(), ["0001 - 2s"])
        self.window.save_state()
        self.restart()
        self.gallery_idle()
        self.assertTrue(self.ui.galleryEditedCheck.isChecked())
        self.assertEqual(self.rows(), ["0001 - 2s"])
        self.ui.galleryEditedCheck.setChecked(False)
        self.assertEqual(len(self.rows()), 2)

    def test_merged_clip_goes_into_the_gallery(self):
        ui, page = self.ui, self.window.gallery
        root = self.open_gallery()
        self.gallery_add(self.clip("a.mp4", seconds=2))
        copy = root / "0001" / "a.mp4"  # the Gallery's own copy
        outside = self.clip("b.mp4", seconds=2)
        self.click(ui.mergeIntoOneButton)
        self.add(copy, outside)
        ui.useLogoCheck.setChecked(False)
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 2)
        seen = []

        def answer(*buttons):
            def run(dialog):
                seen.append({name: (dialog.findChild(QPushButton, name).isVisibleTo(dialog),
                                    dialog.findChild(QPushButton, name).isChecked())
                             for name in ("galleryButton", "customButton", "originalButton")})
                for name in buttons:
                    dialog.findChild(QPushButton, name).click()
                return 0
            return patch.object(QDialog, "exec", run)

        # a clip from the Gallery: "Add to the Gallery" is picked, and "Same folder as the first clip" isn't offered
        with answer("mergeButton"), patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Merges", "", ""), None)):
            self.export()
            self.gallery_idle()
        self.assertEqual(seen[-1], {"galleryButton": (True, True), "customButton": (True, False),
                                    "originalButton": (False, False)})
        item = next(item for item in page.data["items"] if item["id"] == "0002")
        self.assertTrue(item["merged"])
        self.assertEqual(item["category"], "Merges")
        info = json.loads((root / "0002" / "info.json").read_text(encoding="utf-8"))
        self.assertEqual([(clip["file"], clip.get("id")) for clip in info["made_from"]], [("a.mp4", "0001"), ("b.mp4", None)])
        self.assertTrue((root / "0002" / item["file"]).is_file())
        self.assertEqual(self.saved(), [root / "0002" / item["file"]] * 2)  # the rows point at the Gallery's copy
        self.assertFalse(list(Path(self.window.temp.name).glob("merged-*")))  # the temporary folder is gone
        # the Gallery: Made from, with a link to item 0001
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        self.assertEqual(page.selected, "0002")
        label = ui.galleryMadeFromLabel
        self.assertTrue(label.isVisibleTo(ui.galleryPage))
        self.assertIn(">0001</a> a.mp4", label.text())
        self.assertIn("b.mp4", label.text())
        ui.galleryMergedCheck.setChecked(True)  # only merged clips
        self.assertEqual(len(self.rows()), 1)
        label.linkActivated.emit(f"{root}|0001")  # the link: shows item 0001, and the filter goes off
        self.assertFalse(ui.galleryMergedCheck.isChecked())
        self.assertEqual(page.selected, "0001")
        self.assertFalse(label.isVisibleTo(ui.galleryPage))
        # "Choose a folder…" with "Also add to the Gallery": kept in the folder, and a copy in the Gallery
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        self.click(ui.videoPageButton)

        def also(dialog):
            dialog.alsoGalleryCheck.setChecked(True)
            return answer("customButton", "mergeButton").new(dialog)
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *_args: elsewhere.as_posix()), \
                patch.object(QDialog, "exec", also), \
                patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            self.export()
            self.gallery_idle()
        kept = elsewhere / Path(item["file"]).name
        self.assertTrue(kept.is_file())
        self.assertTrue(next(item for item in page.data["items"] if item["id"] == "0003")["merged"])
        self.assertTrue(self.window.merge_also_gallery)

    def test_gallery_versions_in_the_item(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.clip())
        ui.galleryList.setCurrentRow(0)
        self.click(ui.galleryEditButton)
        self.add_logo()
        self.save_from_gallery("item")
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        self.save_from_gallery("custom", elsewhere)
        page = self.window.gallery
        item = page.data["items"][0]
        # noted by its place inside the item, so moving the gallery folder keeps it
        self.assertEqual([edit["path"] for edit in item["edits"]][0], "versions/clip_logo.mp4")
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        ui.galleryList.setCurrentRow(0)
        versions = ui.galleryVersionsList
        self.assertIn("in this item", versions.item(2).toolTip())
        self.assertIn("in elsewhere", versions.item(1).toolTip())
        # arrows only when they don't all fit
        QTest.qWait(50)
        self.assertEqual(ui.galleryVersionsLeftButton.isVisibleTo(ui.galleryPage),
                         versions.horizontalScrollBar().maximum() > 0)
        # each row has a small picture; a video's is made in the background
        self.gallery_idle()
        self.assertTrue(all(not versions.item(i).icon().isNull() for i in range(versions.count())))
        # Export: with Include versions, in a versions folder; two with one name both kept
        out = self.dir / "exported"
        out.mkdir()

        def export(choice, include):
            def run(dialog):
                dialog.findChild(QPushButton, choice).click()
                self.assertTrue(dialog.includeVersionsCheck.isVisibleTo(dialog))
                self.assertEqual(dialog.includeVersionsCheck.isEnabled(), choice != "fileButton")
                dialog.includeVersionsCheck.setChecked(include)
                dialog.exportButton.click()
                return 0
            with patch.object(QDialog, "exec", run), \
                    patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(out)):
                self.click(ui.galleryExportButton)
        thumbs = ["thumb.jpg", "thumb_end.jpg", "thumb_mid.jpg"]
        export("zipButton", True)
        with zipfile.ZipFile(out / "clip.zip") as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ["clip.mp4", *thumbs, "versions/clip_logo.mp4", "versions/clip_logo_2.mp4"])
        export("allButton", False)
        self.assertEqual(sorted(p.name for p in (out / "clip").iterdir()), ["clip.mp4", *thumbs])
        export("fileButton", True)  # only the file: never versions
        self.assertTrue((out / "clip.mp4").is_file())
        # Remove says the versions inside go with it; Undo brings them back
        asked = []
        with patch.object(gallery_page.GalleryPage, "confirm", lambda _self, text, _action: asked.append(text) or True):
            self.click(ui.galleryRemoveButton)
        self.assertIn("1 edited version in the gallery item goes with it", asked[0])
        self.gallery_idle()
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertTrue((root / "0001" / "versions" / "clip_logo.mp4").is_file())
        # many versions: the arrows show, and step along the strip
        self.click(ui.galleryPageButton)
        ui.galleryList.setCurrentRow(0)
        self.click(ui.galleryEditButton)
        for _ in range(6):
            self.save_from_gallery("item")
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        ui.galleryList.setCurrentRow(0)
        left, right, bar = ui.galleryVersionsLeftButton, ui.galleryVersionsRightButton, versions.horizontalScrollBar()
        QTest.qWait(50)
        self.assertTrue(right.isVisibleTo(ui.galleryPage))
        self.assertTrue(right.isEnabled())
        self.assertFalse(left.isEnabled())  # at the start
        self.click(right)
        self.assertGreater(bar.value(), 0)
        self.assertTrue(left.isEnabled())
        while right.isEnabled():
            self.click(right)
        self.assertEqual(bar.value(), bar.maximum())
        self.click(left)
        self.assertLess(bar.value(), bar.maximum())
        # the gallery folder moved: the version inside is still found
        self.window.shut_down()
        self.ui.close()
        moved = self.dir / "moved"
        root.rename(moved)
        self.open_window()
        self.open_gallery("moved")
        self.ui.galleryList.setCurrentRow(0)
        self.assertNotIn("not found", self.ui.galleryVersionsList.item(2).text())

    def test_gallery_buttons_work_on_a_picked_version(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.clip())
        ui.galleryList.setCurrentRow(0)
        self.click(ui.galleryEditButton)
        self.add_logo()
        self.save_from_gallery("item")
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        self.save_from_gallery("custom", elsewhere)
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        ui.galleryList.setCurrentRow(0)
        versions, page = ui.galleryVersionsList, self.window.gallery

        def pick(path):
            for index in range(versions.count()):
                if Path(versions.item(index).data(gallery_page.ROLE)) == path:
                    versions.setCurrentRow(index)
                    return
            self.fail(f"{path} is not in the strip")
        inside, outside = root / "0001" / "versions" / "clip_logo.mp4", elsewhere / "clip_logo.mp4"
        pick(inside)
        self.assertIn("version clip_logo.mp4", ui.galleryTitle.text())
        # Metadata: the version's own file
        shown = []
        page.metadataWanted.connect(shown.append)
        self.click(ui.galleryMetadataButton)
        self.assertEqual(Path(shown[-1]), inside)
        # Rename: the file and the list, and it stays picked
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("Sunset", True)):
            self.click(ui.galleryRenameFileButton)
        renamed = root / "0001" / "versions" / "Sunset.mp4"
        self.assertTrue(renamed.is_file())
        self.assertFalse(inside.exists())
        self.assertEqual(Path(versions.currentItem().data(gallery_page.ROLE)), renamed)
        self.assertEqual(page.data["items"][0]["edits"][0]["path"], "versions/Sunset.mp4")
        # Export: only the file, under the name typed
        out = self.dir / "exported"
        out.mkdir()

        def export(dialog):
            self.assertFalse(dialog.allButton.isVisibleTo(dialog))
            self.assertFalse(dialog.includeVersionsCheck.isVisibleTo(dialog))
            dialog.nameEdit.setText("Shared")
            dialog.exportButton.click()
            return 0
        with patch.object(QDialog, "exec", export), \
                patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(out)):
            self.click(ui.galleryExportButton)
        self.assertEqual([p.name for p in out.iterdir()], ["Shared.mp4"])
        # Edit in Video: the version goes to the list, and what is saved becomes another version of the item
        self.click(ui.galleryEditButton)
        self.assertEqual(Path(ui.fileList.currentItem().data(kexvyn_app.PATH_ROLE)), renamed)
        for index in range(ui.fileList.count()):  # only the version is saved
            item = ui.fileList.item(index)
            item.setCheckState(Qt.CheckState.Checked if Path(item.data(kexvyn_app.PATH_ROLE)) == renamed
                               else Qt.CheckState.Unchecked)
        self.save_from_gallery("item")
        self.assertEqual(self.saved(), [root / "0001" / "versions" / "Sunset_logo.mp4"])
        self.assertEqual(len(page.data["items"][0]["edits"]), 3)
        # Remove a version inside the item: to the trash, and Undo puts it back
        self.click(ui.galleryPageButton)
        self.gallery_idle()
        ui.galleryList.setCurrentRow(0)
        pick(renamed)
        asked = []
        with patch.object(gallery_page.GalleryPage, "confirm", lambda _self, text, _action: asked.append(text) or True):
            self.click(ui.galleryRemoveButton)
        self.assertIn("moved to the", asked[-1])
        self.assertFalse(renamed.exists())
        self.assertEqual(len(page.data["items"][0]["edits"]), 2)
        self.assertTrue((root / "0001" / "clip.mp4").is_file())  # the item itself stays
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertTrue(renamed.is_file())
        self.assertEqual(len(page.data["items"][0]["edits"]), 3)
        # Remove a version elsewhere: only off the list, the file stays; Undo puts it back on the list
        ui.galleryList.setCurrentRow(0)
        pick(outside)
        with patch.object(gallery_page.GalleryPage, "confirm", lambda _self, text, _action: asked.append(text) or True):
            self.click(ui.galleryRemoveButton)
        self.assertIn("only taken off the list", asked[-1])
        self.assertTrue(outside.is_file())
        self.assertEqual(len(page.data["items"][0]["edits"]), 2)
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertEqual(len(page.data["items"][0]["edits"]), 3)
        # the original picked again: the buttons work on the item
        ui.galleryList.setCurrentRow(0)
        versions.setCurrentRow(0)
        self.assertNotIn("version", ui.galleryTitle.text())

    def test_gallery_remove_and_undo(self):
        # all saved in the same minute, also when the clock goes to the next one during the test
        clock = patch.object(gallery.time, "strftime", lambda *_: "2026-01-02 03:04")
        clock.start()
        self.addCleanup(clock.stop)
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(*(self.picture(f"{n}.png") for n in "abc"), category="X")
        before = json.loads((root / "gallery.json").read_text())
        asked = []
        with patch.object(gallery_page.GalleryPage, "confirm", lambda _self, text, action: asked.append(text)):
            ui.galleryList.setCurrentRow(1)
            self.click(ui.galleryRemoveButton)  # Cancel
        self.assertIn("0002", asked[0])
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002", "0003"])
        self.assertFalse(ui.galleryUndoButton.isVisible())
        self.assertFalse(ui.galleryUndoButton.property("highlight"))
        yes = patch.object(gallery_page.GalleryPage, "confirm", lambda *a: True)
        yes.start()
        self.addCleanup(yes.stop)
        for _ in range(2):
            ui.galleryList.setCurrentRow(1)
            self.click(ui.galleryRemoveButton)
        self.gallery_idle()
        self.assertTrue(ui.galleryUndoButton.isVisible())
        self.assertTrue(ui.galleryUndoButton.property("highlight"))
        self.assertEqual(ui.galleryUndoButton.palette().button().color().name(), "#3b82f6")
        self.assertEqual(self.rows(), ["0001"])
        self.assertTrue((self.bin / "$RTEST01/b.png").is_file())  # 0002 went to the Recycle Bin
        self.assertIn(gallery.TRASH_NAME, ui.galleryStatus.text())  # "Recycle Bin" on Windows, "Trash" elsewhere
        self.assertFalse((root / "Trash").exists())
        # the message floats over the bottom of the list, which reaches the bottom of the page; Undo stays after it
        box, card, message = ui.galleryMessage, ui.galleryListCard, self.window.gallery.message
        self.assertEqual(card.mapTo(ui.galleryPage, card.rect().bottomLeft()).y(), ui.galleryPage.height() - 1)
        self.assertTrue(box.isVisible() and card.rect().contains(box.geometry()))
        self.assertEqual((message.timer.isActive(), message.timer.interval()), (True, 10000))
        message.timer.timeout.emit()  # the time is up: the message and Undo both go
        self.assertTrue(box.isHidden() and ui.galleryUndoButton.isHidden())
        ui.galleryList.setCurrentRow(0)
        self.assertTrue(ui.galleryUndoButton.isHidden())  # it stays away
        count = len(self.window.gallery.removed)
        QTest.keyClick(ui.galleryNameEdit, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # a text box keeps its own
        self.assertEqual(len(self.window.gallery.removed), count)
        QTest.keyClick(ui.galleryList, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # Undo is back for the one before
        self.assertTrue(ui.galleryUndoButton.isVisible())
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002", "0003"])
        self.assertEqual(json.loads((root / "gallery.json").read_text()), before)
        self.assertFalse(ui.galleryUndoButton.isVisible())
        self.assertFalse(ui.galleryUndoButton.property("highlight"))
        message.timer.timeout.emit()
        self.assertTrue(box.isHidden())  # nothing to say and nothing to put back
        # the number was used again meanwhile
        ui.galleryList.setCurrentRow(2)
        self.click(ui.galleryRemoveButton)
        self.gallery_add(self.picture("d.png"))
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002", "0003", "0004"])  # in the order saved
        self.assertTrue((root / "0004/c.png").is_file() and (root / "0003/d.png").is_file())
        self.assertEqual(self.boxes, [])
        self.assertEqual(list(self.bin.iterdir()), [])  # taken back, with Windows' notes about them

    def test_the_time_the_undo_message_stays_is_chosen_in_settings(self):
        window = self.window
        self.assertEqual(window.gallery.undo_seconds, 10)
        window.show_app_settings()
        combo = window.settings_dialog.messageTimeCombo
        self.assertEqual(combo.currentData(), 10)
        combo.setCurrentIndex(combo.findData(30))
        combo.activated.emit(combo.currentIndex())
        window.settings_dialog.accept()
        self.open_gallery()
        self.gallery_add(self.picture("a.png"))
        self.ui.galleryList.setCurrentRow(0)
        with patch.object(gallery_page.GalleryPage, "confirm", lambda *a: True):
            self.click(self.ui.galleryRemoveButton)
        self.gallery_idle()
        self.assertEqual(window.gallery.message.timer.interval(), 30_000)
        window.save_state()
        self.restart()
        self.assertEqual(self.window.gallery.undo_seconds, 30)

    def test_gallery_without_a_recycle_bin(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.picture("a.png"))
        ui.galleryList.setCurrentRow(0)
        asked = []
        with patch.object(gallery, "system_trash_usable", lambda path: False), \
                patch.object(gallery_page.GalleryPage, "confirm", lambda _self, text, action: asked.append(text) or True):
            self.click(ui.galleryRemoveButton)
        self.assertIn(f"no {gallery.TRASH_NAME}", asked[0])
        self.assertTrue((root / "Trash/0001/a.png").is_file())
        self.assertEqual(list(self.bin.iterdir()), [])
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001"])

    def test_gallery_undo_after_the_bin_was_emptied(self):
        ui = self.ui
        self.open_gallery()
        self.gallery_add(self.picture("a.png"))
        ui.galleryList.setCurrentRow(0)
        with patch.object(gallery_page.GalleryPage, "confirm", lambda *a: True):
            self.click(ui.galleryRemoveButton)
        for path in self.bin.iterdir():
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        self.click(ui.galleryUndoButton)
        self.assertEqual(len(self.boxes), 1)
        self.assertIn("no longer in the", str(self.boxes[0]))
        self.assertEqual(self.rows(), [])

    def test_gallery_takes_back_a_folder_restored_by_hand(self):
        ui, root = self.ui, self.open_gallery()
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cats", sub="Small")
        ui.galleryList.setCurrentRow(1)
        with patch.object(gallery_page.GalleryPage, "confirm", lambda *a: True):
            self.click(ui.galleryRemoveButton)
        Path(self.bin / "$RTEST01").rename(root / "0002")  # what Restore in the Recycle Bin does
        (root / "0099").mkdir()  # not one of ours: no info.json
        self.restart()  # Undo is gone with the old window
        self.ui.galleryPageButton.click()
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002"])
        entry = next(item for item in Gallery(root).load()["items"] if item["id"] == "0002")
        self.assertEqual((entry["file"], entry["category"], entry["subcategory"]), ("b.png", "Cats", "Small"))
        self.assertIn("Put back 0002", self.ui.galleryStatus.text())

    def test_gallery_has_three_levels_of_categories(self):
        ui, page, _root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), category="Animals", sub="Birds", third="Parrots")
        self.gallery_add(self.picture("b.png"), category="Animals", sub="Birds")
        self.gallery_add(self.picture("c.png"), category="Animals")
        lines = ["All (3)", "Animals (3)", "Birds (2)", "Parrots (1)", "Uncategorized (0)"]
        self.assertEqual(self.tree(), lines)
        for line, rows, can_add in (("Parrots", ["0001"], False), ("Birds", ["0001", "0002"], True),
                                    ("Animals", ["0001", "0002", "0003"], True), ("All", ["0001", "0002", "0003"], False)):
            self.choose_category(line)
            self.assertEqual((sorted(self.rows()), ui.newSubcategoryButton.isEnabled()), (rows, can_add), line)

        # a new one goes inside the selected line
        def name(text):
            return patch.object(page, "ask_name", lambda title, old="": titles.append(title) or text)
        titles = []
        self.choose_category("Birds")
        with name("Owls"):
            self.click(ui.newSubcategoryButton)
        self.assertEqual((titles, page.view), (["New sub-subcategory in Birds"], ("Animals", "Birds", "Owls")))
        with name("Night birds"):
            self.click(ui.renameCategoryButton)
        self.assertEqual(page.view, ("Animals", "Birds", "Night birds"))
        self.choose_category("Birds")
        with name("Flyers"):  # renaming the one above keeps what is inside it
            self.click(ui.renameCategoryButton)
        lines[2:4] = ["Flyers (2)", "Night birds (0)", "Parrots (1)"]
        self.assertEqual(self.tree(), lines)

        # one folded by hand stays folded
        node, = ui.galleryTree.findItems("Flyers", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)
        node.setExpanded(False)
        page.refresh()
        node, = ui.galleryTree.findItems("Flyers", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)
        self.assertFalse(node.isExpanded())

        # deleted: the files go one level up, and what is inside is named first
        asked = []
        with patch.object(gallery_page.QMessageBox, "question",
                          lambda *a: asked.append(a[2]) or gallery_page.QMessageBox.StandardButton.Yes):
            self.click(ui.deleteCategoryButton)
        self.assertIn("They move to “Animals”", asked[0])
        self.assertIn("deleted too: Parrots, Night birds", asked[0])
        self.assertEqual(self.tree(), ["All (3)", "Animals (3)", "Uncategorized (0)"])
        self.assertEqual((page.view, sorted(self.rows())), (("Animals", "", ""), ["0001", "0002", "0003"]))

    def test_gallery_makes_the_same_subcategory_in_several(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        for name in ("Animals", "People", "Places"):
            Gallery(root).add_category(name)
        Gallery(root).add_category("Night", "People")
        page.refresh()
        self.choose_category("Animals")
        asked = []

        def ask(_parent, *question):
            asked.append(question)
            return "Night", question[2]  # all of them
        with patch.object(subcategory_window, "ask", ask):
            self.click(ui.newSubcategoryButton)
            self.gallery_idle()
            self.assertEqual(page.view, ("Animals", "Night", ""))
            self.click(ui.newSubcategoryButton)
        self.gallery_idle()
        self.assertEqual(asked, [("New subcategory in Animals", ("Animals",), [("People",), ("Places",)]),
                                 ("New sub-subcategory in Night", ("Animals", "Night"), [("People", "Night"), ("Places", "Night")])])
        self.assertEqual(self.tree(), ["All (0)", "Animals (0)", "Night (0)", "Night (0)", "People (0)", "Night (0)", "Night (0)",
                                       "Places (0)", "Night (0)", "Night (0)", "Uncategorized (0)"])
        self.assertIn("“Night” is now in 3 places", ui.galleryStatus.text())
        self.click(ui.galleryUndoButton)
        self.gallery_idle()
        self.assertEqual((page.view, self.tree()[1:]), (("Animals", "Night", ""), [
            "Animals (0)", "Night (0)", "People (0)", "Night (0)", "Places (0)", "Night (0)", "Uncategorized (0)"]))
        page.message.timer.timeout.emit()  # the time is up: only Ctrl+Z is left
        self.assertTrue(ui.galleryUndoButton.isHidden())
        QTest.keyClick(ui.galleryTree, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # People had it before: it stays there
        self.gallery_idle()
        self.assertEqual((page.view, self.tree()[1:]), (("Animals", "", ""), [
            "Animals (0)", "People (0)", "Night (0)", "Places (0)", "Uncategorized (0)"]))
        self.assertIn("Took “Night” away again", ui.galleryStatus.text())
        self.assertTrue(ui.galleryUndoButton.isHidden())  # nothing left
        with patch.object(subcategory_window, "ask", lambda *_: ("", [])):  # cancelled
            self.choose_category("Animals")
            self.click(ui.newSubcategoryButton)
        self.assertEqual(page.view, ("Animals", "", ""))

    def gallery_menu(self, view, row, *choose):
        """Right-click this row. Gives the menu's rows ("-" is a line); choose: a row to click, or a menu and then its row."""
        rows = []

        def answer(_page, menu):
            rows.extend("-" if action.isSeparator() else action.text() for action in menu.actions())
            for text in choose:
                action = next(action for action in menu.actions() if action.text().strip() == text)
                self.assertTrue(action.isEnabled(), text)
                menu = action.menu() or action.trigger()
        with patch.object(gallery_page.GalleryPage, "show_menu", answer):
            view.customContextMenuRequested.emit(view.visualItemRect(view.item(row)).center())
        self.gallery_idle()
        return rows

    def test_quick_clip_in_the_gallery(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("still.png"), self.clip("fox.mp4", seconds=1), category="Animals")
        view, strip, says = ui.galleryList, ui.galleryVersionsList, []
        self.window.presets = [{"name": "Quick", "gallery": False, "settings": self.window.preset_settings() | {
            "use_logo": False, "use_text": False, "suffix": "_quick"}}]

        def pick(name):
            row = next(i for i in range(view.count()) if view.item(i).data(gallery_page.ROLE)
                       and Path(page.gallery.media(view.item(i).data(gallery_page.ROLE))).name == name)
            view.setCurrentRow(row)
            self.gallery_idle()
            return row

        def quick(where, row, folder=None):
            """Quick-Clip from the menu of this row. The Save as window gives its own suggestion, or the name in folder."""
            asked = []

            def save_as(_window, _title, suggested, _kinds):
                asked.append(Path(suggested))
                return str(folder / Path(suggested).name if folder else suggested), ""
            with patch.object(kexvyn_app.QFileDialog, "getSaveFileName", save_as), \
                    patch.object(kexvyn_app, "show_in_folder"):
                self.gallery_menu(where, row, "Quick-Clip", "Quick")
                wait_for(lambda: self.window.quick is None, 60)
            self.gallery_idle()
            return asked[0]
        self.assertNotIn("Quick-Clip", self.gallery_menu(view, pick("still.png")))
        row = pick("fox.mp4")
        rows = self.gallery_menu(view, row)
        self.assertEqual(rows[rows.index("Quick-Clip") + 1], "Share")
        item = page.current()["id"]
        show = page.message.show
        with patch.object(page.message, "show", lambda *a: (says.append(a), show(*a))), \
                patch.object(self.window.feed, "say") as feed_says:
            first = quick(view, row)
        feed_says.assert_not_called()  # it was started here
        self.assertEqual(says[0][1:], (0, 0))  # with the bar, and it stays
        self.assertIn("1 clip saved with “Quick”", says[-1][0])
        self.assertTrue(ui.galleryProgress.isHidden())
        self.assertEqual(first.parent, root / item / "versions")
        self.assertTrue(first.is_file())

        def versions():
            pick("fox.mp4")
            return {Path(strip.item(i).data(gallery_page.ROLE)).name: i for i in range(1, strip.count())}
        self.assertEqual(list(versions()), [first.name])
        # of a version, and saved in another folder: still a version of the item
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        second = quick(strip, versions()[first.name], elsewhere)
        self.assertIn(second.name, versions())
        self.assertTrue((elsewhere / second.name).is_file())
        self.assertEqual(self.boxes, [])
        # one that can't be saved says so
        with patch.object(kexvyn_app.video.Exporter, "export", side_effect=RuntimeError("no room")), \
                patch.object(kexvyn_app.QMessageBox, "warning") as warned:
            quick(view, pick("fox.mp4"))
        self.assertIn("no room", warned.call_args.args[2])

    def test_gallery_marks(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cars")
        self.gallery_add(self.picture("c.png"), self.clip("d.mp4"), category="Boats")
        view, tree = ui.galleryList, ui.galleryTree
        tops = lambda: [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]  # noqa: E731
        colours = lambda: [(top.child(i).toolTip(0), top.child(i).text(0)) for top in [tree.topLevelItem(0)]  # noqa: E731
                           for i in range(top.childCount())]

        def pick(row, colour=None):
            top = tree.topLevelItem(row)
            tree.setCurrentItem(next(top.child(i) for i in range(top.childCount()) if top.child(i).toolTip(0) == colour)
                                if colour else top)
            self.gallery_idle()

        # always there: last, or first when that is picked in Settings, which is remembered
        self.assertEqual(tops(), ["All (4)", "Boats (2)", "Cars (2)", "Uncategorized (0)", "Marked (0)"])
        tree.setCurrentItem(tree.topLevelItem(4))
        self.click(ui.appSettingsButton)
        combo = self.window.settings_dialog.markedPlaceCombo
        self.assertEqual(combo.currentData(), "bottom")
        self.choose(combo, "top")
        self.assertEqual((page.view[0], tree.currentItem().text(0)), (gallery_page.MARKED, "Marked (0)"))  # still selected
        self.window.settings_dialog.close()
        self.assertEqual(page.save()["gallery_marked_place"], "top")
        page.marked_place = "bottom"
        page.restore(page.save() | {"gallery_marked_place": "top"})
        self.assertEqual(page.marked_place, "top")
        page.restore(page.save() | {"gallery_marked_place": "left"})  # not one of the two: as it was
        # also with nothing in it, and it isn't a category to change
        self.assertEqual((tops(), colours()), (["Marked (0)", "All (4)", "Boats (2)", "Cars (2)", "Uncategorized (0)"], []))
        pick(0)
        self.assertEqual((self.rows(), ui.galleryEmptyLabel.text()), ([], "Nothing is marked yet. Right-click an item and choose Mark."))
        self.assertFalse(ui.newSubcategoryButton.isEnabled() or ui.renameCategoryButton.isEnabled() or ui.deleteCategoryButton.isEnabled())
        self.assertTrue(ui.newCategoryButton.isEnabled())

        # marked from the menu; the list on the left follows, in the order of the colours, and the category stays
        pick(1)
        ids = [item["id"] for item in (row.data(gallery_page.ROLE) for row in (view.item(i) for i in range(4)))]
        rows = lambda *choose: self.gallery_menu(view, 0, *choose)  # noqa: E731
        texts = [mark.capitalize() for mark in marks.MARKS]
        self.assertEqual(len(texts), 10)
        self.assertEqual(rows("Mark", "Green")[6:8], ["Move to category", "Mark"])
        self.gallery_menu(view, 1, "Mark", "Red")
        self.gallery_menu(view, 2, "Mark", "Green")
        self.assertEqual((tops()[:2], colours()), (["Marked (3)", "All (4)"], [("Red", "(1)"), ("Green", "(2)")]))
        self.assertEqual({item["id"]: item.get("mark") for item in Gallery(root).load()["items"]},
                         dict(zip(ids, ("green", "red", "green", None))))
        self.assertEqual(Gallery(root).info(ids[0])["mark"], "green")
        self.assertEqual(len(self.rows()), 4)

        # the dot is on the card
        picture = page.picture(view.item(1).data(gallery_page.ROLE)).toImage()
        red = QColor(marks.MARKS["red"]).rgb()
        self.assertTrue(any(picture.pixel(x, y) == red for x in range(picture.width() // 2, picture.width())
                            for y in range(picture.height() // 3)))
        plain = page.picture(view.item(3).data(gallery_page.ROLE)).toImage()
        self.assertFalse(any(plain.pixel(x, y) in {QColor(colour).rgb() for colour in marks.MARKS.values()}
                             for x in range(plain.width() // 2, plain.width()) for y in range(plain.height() // 3)))

        # Marked shows them all, a colour only its own; another colour takes the item out of it, and the next is selected
        pick(0)
        self.assertEqual(len(self.rows()), 3)
        pick(0, "Green")
        self.assertEqual(len(self.rows()), 2)
        self.gallery_menu(view, 0, "Mark", "Blue")
        self.assertEqual((len(self.rows()), page.current()["id"]), (1, ids[2]))
        self.assertEqual(colours(), [("Red", "(1)"), ("Green", "(1)"), ("Blue", "(1)")])
        self.gallery_menu(view, 0, "Mark", "No mark")  # the last green one: back to everything marked
        self.assertEqual((page.view, len(self.rows()), colours()), ((gallery_page.MARKED, "", ""), 2, [("Red", "(1)"), ("Blue", "(1)")]))
        self.assertNotIn("mark", Gallery(root).info(ids[2]))

        # moving to a category, a new category and deleting work from there, and an undone delete has its mark
        self.gallery_menu(view, 0, "Move to category", "Cars")
        self.assertEqual((page.view[0], len(self.rows())), (gallery_page.MARKED, 2))
        gone = page.current()["id"]
        entry = page.gallery.remove(gone)
        page.refresh()
        self.assertEqual(tops()[0], "Marked (1)")
        page.gallery.restore(entry)
        page.refresh()
        self.assertEqual(tops()[0], "Marked (2)")

        # only what is shown is counted, but Marked stays; adding a file shows it in its category
        ui.galleryVideosCheck.setChecked(True)
        self.assertEqual(tops()[0], "Marked (0)")
        ui.galleryVideosCheck.setChecked(False)
        pick(0)
        self.gallery_add(self.picture("e.png"), category="Boats")
        self.assertEqual(page.view, ("Boats", "", ""))
        # an item can't be dragged onto it
        page.dragged = page.current()
        self.assertIsNone(page.place_for_dragged(tree.topLevelItem(0)))
        page.dragged = None

        # a list made again from the folders has the marks, and one from a newer Kexvyn is left alone
        (root / "gallery.json").unlink()
        (root / "gallery.json.bak").unlink(missing_ok=True)
        page.refresh()
        self.assertEqual(sorted(item["mark"] for item in Gallery(root).load()["items"] if "mark" in item), ["blue", "red"])
        page.gallery.set_mark(ids[3], "silver")
        page.refresh()
        self.assertEqual(tops()[0], "Marked (2)")
        page.gallery.set_mark(ids[3], "brown")  # a colour there was at first
        page.refresh()
        self.assertEqual(colours()[-1], ("White", "(1)"))
        self.gallery_idle()

    def test_gallery_right_click_menus(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cars")
        self.gallery_add(self.picture("c.png"), category="Animals", sub="Birds", third="Parrots")
        view, strip = ui.galleryList, ui.galleryVersionsList
        self.choose_category("Cars")
        view.setCurrentRow(0)
        first = page.current()["id"]
        other = page.gallery_of(page.current())
        # an item: it is selected first
        rows = self.gallery_menu(view, 1)
        self.assertNotEqual(page.current()["id"], first)
        self.assertEqual(rows, ["View", "Edit", "Compare with…", "Show in folder", "Copy path", "-", "Move to category", "Mark", "Rename file…", "Add files to item…",
                                "-", "Add to note…", "Add to storyboard", "Save as prompt", "-", "Metadata…", "Export…", "Share", "-",
                                "Delete item"])
        self.gallery_menu(view, 1, "Copy path")
        self.assertEqual(self.copied.pop(), f'"{other.media(page.current())}"')
        # Move to category lists every place, and the one it is in is grey
        self.assertEqual(page.places(), [("Animals", "", ""), ("Animals", "Birds", ""), ("Animals", "Birds", "Parrots"),
                                         ("Cars", "", ""), ("Uncategorized", "", "")])
        moved = page.current()["id"]
        self.gallery_menu(view, 1, "Move to category", "Parrots")
        self.assertEqual(place_of(Gallery(root).info(moved)), ("Animals", "Birds", "Parrots"))
        self.assertEqual((page.view, page.current()["id"]), (("Cars", "", ""), first))  # the category shown stays
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("", False)):  # cancelled
            self.gallery_menu(view, 0, "Move to category", "New category…")
        self.assertEqual(place_of(Gallery(root).info(first))[0], "Cars")
        with patch.object(gallery_page.QInputDialog, "getText", lambda *a, **k: ("Boats", True)):
            self.gallery_menu(view, 0, "Move to category", "New category…")
        self.assertEqual(place_of(Gallery(root).info(first))[0], "Boats")
        self.assertIn("Boats", page.data["categories"])
        # a version in the item's folder, one that is the user's own file elsewhere, and an added file
        versions = root / first / "versions"
        versions.mkdir()
        inside, outside = versions / "inside.png", self.picture("outside.png")
        shutil.copyfile(outside, inside)
        other.add_edit(first, inside)
        other.add_edit(first, outside)
        page.selected = first
        self.choose_category("Boats")
        page.refresh()
        self.gallery_idle()
        view.setCurrentRow(0)
        row = {Path(strip.item(i).data(gallery_page.ROLE)).name: i for i in range(strip.count())}
        rows = self.gallery_menu(strip, row["inside.png"])
        self.assertEqual(rows, ["View", "Edit", "Compare with…", "Show in folder", "Copy path", "-", "Use as thumbnail", "Rename file…", "-", "Add to note…",
                                "Add to storyboard", "Save as prompt", "-", "Metadata…", "Share", "-", "Delete this version"])
        self.assertEqual(page.version(), inside)
        self.gallery_menu(strip, row["inside.png"], "Copy path")
        self.assertEqual(self.copied.pop(), f'"{inside}"')  # of the version, not of the item
        self.assertEqual(self.gallery_menu(strip, row["outside.png"])[-1], "Remove this version")
        # on the original there is nothing to delete but the whole item: that is in the item's own menu
        self.assertFalse([text for text in self.gallery_menu(strip, 0) if "Delete" in text or "Remove" in text])
        # with a version picked, the item's menu is still for the item
        self.gallery_menu(strip, row["inside.png"])
        asked = []
        with patch.object(page, "confirm", lambda text, action: asked.append(text)):
            self.gallery_menu(view, 0, "Delete item")
            self.gallery_menu(strip, row["inside.png"], "Delete this version")
        self.assertIn(f"Delete {first}", asked[0])
        self.assertIn("Delete the version inside.png", asked[1])
        shared = []
        with patch.object(self.window.share, "copy", lambda paths, *a: shared.append(paths)):
            self.gallery_menu(strip, row["inside.png"], "Share", "Copy")
        self.assertEqual(shared, [[str(inside)]])
        # an item found in another gallery folder isn't moved from here
        page.everywhere = True
        self.assertNotIn("Move to category", self.gallery_menu(view, 0))

    def test_an_item_is_dragged_onto_a_category(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cars")
        self.gallery_add(self.picture("c.png"), category="Animals", sub="Birds", third="Parrots")
        tree, view = ui.galleryTree, ui.galleryList
        self.choose_category("Cars")

        def line(text):
            found, = tree.findItems(text, Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)
            return found

        def over(data, text, kind):
            """A drag event over this line of the tree. Whether it was accepted."""
            tree.scrollToItem(line(text))
            point = tree.visualItemRect(line(text)).center()
            args = Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            event = QDropEvent(QPointF(point), *args) if kind == QEvent.Type.Drop else QDragEnterEvent(point, *args)
            QApplication.sendEvent(tree.viewport(), event)
            return event.isAccepted()

        def drag(row, *steps):
            """Drag this item of the list, with these steps while the mouse button is down."""
            view.setCurrentRow(row)
            with patch.object(gallery_page.QDrag, "exec", lambda drag, *_args: [step(drag.mimeData()) for step in steps]):
                page.drag_out(view.item(row))
            self.gallery_idle()

        def drop(text):
            def step(data):
                over(data, text, QEvent.Type.DragEnter)
                self.assertEqual([found.text(0) for found in tree.selectedItems()], [line(text).text(0)])  # marked
                self.assertTrue(over(data, text, QEvent.Type.Drop))
            return step
        drag(0, drop("Parrots"))
        self.assertEqual(self.tree(), ["All (3)", "Animals (2)", "Birds (2)", "Parrots (2)", "Cars (1)", "Uncategorized (0)"])
        self.assertIn("Moved 0001 to Animals › Birds › Parrots", ui.galleryStatus.text())
        # the category shown stays, with the next item selected
        self.assertEqual((page.view, self.rows(), page.current()["id"]), (("Cars", "", ""), ["0002"], "0002"))
        self.assertEqual(place_of(Gallery(root).info("0001")), ("Animals", "Birds", "Parrots"))
        self.choose_category("Parrots")
        drag(0, drop("Birds"))  # one level up
        drag(0, drop("Uncategorized"))
        self.assertEqual({item["id"]: place_of(item) for item in Gallery(root).load()["items"]},
                         {"0001": ("Animals", "Birds", ""), "0002": ("Cars", "", ""), "0003": ("Uncategorized", "", "")})

        # nothing happens on All, on the item's own category, or with a file from elsewhere
        self.choose_category("Cars")
        before = (root / "gallery.json").read_bytes()
        drag(0, lambda data: self.assertFalse(over(data, "All", QEvent.Type.Drop)),
             lambda data: self.assertFalse(over(data, "Cars", QEvent.Type.Drop)))
        self.assertEqual((root / "gallery.json").read_bytes(), before)
        # a folded category opens when the item is held over it
        line("Animals").setExpanded(False)

        def hold(data):
            over(data, "Animals", QEvent.Type.DragEnter)
            wait_for(lambda: line("Animals").isExpanded(), 5)
            QApplication.sendEvent(tree.viewport(), QDragLeaveEvent())
            self.assertFalse(page.tree_hold.timer.isActive())
            self.assertEqual([found.text(0) for found in tree.selectedItems()], ["Cars (1)"])
        drag(0, hold)
        self.assertEqual((root / "gallery.json").read_bytes(), before)

    def test_files_held_over_a_category_open_and_show_it(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), category="Cars")
        self.gallery_add(self.picture("b.png"), category="Animals", sub="Birds")
        tree, view = ui.galleryTree, ui.galleryList
        self.choose_category("Cars")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.picture("other.png")))])

        def line(text):
            found, = tree.findItems(text, Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)
            return found

        def over(kind, area, point):
            args = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            event = QDropEvent(QPointF(point), *args) if kind == QEvent.Type.Drop else QDragEnterEvent(point, *args)
            event.ignore()
            QApplication.sendEvent(area, event)
            self.assertTrue(event.isAccepted())

        def on_tree(kind, text):
            over(kind, tree.viewport(), tree.visualItemRect(line(text)).center())

        def marked():
            return [found.text(0) for found in tree.selectedItems()]
        line("Animals").setExpanded(False)
        # only passing over it: coloured, but the list stays
        on_tree(QEvent.Type.DragEnter, "Animals")
        self.assertEqual((marked(), page.view, self.rows()), (["Animals (1)"], ("Cars", "", ""), ["0001"]))
        QApplication.sendEvent(tree.viewport(), QDragLeaveEvent())
        self.assertEqual(marked(), ["Cars (1)"])
        # held there it opens, and its items are shown; the same for the one inside it
        for text, place in (("Animals", ("Animals", "", "")), ("Birds", ("Animals", "Birds", ""))):
            on_tree(QEvent.Type.DragEnter, text)
            wait_for(lambda place=place: page.view == place, 5)
            self.assertEqual((page.view, self.rows()), (place, ["0002"]))
            self.assertTrue(line("Animals").isExpanded())
        QApplication.sendEvent(tree.viewport(), QDragLeaveEvent())
        self.assertFalse(page.tree_hold.timer.isActive())
        self.assertEqual(marked(), ["Birds (1)"])
        # and let go on the item, the file joins it
        point = view.visualItemRect(view.item(0)).center()
        over(QEvent.Type.DragEnter, view.viewport(), point)
        self.assertEqual(page.item_mark.text(), "Add to 0002")
        over(QEvent.Type.Drop, view.viewport(), point)
        QTest.qWait(50)
        self.gallery_idle()
        self.assertEqual([path.name for path in (root / "0002" / "versions").iterdir()], ["other.png"])
        # let go on a category, the Add window starts there; on All it starts at the category shown
        starts = []

        def ask(dialog):
            starts.append((dialog.ui.categoryCombo.currentText(), dialog.ui.subcategoryCombo.currentText()))
        with patch.object(gallery_page.AddDialog, "ask", ask):
            for text in ("Cars", "Birds", "All"):
                self.choose_category("Birds" if text == "All" else "All")
                on_tree(QEvent.Type.DragEnter, text)
                on_tree(QEvent.Type.Drop, text)
                QTest.qWait(50)
        self.assertEqual(starts, [("Cars", ""), ("Animals", "Birds"), ("Animals", "Birds")])
        self.assertFalse(page.tree_hold.timer.isActive())

    def test_compare_with_waits_for_the_other_picture(self):
        ui, page, root = self.ui, self.window.gallery, self.open_gallery()
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cars")
        self.gallery_add(self.clip("c.mp4"), category="Cars")
        self.choose_category("Cars")
        view, strip, opened = ui.galleryList, ui.galleryVersionsList, []
        page.open_compare = opened.append
        row = {view.item(i).data(gallery_page.ROLE)["id"]: i for i in range(view.count())}

        def click(area_of, number):
            place = area_of.visualItemRect(area_of.item(number)).center()
            QTest.mouseClick(area_of.viewport(), Qt.MouseButton.LeftButton, pos=place)
            QTest.qWait(20)
        self.assertNotIn("Compare with…", self.gallery_menu(view, row["0003"]))  # a clip
        self.gallery_menu(view, row["0001"], "Compare with…")
        self.assertIn("compare 0001 with", ui.galleryStatus.text())
        click(view, row["0003"])
        self.assertIn("Only pictures", ui.galleryStatus.text())
        click(view, row["0001"])
        self.assertIn("the same picture", ui.galleryStatus.text())
        self.assertEqual(opened, [])
        click(view, row["0002"])
        self.assertEqual([picture.name for picture in opened.pop()], ["0001: a.png", "0002: b.png"])
        self.assertIsNone(page.compare_first)
        self.assertEqual(page.current()["id"], "0001")  # the click only chose the picture
        click(view, row["0002"])  # and now a click selects again
        self.assertEqual((page.current()["id"], opened), ("0002", []))
        # Esc cancels, and so does doing something else
        self.gallery_menu(view, row["0001"], "Compare with…")
        page.compare_escape.activated.emit()
        self.assertEqual((page.compare_first, ui.galleryStatus.text()), (None, ""))
        self.gallery_menu(view, row["0001"], "Compare with…")
        page.say("Moved")
        self.assertIsNone(page.compare_first)
        # an edited version with its original, in the strip
        view.setCurrentRow(row["0001"])
        page.add_to(page.current(), [str(self.picture("a_edit.png"))])
        self.gallery_idle()
        view.setCurrentRow(row["0001"])
        names = [Path(strip.item(i).data(gallery_page.ROLE)).name for i in range(strip.count())]
        QTest.qWait(50)
        self.gallery_menu(strip, names.index("a_edit.png"), "Compare with…")
        click(strip, 0)
        self.assertEqual([picture.name for picture in opened.pop()], ["0001: a_edit.png", "0001: a.png"])

    def test_the_add_window_has_three_levels(self):
        data = {"categories": ["Animals", "Cars"], "subcategories": {"Animals": ["Birds", "Cats"], "Cars": []},
                "subsubcategories": {"Animals": {"Birds": ["Parrots", "Owls"]}}, "items": []}
        dialog = gallery_page.AddDialog(self.ui, [str(self.picture("a.png"))], data, ("Animals", "Birds", "Parrots"))
        ui, third = dialog.ui, dialog.ui.subsubcategoryCombo
        self.assertEqual(third.currentText(), "Parrots")
        self.assertEqual([third.itemText(i) for i in range(third.count())], ["", "Owls", "Parrots"])
        ui.subcategoryCombo.setCurrentText("Cats")  # another subcategory has its own
        self.assertEqual((third.currentText(), third.count(), third.isEnabled()), ("", 1, True))
        third.setCurrentText("Lions")
        ui.categoryCombo.setCurrentText("Cars")
        self.assertEqual((ui.subcategoryCombo.currentText(), third.currentText(), third.isEnabled()), ("", "", False))
        ui.subcategoryCombo.setCurrentText("Red")
        third.setCurrentText("Fast")
        QTimer.singleShot(0, ui.saveButton.click)
        self.assertEqual(dialog.ask(), (("Cars", "Red", "Fast"), None))

    def test_gallery_rebuild_from_the_folder_list(self):
        ui, root = self.ui, self.open_gallery("Pets")
        self.gallery_add(self.picture("a.png"), self.picture("b.png"), category="Cats")
        (root / "gallery.json").write_text("{ damaged", encoding="utf-8")
        self.restart()
        self.ui.galleryPageButton.click()
        self.gallery_idle()
        self.assertEqual(self.rows(), [])
        self.assertIn("Rebuild", self.ui.galleryEmptyLabel.text())
        answers = []
        with patch.object(gallery_page.QMessageBox, "question",
                          lambda *a: answers.append(a[2]) or gallery_page.QMessageBox.StandardButton.Yes):
            self.pick_folder_choice("Rebuild “Pets”…")
        self.assertIn("Nothing is deleted", answers[0])
        self.assertEqual(self.rows(), ["0001", "0002"])
        self.assertEqual(self.tree(), ["All (2)", "Cats (2)", "Uncategorized (0)"])
        self.assertEqual((root / "gallery.json.before-rebuild").read_text(encoding="utf-8"), "{ damaged")
        self.assertIn("Rebuilt: 2 items", self.ui.galleryStatus.text())
        # a deleted list comes back by itself, and says so
        (root / "gallery.json").unlink()
        self.restart()
        self.ui.galleryPageButton.click()
        self.gallery_idle()
        self.assertEqual(self.rows(), ["0001", "0002"])
        self.assertEqual(self.ui.galleryStatus.text(), "The Gallery's list was missing, so it was rebuilt: "
                                                       "2 items put back. Nothing was deleted.")
        # an item whose info file was damaged: a warning, and its link rebuilds
        ui = self.ui
        (root / "0002" / "info.json").write_text("{ edited by hand", encoding="utf-8")
        ui.galleryList.setCurrentRow(0)
        ui.galleryList.setCurrentRow(1)
        QApplication.processEvents()
        warning = ui.galleryInfoWarning
        self.assertTrue(warning.isVisible())
        self.assertIn("info file is missing or damaged", warning.text())
        ui.galleryList.setCurrentRow(0)
        self.assertFalse(warning.isVisible())  # 0001 is fine
        ui.galleryList.setCurrentRow(1)
        with patch.object(gallery_page.QMessageBox, "question",
                          lambda *a: gallery_page.QMessageBox.StandardButton.Yes):
            warning.linkActivated.emit("rebuild")
        self.assertIn("1 damaged or missing info file repaired. Nothing was deleted.", ui.galleryStatus.text())
        self.assertEqual((root / "0002" / "info-damaged.json").read_text(encoding="utf-8"), "{ edited by hand")
        ui.galleryList.setCurrentRow(1)
        QApplication.processEvents()
        self.assertFalse(warning.isVisible())

    def test_gallery_shows_its_own_copy(self):
        ui, root = self.ui, self.open_gallery()
        picture = self.picture("fox.png")
        self.gallery_add(picture)
        ui.galleryList.setCurrentRow(0)
        shown = []
        with patch.object(gallery_page, "show_in_folder", shown.append):
            self.click(ui.gallerySourceButton)
            picture.unlink()  # the original is not needed
            self.click(ui.gallerySourceButton)
        self.assertEqual(shown, [root / "0001" / "fox.png"] * 2)
        self.assertEqual(self.boxes, [])

    def test_gallery_categories(self):
        ui, root = self.ui, self.open_gallery()
        self.name("Animals", ui.newCategoryButton)
        self.name("Foxes", ui.newSubcategoryButton)
        self.gallery_add(self.picture("a.png"), category="animals", sub="foxes")
        self.assertEqual(self.tree(), ["All (1)", "Animals (1)", "Foxes (1)", "Uncategorized (0)"])
        self.choose_category("Animals")
        self.name("Pets", ui.renameCategoryButton)
        self.assertEqual(Gallery(root).info("0001")["category"], "Pets")
        self.choose_category("Foxes")
        self.name("Cats", ui.renameCategoryButton)
        self.assertEqual(self.tree(), ["All (1)", "Pets (1)", "Cats (1)", "Uncategorized (0)"])
        self.name("PETS", ui.newCategoryButton)
        self.assertIn("already exists", self.boxes.pop())
        yes = gallery_page.QMessageBox.StandardButton.Yes
        with patch.object(gallery_page.QMessageBox, "question", lambda *a: yes):
            self.click(ui.deleteCategoryButton)
            self.assertEqual(self.tree(), ["All (1)", "Pets (1)", "Uncategorized (0)"])
            self.click(ui.deleteCategoryButton)
        self.assertEqual(self.tree(), ["All (1)", "Uncategorized (1)"])
        self.choose_category("Uncategorized")
        self.assertFalse(ui.deleteCategoryButton.isEnabled())
        self.assertTrue((root / "0001/a.png").is_file())

    def test_gallery_shows_the_kind_just_added(self):
        ui = self.ui
        self.open_gallery()
        self.name("Clips", ui.newCategoryButton)
        self.gallery_add(self.picture("a.png"), category="Photos")
        self.choose_category("Photos")
        ui.galleryImagesCheck.setChecked(True)
        self.gallery_add(self.clip(), category="Clips")  # a video while only images are shown
        self.assertEqual((ui.galleryImagesCheck.isChecked(), ui.galleryVideosCheck.isChecked()), (False, True))
        self.assertEqual(self.window.gallery.view, ("Clips", "", ""))
        self.assertEqual(self.rows(), ["0002 - 2s"])
        self.assertEqual(ui.galleryList.currentItem().text(), "0002 - 2s")
        self.gallery_add(self.picture("b.png"), category="Clips")  # and back
        self.assertEqual((ui.galleryImagesCheck.isChecked(), ui.galleryVideosCheck.isChecked()), (True, False))
        self.assertEqual(self.rows(), ["0003"])
        self.gallery_add(self.picture("c.png"), self.clip("d.mp4"), category="Clips")  # both kinds: everything
        self.assertEqual((ui.galleryImagesCheck.isChecked(), ui.galleryVideosCheck.isChecked()), (False, False))
        self.assertEqual(self.rows(), ["0002 - 2s", "0003", "0004", "0005 - 2s"])
        ui.galleryImagesCheck.setChecked(True)
        self.gallery_add(self.picture("e.png"), category="Clips")  # already shown: the boxes stay
        self.assertEqual((ui.galleryImagesCheck.isChecked(), ui.galleryVideosCheck.isChecked()), (True, False))

    def test_gallery_damaged_list_is_left_alone(self):
        root = self.dir / "gallery"
        root.mkdir()
        for text in ('{"items": [{"id": "00', "[]"):
            (root / "gallery.json").write_text(text)
            self.open_gallery()
            self.assertIn("damaged", self.ui.galleryEmptyLabel.text())
            self.gallery_add(self.picture("a.png"))
            self.assertIn("damaged", self.boxes.pop())
            self.assertEqual((root / "gallery.json").read_text(), text)
            self.assertEqual([p.name for p in root.iterdir()], ["gallery.json"])

    def test_gallery_from_the_old_app(self):
        root = self.dir / "gallery"
        (root / "0007").mkdir(parents=True)
        self.clip().rename(root / "0007/old.mp4")
        outside = self.dir / "outside"
        outside.mkdir()
        (root / "0007/info.json").write_text(json.dumps({"id": "0007", "file": "old.mp4", "positive": "old prompt",
                                                         "settings": [["LoRA", "x"], ["Str", "1"]], "thumb_at": [0, 1, 2]}))
        (root / "gallery.json").write_text(json.dumps({"categories": ["B"], "subcategories": {}, "extra": 1, "items": [
            {"id": "0007", "file": "old.mp4", "category": "", "note": "kept"}, {"id": "../outside", "file": "x"},
            {"id": "Trash"}, "junk"]}))
        self.open_gallery()
        self.assertEqual(self.rows(), ["0007 - 2s"])  # the missing length and thumbnails were made
        self.assertTrue((root / "0007/thumb_end.jpg").is_file())
        self.ui.galleryList.setCurrentRow(0)
        self.assertEqual(self.ui.galleryPositiveView.toPlainText(), "old prompt")
        data = json.loads((root / "gallery.json").read_text())
        self.assertEqual((data["extra"], data["items"][0]["note"]), (1, "kept"))
        self.assertEqual(Gallery(root).info("0007")["thumb_at"], [0, 1, 2])
        self.gallery_add(self.picture("new.png"))
        self.assertEqual(self.rows()[-1], "0008")

    def test_gallery_failed_add_leaves_nothing(self):
        root = self.open_gallery()
        with patch.object(Gallery, "_save", side_effect=OSError("disk full")):
            self.gallery_add(self.picture("a.png"))
        self.assertIn("disk full", self.boxes.pop())
        self.assertEqual(list(root.iterdir()), [])

    def test_gallery_add_dialog(self):
        ui, root = self.ui, self.open_gallery()
        ffmpeg("-f", "lavfi", "-i", "color=red:s=320x180:d=2", "-f", "lavfi", "-i", "color=blue:s=320x180:d=2",
               "-filter_complex", "concat=n=2", self.dir / "two.mp4")
        seen = []

        def fill(dialog):
            dialog.ui.show()
            self.assertEqual(dialog.times(), [0.5, 2.0, 3.8])
            dialog.sliders[0].setValue(35)
            dialog.ui.categoryCombo.setCurrentText("Colors")
            wait_for(lambda: all(shot.pixmap() and not shot.pixmap().isNull() for shot in dialog.shots))
            seen.append(dialog.shots[0].pixmap().toImage().pixelColor(80, 40))
            QTimer.singleShot(0, dialog.ui.saveButton.click)
            return real(dialog)
        real = gallery_page.AddDialog.ask
        with patch.object(gallery_page.AddDialog, "ask", fill):
            self.drop(self.dir / "two.mp4")
            wait_for(lambda: self.window.gallery.tasks and seen)
        self.gallery_idle()
        self.assertEqual(self.tree(), ["All (1)", "Colors (1)", "Uncategorized (0)"])
        self.assertEqual(Gallery(root).info("0001")["thumb_at"], [3.5, 2.0, 3.8])
        for color in (seen[0], QImage(str(root / "0001/thumb.jpg")).pixelColor(50, 50)):
            self.assertGreater(color.blue(), 200)

    def test_save_to_gallery_from_the_metadata_page(self):
        self.open_gallery()
        self.assertFalse(self.ui.saveToGalleryButton.isEnabled())
        self.read_prompts(self.picture("fox.png", prompt=json.dumps(self.GRAPH)))
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            self.click(self.ui.saveToGalleryButton)
        self.gallery_idle()
        self.assertIs(self.ui.pages.currentWidget(), self.ui.galleryPage)
        self.assertEqual(self.ui.galleryPositiveView.toPlainText(), "a red fox, {snow}")

    def test_start_explains_what_is_missing(self):
        self.click(self.ui.startButton)
        self.add(self.clip())
        self.click(self.ui.startButton)
        self.ui.fileList.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.click(self.ui.startButton)
        self.assertEqual([b.split()[0] for b in self.boxes], ["Add", "Load", "Tick"])
        self.assertIsNone(self.window.worker)

    def test_playback_runs_stops_and_ends(self):
        self.add(self.clip())
        button, player = self.ui.previewButton, self.window.player
        wait_for(lambda: button.isEnabled() and not self.ui.preview.frame.isNull())
        self.click(button)
        self.assertEqual(button.toolTip(), "Stop. Space pauses")
        wait_for(lambda: player.position() > 600)
        self.assertRegex(self.ui.previewTimeLabel.text(), r"^0:0\d / 0:02$")
        self.click(button)
        self.assertEqual(button.toolTip(), "Preview (Space)")
        wait_for(lambda: player.position() == self.window.still_ms)
        self.click(button)
        wait_for(lambda: player.position() > 600)
        wait_for(lambda: button.toolTip() == "Preview (Space)", 10)
        self.assertFalse(self.ui.preview.frame.isNull())
        self.click(self.ui.clearButton)
        QTest.qWait(200)
        self.assertTrue(self.ui.preview.frame.isNull())
        self.assertFalse(button.isEnabled())

    def test_the_page_shown_keeps_its_button_blue(self):
        ui = self.ui
        for button in self.window.page_buttons:
            for _ in range(3):  # clicked again and again
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.assertEqual([b.objectName() for b in self.window.page_buttons if b.isChecked()], [button.objectName()])
        self.click(ui.videoPageButton)
        for button in (ui.mergeIntoOneButton, ui.saveEachButton):  # the kind of video stays chosen as well
            self.click(button)
            self.click(ui.videoPageButton)
            self.assertTrue(button.isChecked() and ui.videoPageButton.isChecked())

    def test_project_saved_goes_away_in_single_batch(self):
        self.window.projects.set_root(self.dir / "Projects")
        self.click(self.ui.mergeIntoOneButton)
        self.add(self.clip("a.mp4", seconds=1), self.clip("b.mp4", seconds=1))
        self.save_project("Trip")
        self.assertEqual(self.ui.statusLabel.text(), "Project saved")
        self.click(self.ui.saveEachButton)
        self.assertEqual(self.ui.statusLabel.text(), "")

    def test_the_tabs_and_the_selected_logo_number_can_be_read(self):
        ui = self.ui
        ui.show()
        for mode, card, ink in (("Dark", "#1d2027", "#e8eaf0"), ("Light", "#ffffff", "#1f2430")):
            self.window.pick_theme(mode)
            for tab in (ui.logoTab, ui.audioTab, ui.colorTab):
                ui.settingsTabs.setCurrentWidget(tab)
                QApplication.processEvents()
                shot = tab.grab().toImage()
                self.assertEqual(shot.pixelColor(5, shot.height() - 5).name(), card, (mode, tab.objectName()))
            slot = next(b for b in self.window.slot_buttons if b.isChecked())
            self.assertEqual(slot.palette().buttonText().color().name(), ink, mode)

    def test_buttons_with_only_an_icon_say_what_they_do(self):
        window, ui = self.window, self.ui
        for button, icon, name in (
                (window.projects_page.ui.projectFolderButton, "folder", "Show in folder"),
                (window.audio_page.ui.audioFolderButton, "folder", "Show in folder"),
                (window.notes.ui.showNoteFileButton, "folder", "Show in folder"),
                (window.projects_page.ui.projectDeleteButton, "bin", "Delete"),
                (window.prompts.ui.promptDeleteButton, "bin", "Delete"),
                (window.audio_page.ui.audioDeleteButton, "bin", "Delete"),
                (window.notes.ui.deleteNoteButton, "bin", "Delete"),
                (ui.aboutButton, "info", "About"), (ui.galleryEditButton, "film", "Edit")):
            self.assertEqual((button.text(), button.property("iconName")), ("", icon), button.objectName())
            self.assertFalse(button.icon().isNull(), button.objectName())
            self.assertTrue(button.accessibleName().startswith(name), button.objectName())
            if button is not ui.galleryEditButton:  # its tooltip comes with a selected item
                self.assertTrue(button.toolTip().startswith(name), button.objectName())

    def test_dropdowns_have_an_arrow_and_room_for_their_texts(self):
        """The longest choice of each dropdown fits beside the arrow."""
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        dialog.settingsSections.setCurrentRow(1)
        dialog.show()
        self.ui.show()
        QApplication.processEvents()
        order = dialog.pageOrderList
        self.assertEqual(order.verticalScrollBar().maximum(), 0)  # all nine pages are seen
        order.setStyleSheet("QListWidget::item { padding: 7px; }")  # also with higher rows, as on Mac and Linux
        dialog.order_list.show(self.window.page_order)
        QApplication.processEvents()
        self.assertGreater(order.sizeHintForRow(0), 27)
        self.assertEqual(order.verticalScrollBar().maximum(), 0)
        for combo in (self.ui.gallerySortCombo, self.window.feed.ui.feedSortCombo, self.window.projects_page.ui.projectsSortCombo,
                      self.window.prompts.ui.promptsSortCombo, dialog.themeCombo, dialog.frameSizeCombo, dialog.overlaySizeCombo):
            longest = max(combo.fontMetrics().horizontalAdvance(combo.itemText(i)) for i in range(combo.count()))
            option = QStyleOptionComboBox()
            combo.initStyleOption(option)
            option.rect.setSize(combo.size().expandedTo(combo.minimumSizeHint()))
            style, control = combo.style(), QStyle.ComplexControl.CC_ComboBox
            arrow = style.subControlRect(control, option, QStyle.SubControl.SC_ComboBoxArrow, combo)
            field = style.subControlRect(control, option, QStyle.SubControl.SC_ComboBoxEditField, combo)
            self.assertGreater(arrow.width(), 10, combo.objectName())
            self.assertLessEqual(longest, field.width(), combo.objectName())

    def test_card_fields_follow_light_mode(self):
        """Beside a picture that isn't as wide as its card: dark, and light grey in light mode."""
        tall = self.dir / "tall.png"
        image = QImage(50, 200, QImage.Format.Format_RGB32)
        image.fill(QColor("#ff0000"))
        image.save(str(tall))
        self.addCleanup(self.window.pick_theme, "Dark")
        for mode, field in (("Dark", "#0d0f12"), ("Light", "#e2e5eb")):
            self.window.pick_theme(mode)
            shot = projects_page.card_picture(tall, QSize(100, 100), self.window.gallery.frame, 1).pixmap(100, 100).toImage()
            self.assertEqual((shot.pixelColor(10, 50).name(), shot.pixelColor(50, 50).name()), (field, "#ff0000"), mode)

    def test_texts_say_color(self):
        """One spelling in what is shown. The code and the settings file keep their own words."""
        self.window.show_app_settings()
        for window in (self.ui, self.window.settings_dialog):
            for widget in [window, *window.findChildren(QWidget)]:
                for prop in ("text", "toolTip", "placeholderText"):
                    self.assertNotIn("colour", str(widget.property(prop) or "").lower(), widget.objectName())

    def test_light_mode_is_chosen_and_remembered(self):
        self.assertIn("#13151a", self.ui.styleSheet())
        self.click(self.ui.appSettingsButton)
        dialog = self.window.settings_dialog
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.themeCombo.currentData(), "Dark")
        pick_choice(dialog.themeCombo, "Light")
        css = self.ui.styleSheet()
        self.assertNotIn("#13151a", css)
        self.assertIn("#eef0f4", css)
        self.assertEqual(self.ui.palette().window().color().name(), "#eef0f4")
        self.assertEqual(theme.color("#1d2027").name(), "#ffffff")
        self.restart()
        self.assertEqual(self.window.theme_mode, "Light")
        self.assertIn("#eef0f4", self.ui.styleSheet())
        self.click(self.ui.appSettingsButton)
        self.assertEqual(self.window.settings_dialog.themeCombo.currentData(), "Light")
        pick_choice(self.window.settings_dialog.themeCombo, "Dark")
        self.assertIn("#13151a", self.ui.styleSheet())  # back to exactly what the layout says
        self.assertEqual(self.ui.palette().window().color().name(), "#13151a")

    def test_settings_and_about_leave_no_selection_on_their_buttons(self):
        for button, name in ((self.ui.appSettingsButton, "settings_dialog"), (self.ui.aboutButton, "about_dialog")):
            self.click(button)
            dialog = getattr(self.window, name)
            self.assertTrue(dialog.isVisible())
            dialog.close()
            self.ui.activateWindow()
            QTest.qWait(50)
            self.assertFalse(button.hasFocus(), name)
            button.setFocus(Qt.FocusReason.TabFocusReason)  # the Tab key still gets there
            self.assertTrue(button.hasFocus(), name)
            button.clearFocus()

    def test_every_dark_colour_has_a_light_partner(self):
        layouts = Path(kexvyn_app.HERE / "ui").glob("*.ui")
        used = {c.lower() for path in layouts for c in re.findall(r"#[0-9a-fA-F]{6}\b", path.read_text(encoding="utf-8"))}
        same = {"#3b82f6", "#2563eb", "#ffffff"}  # blue and white look right on both
        self.assertEqual(used - same - set(theme.LIGHT), set())

    def choose(self, combo, value):
        """Pick a choice in a dropdown, as the user does."""
        combo.setCurrentIndex(combo.findData(value))
        combo.activated.emit(combo.currentIndex())

    def test_comfyui_settings_can_be_hidden(self):
        self.ui.metadataPageButton.click()
        self.click(self.ui.appSettingsButton)
        dialog = self.window.settings_dialog
        self.assertEqual([dialog.promptSettingsCombo.currentData(), dialog.gallerySettingsCombo.currentData()], ["show"] * 2)
        self.choose(dialog.promptSettingsCombo, "hide")
        self.choose(dialog.gallerySettingsCombo, "hide")
        self.assertFalse(self.ui.promptSettingsCard.isVisible())
        self.assertTrue(self.ui.promptCard.isVisible())
        self.assertTrue(self.ui.gallerySettingsView.isHidden())
        self.assertTrue(self.ui.gallerySettingsLabel.isHidden())
        self.click(dialog.closeButton)
        self.assertFalse(dialog.isVisible())
        self.restart()
        self.assertTrue(self.ui.promptSettingsCard.isHidden())
        self.assertTrue(self.ui.gallerySettingsView.isHidden())
        self.click(self.ui.appSettingsButton)
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.promptSettingsCombo.currentData(), "hide")
        self.choose(dialog.promptSettingsCombo, "show")
        self.choose(dialog.gallerySettingsCombo, "show")
        self.assertFalse(self.ui.promptSettingsCard.isHidden())
        self.assertFalse(self.ui.gallerySettingsView.isHidden())

    def test_comfyui_settings_from_0_8_0(self):
        """Its settings file only says shown or not; one saved now still says that too, for an older Kexvyn."""
        window = self.window
        window.restore_parts({"show_prompt_settings": False, "show_gallery_settings": False})
        self.assertEqual((window.prompt_settings, window.gallery.settings_mode), ("hide", "hide"))
        window.restore_parts({"show_prompt_settings": True, "show_gallery_settings": True, "gallery_settings": "sideways"})
        self.assertEqual((window.prompt_settings, window.gallery.settings_mode), ("show", "show"))
        window.pick_gallery_settings("expand")
        self.assertIs(window.parts()["show_gallery_settings"], True)

    def test_gallery_settings_expand(self):
        self.open_gallery()
        ui, window = self.ui, self.window
        page, sheet = window.gallery, window.gallery.sheet
        self.gallery_add(self.picture("fox.png"))
        info = page.gallery.info(page.data["items"][0]["id"]) | {
            "positive": "a red fox", "negative": "blurry", "settings": [["Model", "dreamy"], ["Seed", "1234567890"]]}
        page.gallery.info = lambda _item: info
        self.assertTrue(sheet.isHidden())
        window.pick_gallery_settings("expand")
        ui.galleryList.setCurrentRow(0)
        page.show_details()
        QTest.qWait(50)
        card = ui.galleryDetailCard
        self.assertTrue(sheet.isVisible() and ui.gallerySettingsView.isHidden())
        self.assertFalse(sheet.view.isVisible())  # closed at first
        bottom = ui.galleryNegativeView.geometry().bottom()
        self.assertGreater(sheet.y(), bottom)  # the bar covers nothing
        self.assertEqual(sheet.geometry().bottom(), card.height() - 1)
        self.click(sheet.header)
        self.assertTrue(sheet.view.isVisible())
        self.assertIn("1234567890", sheet.view.toPlainText())
        self.assertLess(sheet.y(), ui.galleryNegativeLabel.y())
        self.assertGreater(sheet.y(), ui.galleryVersionsBox.y())
        ui.resize(ui.width() + 90, ui.height() + 60)  # it follows the card
        QTest.qWait(50)
        self.assertEqual((sheet.width(), sheet.geometry().bottom()), (card.width(), card.height() - 1))
        self.click(sheet.copy)
        self.assertIn("Seed: 1234567890", self.copied[-1])
        # a search opens it at a match, moves it away from one it covers, and then leaves it as it was
        self.click(sheet.header)
        page.finder.search("1234567")
        self.assertEqual(len(page.finder.matches), 1)  # not also in the hidden box
        self.assertTrue(sheet.opened)
        page.finder.search("blurry")
        self.assertFalse(sheet.opened)
        page.finder.search("1234567")
        page.finder.search("")
        self.assertFalse(sheet.opened)
        self.assertEqual(page.matches_in(page.current(), "1234567"), 0 if page.settings_mode == "hide" else 1)
        self.click(sheet.header)
        window.save_state()
        self.restart()  # remembered, also that it was open
        page, sheet = self.window.gallery, self.window.gallery.sheet
        self.assertEqual(page.settings_mode, "expand")
        self.assertTrue(sheet.opened and not sheet.isHidden())
        self.window.pick_gallery_settings("hide")
        self.assertTrue(sheet.isHidden() and self.ui.gallerySettingsView.isHidden())

    def test_metadata_page_settings_expand(self):
        ui, window, sheet = self.ui, self.window, self.window.prompt_sheet
        ui.metadataPageButton.click()
        narrow = ui.promptCard.width()
        window.show_app_settings()
        self.choose(window.settings_dialog.promptSettingsCombo, "expand")
        QTest.qWait(50)
        self.assertTrue(ui.promptSettingsCard.isHidden() and sheet.isVisible())
        self.assertFalse(sheet.view.isVisible())  # closed at first
        self.assertGreater(ui.promptCard.width(), narrow * 1.4)  # the prompts have the whole width
        self.assertGreater(sheet.y(), ui.negativeView.geometry().bottom())
        rows = [["Model", "dreamy"], ["Seed", "1234567890"]]
        with patch.object(kexvyn_app.comfy, "read", lambda _path: ("a red fox", "blurry", rows)):
            window.read_prompts(str(self.picture("fox.png")))
            wait_for(lambda: "red fox" in ui.positiveView.toPlainText())
        self.click(sheet.header)
        self.assertIn("1234567890", sheet.view.toPlainText())
        self.assertEqual(sheet.geometry().bottom(), ui.promptCard.height() - 1)
        self.assertLess(sheet.y(), ui.negativeLabel.y())
        self.click(sheet.header)
        # Ctrl+F: opens at a match in there, and closes again when the search ends
        window.open_find()
        find = ui.promptFindEdit
        find.setText("12345")
        wait_for(lambda: sheet.opened)
        self.assertEqual(len(window.prompt_finder.matches), 1)
        find.setText("blurry")
        wait_for(lambda: not sheet.opened)
        find.setText("12345")
        wait_for(lambda: sheet.opened)
        self.click(ui.promptFindCloseButton)
        wait_for(lambda: not sheet.opened)
        # a file without any says so, and that text is not a match
        with patch.object(kexvyn_app.comfy, "read", lambda _path: ("", "", [])):
            window.read_prompts(str(self.picture("plain.png")))
            wait_for(lambda: "No settings" in sheet.view.placeholderText())
        self.assertEqual((sheet.view.toPlainText(), sheet.copy.isEnabled()), ("", False))
        self.click(sheet.header)
        window.save_state()
        self.restart()
        self.assertEqual(self.window.prompt_settings, "expand")
        self.assertTrue(self.window.prompt_sheet.opened and not self.window.prompt_sheet.isHidden())
        self.window.pick_prompt_settings("show")
        self.assertTrue(self.window.prompt_sheet.isHidden() and not self.ui.promptSettingsCard.isHidden())
        self.assertEqual(self.ui.promptCardLayout.contentsMargins().bottom(), 14)

    def drag_divider(self, divider, pixels):
        middle = divider.rect().center()
        QTest.mousePress(divider, Qt.MouseButton.LeftButton, pos=middle)
        to = middle + QPoint(0, pixels)
        QApplication.sendEvent(divider, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(to), QPointF(divider.mapToGlobal(to)), Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        QTest.mouseRelease(divider, Qt.MouseButton.LeftButton, pos=divider.rect().center())
        QTest.qWait(50)

    def test_line_between_the_prompts_can_be_dragged(self):
        places = {"gallery": ("galleryPageButton", lambda: self.window.gallery.divider),
                  "feed": ("feedPageButton", lambda: self.window.feed.divider),
                  "prompts": ("promptsPageButton", lambda: self.window.prompts.divider)}
        self.ui.resize(1280, 900)
        kept = {}
        with patch.object(kexvyn_app.PromptsPage, "where_dialog", lambda *_: "later"):
            for number, (name, (button, get)) in enumerate(places.items()):
                with self.subTest(name):
                    getattr(self.ui, button).click()
                    QTest.qWait(50)
                    line = get()
                    self.assertTrue(line.isVisible())
                    self.assertIsNone(line.share)
                    first = line.positive.height(), line.negative.height()
                    self.drag_divider(line, 0)  # only a click: nothing changes
                    self.assertIsNone(line.share)
                    self.drag_divider(line, -20 - 5 * number)
                    self.assertAlmostEqual(line.positive.height(), first[0] - 20 - 5 * number, delta=3)
                    # 8: on the Gallery page the first drag also gives Settings its own fixed part, a few pixels off
                    self.assertAlmostEqual(line.positive.height() + line.negative.height(), sum(first), delta=8)
                    self.assertGreater(line.geometry().center().y(), line.positive.geometry().bottom())  # it follows
                    self.drag_divider(line, -5000)  # never smaller than its smallest
                    self.assertAlmostEqual(line.positive.height(), line.positive.minimumHeight(), delta=2)
                    self.drag_divider(line, 5000)
                    self.assertAlmostEqual(line.negative.height(), line.negative.minimumHeight(), delta=2)
                    QTest.mouseDClick(line, Qt.MouseButton.LeftButton)
                    QTest.qWait(50)
                    self.assertIsNone(line.share)
                    self.assertEqual((line.positive.height(), line.negative.height()), first)
                    self.drag_divider(line, -20 - 5 * number)
                    kept[name] = line.share
        self.assertEqual(len(set(kept.values())), 3)  # each its own
        self.window.save_state()
        self.restart()
        self.assertEqual({name: get().share for name, (_button, get) in places.items()}, kept)
        # something else than a number in the file is the page's own layout
        for wrong in ("0.5", 3.0, -1.0, float("nan"), True, None):
            self.window.gallery.divider.set_share(wrong)
            self.assertIsNone(self.window.gallery.divider.share)

    def test_rows_of_a_menu_look_clickable(self):
        menu = QMenu(self.ui)
        rows = {text: menu.addAction(text) for text in ("Copy\tCtrl+C", "Fade in", "Title", "Delete", "Now", "Other")}
        rows["Title"].setEnabled(False)
        rows["Delete"].setEnabled(False)
        for text in ("Now", "Other"):
            rows[text].setCheckable(True)
        rows["Now"].setChecked(True)
        line = menu.addSeparator()
        inside = menu.addMenu("More").addAction("Iris")
        menus.dress(menu)

        def looks_like(text, name, colour):
            return rows[text].icon().pixmap(16).toImage() == icons.icon(name, colour, 16).pixmap(16).toImage()
        self.assertTrue(looks_like("Copy\tCtrl+C", "copy", theme.TEXT))
        self.assertTrue(looks_like("Fade in", "dot", menus.BLUE) and looks_like("Other", "dot", menus.BLUE))
        self.assertTrue(looks_like("Now", "check", menus.BLUE))
        self.assertTrue(rows["Title"].icon().isNull() and line.icon().isNull())  # nothing to click there
        self.assertFalse(rows["Delete"].icon().isNull() or inside.icon().isNull())
        self.assertEqual([name for name in menus.ICONS.values() if name not in icons.SHAPES], [])

    def test_starting_again_brings_the_window_back(self):
        self.ui.setWindowState(Qt.WindowState.WindowMaximized | Qt.WindowState.WindowMinimized)
        self.window.come_forward()
        state = self.ui.windowState()
        self.assertFalse(state & Qt.WindowState.WindowMinimized)
        self.assertTrue(state & Qt.WindowState.WindowMaximized)  # as it was before it was minimized
        self.assertTrue(self.ui.isVisible())

    def test_settings_sections(self):
        """The list on the left shows one section at a time on the right."""
        self.click(self.ui.appSettingsButton)
        dialog = self.window.settings_dialog
        sections, pages = dialog.settingsSections, dialog.settingsPages
        self.assertEqual(sections.count(), pages.count())
        first_in = {"General": dialog.startPageCombo, "Appearance": dialog.themeCombo,
                    "Thumbnails & categories": dialog.frameSizeCombo, "Viewer": dialog.openWithCombo,
                    "Saving & deleting": dialog.mergeWhereCombo, "Folders": dialog.notesFolderChange,
                    "Sharing": dialog.websiteAddButton, "Model names": dialog.civitaiNamesCheck,
                    "ComfyUI": dialog.comfyAddButton}
        self.assertEqual([sections.item(row).text() for row in range(sections.count())], list(first_in))
        self.assertTrue(dialog.startPageCombo.isVisible())  # General is shown first
        for row, shown in enumerate(first_in.values()):
            rect = sections.visualItemRect(sections.item(row))
            QTest.mouseClick(sections.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
            self.assertEqual([w.isVisible() for w in first_in.values()], [w is shown for w in first_in.values()])
            page = pages.currentWidget()
            for label in page.findChildren(QLabel):  # no text is cut off, in any section
                if label.wordWrap() and label.isVisible():
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.objectName())
        # with the keyboard; and opening Settings shows the choices without picking them
        sections.setCurrentRow(0)
        self.assertEqual(self.window.start_page, "video")
        QTest.keyClick(dialog.startPageCombo, Qt.Key.Key_Down)
        self.assertEqual(self.window.start_page, "images")  # the next one in the list
        self.window.when_done = "sound"
        with patch.object(self.window, "play_done_sound") as sound:
            self.window.show_app_settings()
        self.assertEqual((dialog.whenDoneCombo.currentData(), sound.called), ("sound", False))

    def test_settings_is_never_too_narrow(self):
        """Every row has room, also on a small screen, where the window opens narrower."""
        self.click(self.ui.appSettingsButton)
        dialog = self.window.settings_dialog
        dialog.resize(600, dialog.height())
        self.assertGreaterEqual(dialog.width(), dialog.minimumSizeHint().width())

    def test_every_setting_has_an_explanation(self):
        """With the mouse over a setting's name, or over what you click, a text says what it is for."""
        self.click(self.ui.appSettingsButton)
        pages = self.window.settings_dialog.settingsPages
        for kind in (QLabel, QAbstractButton, QComboBox, QSlider, QListWidget):
            for widget in pages.findChildren(kind):
                name = widget.objectName()
                if widget.property("muted") or name.endswith(("Path", "Status", "TestLabel")):
                    continue  # the grey texts are explanations themselves; the others tell a folder or an answer
                self.assertTrue(widget.toolTip(), name)
                self.assertLessEqual(max(map(len, widget.toolTip().split("\n"))), 70, name)  # not one very long line

    def test_start_page(self):
        """Settings chooses the page Kexvyn opens on: Video at first, or the page used last."""
        def start_again():
            self.window.save_state()
            self.restart()
            self.window.open_start_page()
            return self.window.page_name()

        def choose(name, value):
            self.window.show_app_settings()
            pick_choice(getattr(self.window.settings_dialog, name), value)
        self.click(self.ui.feedPageButton)
        self.assertEqual(start_again(), "video")  # as before the setting came
        choose("startPageCombo", "feed")
        self.assertEqual(start_again(), "feed")
        self.assertIs(self.ui.pages.currentWidget(), self.window.feed.ui)
        for page in kexvyn_app.PAGE_BUTTONS:  # every page can be chosen
            choose("startPageCombo", page)
            self.assertEqual(start_again(), page)
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        combo = dialog.startPageCombo

        def offered():
            return [combo.itemText(row) for row in range(combo.count())]
        self.assertEqual(offered(), ["Video", "Image", "Gallery", "Feed", "Projects", "Storyboard", "Prompts", "Audio", "Notes & Ideas", "Metadata",
                                     "Last used"])
        dialog.pageOrderList.setCurrentRow(1)
        self.click(dialog.pageUpButton)  # the list follows the order of the buttons, and the choice stays
        self.assertEqual((offered()[:2], combo.currentData()), (["Image", "Video"], "metadata"))
        choose("startPageCombo", "last")
        for page, button in kexvyn_app.PAGE_BUTTONS.items():
            self.click(getattr(self.ui, button))
            self.assertEqual(start_again(), page)
        self.window.show_app_settings()
        self.assertEqual(self.window.settings_dialog.startPageCombo.currentData(), "last")  # remembered
        self.window.shut_down()  # it saves the settings, so they are changed after it
        self.ui.close()
        data = json.loads(self.state_file.read_text("utf-8"))
        self.state_file.write_text(json.dumps(data | {"start_page": "?", "last_page": 5}), "utf-8")
        self.open_window()  # unusable values: the Video page
        self.window.open_start_page()
        self.assertEqual(self.window.page_name(), "video")

    def test_projects_and_prompts_ask_for_their_folder_when_opened(self):
        places = []
        for button, page, owner in (("projectsPageButton", project_bar.ProjectBar, lambda: self.window.projects),
                                    ("promptsPageButton", kexvyn_app.PromptsPage, lambda: self.window.prompts)):
            chosen = self.dir / button
            places.clear()
            with patch.object(page, "where_dialog", lambda _page, place: places.append(place) or "later"):
                self.click(getattr(self.ui, button))
                self.click(self.ui.videoPageButton)
            self.assertEqual((len(places), owner().chosen), (1, ""))
            with patch.object(page, "where_dialog", lambda _page, place: places.append(place) or "choose"), \
                    patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(chosen)):
                self.click(getattr(self.ui, button))  # asked again after Later
                self.click(self.ui.videoPageButton)
                self.click(getattr(self.ui, button))  # but not once it is chosen
            self.assertEqual((len(places), owner().chosen), (2, str(chosen)))
        self.assertEqual(self.boxes, [])

    def test_gallery_tick_boxes_are_never_cut(self):
        """Closed before the Gallery was opened, its widths aren't known yet and must not be remembered as 0."""
        ui = self.ui
        self.assertFalse(any(ui.gallerySplitter.sizes()))
        zeros = ui.gallerySplitter.saveState().toBase64().toStdString()  # what earlier versions saved

        def check_texts():
            self.click(self.ui.galleryPageButton)
            QApplication.processEvents()
            for name in ("Images", "Videos", "Edited", "Merged"):
                box = getattr(self.ui, f"gallery{name}Check")
                self.assertGreaterEqual(box.width(), box.sizeHint().width(), name)
        self.window.save_state()
        self.assertEqual(json.loads(self.state_file.read_text("utf-8"))["gallery_split"], "")
        self.restart()
        check_texts()
        self.window.shut_down()
        self.ui.close()
        data = json.loads(self.state_file.read_text("utf-8"))
        self.state_file.write_text(json.dumps(data | {"gallery_split": zeros}), "utf-8")
        self.open_window()
        check_texts()
        self.ui.gallerySplitter.setSizes([10, 500, 500])  # dragged as narrow as it goes
        check_texts()
        self.ui.gallerySplitter.setSizes([400, 400, 400])
        wide = self.ui.gallerySplitter.sizes()
        self.restart()
        self.restart()  # started and closed once without opening the Gallery: the widths are still there
        self.click(self.ui.galleryPageButton)
        QApplication.processEvents()
        self.assertEqual(self.ui.gallerySplitter.sizes(), wide)

    def test_page_order(self):
        """The pages start in Kexvyn's order; the list in Settings changes it, and it is remembered."""
        def shown():
            names = {getattr(self.ui, button): name for name, button in kexvyn_app.PAGE_BUTTONS.items()}
            return [names[button] for button in sorted(names, key=lambda button: button.x())]
        default = ["video", "images", "gallery", "feed", "projects", "storyboards", "prompts", "audio", "notes", "metadata"]
        self.assertEqual(shown(), default)
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        pages = dialog.pageOrderList
        self.assertEqual([pages.item(row).text() for row in range(10)],
                         ["Video", "Image", "Gallery", "Feed", "Projects", "Storyboard", "Prompts", "Audio",
                          "Notes & Ideas", "Metadata"])
        self.assertFalse(dialog.pageUpButton.isEnabled() or dialog.pageOrderDefaultButton.isEnabled())
        pages.setCurrentRow(9)
        self.assertFalse(dialog.pageDownButton.isEnabled())
        self.click(dialog.pageUpButton)
        self.click(dialog.pageUpButton)
        QApplication.processEvents()
        self.assertEqual(shown(), ["video", "images", "gallery", "feed", "projects", "storyboards", "prompts", "metadata",
                                   "audio", "notes"])
        self.assertEqual(pages.currentItem().text(), "Metadata")  # still selected, to move it further
        pages.model().moveRow(QModelIndex(), 3, QModelIndex(), 0)  # as a drag does: the Feed first
        QApplication.processEvents()
        mine = ["feed", "video", "images", "gallery", "projects", "storyboards", "prompts", "metadata", "audio", "notes"]
        self.assertEqual(shown(), mine)
        self.click(self.ui.feedPageButton)  # they still open their own pages
        self.assertIs(self.ui.pages.currentWidget(), self.window.feed.ui)
        self.restart()
        QApplication.processEvents()
        self.assertEqual(shown(), mine)
        self.window.show_app_settings()
        self.click(self.window.settings_dialog.pageOrderDefaultButton)
        QApplication.processEvents()
        self.assertEqual(shown(), default)
        # a page that came later goes to its usual place; nonsense is left out
        self.assertEqual(page_order.tidy(["feed", "video", "gallery", 5, "feed", "gone", []], default),
                         ["feed", "projects", "storyboards", "prompts", "audio", "notes", "metadata", "video", "images",
                          "gallery"])
        self.assertEqual(page_order.tidy("x", default), default)

    def test_prompts_page_in_the_window(self):
        """The Prompts page is reached and saved as the others: dropped files, Settings, leaving it and a restart."""
        ui, window, page = self.ui, self.window, self.window.prompts
        root, new = self.dir / "prompts", self.dir / "new prompts"
        self.click(ui.promptsPageButton)
        self.assertIs(ui.pages.currentWidget(), page.ui)
        page.set_root(root)
        window.drop([str(self.logo)])
        wait_for(lambda: page.prompt is not None and page.prompt.files == [self.logo.name])
        page.ui.promptPositiveEdit.setPlainText("typed just before leaving")
        self.click(ui.videoPageButton)
        self.assertEqual(kexvyn_prompts.load(page.prompt.folder).text, "typed just before leaving")
        self.click(ui.promptsPageButton)
        page.ui.promptNegativeEdit.setPlainText("typed just before closing")
        self.restart()
        page = self.window.prompts
        self.click(self.ui.promptsPageButton)
        self.assertEqual((page.chosen, page.prompt.negative), (str(root), "typed just before closing"))
        self.window.show_app_settings()
        dialog = self.window.settings_dialog
        self.assertEqual(dialog.promptsFolderPath.toolTip(), str(root))
        new.mkdir()
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(new)):
            self.click(dialog.promptsFolderChange)
        self.assertEqual((page.chosen, dialog.promptsFolderPath.toolTip(), page.prompt), (str(new), str(new), None))
        self.assertEqual(len(kexvyn_prompts.load_all(root)), 1)  # nothing was moved
        self.assertEqual(self.boxes, [])

    def test_searched_words_are_highlighted(self):
        ui, window = self.ui, self.window
        marked = lambda box: [mark.cursor.selectedText() for mark in box.extraSelections()]
        found = lambda widget: bool(widget.property("found"))
        notes_page = window.notes
        self.click(ui.notesPageButton)
        notes_page.chosen = str(self.dir / "notes")
        notes_page.shown()
        self.click(notes_page.ui.newNoteButton)
        notes_page.ui.noteTitleEdit.setText("Red fox")
        notes_page.ui.noteTextEdit.setPlainText("A fox in the snow. FOX!")
        notes_page.typed()
        notes_page.ui.notesSearchEdit.setText("fox snow")
        self.assertEqual(sorted(marked(notes_page.ui.noteTextEdit)), ["FOX", "fox", "snow"])
        self.assertTrue(found(notes_page.ui.noteTitleEdit))
        notes_page.ui.notesSearchEdit.clear()
        self.assertEqual((marked(notes_page.ui.noteTextEdit), found(notes_page.ui.noteTitleEdit)), ([], False))

        page = window.prompts
        self.click(ui.promptsPageButton)
        page.set_root(self.dir / "prompts")
        window.drop([str(self.logo)])
        wait_for(lambda: page.prompt is not None and page.prompt.files)
        page.ui.promptPositiveEdit.setPlainText("a castle at night")
        page.ui.promptNegativeEdit.setPlainText("no castle")
        page.add_setting()
        page.ui.promptSettingsTable.item(0, 0).setText("sampler")
        page.ui.promptSettingsTable.item(0, 1).setText("euler")
        page.search_bar.open()
        page.ui.promptsFindEdit.setText("castle euler")
        self.assertEqual((marked(page.ui.promptPositiveEdit), marked(page.ui.promptNegativeEdit)), (["castle"], ["castle"]))
        self.assertTrue(found(page.ui.promptSettingsButton))
        self.assertIsNotNone(page.ui.promptSettingsTable.item(0, 1).data(Qt.ItemDataRole.BackgroundRole))
        self.assertIsNone(page.ui.promptSettingsTable.item(0, 0).data(Qt.ItemDataRole.BackgroundRole))
        if len(sys.argv) > 1 and sys.argv[1].endswith(".png"):
            page.open_settings(True)
            ui.resize(1300, 800)
            QTest.qWait(500)
            ui.grab().save(sys.argv[1])
        page.search_bar.close()
        self.assertEqual((marked(page.ui.promptPositiveEdit), found(page.ui.promptSettingsButton)), ([], False))

        bar, projects_page = window.projects, window.projects_page
        self.click(ui.videoPageButton)
        self.merge_clips()
        bar.set_root(self.dir / "Projects")
        self.save_project("One")
        self.click(ui.projectsPageButton)
        QTest.keyClicks(projects_page.ui.projectNotesEdit, "Shorter end")
        projects_page.save_notes()
        projects_page.find.open()
        projects_page.ui.projectFindEdit.setText("end")
        self.assertEqual(marked(projects_page.ui.projectNotesEdit), ["end"])
        projects_page.find.close()
        self.assertEqual(marked(projects_page.ui.projectNotesEdit), [])

    def test_audio_page(self):
        ui, window, page = self.ui, self.window, self.window.audio_page
        root, song, tone = self.dir / "audio", self.music(), self.music("tone.wav", seconds=3)
        own = {path: path.read_bytes() for path in (song, tone)}
        self.click(ui.audioPageButton)
        self.assertIs(ui.pages.currentWidget(), page.ui)
        page.set_root(root)
        self.assertEqual(page.ui.audioList.count(), 0)
        with patch.object(page, "ask_how", lambda paths: None):  # Cancel adds nothing
            page.add_files([str(song)])
        self.assertEqual(page.sounds, [])
        with patch.object(page, "ask_how", lambda paths: "copy"):
            window.drop([str(song), str(self.logo)])  # a picture is skipped
            wait_for(lambda: page.sounds)
        self.assertIn("1 file skipped", str(self.boxes.pop()))
        with patch.object(page, "ask_how", lambda paths: "link"):
            page.add_files([str(tone)])
        linked, copy = sorted(page.sounds, key=lambda s: not s.linked)
        self.assertEqual((copy.files, copy.linked, linked.files, linked.linked), ([song.name], "", [], str(tone.resolve())))
        self.assertAlmostEqual(linked.seconds, 3.0, delta=0.1)
        cards = lambda: sorted(page.ui.audioList.item(i).text().split(" · ")[1] for i in range(page.ui.audioList.count()))
        self.assertEqual(cards(), ["linked file", "own copy"])
        self.assertEqual(gallery.kept_in(copy.sound()), "a saved sound")  # nothing else may delete it

        # notes, search, categories and Rename are kept after a restart
        page.ui.audioList.setCurrentRow(0)
        first = page.current().folder
        QTest.keyClicks(page.ui.audioNotesEdit, "for the beach")
        page.ui.audioSearchEdit.setText("beach")
        self.assertEqual(page.ui.audioList.count(), 1)
        page.ui.audioSearchEdit.clear()
        with patch.object(page, "ask_name", lambda *a: "Calm"):
            page.new_category()
        page.ui.audioList.setCurrentRow(0)
        page.move_item(("Calm", "", ""))
        page.rename()  # F2: the name in the details
        page.ui.audioNameEdit.setText("Sea song")
        QTest.keyClick(page.ui.audioNameEdit, Qt.Key.Key_Return)
        self.assertIn("Sea song", page.ui.audioList.currentItem().text())
        window.save_state()
        self.restart()
        ui, page = self.ui, self.window.audio_page
        self.click(ui.audioPageButton)
        self.assertEqual((page.chosen, list(page.categories)), (str(root), ["Calm"]))
        moved = next(s for s in page.sounds if s.category == "Calm")
        self.assertEqual(moved.name(), "Sea song")
        self.assertEqual(sorted(s.text for s in page.sounds), ["", "for the beach"])

        # a linked file that was moved is shown as missing, and can be found again
        away = tone.rename(self.dir / "moved.wav")
        page.reload(next(s for s in page.sounds if s.linked).folder)
        self.assertEqual(cards(), ["missing", "own copy"])
        self.assertFalse(page.ui.audioFindButton.isHidden())
        with patch.object(audio_page.QFileDialog, "getOpenFileName", lambda *a: (str(away), "")):
            self.click(page.ui.audioFindButton)
        self.assertEqual(cards(), ["linked file", "own copy"])

        # Delete and Undo; the user's own files are never touched
        yes = lambda *a: audio_page.QMessageBox.StandardButton.Yes
        for sound in list(page.sounds):
            page.reload(sound.folder)
            with patch.object(audio_page.QMessageBox, "question", yes):
                self.click(page.ui.audioDeleteButton)
        self.assertEqual(page.sounds, [])
        self.click(page.ui.audioUndoButton)
        self.click(page.ui.audioUndoButton)
        self.assertEqual(len(page.sounds), 2)
        self.assertEqual((song.read_bytes(), away.read_bytes()), (own[song], own[tone]))
        self.assertEqual(self.boxes, [])

    def test_storyboard_page(self):
        ui, window, page = self.ui, self.window, self.window.storyboards
        root, details = self.dir / "boards å", page.ui
        self.click(ui.storyboardsPageButton)
        self.assertIs(ui.pages.currentWidget(), page.ui)
        with patch.object(page, "ask_new") as asked:  # no folder yet, and "Later" was the answer: nothing is asked
            self.click(details.newStoryboardButton)
        asked.assert_not_called()
        page.set_root(root)
        self.assertFalse(details.storyboardsEmptyLabel.isHidden())
        self.assertFalse(details.storyboardNameEdit.isEnabled())
        for answer in (None, ("Beach film", ("Trips", "Summer", ""), True), ("Fox", ("", "", ""), False)):
            with patch.object(page, "ask_new", lambda answer=answer: answer):
                self.click(details.newStoryboardButton)
        beach, fox = sorted(page.boards, key=lambda board: board.name())
        self.assertEqual((beach.name(), beach.copies, beach.place), ("Beach film", True, ("Trips", "Summer", "")))
        self.assertEqual((fox.copies, page.current().name(), page.categories), (False, "Fox", {"Trips": {"Summer": {}}}))

        # scenes, as the storyboard window will make them: the page shows them
        beach.scenes = [storyboards.Scene("Waves", seconds=5), storyboards.Scene("The fox on the sand", seconds=70)]
        beach.add_picture(beach.scenes[1], self.logo)
        beach.save()
        page.view = None
        page.reload(beach.folder)
        self.assertEqual(details.storyboardsCountLabel.text().split()[0], "2")
        text = details.storyboardsList.currentItem().text().split("\n")
        self.assertEqual((text[0], text[2:]), ("Beach film", ["2 scenes · 1:15", "own copies"]))
        self.assertEqual(details.storyboardKindLabel.text(), "Trips › Summer · own copies")
        self.assertEqual([details.storyboardScenesList.item(row).text() for row in range(2)],
                         ["1. Waves", "2. The fox on the sand"])
        picture = details.storyboardsList.currentItem().icon().pixmap(160, 90).toImage()
        self.assertGreater(picture.pixelColor(picture.width() // 2, picture.height() // 2).red(), 200)  # the logo

        # the name and the notes are saved, the notes when another page is opened too
        page.rename()
        details.storyboardNameEdit.setText("Sea film")
        QTest.keyClick(details.storyboardNameEdit, Qt.Key.Key_Return)
        QTest.keyClicks(details.storyboardNotesEdit, "for the summer")
        self.click(ui.videoPageButton)
        saved = {board.name(): board for board in storyboards.load_all(root)}
        self.assertEqual((saved["Sea film"].text, len(saved["Sea film"].scenes)), ("for the summer", 2))
        self.click(ui.storyboardsPageButton)
        self.assertIn("Sea film", details.storyboardsList.currentItem().text())

        # Search looks in the scenes too; Ctrl+F is for the page shown
        window.open_find()
        self.assertTrue(ui.topSearchButton.isChecked())
        details.storyboardFindEdit.setText("sand")
        self.assertEqual((details.storyboardsList.count(), details.storyboardFindCount.text()), (1, "1 found"))
        page.find.close()
        self.assertEqual(details.storyboardsList.count(), 2)

        # another category, and the order
        page.reload(fox.folder)
        page.move_item(("Animals", "", ""))
        self.assertEqual(next(b for b in storyboards.load_all(root) if b.name() == "Fox").place, ("Animals", "", ""))
        details.storyboardsSortCombo.setCurrentIndex(details.storyboardsSortCombo.findData("name"))
        page.row.sort_chosen()
        self.assertEqual([details.storyboardsList.item(row).text().split("\n")[0] for row in range(2)], ["Fox", "Sea film"])

        # Delete and Undo: the user's own image is never touched
        page.reload(beach.folder)
        button = storyboards_page.QMessageBox.StandardButton
        with patch.object(storyboards_page.QMessageBox, "question", lambda *a: button.No):
            self.click(details.storyboardDeleteButton)
        self.assertEqual(len(page.boards), 2)
        with patch.object(storyboards_page.QMessageBox, "question", lambda *a: self.boxes.append(a[2]) or button.Yes):
            self.click(details.storyboardDeleteButton)
        self.assertIn("Your own images are not touched", self.boxes.pop())
        self.assertEqual(([board.name() for board in page.boards], self.logo.is_file()), (["Fox"], True))
        self.assertFalse(details.storyboardUndoButton.isHidden())
        self.click(details.storyboardUndoButton)
        self.assertEqual((page.current().name(), page.current().text, len(page.boards)), ("Sea film", "for the summer", 2))
        self.assertTrue(page.current().file(page.current().scenes[1].picture()).is_file())
        with patch.object(storyboards_page, "show_in_folder") as shown:
            self.click(details.storyboardFolderButton)
        shown.assert_called_once_with(page.current().folder / "storyboard.json")
        self.assertEqual(gallery.kept_in(page.current().folder / "logo.png"), "a storyboard")  # the Feed can't delete it

        # remembered, and changed in Settings
        details.storyboardsSizeSlider.setValue(200)
        window.save_state()
        self.restart()
        window, page = self.window, self.window.storyboards
        self.assertEqual((page.chosen, page.ui.storyboardsSizeSlider.value()), (str(root), 200))
        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertEqual(dialog.storyboardsFolderPath.toolTip(), str(root))
        sounds = self.dir / "sounds"
        (sounds / "0001").mkdir(parents=True)
        (sounds / "0001" / "audio.json").write_text("{}")
        with patch.object(storyboards_page.QFileDialog, "getExistingDirectory", lambda *a: str(sounds)):
            self.click(dialog.storyboardsFolderChange)
        self.assertEqual(page.chosen, str(sounds / "Storyboards"))  # a folder of their own, beside the sounds
        self.assertEqual(len(storyboards.load_all(root)), 2)  # nothing was moved

    def test_storyboard_window(self):
        ui, window, page = self.ui, self.window, self.window.storyboards
        root, mine = self.dir / "boards å", self.picture("fox å.png")
        page.set_root(root)
        self.click(ui.storyboardsPageButton)
        for name, copies in (("Linked", False), ("Beach", True)):
            with patch.object(page, "ask_new", lambda name=name, copies=copies: (name, ("", "", ""), copies)):
                self.click(page.ui.newStoryboardButton)
        self.click(page.ui.storyboardOpenButton)
        (board_window,) = page.windows.values()
        own = board_window.ui
        self.assertTrue(own.isVisible() and own.windowTitle().startswith("Beach"))
        self.assertFalse(own.sceneDescriptionEdit.isEnabled() or own.copySceneImageButton.isEnabled())
        self.click(page.ui.storyboardOpenButton)  # the same window, not a second one
        self.assertEqual(list(page.windows.values()), [board_window])
        saved = lambda: next(b for b in storyboards.load_all(root) if b.name() == "Beach")  # noqa: E731

        # images dropped on it with no scene yet start the first one; other files are skipped
        text = self.dir / "list.txt"
        text.write_text("no image")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in (self.logo, mine, text)])
        for kind in (QDragEnterEvent, QDropEvent):
            place = QPoint(50, 50) if kind is QDragEnterEvent else QPointF(50, 50)
            event = kind(place, Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(own, event)
            self.assertTrue(event.isAccepted())
        wait_for(lambda: self.boxes)
        self.assertIn("1 file skipped", self.boxes.pop())
        self.assertEqual((saved().files, len(saved().scenes)), ([self.logo.name, "fox å.png"], 1))  # saved at once
        self.assertEqual((own.sceneImagesList.count(), own.sceneImagesList.currentRow()), (2, 0))
        seen = lambda: own.sceneView.pixmap().toImage().pixelColor(5, 5).name()  # noqa: E731
        self.assertEqual(seen(), "#ff0000")
        own.sceneImagesList.setCurrentRow(1)  # the other one is used instead
        self.assertEqual((seen(), board_window.scene.chosen), ("#336699", 1))

        window.pick_theme("Light")
        self.assertIn(theme.LIGHT["#13151a"], own.styleSheet())
        self.assertEqual(own.sceneImagesList.currentRow(), 1)
        window.pick_theme("Dark")

        # what is typed, on the card at once and on the disk after a pause
        QTest.keyClicks(own.sceneDescriptionEdit, "Waves roll in")
        QTest.keyClicks(own.scenePromptEdit, "sea at sunrise")
        QTest.keyClicks(own.sceneNotesEdit, "slow")
        own.sceneLengthSpin.setValue(7.5)
        self.assertEqual(own.scenesList.item(0).text(), f"Scene 1 · {storyboard_window.seconds_text(7.5)}\nWaves roll in\n2 images")
        wait_for(lambda: saved().scenes[0].notes == "slow" and saved().scenes[0].seconds == 7.5)
        scene = saved().scenes[0]
        self.assertEqual((scene.description, scene.prompt, scene.chosen), ("Waves roll in", "sea at sunrise", 1))
        self.assertIn("1 scene · 0:07", page.ui.storyboardsList.currentItem().text())  # and on the page
        self.assertEqual(page.ui.storyboardScenesList.item(0).text(), "1. Waves roll in")
        self.click(own.copyScenePromptButton)
        self.assertEqual(self.copied.pop(), "sea at sunrise")
        pasted = []
        with patch.object(widgets.QGuiApplication, "clipboard", lambda: SimpleNamespace(setImage=pasted.append)):
            self.click(own.copySceneImageButton)
        self.assertEqual(pasted[0].pixelColor(5, 5).name(), "#336699")

        # a second scene has boxes of its own
        self.click(own.addSceneButton)
        self.assertEqual((own.scenesList.currentRow(), own.sceneDescriptionEdit.toPlainText()), (1, ""))
        self.assertEqual((own.sceneLengthSpin.value(), own.boardTotalLabel.text()), (5.0, "2 scenes · 0:12"))
        self.assertFalse(own.copyScenePromptButton.isEnabled() or own.copySceneImageButton.isEnabled())
        QTest.keyClicks(own.sceneDescriptionEdit, "The fox")
        own.scenesList.setCurrentRow(0)
        self.assertEqual(own.sceneDescriptionEdit.toPlainText(), "Waves roll in")

        # the page and the window don't undo each other's work, also while something typed isn't saved yet
        QTest.keyClicks(own.sceneDescriptionEdit, "Big ")
        page.rename()
        page.ui.storyboardNameEdit.setText("Sea")
        QTest.keyClick(page.ui.storyboardNameEdit, Qt.Key.Key_Return)
        self.assertTrue(own.windowTitle().startswith("Sea"))
        QTest.keyClicks(own.sceneDescriptionEdit, "Slow ")
        page.move_item(("Trips", "", ""))
        page.reload()
        self.assertIs(page.current(), board_window.board)
        found = next(b for b in storyboards.load_all(root) if b.name() == "Sea")
        self.assertEqual((found.category, [scene.description for scene in found.scenes]),
                         ("Trips", ["Big Slow Waves roll in", "The fox"]))

        # linked images: nothing is copied, and one that is gone is still shown small
        linked = next(b for b in page.boards if b.name() == "Linked")
        page.reload(linked.folder)
        linked = page.current()  # read again from the disk
        page.open()
        second = page.windows[str(linked.folder)]
        with patch.object(kexvyn_app.QFileDialog, "getOpenFileNames", lambda *a: ([str(mine)], "")):
            self.click(second.ui.addImagesButton)
        self.assertEqual((linked.files, linked.scenes[0].pictures[0].file), ([], str(mine.resolve())))
        self.assertTrue(second.ui.imageGoneLabel.isHidden())
        mine.unlink()
        second.show_scene()
        self.assertIn("was moved or deleted", second.ui.imageGoneLabel.text())
        self.assertFalse(second.picture.isNull())

        # images added a few at a time lie beside each other, and so do many scenes
        for _round in range(3):
            board_window.add_images([str(self.logo)] * 4)
            QTest.qWait(20)
        for _scene in range(8):
            self.click(own.addSceneButton)
        for view, scene in ((own.scenesList, 0), (own.sceneImagesList, 0)):
            own.scenesList.setCurrentRow(scene)
            QTest.qWait(20)
            places = [view.visualItemRect(view.item(row)) for row in range(view.count())]
            self.assertGreaterEqual(len(places), 10)
            for place, following in zip(places, places[1:]):
                self.assertGreater(following.left(), place.right())
                self.assertGreater(place.width(), view.iconSize().width())

        # Delete closes its window; Kexvyn closes the other one, which saves what was typed last
        with patch.object(storyboards_page.QMessageBox, "question",
                          lambda *a: storyboards_page.QMessageBox.StandardButton.Yes):
            page.delete()
        self.assertEqual(list(page.windows.values()), [board_window])
        QTest.keyClicks(own.sceneDescriptionEdit, "Very ")
        own.resize(1000, 700)
        ui.close()
        self.assertEqual(page.windows, {})
        self.assertIn("Very ", storyboards.load_all(root)[0].scenes[0].description)
        self.restart()
        self.assertEqual(self.window.storyboards.window_place, page.window_place)
        self.assertTrue(page.window_place)

    def test_storyboard_scene_is_double_clicked(self):
        """On the page, in the list on the right: the window opens with that scene."""
        page = self.window.storyboards
        page.set_root(self.dir / "boards å")
        self.click(self.ui.storyboardsPageButton)
        with patch.object(page, "ask_new", lambda: ("Beach", ("", "", ""), False)):
            self.click(page.ui.newStoryboardButton)
        board, scenes = page.current(), page.ui.storyboardScenesList
        board.scenes = [storyboards.Scene(f"Scene {number}", seconds=5) for number in range(1, 21)]
        board.save()
        page.refresh(board)

        def double_click(row):
            scenes.scrollToItem(scenes.item(row))
            place = scenes.visualItemRect(scenes.item(row)).center()
            QTest.mouseClick(scenes.viewport(), Qt.MouseButton.LeftButton, pos=place)
            QTest.mouseDClick(scenes.viewport(), Qt.MouseButton.LeftButton, pos=place)
            QTest.qWait(50)
        QTest.keyClicks(page.ui.storyboardNotesEdit, "typed just before")
        double_click(17)
        (board_window,) = page.windows.values()
        own = board_window.ui
        self.assertTrue(own.isVisible())
        self.assertEqual((own.scenesList.currentRow(), own.sceneDescriptionEdit.toPlainText()), (17, "Scene 18"))
        self.assertTrue(own.scenesList.viewport().rect().contains(own.scenesList.visualItemRect(own.scenesList.item(17)).center()))
        self.assertEqual(storyboards.load_all(page.chosen)[0].text, "typed just before")
        board_window.start()  # open already, and playing: it stops, and shows the other scene
        double_click(2)
        self.assertEqual(list(page.windows.values()), [board_window])
        self.assertEqual((own.scenesList.currentRow(), board_window.play_timer.isActive()), (2, False))
        self.click(page.ui.storyboardOpenButton)  # Open leaves the selected scene as it is
        self.assertEqual(own.scenesList.currentRow(), 2)

    def test_storyboard_scenes_are_dragged_on_the_page(self):
        window, page = self.window, self.window.storyboards
        root = self.dir / "boards å"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Beach", True)
        board.scenes = [storyboards.Scene(name) for name in "ABCDEFGHIJKLMNOPQRST"]
        board.save()
        page.reload(board.folder)
        board, view = page.current(), page.ui.storyboardScenesList
        spot, bar = view.viewport(), view.verticalScrollBar()
        order = lambda: "".join(scene.description for scene in board.scenes)  # noqa: E731
        saved = lambda: "".join(scene.description for scene in storyboards.load_all(root)[0].scenes)  # noqa: E731
        shown = lambda: "".join(view.item(row).text()[-1] for row in range(view.count()))  # noqa: E731

        def mouse(kind, point):
            left = Qt.MouseButton.LeftButton
            button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else left
            held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else left
            QApplication.sendEvent(spot, QMouseEvent(kind, QPointF(point), QPointF(spot.mapToGlobal(point)), button, held,
                                                     Qt.KeyboardModifier.NoModifier))

        def drag(row, y, drop=True):
            place = view.visualItemRect(view.item(row)).center()
            mouse(QEvent.Type.MouseButtonPress, place)
            mouse(QEvent.Type.MouseMove, QPoint(place.x(), y))
            if drop:
                mouse(QEvent.Type.MouseButtonRelease, QPoint(place.x(), y))
                QTest.qWait(20)
        top = lambda row: view.visualItemRect(view.item(row)).top() + 5  # noqa: E731  just inside the row

        drag(0, top(3))  # down: between C and D
        self.assertEqual((order()[:5], saved(), shown()), ("BCADE", order(), order()))
        self.assertTrue(view.item(2).text().startswith("3. A"))
        drag(2, 1)  # to the top
        self.assertEqual(order()[:5], "ABCDE")
        drag(1, top(2))  # beside itself: nothing happens
        self.assertEqual((order()[:5], len(board.steps)), ("ABCDE", 2))

        # the blue line lies across the list, and Esc stops it
        drag(1, top(3), drop=False)
        line = page.drag.line
        self.assertTrue(line.isVisible() and line.width() > 10 * line.height())
        self.assertLess(abs(line.y() - view.visualItemRect(view.item(3)).top()), 3)
        QTest.keyClick(view, Qt.Key.Key_Escape)
        mouse(QEvent.Type.MouseButtonRelease, QPoint(20, top(3)))
        QTest.qWait(20)
        self.assertEqual((order()[:5], line.isVisible()), ("ABCDE", False))

        # held near the bottom it scrolls, and it stays there when the scene is dropped
        self.assertGreater(bar.maximum(), 100)
        drag(0, spot.height() - 5, drop=False)
        wait_for(lambda: bar.value() == bar.maximum())
        mouse(QEvent.Type.MouseButtonRelease, QPoint(20, spot.height() - 1))
        QTest.qWait(20)
        self.assertEqual((order()[-3:], shown(), bar.value()), ("STA", order(), bar.maximum()))

        # with its window open: that shows the new order, keeps its own scene, and can undo it
        page.open()
        (board_window,) = page.windows.values()
        own = board_window.ui
        self.assertTrue(own.undoSceneButton.isEnabled())  # for what was dragged before it was opened
        own.scenesList.setCurrentRow(19)
        bar.setValue(0)
        drag(0, top(2))
        self.assertEqual((order()[:3], own.scenesList.item(0).text().split("\n")[1]), ("CBD", "C"))
        self.assertEqual((own.scenesList.currentRow(), own.sceneDescriptionEdit.toPlainText()), (19, "A"))
        self.click(own.undoSceneButton)
        self.assertEqual((order()[:3], shown(), saved()), ("BCD", order(), order()))
        self.click(own.undoSceneButton)
        self.assertEqual(order(), "ABCDEFGHIJKLMNOPQRST")

    def test_storyboard_scenes_are_dragged_and_deleted(self):
        window, page = self.window, self.window.storyboards
        root = self.dir / "boards å"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Beach", True)
        for name in "ABCDEFGH":
            board.scenes.append(storyboards.Scene(name))
        pictures = [self.picture("a å.png"), self.picture("b.png")]
        for path in pictures:
            board.add_picture(board.scenes[1], path)
        board.save()
        page.reload(board.folder)
        page.open()
        (board_window,) = page.windows.values()
        own, board = board_window.ui, board_window.board
        view, spot = own.scenesList, own.scenesList.viewport()
        order = lambda: "".join(scene.description for scene in board.scenes)  # noqa: E731
        saved = lambda: "".join(scene.description for scene in storyboards.load_all(root)[0].scenes)  # noqa: E731
        self.assertFalse(own.undoSceneButton.isEnabled())

        def mouse(kind, point):
            left = Qt.MouseButton.LeftButton
            button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else left
            held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else left
            QApplication.sendEvent(spot, QMouseEvent(kind, QPointF(point), QPointF(spot.mapToGlobal(point)), button, held,
                                                     Qt.KeyboardModifier.NoModifier))

        def drag(row, x, drop=True):
            place = view.visualItemRect(view.item(row)).center()
            mouse(QEvent.Type.MouseButtonPress, place)
            mouse(QEvent.Type.MouseMove, QPoint(x, place.y()))
            if drop:
                mouse(QEvent.Type.MouseButtonRelease, QPoint(x, place.y()))
                QTest.qWait(20)
        side = lambda row: view.visualItemRect(view.item(row)).left() + 10  # noqa: E731  just inside the card

        drag(0, side(3))  # to the right: between C and D
        self.assertEqual((order(), saved(), view.currentRow()), ("BCADEFGH",) * 2 + (2,))
        self.assertEqual(own.sceneDescriptionEdit.toPlainText(), "A")
        self.assertTrue(view.item(2).text().startswith("Scene 3"))
        drag(2, 2)  # to the front
        self.assertEqual(order(), "ABCDEFGH")
        drag(1, side(2))  # beside itself: nothing happens
        self.assertEqual((order(), len(board.steps)), ("ABCDEFGH", 2))
        drag(1, side(4), drop=False)
        self.assertTrue(board_window.drag.line.isVisible())
        QTest.keyClick(view, Qt.Key.Key_Escape)
        mouse(QEvent.Type.MouseButtonRelease, QPoint(side(4), 40))
        QTest.qWait(20)
        self.assertEqual((order(), board_window.drag.line.isVisible()), ("ABCDEFGH", False))
        drag(0, spot.width() - 5, drop=False)  # held at the edge: the row scrolls to the last scene
        bar = view.horizontalScrollBar()
        wait_for(lambda: bar.value() == bar.maximum() > 0)
        mouse(QEvent.Type.MouseButtonRelease, QPoint(spot.width() - 1, 40))
        QTest.qWait(20)
        self.assertEqual((order(), view.currentRow()), ("BCDEFGHA", 7))
        self.assertGreater(bar.value(), 0)  # still there
        for _step in range(3):
            self.click(own.undoSceneButton)
        self.assertEqual((order(), saved(), own.undoSceneButton.isEnabled()), ("ABCDEFGH", "ABCDEFGH", False))

        # deleted: its own copies go to the Recycle Bin, the user's files stay
        view.setCurrentRow(1)
        view.setFocus()
        copies = [board.path(name) for name in board.files]
        QTest.keyClick(view, Qt.Key.Key_Delete)
        self.assertEqual((order(), saved(), board.files, view.currentRow()), ("ACDEFGH", "ACDEFGH", [], 1))
        self.assertFalse(any(path.exists() for path in copies))
        self.assertTrue(all(path.is_file() for path in pictures))
        self.click(own.deleteSceneButton)  # C, without images
        self.assertEqual(own.boardTotalLabel.text().split(" ·")[0], "6 scenes")
        own.close()  # Undo is still there when it is opened again
        page.reload()
        page.open()
        (board_window,) = page.windows.values()
        own, board = board_window.ui, board_window.board
        wait_for(lambda: QApplication.focusWidget() is own.scenesList)  # its keys work without a click first
        self.click(own.undoSceneButton)
        copies[0].write_bytes(b"another file")  # its name is taken by now
        QTest.keyClick(own.scenesList, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        again = storyboards.load_all(root)[0]
        self.assertEqual("".join(scene.description for scene in again.scenes), "ABCDEFGH")
        self.assertEqual(own.sceneImagesList.count(), 2)
        self.assertEqual(copies[0].read_bytes(), b"another file")
        for picture, path in zip(again.scenes[1].pictures, pictures):
            self.assertIn(picture.file, again.files)
            self.assertEqual(again.file(picture).read_bytes(), path.read_bytes())

        # when it can't be saved, nothing is deleted
        own.scenesList.setCurrentRow(1)
        with patch.object(storyboards.Storyboard, "save", side_effect=OSError("disk full")):
            self.click(own.deleteSceneButton)
        self.assertIn("disk full", self.boxes.pop())
        self.assertEqual((len(board.scenes), len(board.files)), (8, 2))
        self.assertTrue(all(board.path(name).is_file() for name in board.files))

        # every scene gone, and one back
        for _scene in range(8):
            self.click(own.deleteSceneButton)
        self.assertEqual(own.boardTotalLabel.text(), "0 scenes · 0:00")
        self.assertFalse(own.deleteSceneButton.isEnabled() or own.sceneDescriptionEdit.isEnabled())
        self.click(own.undoSceneButton)
        self.assertEqual(len(board.scenes), 1)

    def test_storyboard_plays(self):
        page = self.window.storyboards
        root = self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Beach", True)
        board.scenes = [storyboards.Scene("A", seconds=0.3), storyboards.Scene("B", seconds=0.6), storyboards.Scene("C", seconds=0.3)]
        board.save()
        page.reload(board.folder)
        page.open()
        (board_window,) = page.windows.values()
        own, view = board_window.ui, board_window.ui.scenesList
        state = lambda: (view.currentRow(), own.playScenesButton.text(), own.scenePlaceLabel.text(),  # noqa: E731
                         own.previousSceneButton.isEnabled(), own.nextSceneButton.isEnabled())
        self.assertEqual(state(), (0, "Play", "Scene 1 of 3", False, True))
        self.click(own.nextSceneButton)
        self.assertEqual(state(), (1, "Play", "Scene 2 of 3", True, True))
        self.click(own.nextSceneButton)
        self.assertEqual(state(), (2, "Play", "Scene 3 of 3", True, False))

        # from the last one Play starts at the first, each scene for its own time, and stays on the last
        shown, start = [], time.monotonic()
        view.currentRowChanged.connect(lambda row: shown.append((row, time.monotonic() - start)))
        self.click(own.playScenesButton)
        self.assertEqual(state()[:2], (0, "Pause"))
        wait_for(lambda: own.playScenesButton.text() == "Play")
        whole = time.monotonic() - start
        self.assertEqual([row for row, _when in shown], [0, 1, 2])
        for when, least in ((shown[1][1], 0.3), (shown[2][1], 0.9), (whole, 1.2)):
            self.assertGreater(when, least - 0.02)
        self.assertEqual(state(), (2, "Play", "Scene 3 of 3", True, False))

        # paused with Space, and the rest of the scene's time after that
        view.setCurrentRow(1)
        view.setFocus()
        QTest.keyClick(view, Qt.Key.Key_Space)
        QTest.qWait(100)
        QTest.keyClick(view, Qt.Key.Key_Space)
        self.assertEqual(state()[:2], (1, "Play"))
        self.assertTrue(0 < board_window.left < 560)
        QTest.qWait(700)
        self.assertEqual(view.currentRow(), 1)
        self.click(own.playScenesButton)
        self.assertLess(board_window.play_timer.interval(), 560)
        self.click(own.previousSceneButton)  # it goes on playing from there, with that scene's whole time
        self.assertEqual((state()[:2], board_window.play_timer.interval()), ((0, "Pause"), 300))

        # the seconds of the scene and of the story: while it plays and when paused, not when it is stopped
        parts = (own.sceneSecondsLabel, own.sceneWholeLabel, own.storyWordLabel, own.storySecondsLabel, own.storyWholeLabel)
        time_text = lambda: "" if own.playTimePart.isHidden() else " ".join(part.text() for part in parts)  # noqa: E731
        self.click(own.playScenesButton)
        self.assertIn("Story 0 / ", time_text())
        view.setCurrentRow(1)  # another scene while it is paused
        self.assertEqual(time_text(), "")
        texts = storyboard_window.seconds_text
        board_window.board.scenes[0].seconds = 1.2
        self.click(own.playScenesButton)
        self.assertEqual(time_text(), f"0 / {texts(0.6)} ·  Story 1 / {texts(2.1)}")
        view.setCurrentRow(0)
        wait_for(lambda: time_text() == f"1 / {texts(1.2)} ·  Story 1 / {texts(2.1)}")
        wait_for(lambda: own.playScenesButton.text() == "Play")
        self.assertEqual((view.currentRow(), time_text()), (2, ""))
        board_window.board.scenes[0].seconds = 0.3
        view.setCurrentRow(0)
        self.click(own.playScenesButton)

        # a click in Length selects the number, so 5 gives 5 seconds; also with the box in use already
        spin, line = own.sceneLengthSpin, own.sceneLengthSpin.lineEdit()
        view.setCurrentRow(1)
        for key, seconds in (("5", 5.0), ("7", 7.0)):
            QTest.mouseClick(line, Qt.MouseButton.LeftButton)
            QTest.qWait(20)
            QTest.keyClicks(line, key)
            self.assertEqual((spin.value(), board_window.scene.seconds), (seconds, seconds))
        view.setCurrentRow(0)
        self.click(own.playScenesButton)

        # typing, a new length and a new scene stop it, so nothing lands in the wrong scene
        QTest.keyClicks(own.sceneNotesEdit, "x")
        self.assertEqual(state()[:2], (0, "Play"))
        self.click(own.playScenesButton)
        own.sceneLengthSpin.setValue(0.7)
        self.assertEqual((state()[:2], board_window.left, time_text()), ((0, "Play"), None, ""))
        self.click(own.playScenesButton)
        self.click(own.addSceneButton)
        self.assertEqual(state(), (3, "Play", "Scene 4 of 4", True, False))
        view.setCurrentRow(0)
        self.click(own.playScenesButton)
        self.click(own.deleteSceneButton)
        self.assertEqual(state()[:3], (0, "Play", "Scene 1 of 3"))
        for _scene in range(3):
            self.click(own.deleteSceneButton)
        self.assertEqual((state(), own.playScenesButton.isEnabled()), ((-1, "Play", "", False, False), False))

    def test_storyboard_duplicate_and_moved_images(self):
        page = self.window.storyboards
        root = self.dir / "boards å"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        self.assertFalse(page.ui.storyboardDuplicateButton.isEnabled())
        first = self.dir / "first å"
        first.mkdir()
        files = [Path(shutil.move(self.picture(name), first / name)) for name in ("a.png", "b.png", "c.png")]
        made = {}
        for name, copies in (("Own", True), ("Linked", False)):
            board = made[name] = storyboards.new_storyboard(root, name, copies, ("Trips", "Summer", ""))
            board.text = "Notes"
            board.scenes = [storyboards.Scene("Waves", "sea", "slow", 7.5), storyboards.Scene("End")]
            for path in files[:2]:
                board.add_picture(board.scenes[0], path)
            board.add_picture(board.scenes[1], files[2])
            board.add_picture(board.scenes[1], files[0])  # the same image in both scenes
            board.scenes[0].chosen = 1
            board.save()
        page.reload(made["Own"].folder)

        # Duplicate, also with what was typed a moment ago in the open window
        page.open()
        own_window = page.windows[str(made["Own"].folder)]
        QTest.keyClicks(own_window.ui.sceneNotesEdit, "Very ")
        self.click(page.ui.storyboardDuplicateButton)
        new, old = page.current(), own_window.board
        self.assertEqual((new.name(), new.place, new.text, new.copies), ("Own copy", ("Trips", "Summer", ""), "Notes", True))
        self.assertEqual([scene.data() for scene in new.scenes], [scene.data() for scene in old.scenes])
        self.assertIn("Very ", new.scenes[0].notes)
        self.assertNotEqual(new.folder, old.folder)
        self.assertEqual(sorted(new.files), sorted(old.files))
        for scene in new.scenes:
            for picture in scene.pictures:
                self.assertTrue(new.file(picture).is_file() and new.small(picture).parent.name == ".thumbs")
        new.remove_scene(0)
        self.assertEqual(len(old.scenes), 2)  # its own scenes
        page.reload(old.folder)
        self.click(page.ui.storyboardDuplicateButton)
        self.assertEqual(page.current().name(), "Own copy 2")
        number = len(list(root.iterdir()))
        with patch.object(storyboards.shutil, "copy2", side_effect=OSError("disk full")):
            self.click(page.ui.storyboardDuplicateButton)
        self.assertIn("disk full", self.boxes.pop())
        self.assertEqual(len(list(root.iterdir())), number)  # nothing half made is left

        page.reload(made["Linked"].folder)
        self.click(page.ui.storyboardDuplicateButton)
        self.assertEqual((page.current().files, page.current().missing()), ([], []))

        # linked images that were moved to another folder
        page.reload(made["Linked"].folder)
        page.open()
        linked = page.windows[str(made["Linked"].folder)]
        own, board = linked.ui, linked.board
        self.assertTrue(own.findImagesButton.isHidden())
        there = self.dir / "second" / "deeper"
        there.parent.mkdir()
        first.rename(there)
        (there / "c.png").unlink()  # and this one is really gone
        linked.show_scene()
        self.assertFalse(own.findImagesButton.isHidden())
        self.assertIn("b.png was moved or deleted", own.imageGoneLabel.text())
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: ""):  # Cancel
            self.click(own.findImagesButton)
        self.assertEqual((len(board.missing()), self.boxes), (3, []))
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(there.parent)):
            self.click(own.findImagesButton)
        said = self.boxes.pop()
        self.assertIn("Found 2 of 3", said)
        self.assertIn("c.png", said)
        self.assertTrue(own.findImagesButton.isHidden() and own.imageGoneLabel.isHidden())
        again = next(b for b in storyboards.load_all(root) if b.folder == board.folder)
        self.assertEqual([again.file(picture) for picture in again.scenes[0].pictures], [there / "a.png", there / "b.png"])
        self.assertEqual(again.file(again.scenes[1].pictures[1]), there / "a.png")  # everywhere it is used
        self.click(own.nextSceneButton)
        self.assertIn("c.png was moved or deleted", own.imageGoneLabel.text())
        own.sceneImagesList.setCurrentRow(1)
        self.assertEqual(own.imageGoneLabel.text(), "1 of this scene's images was moved or deleted.")

        # its own copy gone: there is nothing to look for elsewhere
        old.path(old.files[0]).unlink()
        own_window.show_scene()
        self.assertFalse(own_window.ui.imageGoneLabel.isHidden())
        self.assertTrue(own_window.ui.findImagesButton.isHidden())

    def drag_card(self, view, number, during=lambda drag: None):
        """Drag a card with the mouse. Gives the text of each label it showed; during: called while it is dragged."""
        texts, area, left, none = [], view.viewport(), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        draw = drag_label.draw_label

        def drawn(text, view):
            texts.append(text)
            return draw(text, view)
        start = QPointF(view.visualItemRect(view.item(number)).center())
        steps = [(QEvent.Type.MouseButtonPress, 0, left, left), *[(QEvent.Type.MouseMove, far, none, left) for far in (2, 40, 60)],
                 (QEvent.Type.MouseButtonRelease, 60, left, none)]
        with patch.object(drag_label, "draw_label", drawn), patch.object(drag_label.QDrag, "exec", lambda drag, *_: during(drag)):
            for kind, far, button, buttons in steps:
                where = start + QPointF(far, 0)
                QApplication.sendEvent(area, QMouseEvent(kind, where, QPointF(area.mapToGlobal(where)), button, buttons,
                                                         Qt.KeyboardModifier.NoModifier))
        return texts

    def test_a_dragged_card_shows_its_name(self):
        window, board_root = self.window, self.dir / "boards"
        page = window.storyboards
        page.set_root(board_root)
        for name in ("Beach", "City"):
            storyboards.new_storyboard(board_root, name, True)
        with patch.object(kexvyn_app.QInputDialog, "getText", lambda *a, **k: ("Films", True)):
            page.new_category()
        self.click(self.ui.storyboardsPageButton)
        page.view = None
        page.reload()
        view, tree = page.ui.storyboardsList, page.tree
        number = next(i for i in range(view.count()) if view.item(i).text().startswith("Beach"))
        seen = []

        def onto_category(drag):
            """What Windows does when it is let go on the category Films."""
            picture = drag.pixmap().toImage()
            seen.append((picture.pixelColor(2, 2).alpha(), picture.pixelColor(picture.width() // 2, picture.height() - 8).alpha(),
                         drag.pixmap().deviceIndependentSize().height() < 60, drag.hotSpot()))
            row = next(row for row in (tree.topLevelItem(i) for i in range(tree.topLevelItemCount())) if row.text(0).startswith("Films"))
            args = Qt.DropAction.CopyAction, drag.mimeData(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
            place = tree.visualItemRect(row).center()
            QApplication.sendEvent(tree.viewport(), QDragEnterEvent(place, *args))
            QApplication.sendEvent(tree.viewport(), QDropEvent(QPointF(place), *args))
        self.assertEqual(self.drag_card(view, number, onto_category), ["Beach"])
        self.assertEqual(seen, [(0, 255, True, QPoint(0, 0))])  # empty at the pointer, and not taller than a label
        QTest.qWait(50)
        self.assertEqual({board.name(): board.place[0] for board in storyboards.load_all(board_root)}, {"Beach": "Films", "City": ""})
        # pressed beside the cards, or let go without moving: no drag
        with patch.object(drag_label.QDrag, "exec", lambda *_: self.fail("a drag")):
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualItemRect(view.item(0)).center())
        # a long name is cut, and a file keeps its ending
        wide = drag_label.draw_label("x" * 500 + ".png", view).deviceIndependentSize().width()
        self.assertLessEqual(wide, drag_label.WIDEST + drag_label.ASIDE.x() + 20)

        # a project, whose name isn't kept in the same way
        row = {"file": str(self.logo), "piece": 0, "start": None, "end": None, "ticked": True}
        projects.save(str(self.dir / "projects"), "Film å", {"rows": [row], "cuts": [], "fills": [], "logo": "", "music": "",
                                                             "settings": {}}, False)
        window.projects.set_root(self.dir / "projects")
        self.click(self.ui.projectsPageButton)
        window.projects_page.reload()
        self.assertEqual(self.drag_card(window.projects_page.ui.projectsList, 0), ["Film å"])

        # the Gallery: the file's name, or the title when it has one
        self.open_gallery()
        self.gallery_add(self.picture("fox.png"))
        gallery = window.gallery
        self.assertEqual(self.drag_card(self.ui.galleryList, 0), ["fox.png"])
        gallery.gallery.set_text(gallery.current()["id"], "A red fox", "")
        gallery.refresh()
        self.gallery_idle()
        self.assertEqual(self.drag_card(self.ui.galleryList, 0), ["A red fox"])

    def test_storyboard_menus(self):
        window, page = self.window, self.window.storyboards
        root = self.dir / "boards å"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        files = {name: self.picture(name + ".png") for name in "abc"}
        for name, copies in (("Own", True), ("Linked", False), ("Trailer & more", True)):
            board = storyboards.new_storyboard(root, name, copies)
            if name != "Trailer & more":
                board.scenes = [storyboards.Scene("Waves", "sea", "slow", 7.5), storyboards.Scene("Fox"), storyboards.Scene("End")]
                for letter in "abc":
                    board.add_picture(board.scenes[0], files[letter])
                board.scenes[0].chosen = 1
            board.save()
        page.reload()
        get = lambda name: next(board for board in page.boards if board.name() == name)  # noqa: E731
        words = lambda board: [scene.description for scene in board.scenes]  # noqa: E731
        names = lambda scene: [Path(picture.file).name for picture in scene.pictures]  # noqa: E731

        def menu_of(owner, view, row, *choose):
            """Right-click this row. Gives the menu's rows; choose: a row to click, or a menu and then its row."""
            rows = []

            def answer(_owner, menu):
                rows.extend("-" if action.isSeparator() else action.text().split("\t")[0] for action in menu.actions())
                for text in choose:
                    action = next(a for a in menu.actions() if a.text().split("\t")[0] == text)
                    menu = action.menu() or action.trigger()
            with patch.object(type(owner), "show_menu", answer):
                view.customContextMenuRequested.emit(view.visualItemRect(view.item(row)).center())
            QTest.qWait(20)
            return rows

        # a storyboard's card
        cards = page.ui.storyboardsList
        at = lambda name: next(i for i in range(cards.count()) if cards.item(i).text().startswith(name))  # noqa: E731
        self.assertEqual(menu_of(page, cards, at("Linked")), ["Open", "-", "Rename", "Duplicate", "Move to category", "-",
                                                             "Show in folder", "-", "Delete storyboard"])
        self.assertEqual(page.current().name(), "Linked")
        menu_of(page, cards, at("Own"), "Rename")
        QTest.keyClick(page.ui.storyboardNameEdit, Qt.Key.Key_Return)
        self.assertEqual(page.windows, {})  # Enter in the name box doesn't open it
        menu_of(page, cards, at("Own"), "Open")
        (own,) = page.windows.values()
        board, scenes, pictures = own.board, own.ui.scenesList, own.ui.sceneImagesList

        # a scene
        self.assertEqual(menu_of(own, scenes, 0), [
            "Copy clip prompt", "Copy image", "Clip", "Status", "-", "Add scene before", "Add scene after", "Duplicate scene", "-", "Move to the end", "-",
            "Copy to storyboard", "Move to storyboard", "-", "Delete scene"])
        self.assertEqual(menu_of(own, scenes, 2)[:4], ["Clip", "Status", "-", "Add scene before"])
        self.assertEqual(scenes.currentRow(), 2)
        menu_of(own, scenes, 2, "Move to the start")
        self.assertEqual(words(board), ["End", "Waves", "Fox"])
        menu_of(own, scenes, 1, "Add scene before")
        self.assertEqual((words(board), scenes.currentRow()), (["End", "", "Waves", "Fox"], 1))
        own.undo()  # the move: also when a scene was added since
        self.assertEqual(sorted(words(board)), ["", "End", "Fox", "Waves"])
        menu_of(own, scenes, words(board).index(""), "Delete scene")
        self.assertEqual(words(board)[0], "Waves")
        menu_of(own, scenes, 0, "Duplicate scene")
        self.assertEqual(words(board)[:2], ["Waves", "Waves"])
        first, second = board.scenes[:2]
        self.assertEqual((second.prompt, second.seconds, second.chosen, len(board.files)), ("sea", 7.5, 1, 6))
        self.assertFalse(set(names(first)) & set(names(second)))  # copies of its own

        # copied to a storyboard with links, whose images must not go with this one: it gets its own copies
        linked = get("Linked")
        menu_of(own, scenes, 1, "Copy to storyboard", "Linked")
        self.assertIn("Copied to “Linked”", own.ui.boardMessageLabel.text())
        there = next(b for b in storyboards.load_all(root) if b.name() == "Linked")
        self.assertEqual((words(there)[-1], there.scenes[-1].chosen, len(there.files)), ("Waves", 1, 3))
        self.assertTrue(all(there.file(picture).is_file() for picture in there.scenes[-1].pictures))
        self.assertEqual(there.missing(), [])

        # moved, and back with Undo
        menu_of(own, scenes, 1, "Move to storyboard", "Trailer && more")
        trailer = get("Trailer & more")
        self.assertEqual((len(board.files), words(trailer), len(trailer.files)), (3, ["Waves"], 3))
        self.click(own.ui.undoSceneButton)
        self.assertEqual((words(board)[:2], len(board.files), words(trailer), trailer.files), (["Waves"] * 2, 6, [], []))
        self.assertTrue(all(board.path(name).is_file() for name in board.files))
        # changed there since: both stay
        menu_of(own, scenes, 1, "Move to storyboard", "Trailer && more")
        trailer.scenes[0].notes = "new"
        self.click(own.ui.undoSceneButton)
        self.assertIn("keeps its own one too", self.boxes.pop())
        self.assertEqual((words(board)[:2], words(trailer)), (["Waves"] * 2, ["Waves"]))
        # an image that is gone can't be copied: a move leaves the scene here
        board.file(board.scenes[1].pictures[0]).unlink()
        menu_of(own, scenes, 1, "Move to storyboard", "Trailer && more")
        self.assertIn("is still here", self.boxes.pop())
        self.assertEqual((words(board)[:2], len(trailer.scenes[-1].pictures)), (["Waves"] * 2, 2))
        # not saved there: nothing is left of it
        before = sorted(path.name for path in trailer.folder.iterdir())
        with patch.object(storyboards.Storyboard, "save", side_effect=OSError("disk full")):
            menu_of(own, scenes, 0, "Move to storyboard", "Trailer && more")
        self.boxes.clear()
        self.assertEqual((sorted(path.name for path in trailer.folder.iterdir()), len(trailer.scenes), words(board)[0]), (before, 2, "Waves"))
        # to a new one
        with patch.object(page, "ask_new", lambda: ("Fresh", ("", "", ""), False)):
            menu_of(own, scenes, 0, "Copy to storyboard", "New storyboard…")
        self.assertEqual((words(get("Fresh")), len(get("Fresh").files)), (["Waves"], 3))

        # an image: a right-click doesn't change which one is used
        menu_of(own, scenes, 1, "Delete scene")
        scenes.setCurrentRow(0)
        QTest.mouseClick(pictures.viewport(), Qt.MouseButton.RightButton, pos=pictures.visualItemRect(pictures.item(0)).center())
        rows = menu_of(own, pictures, 0)
        self.assertEqual(rows, ["Use this image", "View", "Copy image", "-", "Copy to scene", "Move to scene", "Copy to storyboard",
                                "-", "Show in folder", "Copy path", "-", "Remove from scene"])
        scene = board.scenes[0]
        menu_of(own, pictures, 0, "Copy path")
        self.assertEqual(self.copied.pop(), f'"{board.file(scene.pictures[0])}"')
        self.assertEqual((scene.chosen, menu_of(own, pictures, 1)[0]), (1, "View"))
        menu_of(own, pictures, 0, "Use this image")
        self.assertEqual(scene.chosen, 0)
        all_three = names(scene)
        menu_of(own, pictures, 1, "Copy to scene", "3. Fox")
        self.assertEqual((names(scene), len(board.scenes[2].pictures), len(board.files)), (all_three, 1, 4))
        menu_of(own, pictures, 0, "Move to scene", "New scene")
        self.assertEqual((names(scene), names(board.scenes[-1]), scene.chosen), (all_three[1:], all_three[:1], 0))
        number = len(board.scenes)
        self.click(own.ui.undoSceneButton)
        self.assertEqual((names(scene), len(board.scenes), scene.chosen), (all_three, number - 1, 0))  # the new one goes too
        menu_of(own, pictures, 2, "Copy to storyboard", "Linked")
        self.assertEqual((linked.scenes[-1].description, len(linked.scenes[-1].pictures)), ("", 1))
        # removed, with its copy to the Recycle Bin, and back: also with the key
        path = board.file(scene.pictures[0])
        menu_of(own, pictures, 0, "Remove from scene")
        self.assertEqual((names(scene), scene.chosen, path.exists()), (all_three[1:], 0, False))
        self.click(own.ui.undoSceneButton)
        self.assertEqual((names(scene), scene.chosen, path.exists()), (all_three, 0, True))
        pictures.setFocus()
        QTest.keyClick(pictures, Qt.Key.Key_Delete)
        self.assertEqual((names(scene), len(board.scenes)), (all_three[1:], number - 1))
        own.undo()

        # View: an edited copy is added to the scene
        shown = []
        with patch.object(page, "open_in_viewer", lambda *a: shown.append(a) or True):
            menu_of(own, pictures, 1, "View")
        paths, start, kept = shown[0]
        self.assertEqual((len(paths), start), (3, 1))
        edited = kept.folder_for(paths[1]) / "edited.png"
        shutil.copy2(files["a"], edited)
        kept.saved(paths[1], edited)
        self.assertEqual((names(scene)[-1], pictures.count(), "edited.png" in board.files), ("edited.png", 4, True))
        again = next(b for b in storyboards.load_all(root) if b.name() == "Own")
        self.assertEqual([scene.data() for scene in again.scenes], [scene.data() for scene in board.scenes])

        # Show in Gallery, for a linked image that is there; removing the link leaves the user's file
        self.open_gallery()
        self.gallery_add(files["c"])
        (item,) = window.gallery.data["items"]
        media = window.gallery.gallery.media(item)
        self.click(self.ui.storyboardsPageButton)
        page.reload(linked.folder)
        page.open()
        other = page.windows[str(linked.folder)]
        other.add_images([str(media)])
        last = other.ui.sceneImagesList.count() - 1
        with patch.object(window.gallery, "show_item") as show:
            menu_of(other, other.ui.sceneImagesList, last, "Show in Gallery")
        self.assertEqual(show.call_args.args[1], item["id"])
        self.assertTrue(self.ui.galleryPageButton.isChecked())
        # the gallery is on the list by way of a folder link, and the storyboard has the image's real place
        link, real = self.dir / "link", media.parent.parent.resolve()
        self.folder_link(link, real)
        with patch.object(window.gallery, "folders", [str(link)]):
            self.assertEqual(window.gallery_place(str(media.resolve())), (str(link), item["id"]))
        self.assertIsNone(window.gallery_place(str(files["c"])))
        menu_of(other, other.ui.sceneImagesList, last, "Remove from scene")
        self.assertTrue(media.is_file())

    def test_add_to_storyboard(self):
        window, page = self.window, self.window.storyboards
        root = self.dir / "boards å"
        for name, copies in (("Own", True), ("Links & more", False)):
            board = storyboards.new_storyboard(root, name, copies)
            board.scenes = [storyboards.Scene("Waves"), storyboards.Scene()]
            board.save()
        page.chosen = str(root)  # as after a start: the page wasn't opened yet
        files = [str(self.picture(name + ".png")) for name in "abc"]
        said = []

        def rows(menu):
            return ["-" if action.isSeparator() else action.text() for action in menu.actions()]

        def choose(paths, *texts):
            """Fill the menu for these images, and click a row in it. Gives the rows of the menu that has it."""
            menu = kexvyn_app.QMenu(self.ui)
            page.fill_add_menu(menu, paths, said.append)
            for text in texts[:-1]:
                menu = next(action for action in menu.actions() if action.text() == text).menu()
            found = rows(menu)
            next(action for action in menu.actions() if action.text() == texts[-1]).trigger()
            return found
        get = lambda name: next(board for board in storyboards.load_all(root) if board.name() == name)  # noqa: E731
        numbers = lambda name: [len(scene.pictures) for scene in get(name).scenes]  # noqa: E731

        self.assertEqual(choose(files[:1], "Own", "New scene"), ["New scene", "-", "1. Waves", "2. No description"])
        self.assertEqual((numbers("Own"), get("Own").files, said.pop()), ([0, 0, 1], ["a.png"], "Added the image to “Own”"))
        choose(files[:1], "Links && more", "1. Waves")
        self.assertEqual((numbers("Links & more"), get("Links & more").files), ([1, 0], []))
        self.assertEqual(choose(files, "Own", "New scene with all 3")[:3], ["New scene with all 3", "3 new scenes", "-"])
        self.assertEqual((numbers("Own"), said.pop()), ([0, 0, 1, 3], "Added 3 images to “Own”"))
        choose(files, "Own", "3 new scenes")
        self.assertEqual(numbers("Own"), [0, 0, 1, 3, 1, 1, 1])
        choose(files, "Own", "2. No description")
        self.assertEqual(numbers("Own"), [0, 3, 1, 3, 1, 1, 1])
        said.clear()

        # an open window shows it at once, and keeps what was just typed
        self.click(self.ui.storyboardsPageButton)
        page.reload(get("Own").folder)
        page.open()
        (own,) = page.windows.values()
        QTest.keyClicks(own.ui.sceneNotesEdit, "typed")
        choose(files[:1], "Own", "1. Waves")
        self.assertEqual((own.ui.sceneImagesList.count(), get("Own").scenes[0].notes), (1, "typed"))
        own.ui.close()

        # not saved: nothing is left of it. One that is gone: the others are added
        said.clear()
        before = sorted(path.name for path in own.board.folder.iterdir())
        with patch.object(storyboards.Storyboard, "save", side_effect=OSError("disk full")):
            choose(files, "Own", "1. Waves")
        self.assertIn("disk full", self.boxes.pop())
        self.assertEqual((sorted(path.name for path in own.board.folder.iterdir()), len(own.board.scenes[0].pictures), said), (before, 1, []))
        choose([files[0], str(self.dir / "gone.png")], "Links && more", "2. No description")
        self.assertIn("gone.png", self.boxes.pop())
        self.assertEqual(numbers("Links & more"), [1, 1])

        # a new one, and Cancel
        with patch.object(page, "ask_new", lambda: None):
            choose(files, "New storyboard", "3 new scenes…")
        with patch.object(page, "ask_new", lambda: ("Fresh", ("", "", ""), True)):
            choose(files, "New storyboard", "3 new scenes…")
            choose(files[:1], "New storyboard…")
        self.assertEqual(sorted(len(board.scenes) for board in storyboards.load_all(root) if board.name() == "Fresh"), [1, 3])

    def test_story_button_in_the_viewer(self):
        """+ Story: the storyboards and their scenes in a menu, for the picture or clip shown."""
        window, page, root = self.window, self.window.storyboards, self.dir / "boards"
        board = storyboards.new_storyboard(root, "Film", True)
        board.scenes = [storyboards.Scene("Waves")]
        board.save()
        page.chosen = str(root)  # the page wasn't opened yet
        picture, clip = str(self.picture("a.png")), str(self.clip())
        window.feed.show_viewer([picture, clip], 0)
        viewer, offered = window.feed.viewer, []

        def choose(*texts):
            def answer(_viewer, menu):
                offered[:] = [action.text() for action in menu.actions() if action.text()]
                for text in texts[:-1]:
                    menu = next(action for action in menu.actions() if action.text() == text).menu()
                next(action for action in menu.actions() if action.text() == texts[-1]).trigger()
            with patch.object(type(viewer), "show_menu", answer), patch.object(viewer_module.QToolTip, "showText") as said:
                self.click(viewer.story_button)
            return said.call_args.args[1] if said.called else None
        now = lambda: storyboards.load_all(root)[0].scenes  # noqa: E731
        self.assertEqual(choose("Film", "1. Waves"), "Added the image to “Film”")
        self.assertEqual(offered, ["Film", "New storyboard…"])
        self.assertEqual([len(scene.pictures) for scene in now()], [1])
        self.assertIsNotNone(viewer.story_button.findChild(QVariantAnimation, "flash"))  # it turns green
        viewer.step(1)
        self.assertEqual(choose("Film", "New scene"), "Added the clip to “Film”")
        self.assertEqual([bool(scene.clip) for scene in now()], [False, True])
        # the scene's own clip, in a viewer opened from the storyboard: it is replaced, and the viewer closes for that
        own = next(iter(page.boards))
        viewer.close()
        page.reload(own.folder)
        page.open()
        (story,) = page.windows.values()
        story.ui.scenesList.setCurrentRow(1)
        story.view_clip()
        viewer = window.feed.viewer
        with patch.object(storyboards_page.QMessageBox, "question", lambda *_: kexvyn_app.QMessageBox.StandardButton.Yes):
            with patch.object(sys, "excepthook") as failed:  # an error while a button is clicked comes here
                self.assertEqual(choose("Film", "2. No description"), "Added the clip to “Film”")
            self.assertEqual(failed.call_args, None)
        self.assertTrue(own.file(now()[1].clip).is_file())
        story.ui.close()
        # while cropping it says why not, and an edited picture is saved first
        window.feed.show_viewer([picture], 0)
        viewer = window.feed.viewer
        self.click(viewer.edit_button)
        viewer.start_crop(1.0)
        with patch.object(viewer_module.QMessageBox, "information") as told:
            self.assertIsNone(choose("Film", "1. Waves"))
        self.assertIn("Finish the crop first", told.call_args.args[2])
        viewer.cancel_crop()
        self.click(viewer.panel.flip_h_button)
        with patch.object(viewer, "save_pressed", lambda: False):  # Cancel: nothing is added
            self.assertIsNone(choose("Film", "1. Waves"))
            with patch.object(page, "ask_new", lambda: ("Second", ("", "", ""), True)):
                self.assertIsNone(choose("New storyboard…"))  # nor is an empty storyboard made
        self.assertEqual((len(now()[0].pictures), len(storyboards.load_all(root))), (1, 1))
        # only once a scene is chosen: not when the menu is closed again, nor when the window for a new one is cancelled
        window.feed.set_save_choice(ask=False, mode=viewer_module.SAVE_NEW)
        edited = self.dir / "a_edit.png"
        with patch.object(type(viewer), "show_menu", lambda *_: None):
            self.click(viewer.story_button)
        with patch.object(page, "ask_new", lambda: None):
            self.assertIsNone(choose("New storyboard…"))
        self.assertTrue(viewer.edit.unsaved() and not edited.exists())
        self.assertEqual(choose("Film", "1. Waves"), "Added the image to “Film”")
        self.assertTrue(edited.is_file() and not viewer.edit.unsaved())
        self.assertEqual(now()[0].pictures[-1].file, "a_edit.png")  # the edited one
        self.click(viewer.panel.flip_v_button)
        with patch.object(page, "ask_new", lambda: ("Second", ("", "", ""), True)):
            self.assertEqual(choose("New storyboard…"), "Added the image to “Second”")
        second = next(board for board in storyboards.load_all(root) if board.name() == "Second")
        self.assertEqual([len(scene.pictures) for scene in second.scenes], [1])
        self.assertFalse(viewer.edit.unsaved())
        with patch.object(viewer, "leave_ok", lambda: True):
            viewer.close()

    def test_enter_in_a_projects_name_box_does_not_open_it(self):
        row = {"file": str(self.logo), "piece": 0, "start": None, "end": None, "ticked": True}
        projects.save(str(self.dir / "projects"), "Film", {"rows": [row], "cuts": [], "fills": [], "logo": "", "music": "",
                                                           "settings": {}}, False)
        self.window.projects.set_root(self.dir / "projects")
        self.click(self.ui.projectsPageButton)
        page = self.window.projects_page
        page.reload()
        page.ui.projectsList.setCurrentRow(0)
        with patch.object(self.window.projects, "open") as opened:
            page.ui.projectNameEdit.setFocus()
            QTest.qWait(20)
            page.ui.projectNameEdit.setText("New name")
            QTest.keyClick(page.ui.projectNameEdit, Qt.Key.Key_Return)
            QTest.qWait(20)
            self.assertEqual((projects.load_all(str(self.dir / "projects"))[0].name, opened.called), ("New name", False))
            page.ui.projectsList.setFocus()
            QTest.keyClick(page.ui.projectsList, Qt.Key.Key_Return)  # on its card it does
            self.assertTrue(opened.called)

    def test_image_prompt_and_clip_prompt(self):
        """A scene has a prompt for its image and one for its clip. The switch above the box chooses which one it shows."""
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Film", True)
        board.scenes = [storyboards.Scene("One", "the fox jumps"), storyboards.Scene("Two")]
        board.save()
        file = next(path for path in board.folder.iterdir() if path.suffix == ".json")
        written = json.loads(file.read_text(encoding="utf-8"))
        for scene in written["scenes"]:
            del scene["image_prompt"]  # as written by an older version
        file.write_text(json.dumps(written), encoding="utf-8")
        page.reload(board.folder)
        page.open()
        (window,) = page.windows.values()
        own, box = window.ui, window.ui.scenePromptEdit
        saved = lambda: [(scene.image_prompt, scene.prompt) for scene in storyboards.load_all(root)[0].scenes]  # noqa: E731
        # the clip's prompt first, as before there were two
        self.assertEqual((box.toPlainText(), own.clipPromptButton.isChecked(), own.imagePromptButton.isChecked()),
                         ("the fox jumps", True, False))
        self.click(own.imagePromptButton)
        self.assertEqual((box.toPlainText(), own.copyScenePromptButton.text(), own.copyScenePromptButton.isEnabled()),
                         ("", "Copy image prompt", False))
        self.assertIn("image", box.placeholderText())
        QTest.keyClicks(box, "a red fox")
        self.click(own.copyScenePromptButton)
        self.assertEqual(self.copied.pop(), "a red fox")
        own.scenesList.setCurrentRow(1)  # the switch stays for the other scenes
        self.assertEqual((box.toPlainText(), own.imagePromptButton.isChecked()), ("", True))
        QTest.keyClicks(box, "a lake")
        self.click(own.clipPromptButton)
        self.assertEqual((box.toPlainText(), own.copyScenePromptButton.text()), ("", "Copy clip prompt"))
        window.save()
        self.assertEqual(saved(), [("a red fox", "the fox jumps"), ("a lake", "")])
        # the menu copies either one, whichever is shown
        own.scenesList.setCurrentRow(0)
        for text, prompt in (("Copy image prompt", "a red fox"), ("Copy clip prompt", "the fox jumps")):
            with patch.object(type(window), "show_menu", lambda _window, menu: next(row for row in menu.actions() if row.text() == text).trigger()):
                window.scene_menu(own.scenesList.visualItemRect(own.scenesList.item(0)).center())
            self.assertEqual(self.copied.pop(), prompt)
        window.duplicate_scene()
        self.assertEqual(saved()[1], ("a red fox", "the fox jumps"))
        self.assertTrue(window.board.matches("lake"))  # found by it
        # a storyboard opened later shows the one chosen last, also after a restart
        self.click(own.imagePromptButton)
        self.assertEqual(page.save()["storyboard_prompt"], "image_prompt")
        for wrong in ("notes", None, 3):
            page.restore({"storyboard_prompt": wrong})
            self.assertEqual(page.shown_prompt, "image_prompt")
        page.restore({"storyboard_prompt": "prompt"})
        self.assertEqual(page.shown_prompt, "prompt")

    def test_number_on_a_scene_with_several_images(self):
        """In the top right corner of its image, in the window and on the page: on black, or on the colour of its status."""
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Film", True)
        board.scenes = [storyboards.Scene("One")]
        board.save()
        page.reload(board.folder)
        page.open()
        (window,) = page.windows.values()
        scene, pictures = window.scene, window.ui.sceneImagesList
        size = {window.ui.scenesList: storyboard_window.CARD, page.ui.storyboardScenesList: storyboards_page.SCENE_PICTURE}
        drawn = []
        real = projects_page.draw_number

        def seen():
            """The numbers drawn now, in the window's list and the page's, and the colour behind each."""
            drawn.clear()
            with patch.object(projects_page, "draw_number", lambda *a: (drawn.append(a[4]), real(*a))):
                window.draw_scene(0)
                page.show_scenes(window.board)
            behind = [view.item(0).icon().pixmap(size[view]).toImage().pixelColor(size[view].width() - 13, 7).name() for view in size]
            return list(drawn), behind
        self.assertEqual(seen()[0], [])
        window.add_images([str(self.picture("a.png"))])
        self.assertEqual(seen()[0], [])  # one: no number
        with patch.object(projects_page, "draw_number", lambda *a: drawn.append(a[4])):
            window.add_images([str(self.picture("b.png"))])
        self.assertIn(2, drawn)  # at once, without asking for it
        self.assertEqual(seen(), ([2, 2], ["#000000", "#000000"]))
        window.set_status("generated")
        self.assertEqual(seen(), ([2, 2], [storyboard_window.DOTS["generated"]] * 2))
        window.set_clip(str(self.clip()))
        window.set_status("done")
        self.assertEqual(seen(), ([2, 2], [storyboard_window.DOTS["done"]] * 2))  # its finished clip isn't counted
        with patch.object(projects_page, "draw_number", lambda *a: drawn.append(a[4])):
            drawn.clear()
            window.remove_image(0)
        self.assertEqual((pictures.count(), drawn, len(scene.media())), (2, [], 2))  # an image and the clip: no number
        window.ui.close()

    def test_the_number_is_in_the_middle_of_its_ring(self):
        """In every font: how much room one has above and below its digits differs."""
        for ratio, family in itertools.product((1, 1.5, 2), (QApplication.font().family(), "Segoe UI", "Verdana", "Georgia")):
            for number in (2, 4, 7, 12):
                high = round(projects_page.NUMBER * ratio)
                image = QImage(high * 2, high, QImage.Format.Format_RGB32)
                image.fill(QColor("#000000"))
                painter = QPainter(image)
                painter.setFont(QFont(family))
                projects_page.draw_number(painter, image.width(), 0, high, number, "", ratio)
                painter.end()
                white = [(x, y) for x in range(image.width()) for y in range(high) if image.pixelColor(x, y).red() > 100]
                top, bottom = min(y for _x, y in white), max(y for _x, y in white)
                self.assertLessEqual(abs(top - (high - 1 - bottom)), 1, (family, ratio, number))  # as much room above as below

    def test_drag_files_out_of_a_storyboards_window(self):
        """The large image, and the small ones with the clip after them: the file goes to another program, as a copy."""
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Film", True)
        board.scenes = [storyboards.Scene("One")]
        board.save()
        page.reload(board.folder)
        page.open()
        (window,) = page.windows.values()
        ui, board, scene = window.ui, window.board, window.scene
        window.add_images([str(self.picture("a.png")), str(self.picture("b.png"))])
        window.set_clip(str(self.clip()))
        dragged, during = [], []

        def run(drag, actions):
            dragged.append(([Path(url.toLocalFile()).name for url in drag.mimeData().urls()], actions, drag.pixmap().isNull()))
            for act in during:
                act(drag)

        def drag(widget, start, end):
            """Press the mouse there, move it, and let go. Gives the files that were dragged."""
            dragged.clear()
            left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
            for kind, point, button, held in ((QEvent.Type.MouseButtonPress, start, left, left), (QEvent.Type.MouseMove, end, none, left),
                                              (QEvent.Type.MouseButtonRelease, end, left, none)):
                QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(point), QPointF(widget.mapToGlobal(point)), button, held,
                                                           Qt.KeyboardModifier.NoModifier))
            for _names, actions, empty in dragged:
                self.assertEqual((actions, empty), (Qt.DropAction.CopyAction, False))  # never moved, and with its name at the mouse
            return [names for names, _actions, _empty in dragged]
        self.enterContext(patch.object(drag_label.QDrag, "exec", run))
        small, far = ui.sceneImagesList, QPoint(60, 0)
        place = lambda row: small.visualItemRect(small.item(row)).center()  # noqa: E731
        names = [picture.file for picture in scene.pictures]
        self.assertEqual(drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far), [[names[0]]])
        # a small one: dragging it doesn't choose it, and a click still does
        self.assertEqual(drag(small.viewport(), place(1), place(1) + far), [[names[1]]])
        self.assertEqual((scene.chosen, small.currentRow()), (0, 0))
        self.assertEqual(drag(small.viewport(), place(1), place(1) + QPoint(1, 0)), [])
        self.assertEqual((scene.chosen, small.currentRow()), (1, 1))
        self.assertEqual(drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far), [[names[1]]])
        # the clip is the last one. It can be dragged and viewed, but not chosen as the image
        self.assertEqual(small.count(), 3)
        self.assertEqual(drag(small.viewport(), place(2), place(2) + far), [[scene.clip.file]])
        QTest.mouseClick(small.viewport(), Qt.MouseButton.LeftButton, pos=place(2))
        QTest.keyClick(small, Qt.Key.Key_Right)
        self.assertEqual((scene.chosen, small.currentRow()), (1, 1))
        with patch.object(type(window), "view_clip") as viewed:
            # an image: the viewer opens at that one, with the scene's other images too
            QTest.mouseDClick(small.viewport(), Qt.MouseButton.LeftButton, pos=place(1))
            QTest.qWait(10)
            viewer = self.window.feed.viewer
            self.assertEqual(([Path(path).name for path in viewer.paths], viewer.index), (names, 1))
            self.assertEqual((scene.chosen, small.currentRow(), viewed.called), (1, 1, False))
            viewer.close()
            QTest.qWait(10)
            QTest.mouseDClick(small.viewport(), Qt.MouseButton.LeftButton, pos=place(2))
            QTest.qWait(10)
        viewed.assert_called_once()
        rows = []
        with patch.object(type(window), "show_menu", lambda _window, menu: rows.extend(action.text() for action in menu.actions())):
            window.image_menu(place(2))
        self.assertIn("Choose another clip…", rows)  # the same menu as its button
        sign = small.item(2).icon().pixmap(storyboard_window.CHOICE, QIcon.Mode.Disabled).toImage()
        self.assertEqual(sign.pixelColor(sign.width() // 2, sign.height() // 2).name(), "#ffffff")
        # let go on its own window: nothing is added
        def drop(drag):
            QApplication.sendEvent(ui, QDropEvent(QPointF(50, 50), Qt.DropAction.CopyAction, drag.mimeData(), Qt.MouseButton.LeftButton,
                                                  Qt.KeyboardModifier.NoModifier))
        during.append(drop)
        drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far)
        QTest.qWait(20)
        self.assertEqual(len(scene.pictures), 2)
        during.clear()
        # a file that is gone, and a scene without any, give nothing to drag
        board.file(scene.pictures[1]).unlink()
        window.fill_images()
        self.assertEqual(drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far), [])
        self.assertEqual(ui.sceneView.toolTip(), "")
        with patch.object(type(window), "view_image") as viewed:
            QTest.mouseDClick(small.viewport(), Qt.MouseButton.LeftButton, pos=place(1))
            QTest.qWait(10)
        self.assertFalse(viewed.called)
        self.assertEqual(drag(small.viewport(), place(1), place(1) + far), [])
        window.add_scene()
        self.assertEqual(drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far), [])
        self.assertTrue(small.isHidden())
        # without images the large picture is a frame of the clip, and it drags the clip
        window.set_clip(str(self.clip("two.mp4")))
        self.assertEqual(drag(ui.sceneView, QPoint(50, 50), QPoint(50, 50) + far), [["two.mp4"]])
        self.assertEqual((small.count(), small.isHidden()), (1, False))
        ui.close()

    def test_a_drag_from_the_feed_brings_the_storyboards_window_to_the_front(self):
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        board = storyboards.new_storyboard(root, "Film", False)
        page.reload(board.folder)
        page.open()
        (window,) = page.windows.values()
        ui, done = window.ui, []
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.picture("a.png")))])
        rest = Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        # Qt knows where a drag started only when it is one of Kexvyn's own
        self.enterContext(patch.object(storyboard_window, "drag_source", lambda _event: source[0]))
        for name in ("raise_", "activateWindow"):
            self.enterContext(patch.object(ui, name, lambda name=name: done.append(name)))
        window.front_timer.timeout.disconnect()
        window.front_timer.timeout.connect(ui.raise_)
        window.front_timer.setInterval(30)

        def over():
            QApplication.sendEvent(ui, QDragEnterEvent(QPoint(50, 50), *rest))

        def drop():
            QApplication.sendEvent(ui, QDropEvent(QPointF(50, 50), *rest))
            QTest.qWait(30)
        source = [self.ui]
        over()
        QApplication.sendEvent(ui, QDragLeaveEvent())
        QTest.qWait(80)
        self.assertEqual(done, [])  # it only passed over the window
        over()
        QTest.qWait(80)
        self.assertEqual(done, ["raise_"])  # seen, and the drag goes on
        drop()
        self.assertEqual((done, len(window.board.scenes)), (["raise_", "raise_", "activateWindow"], 1))
        done.clear()
        source[0] = None  # from the Explorer or a browser: added as before, and the window stays where it is
        over()
        QTest.qWait(80)
        drop()
        self.assertEqual((done, len(window.scene.pictures)), ([], 2))
        ui.close()

    def test_storyboard_finished_clips(self):
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        for name, copies in (("Linked", False), ("Own", True)):
            board = storyboards.new_storyboard(root, name, copies)
            board.scenes = [storyboards.Scene("One"), storyboards.Scene("Two")]
            board.save()
        page.reload()
        one, two = self.clip("one.mp4"), self.clip("two.mp4", seconds=3)
        board = next(board for board in page.boards if board.name() == "Own")
        page.ui.storyboardsList.setCurrentItem(page.card_of(board))
        self.click(page.ui.storyboardOpenButton)
        (window,) = page.windows.values()
        own, button = window.ui, window.ui.sceneClipButton
        self.assertEqual(button.text(), "+ Clip")
        # chosen with the button: a copy, and the scene is generated
        with patch.object(storyboard_window.QFileDialog, "getOpenFileName", lambda *a: (str(one), "")):
            self.click(button)
        scene = board.scenes[0]
        self.assertEqual((scene.clip.file, scene.status, board.files), ("one.mp4", "generated", ["one.mp4"]))
        self.assertTrue(board.path("one.mp4").is_file() and board.small(scene.clip).suffix == ".jpg")
        self.assertEqual((button.text(), own.sceneStatusCombo.currentText()), ("Clip options ▾", "Generated"))
        self.assertIn("Clip options", own.boardMessageLabel.text())
        self.assertTrue(own.scenesList.item(0).text().endswith("Clip · Generated"))
        self.assertFalse(window.picture.isNull() or own.copySceneImageButton.isEnabled())  # a frame of it is shown
        # another one dropped on the window takes its place, and Undo puts the first one back
        window.set_status("done")
        window.add_images([str(two)])
        self.assertEqual((scene.clip.file, scene.status, board.files), ("two.mp4", "done", ["two.mp4"]))
        self.assertFalse(board.path("one.mp4").exists())
        window.undo()
        self.assertEqual((scene.clip.file, board.files), ("one.mp4", ["one.mp4"]))
        self.assertTrue(board.path("one.mp4").is_file())
        self.assertFalse(board.path("two.mp4").exists())
        # its menu: the button opens it, and it is in the scene's menu
        rows = []

        def answer(_window, menu):
            rows.extend(action.text() for action in menu.actions() if action.text())
            next(action for action in menu.actions() if action.text() == "Remove from scene").trigger()
        with patch.object(type(window), "show_menu", answer):
            self.click(button)
        self.assertEqual(rows, ["View", "Show in folder", "Copy path", "Choose another clip…", "Remove from scene"])
        self.assertEqual((scene.clip, board.files, button.text()), (None, [], "+ Clip"))
        window.undo()
        self.assertEqual(scene.clip.file, "one.mp4")
        # deleted with its scene, and back with it
        window.delete_scene()
        self.assertFalse(board.path("one.mp4").exists())
        window.undo()
        self.assertTrue(board.path("one.mp4").is_file())
        # it can't be saved: nothing changes, and no copy is left behind
        with patch.object(storyboards.Storyboard, "save", side_effect=OSError("full")):
            window.set_clip(str(two))
        self.assertIn("could not be saved", self.boxes.pop())
        self.assertEqual((board.scenes[0].clip.file, board.files), ("one.mp4", ["one.mp4"]))
        self.assertFalse(board.path("two.mp4").exists())
        # what was typed just before is still saved when a clip can't be added
        own.sceneNotesEdit.setPlainText("typed")
        window.set_clip(str(self.dir / "gone.mp4"))
        self.assertIn("could not be added", self.boxes.pop())
        self.assertTrue(window.save_timer.isActive())
        window.add_images([str(one), str(two)])
        self.assertIn("A scene has one clip", self.boxes.pop())
        own.close()
        # from the menus of the Gallery and the Feed: a linked one, for new scenes and for a scene that has one
        linked, said = next(board for board in page.boards if board.name() == "Linked"), []
        page.add_files(linked, [str(one), str(two)], said.append, each=True)
        self.assertEqual([(scene.clip.file if scene.clip else None, scene.seconds) for scene in linked.scenes][2:],
                         [(str(one.resolve()), 2.0), (str(two.resolve()), 3.0)])
        self.assertEqual((said.pop(), linked.files), ("Added 2 clips to “Linked”", []))
        for reply, file in ((storyboards_page.QMessageBox.StandardButton.No, one),
                            (storyboards_page.QMessageBox.StandardButton.Yes, two)):
            with patch.object(storyboards_page.QMessageBox, "question", lambda *a, reply=reply: reply):
                page.add_files(linked, [str(two)], said.append, linked.scenes[2])
            self.assertEqual(linked.scenes[2].clip.file, str(file.resolve()))
        self.assertTrue(one.is_file() and two.is_file())  # the user's own are never touched
        menu = QMenu()
        page.fill_add_menu(menu, [str(one), str(two)], said.append)
        inside = next(action.menu() for action in menu.actions() if action.text() == "Linked")
        self.assertEqual([action.text() for action in inside.actions() if action.text()], ["2 new scenes"])

    def test_storyboard_clips_to_merge(self):
        page, ui, root = self.window.storyboards, self.ui, self.dir / "boards"
        page.set_root(root)
        self.click(ui.storyboardsPageButton)
        one, two, other = (self.clip(name, seconds=1) for name in ("one.mp4", "two.mp4", "other.mp4"))
        board = storyboards.new_storyboard(root, "Film", False)
        board.scenes = [storyboards.Scene(str(number)) for number in range(4)]
        own = storyboards.new_storyboard(root, "Own", True)
        own.scenes = [storyboards.Scene("a", clip=own.bring_in(one))]
        for each in (board, own):
            each.save()
        page.reload()
        board, own = (next(each for each in page.boards if each.name() == name) for name in ("Film", "Own"))
        page.ui.storyboardsList.setCurrentItem(page.card_of(board))
        self.click(page.ui.storyboardOpenButton)
        (window,) = page.windows.values()
        button = window.ui.sendClipsButton
        self.assertFalse(button.isEnabled())  # no clips yet
        for scene, clip in zip(board.scenes, (two, one, two)):
            page.set_clip(board, scene, str(clip))
        self.assertTrue(button.isEnabled())
        names = lambda: [Path(item.data(kexvyn_app.PATH_ROLE)).name for item in self.window.items()]
        # an empty list: in the order of the scenes, and a clip that two scenes have is there twice
        self.click(button)
        self.assertTrue(self.window.merging() and ui.pages.currentWidget() is ui.videoPage)
        self.assertEqual(names(), ["two.mp4", "one.mp4", "two.mp4"])
        self.assertEqual(len({self.window.key_of(item) for item in self.window.items()}), 3)
        self.assertEqual(ui.statusLabel.text(), "Added 3 clips from “Film”. 1 scene has no clip yet")
        # clips are there already: cancel, add those that are new, or replace them
        self.window.clear_videos()
        self.window.add_paths([str(other), str(one)])
        for answer, wanted in (("cancel", ["other.mp4", "one.mp4"]), ("add", ["other.mp4", "one.mp4", "two.mp4", "two.mp4"]),
                               ("new", ["two.mp4", "one.mp4", "two.mp4"])):
            with patch.object(self.window, "clips_dialog", lambda _name, answer=answer: answer):
                self.click(button)
            self.assertEqual(names(), wanted, answer)
        # a clip that is on the list by way of a folder link is the same clip
        link = self.dir / "link"
        self.folder_link(link, one.parent.resolve())
        self.window.clear_videos()
        self.window.add_paths([str(link / "one.mp4")])
        with patch.object(self.window, "clips_dialog", lambda _name: "add"):
            self.click(button)
        self.assertEqual(names(), ["one.mp4", "two.mp4", "two.mp4"])
        with patch.object(self.window, "clips_dialog", lambda _name: "new"):
            self.click(button)
        # an open project with changes: asked about first, and Cancel leaves the list alone
        with patch.object(self.window, "clips_dialog", lambda _name: "new"), \
                patch.object(self.window.projects, "ask_unsaved", lambda *a: False):
            page.send_clips(own)
        self.assertEqual(len(names()), 3)
        # a storyboard's own copy leaves the list before it goes to the Recycle Bin
        with patch.object(self.window, "clips_dialog", lambda _name: "new"):
            page.send_clips(own)
        self.assertEqual(Path(self.window.items()[0].data(kexvyn_app.PATH_ROLE)), own.path("one.mp4"))
        # merging it: the storyboard's own folder isn't offered to save in. The folder of the user's own clips is
        self.window.merge_where, self.window.merge_custom_folder, offered = "original", str(self.dir), []

        def look(dialog):
            offered.append([dialog.originalButton.isVisibleTo(dialog), dialog.originalFolder.isVisibleTo(dialog),
                            dialog.customButton.isChecked()])
            return 0
        with patch.object(kexvyn_app.QDialog, "exec", look):
            for path in (own.path("one.mp4"), one):
                self.window.ask_where_to_merge([str(path)], self.window.settings())
        self.assertEqual(offered, [[False, False, True], [True, True, False]])
        page.set_clip(own, own.scenes[0], None)
        self.assertEqual((names(), own.path("one.mp4").exists()), ([], False))
        # while something is being saved, the list stays as it is, and so do the storyboard's files
        page.set_clip(own, own.scenes[0], str(one))
        with patch.object(self.window, "worker", object()):
            page.send_clips(own)
            self.assertIn("Wait until saving", self.boxes.pop())
            self.assertFalse(page.set_clip(own, own.scenes[0], None))
            self.assertIn("Wait until saving", self.boxes.pop())
        self.assertTrue(own.scenes[0].clip and own.path("one.mp4").is_file())
        # the files are gone
        self.delete_clip(two), self.delete_clip(one)
        page.send_clips(board)
        self.assertIn("moved or deleted", self.boxes.pop())

    def test_storyboard_own_copies_are_saved_elsewhere(self):
        window, ui, saved = self.window, self.ui, self.dir / "saved"
        saved.mkdir()
        mine = self.clip("mine.mp4", seconds=1)
        board = storyboards.new_storyboard(self.dir / "boards", "Own", True)
        board.scenes = [storyboards.Scene("a", clip=board.bring_in(self.clip("one.mp4", seconds=1)))]
        board.save()
        own, before = board.path("one.mp4"), sorted(path.name for path in board.folder.iterdir())
        self.click(ui.saveEachButton)
        self.add(own, mine)
        ui.useLogoCheck.setChecked(False)
        beside = set(self.dir.glob("*.mp4"))
        # Cancel, or the storyboard's own folder: nothing is saved
        for answer in ("", str(board.folder)):
            with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a, answer=answer: answer):
                self.click(ui.startButton)
            self.assertIsNone(window.worker)
        self.assertIn("storyboard's own folder", self.boxes.pop())
        # a folder: only the storyboard's copy goes there, the user's own clip is saved beside itself as usual
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(saved)):
            self.export()
        self.assertEqual(len(list(saved.glob("*.mp4"))), 1)
        self.assertEqual(len(set(self.dir.glob("*.mp4")) - beside), 1)
        self.assertEqual(sorted(path.name for path in board.folder.iterdir()), before)

    def test_told_when_a_small_update_could_not_start(self):
        with patch.object(kexvyn_app.starter, "ready", return_value=""):
            self.window.started()
        self.assertEqual(self.boxes, [])
        with patch.object(kexvyn_app.starter, "ready", return_value="9.9.9"):
            self.window.started()
        self.assertIn(f"Kexvyn 9.9.9 could not start on this computer, so Kexvyn {__version__} is used", self.boxes.pop())

    def test_storyboard_scene_status(self):
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Film", True)
        board.scenes = [storyboards.Scene("One"), storyboards.Scene("Two")]
        board.save()
        page.reload()
        page.ui.storyboardsList.setCurrentRow(0)
        self.click(page.ui.storyboardOpenButton)
        (window,) = page.windows.values()
        own, board = window.ui, window.board
        combo, corner = own.sceneStatusCombo, lambda row: own.scenesList.item(row).icon().pixmap(160, 90).toImage()
        plain = corner(0)
        own.resize(own.minimumSize())  # the box fits in the narrowest window
        QTest.qWait(20)
        self.assertLessEqual(combo.geometry().right(), own.sceneNotesEdit.geometry().right())

        def pick(name):
            combo.setCurrentIndex(combo.findText(name))
            combo.activated.emit(combo.currentIndex())
        self.assertEqual((combo.currentText(), own.boardTotalLabel.text()), ("Planned", "2 scenes · 0:10"))
        pick("Generated")
        self.assertTrue(own.scenesList.item(0).text().endswith("0 images · Generated"))
        self.assertNotEqual(corner(0), plain)
        # in the scene's menu, which shows the one it has
        shown = {}

        def answer(_window, menu):
            choices = next(action.menu() for action in menu.actions() if action.text() == "Status")
            shown.update({action.text(): action.isChecked() for action in choices.actions()})
            next(action for action in choices.actions() if action.text() == "Done").trigger()
        with patch.object(type(window), "show_menu", answer):
            own.scenesList.customContextMenuRequested.emit(own.scenesList.visualItemRect(own.scenesList.item(0)).center())
        self.assertEqual(shown, {"Planned": False, "Generated": True, "Done": False})
        self.assertEqual((combo.currentText(), own.boardTotalLabel.text()), ("Done", "2 scenes · 0:10 · 1 done"))
        own.scenesList.setCurrentRow(1)
        self.assertEqual(combo.currentText(), "Planned")  # each scene its own
        window.save_now()
        self.assertEqual([scene.status for scene in storyboards.load_all(root)[0].scenes], ["done", "planned"])
        self.assertIn("Done", page.ui.storyboardScenesList.item(0).toolTip())
        own.scenesList.setCurrentRow(0)
        pick("Planned")
        self.assertEqual((corner(0), own.boardTotalLabel.text()), (plain, "2 scenes · 0:10"))

    def test_storyboard_seconds_with_wider_fonts(self):  # as on Linux
        app = QApplication.instance()
        before = app.font()
        self.addCleanup(app.setFont, before)
        wide = app.font()
        wide.setStretch(125)
        app.setFont(wide)
        self.test_storyboard_seconds_stay_in_place()

    def test_storyboard_seconds_stay_in_place(self):
        page, root = self.window.storyboards, self.dir / "boards"
        page.set_root(root)
        self.click(self.ui.storyboardsPageButton)
        board = storyboards.new_storyboard(root, "Beach", True)
        board.scenes = [storyboards.Scene(seconds=seconds) for seconds in (5, 20.5, 120.5, *[125.5] * 9)]
        board.save()
        page.reload(board.folder)
        page.open()
        (window,) = page.windows.values()
        own = window.ui
        own.resize(own.minimumSize())
        parts = (own.scenePlaceLabel, own.sceneSecondsLabel, own.sceneWholeLabel, own.storyWordLabel, own.storySecondsLabel,
                 own.storyWholeLabel)
        self.click(own.playScenesButton)
        places = set()
        for row, played in ((0, 1), (0, 4), (1, 9), (1, 12), (2, 101), (11, 7)):  # one to four figures
            own.scenesList.setCurrentRow(row)
            window.play_timer.start(round(board.scenes[row].seconds * 1000) - played * 1000 - 50)
            window.show_time()
            QTest.qWait(20)
            self.assertEqual(own.sceneSecondsLabel.text(), str(played))
            places.add(tuple((part.mapTo(own, part.rect().topLeft()).x(), part.width()) for part in parts))
            for part in parts:
                self.assertLessEqual(part.sizeHint().width(), part.width(), part.objectName())  # nothing is cut off
        self.assertEqual(len(places), 1)
        self.assertEqual(own.width(), own.minimumSize().width())
        card = own.playTimePart.parentWidget()
        self.assertLessEqual(own.playTimePart.geometry().right(), card.width())
        window.pause()

    def test_new_storyboard_window(self):
        asked = kexvyn_app.StoryboardsPage  # the window itself, filled in as the user does
        page = self.window.storyboards
        page.chosen = str(self.dir / "boards")
        page.categories = {"Trips": {"Summer": {}}}
        page.view = ("Trips", "", "")

        def fill_in(box):
            self.assertEqual(box.choice.currentText(), "Trips")  # the category shown
            box.name.setText("  My film ")
            before = box.about.text()
            box.kind.setCurrentIndex(1)
            self.assertNotEqual(box.about.text(), before)
            box.sub_choice.setCurrentText("summer")
            return True
        with patch.object(storyboards_page.StoryboardWindow, "exec", fill_in):
            self.assertEqual(asked.ask_new(page), ("My film", ("Trips", "Summer", ""), False))
        with patch.object(storyboards_page.StoryboardWindow, "exec", lambda box: False):
            self.assertIsNone(asked.ask_new(page))

    def test_audio_right_click_menu(self):
        ui, window, page = self.ui, self.window, self.window.audio_page
        page.chosen = str(self.dir / "audio")
        mine = self.music("mine.wav", seconds=8)
        for how, file in (("link", mine), ("copy", self.music("song.wav", seconds=8))):
            with patch.object(page, "ask_how", lambda paths, how=how: how):
                page.add_files([str(file)])
        self.click(ui.audioPageButton)
        cards = page.ui.audioList

        def menu_of(name, *choose):
            """Right-click this sound. Gives the menu's rows; choose: a row to click, or a menu and then its row."""
            rows = []

            def answer(_page, menu):
                rows.extend("-" if action.isSeparator() else action.text().split("\t")[0] for action in menu.actions())
                for text in choose:
                    action = next(a for a in menu.actions() if a.text().split("\t")[0].strip() == text)
                    self.assertTrue(action.isEnabled(), text)
                    menu = action.menu() or action.trigger()
            card = next(cards.item(i) for i in range(cards.count()) if cards.item(i).text().split("\n")[0] == name)
            with patch.object(type(page), "show_menu", answer):
                cards.customContextMenuRequested.emit(cards.visualItemRect(card).center())
            QTest.qWait(30)
            return rows
        self.assertEqual(menu_of("mine"), ["Play", "Use as music", "-", "Rename", "Move to category", "-", "Show in folder",
                                           "-", "Delete"])
        self.assertEqual(page.current().name(), "mine")  # it is selected first
        # Play, and then the same row says Pause
        menu_of("song", "Play")
        playing = audio_page.QMediaPlayer.PlaybackState.PlayingState
        wait_for(lambda: page.player.playbackState() == playing)
        self.assertEqual(menu_of("song", "Pause")[0], "Pause")
        self.assertNotEqual(page.player.playbackState(), playing)
        page.stop()
        menu_of("song", "Rename")
        self.assertEqual(page.ui.audioNameEdit.selectedText(), "song")
        # Move to category: a new one, and back
        with patch.object(category_list.QInputDialog, "getText", lambda *a, **k: ("Calm", True)):
            menu_of("song", "Move to category", "New category…")
        places = lambda: {sound.name(): sound.place[0] for sound in audio_page.audio_library.load_all(page.chosen)}
        self.assertEqual((places(), list(page.categories)), ({"mine": "", "song": "Calm"}, ["Calm"]))
        menu_of("song", "Move to category", "Uncategorized")
        self.assertEqual(places()["song"], "")
        self.click(ui.videoPageButton)
        self.add(self.clip("only.mp4", seconds=4))
        self.click(ui.audioPageButton)
        menu_of("song", "Use as music")
        self.assertEqual((ui.pages.currentWidget(), Path(window.music_file).name), (ui.videoPage, "song.wav"))
        # a file that is missing: it can't be played, but looked for
        self.click(ui.audioPageButton)
        mine.rename(self.dir / "moved.wav")
        page.reload()
        self.assertEqual([row for row in menu_of("mine") if row != "-"], ["Rename", "Move to category", "Find file…", "Delete"])
        with patch.object(audio_page.QMessageBox, "question", lambda *a: self.boxes.append(a[2])):
            menu_of("song", "Delete")
        self.assertTrue(self.boxes.pop())  # it asks; the answer was no
        self.assertEqual(len(page.sounds), 2)

    def test_audio_details_and_sort(self):
        ui, page = self.ui, self.window.audio_page
        self.click(ui.audioPageButton)
        page.set_root(self.dir / "audio")
        names = lambda: [page.ui.audioList.item(i).text().split("\n")[0] for i in range(page.ui.audioList.count())]  # noqa: E731
        self.assertEqual((page.ui.audioNameEdit.isEnabled(), page.ui.audioNotesEdit.isEnabled()), (False, False))
        with patch.object(page, "ask_how", lambda paths: "copy"):
            for name, seconds in (("beta.wav", 2), ("alpha.wav", 6), ("gamma.wav", 4)):
                page.add_files([str(self.music(name, seconds=seconds))])
        for number, name in enumerate(("beta", "alpha", "gamma")):  # added one after another, whatever the clock says
            sound = next(s for s in page.sounds if s.name() == name)
            sound.changed = 1000 + number
            sound.save()
        page.reload()
        self.assertEqual(page.ui.audioCountLabel.text(), "3 sounds")
        page.ui.audioList.setCurrentRow(1)
        for key, order in (("newest", "gamma alpha beta"), ("oldest", "beta alpha gamma"), ("name", "alpha beta gamma"),
                           ("name_back", "gamma beta alpha"), ("largest", "alpha gamma beta"),
                           ("smallest", "beta gamma alpha")):
            page.ui.audioSortCombo.setCurrentIndex(page.ui.audioSortCombo.findData(key))
            page.sort_chosen()
            self.assertEqual((names(), page.current().name()), (order.split(), "alpha"), key)

        # the name: Enter saves it, an empty one is not taken, and another card shows its own
        box = page.ui.audioNameEdit
        self.assertEqual(box.text(), "alpha")
        box.setText("  ")
        QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertEqual((box.text(), page.current().name()), ("alpha", "alpha"))
        box.setText("Waves")  # not saved with Enter: choosing another card saves it
        page.ui.audioList.setCurrentRow(0)
        self.assertEqual((box.text(), sorted(names())), ("beta", ["Waves", "beta", "gamma"]))
        page.reload()
        self.assertEqual(sorted(s.name() for s in page.sounds), ["Waves", "beta", "gamma"])
        with patch.object(audio_library.Sound, "save", side_effect=OSError("full")):
            box.setText("Lost")
            QTest.keyClick(box, Qt.Key.Key_Return)
        self.assertIn("could not be saved", str(self.boxes.pop()))
        self.assertEqual((box.text(), page.current().name(), self.boxes), ("beta", "beta", []))

        # Undo is in the message over the cards, not over the player
        self.assertTrue(page.ui.audioUndoButton.isHidden())
        with patch.object(audio_page.QMessageBox, "question", lambda *a: audio_page.QMessageBox.StandardButton.Yes):
            self.click(page.ui.audioDeleteButton)
        self.assertTrue(page.ui.audioUndoButton.isVisible())
        self.assertTrue(page.ui.audioListPart.rect().contains(page.ui.audioMessage.geometry()))
        self.click(page.ui.audioUndoButton)
        self.assertEqual((len(page.sounds), box.text()), (3, "beta"))

    def test_audio_page_shapes_and_player(self):
        ui, window, page = self.ui, self.window, self.window.audio_page
        self.click(ui.audioPageButton)
        page.set_root(self.dir / "audio")
        with patch.object(page, "ask_how", lambda paths: "copy"):
            page.add_files([str(self.music("first.wav", seconds=20)), str(self.music("second.wav", seconds=4))])
        wait_for(lambda: len(page.shapes) == 2 and page.task is None)
        self.assertEqual([len(shape) for shape in page.shapes.values()], [audio_library.BARS] * 2)
        self.assertEqual(len(list((self.dir / "audio").glob("*/shape.json"))), 2)
        cards, line, player = page.ui.audioList, page.ui.audioSeekSlider, page.player
        playing = lambda: player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        first = next(row for row in range(2) if cards.item(row).text().startswith("first"))
        cards.setCurrentRow(first)
        self.assertEqual((page.ui.audioTimeLabel.text(), player.source().isEmpty()), ("0:00 / 0:20", True))
        line.setValue(5000)  # dragged before playing: it starts there
        QTest.keyClick(cards, Qt.Key.Key_Space)
        wait_for(lambda: playing() and player.position() >= 5000)
        page.ui.audioVolumeSlider.setValue(30)
        self.assertEqual(page.ui.audioVolumeValue.text(), "30%")
        self.assertAlmostEqual(page.output.volume(), 0.3, delta=0.01)
        line.setValue(12000)
        wait_for(lambda: player.position() >= 12000)
        self.click(page.ui.audioPlayButton)
        self.assertFalse(playing())
        # the card of the sound that plays has a button: one click pauses, one more goes on
        page.play_from_start()
        wait_for(playing)
        card = cards.visualItemRect(cards.currentItem())
        button = QPoint(card.center().x(), card.top() + 8 + audio_page.PICTURE.height() // 2)
        plain = cards.item(1 - first).icon().pixmap(audio_page.PICTURE).toImage()
        for goes_on in (False, True, False):
            QTest.mouseClick(cards.viewport(), Qt.MouseButton.LeftButton, pos=button)
            wait_for(lambda: playing() == goes_on)
        self.assertEqual(cards.currentItem().icon().pixmap(audio_page.PICTURE).toImage().pixelColor(90, 25).name(), "#2563eb")
        self.assertNotEqual(plain.pixelColor(90, 25).name(), "#2563eb")
        page.stop()
        self.assertNotEqual(cards.currentItem().icon().pixmap(audio_page.PICTURE).toImage().pixelColor(90, 25).name(), "#2563eb")
        line.setValue(20000)  # to the very end, then Play: from the start again
        page.stop()
        self.click(page.ui.audioPlayButton)
        wait_for(playing)
        self.assertLess(line.value(), 19000)
        line.setValue(19700)  # it plays to its end and stops there, back at the start
        wait_for(lambda: player.source().isEmpty() and line.value() == 0, 30)
        self.click(page.ui.audioPlayButton)
        wait_for(playing)
        cards.setCurrentRow(1 - first)  # another sound: the first one is let go of
        self.assertEqual((player.source().isEmpty(), page.ui.audioTimeLabel.text()), (True, "0:00 / 0:04"))
        page.play_from_start()
        wait_for(playing)
        self.click(ui.videoPageButton)  # leaving the page stops it
        self.assertTrue(player.source().isEmpty())
        self.click(ui.audioPageButton)
        page.play_from_start()
        wait_for(playing)
        with patch.object(audio_page.QMessageBox, "question", lambda *a: audio_page.QMessageBox.StandardButton.Yes):
            self.click(page.ui.audioDeleteButton)  # while it plays
        self.assertEqual((len(page.sounds), player.source().isEmpty(), self.boxes), (1, True, []))
        window.save_state()
        self.restart()
        self.assertEqual(self.window.audio_page.ui.audioVolumeSlider.value(), 30)
        self.assertEqual(self.window.audio_page.ui.audioVolumeValue.text(), "30%")

    def test_audio_use_as_music_and_folder_in_settings(self):
        ui, window, page = self.ui, self.window, self.window.audio_page
        self.click(ui.audioPageButton)
        page.set_root(self.dir / "audio")
        with patch.object(page, "ask_how", lambda paths: "copy"):
            page.add_files([str(self.music("song.wav", seconds=8))])
        sound = str(page.current().sound())
        def stays():
            """Use as music without a clip: the Audio page stays, with a note on it, and nothing is changed."""
            self.click(ui.audioPageButton)
            page.say("")
            self.click(page.ui.audioUseButton)
            self.assertIs(ui.pages.currentWidget(), page.ui)
            self.assertIn("Add a clip on the Video page first", page.ui.audioStatusLabel.text())
            self.assertTrue(page.ui.audioMessage.isVisible())
            self.assertEqual((window.music_file, window.audio_blocks), ("", ()))
        stays()
        self.click(ui.videoPageButton)
        self.click(ui.mergeIntoOneButton)
        stays()
        self.click(ui.imagesPageButton)  # a picture on the Image page is not a clip
        self.add(self.logo)
        stays()
        self.click(ui.videoPageButton)
        self.click(ui.saveEachButton)
        self.add(self.clip("only.mp4", seconds=4))
        self.click(ui.imagesPageButton)  # with a clip it goes there, also when the Image page was used last
        self.click(ui.audioPageButton)
        self.click(page.ui.audioUseButton)  # Single / Batch: the Audio tab
        self.assertEqual((ui.pages.currentWidget(), window.music_file, ui.settingsTabs.currentWidget()),
                         (ui.videoPage, sound, ui.audioTab))
        self.click(ui.mergeIntoOneButton)  # Merge / Edit: the timeline
        wait_for(lambda: window.facts_task is None and len(window.clip_facts) == 1)
        self.click(ui.audioPageButton)
        self.click(page.ui.audioUseButton)
        (block,) = window.audio_blocks
        self.assertEqual((block.file, ui.pages.currentWidget()), (sound, ui.videoPage))

        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertEqual(dialog.audioFolderPath.toolTip(), str(self.dir / "audio"))
        new = self.dir / "new audio"
        new.mkdir()
        with patch.object(audio_page.QFileDialog, "getExistingDirectory", lambda *a: str(new)):
            self.click(dialog.audioFolderChange)
        self.assertEqual((page.chosen, dialog.audioFolderPath.toolTip(), page.sounds), (str(new), str(new), []))
        self.assertTrue(Path(sound).is_file())  # nothing was moved
        self.assertEqual(self.boxes, [])

    def test_folders_in_settings(self):
        """Settings shows and changes the notes folder and where merged clips go, and moves nothing."""
        old, new, merged = self.dir / "old notes", self.dir / "new notes", self.dir / "merged"
        for folder in (old, new, merged):
            folder.mkdir()
        window = self.window
        window.notes.set_root(old)
        window.notes.new_note()
        kept = sorted(old.rglob("*"))
        self.assertTrue(kept)
        window.show_app_settings()
        dialog = window.settings_dialog

        def pick(button, folder):
            with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(folder)):
                self.click(button)

        def pick_where(folder):
            with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(folder)):
                pick_choice(dialog.mergeWhereCombo, "custom")
        window.show_section(dialog.foldersSection)
        self.assertEqual(dialog.galleryFolderPath.text(), "Not chosen yet")
        first, second = self.dir / "first gallery", self.dir / "second gallery"
        for folder in (first, second):
            folder.mkdir()
            pick(dialog.galleryFolderChange, folder)
            self.assertEqual((dialog.galleryFolderPath.toolTip(), window.gallery.gallery.root), (str(folder), folder))
        self.assertEqual(window.gallery.folders, [str(first), str(second)])  # the one before stays on the list
        self.assertTrue(dialog.mergeWhereCombo.model().item(2).isEnabled())  # merged clips can go there now
        window.gallery.folders, window.gallery.gallery = [], None
        window.show_folders()
        self.assertEqual(dialog.notesFolderPath.toolTip(), str(old))
        pick(dialog.notesFolderChange, "")  # cancelled
        self.assertEqual(window.notes.root(), old)
        pick(dialog.notesFolderChange, new)
        self.assertEqual((window.notes.root(), dialog.notesFolderPath.toolTip()), (new, str(new)))
        self.assertEqual(sorted(old.rglob("*")), kept)  # the old notes are still there
        # merged clips: the first clip's folder at first; A folder I choose asks for one the first time
        self.assertEqual(dialog.mergeWhereCombo.currentData(), "original")
        self.assertFalse(dialog.mergeWhereCombo.model().item(2).isEnabled())  # no gallery folder yet
        window.show_section(dialog.savingSection)
        self.assertFalse(dialog.mergeFolderChange.isVisible() or dialog.mergeFolderLabel.isVisible())
        pick_where("")
        self.assertFalse(dialog.mergeFolderChange.isVisible())
        self.assertEqual(dialog.mergeWhereCombo.currentData(), "original")  # cancelled: as it was
        self.assertEqual(window.merge_where, "original")
        pick_where(merged)
        self.assertEqual(dialog.mergeWhereCombo.currentData(), "custom")
        self.assertEqual((window.merge_where, window.merge_custom_folder), ("custom", str(merged)))
        self.assertTrue(dialog.mergeFolderChange.isVisible() and dialog.mergeFolderLabel.isVisible())
        self.assertEqual(dialog.mergeFolderPath.toolTip(), str(merged))
        pick_choice(dialog.mergeWhereCombo, "original")
        self.assertEqual((window.merge_where, window.merge_custom_folder), ("original", str(merged)))  # kept for later
        pick_choice(dialog.mergeWhereCombo, "custom")  # known now: not asked again
        self.assertEqual(window.merge_where, "custom")
        self.restart()
        window = self.window
        self.assertEqual((window.notes.root(), window.merge_where, window.merge_custom_folder), (new, "custom", str(merged)))
        window.gallery.folders = [str(self.dir)]
        window.show_app_settings()
        pick_choice(window.settings_dialog.mergeWhereCombo, "gallery")
        self.assertEqual(window.merge_where, "gallery")

    def test_metadata_start(self):
        """Settings chooses what the Metadata tab is on at start. A chosen preset keeps its own choice."""
        def mode():
            return self.window.metadata().mode

        def choose(name, value):
            self.window.show_app_settings()
            pick_choice(getattr(self.window.settings_dialog, name), value)
        self.click(self.ui.imagesPageButton)
        self.ui.metadataReplaceButton.click()
        self.click(self.ui.videoPageButton)
        self.ui.metadataReplaceButton.click()
        self.restart()
        self.assertEqual(mode(), "Replace")  # at first: the same as last time
        choose("metadataStartCombo", "Remove")
        self.assertEqual(mode(), "Replace")  # only at the next start
        self.restart()
        self.assertEqual(mode(), "Remove")
        self.click(self.ui.imagesPageButton)
        self.assertEqual(mode(), "Remove")  # the Image page too
        self.click(self.ui.videoPageButton)
        choose("metadataStartCombo", "Keep")
        self.restart()
        self.assertEqual(mode(), "Keep")
        # a preset with Remove all, still the chosen one at the next start
        self.ui.metadataRemoveButton.click()
        window = self.window
        window.presets = [{"name": "Clean", "settings": window.preset_settings(), "gallery": False}]
        window.preset_name = "Clean"
        self.ui.metadataKeepButton.click()
        self.restart()
        self.assertEqual(mode(), "Remove")
        choose("metadataStartCombo", "last")
        self.ui.metadataReplaceButton.click()
        self.restart()
        self.assertEqual(mode(), "Replace")

    def test_when_a_job_is_done(self):
        """Settings chooses what happens after saving: nothing at first, a sound, or the folder opens."""
        sounds, shown = [], []
        self.enterContext(patch.object(kexvyn_app.QSoundEffect, "play", lambda _sound: sounds.append(1)))
        self.enterContext(patch.object(kexvyn_app, "show_in_folder", shown.append))
        self.assertTrue(kexvyn_app.DONE_SOUND.is_file())

        def choose(name, value):
            self.window.show_app_settings()
            pick_choice(getattr(self.window.settings_dialog, name), value)
        self.add(self.clip("a.mp4", seconds=1))
        self.ui.useLogoCheck.setChecked(False)
        self.export()
        self.assertEqual((sounds, shown), ([], []))
        choose("whenDoneCombo", "sound")
        self.assertEqual(len(sounds), 1)  # heard when chosen
        self.export()
        self.assertEqual((len(sounds), shown), (2, []))
        choose("whenDoneCombo", "folder")
        self.export()
        self.assertEqual((len(sounds), shown), (2, [self.window.last_saved]))
        self.assertTrue(Path(shown[0]).is_file())
        self.window.job_done("")  # nothing was saved: no folder to open
        self.assertEqual(len(shown), 1)
        self.restart()
        self.assertEqual(self.window.when_done, "folder")  # remembered

    def test_cancelled_job_is_not_done(self):
        self.window.when_done = "folder"
        with patch.object(kexvyn_app, "show_in_folder") as shown:
            self.add(self.clip("a.mp4", seconds=2))
            self.ui.useLogoCheck.setChecked(False)
            self.ui.startButton.click()
            self.ui.cancelButton.click()
            wait_for(lambda: self.window.worker is None)
        shown.assert_not_called()

    def test_about(self):
        self.click(self.ui.aboutButton)
        about = self.window.about_dialog
        QApplication.processEvents()
        self.assertEqual(about.aboutText.verticalScrollBar().maximum(), 0)  # it all fits
        self.assertTrue(about.isVisible())
        self.assertIn(__version__, about.aboutVersionLabel.text())
        text = about.aboutText.toPlainText()
        for name in ("FFmpeg", "GNU General Public License", "Qt for Python", "Lesser General Public License",
                     "GPL-3.0", "© MadJokerAI 2026", "github.com/MadJokerAI/Kexvyn"):
            self.assertIn(name, text)
        self.assertFalse(about.licensesButton.isVisible())  # only the installed program has the folder
        self.click(self.ui.aboutButton)  # a second click brings back the same window
        self.assertIs(self.window.about_dialog, about)
        self.click(about.closeButton)
        self.assertFalse(about.isVisible())

    @unittest.skipUnless(exiftool.EXIFTOOL, "ExifTool is not installed")
    def test_keep_tab_shows_every_tag(self):
        self.add(self.clip("klipp å.mp4", extra=("-metadata", "title=Hello")))
        view = self.ui.metadataView
        wait_for(lambda: "ExifTool Version Number" in view.toPlainText())
        text = view.toPlainText()
        self.assertIn("klipp å.mp4", text)
        self.assertRegex(text, r"Title\s+: Hello")
        self.assertRegex(text, r"Audio Format\s+: mp4a")

    @unittest.skipUnless(exiftool.EXIFTOOL, "ExifTool is not installed")
    def test_metadata_window(self):
        self.add(self.clip(extra=("-metadata", "comment=" + "x" * 5000)))
        self.window.show_metadata(self.window.current)  # from the list's right-click menu
        window = self.window.metadata_window
        view = window.ui.allMetadataView
        wait_for(lambda: "Comment" in view.toPlainText())
        self.assertTrue(window.ui.isVisible())
        self.assertEqual(window.ui.metadataFileLabel.text(), "clip.mp4")
        self.assertEqual(window.ui.metadataSourceLabel.text(), "Read with ExifTool")
        self.assertIn("(5,", view.toPlainText())  # the long comment is cut
        self.assertLess(max(map(len, view.toPlainText().splitlines())), 2100)
        for _ in range(3):
            self.click(window.ui.zoomInButton)
        self.assertEqual(window.ui.textSizeLabel.text(), "13 pt")
        self.assertIn("13pt", self.ui.metadataView.styleSheet())
        for _ in range(20):
            self.click(window.ui.zoomOutButton)
        self.assertEqual(window.ui.textSizeLabel.text(), "8 pt")
        self.click(window.ui.closeButton)
        self.assertFalse(window.ui.isVisible())
        self.restart()
        self.assertIn("8pt", self.ui.metadataView.styleSheet())

    @unittest.skipUnless(exiftool.EXIFTOOL, "ExifTool is not installed")
    def test_copy_path_in_the_list_of_files(self):
        """On the Video page: where the file is, and after saving, where the saved one is too."""
        window, files, clip = self.window, self.ui.fileList, self.clip()
        self.add(clip)
        offered = []

        def pick(text):
            def answer(menu, _where):
                offered[:] = [action.text() for action in menu.actions() if action.text()]
                next(action for action in menu.actions() if action.text() == text).trigger()
            with patch.object(kexvyn_app.menus, "open_menu", answer):
                window.file_menu(files.visualItemRect(files.item(0)).center())
            return self.copied.pop()
        self.assertEqual(pick("Copy path"), f'"{Path(clip)}"')
        self.assertEqual(offered, ["Copy path", "Show all metadata"])
        saved = self.dir / "a folder" / "clip_done.mp4"
        files.item(0).setData(widgets.MARK_ROLE, ("saved", str(saved)))
        self.assertEqual(pick("Copy the saved file's path"), f'"{saved}"')
        self.assertEqual(pick("Copy the original's path"), f'"{Path(clip)}"')

    def test_metadata_window_search(self):
        first = self.clip("one.mp4", extra=("-metadata", "title=Foxglove", "-metadata", "comment=a foxglove and a FOXGLOVE"))
        second = self.clip("two.mp4", extra=("-metadata", "title=foxglove"))
        self.window.show_metadata(str(first))
        window = self.window.metadata_window
        ui, view = window.ui, window.ui.allMetadataView
        wait_for(lambda: "Comment" in view.toPlainText())
        self.assertTrue(ui.metadataFindBar.isHidden())
        ui.activateWindow()
        QTest.keyClick(view, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(ui.metadataFindBar.isVisible() and ui.metadataSearchButton.isChecked())
        self.assertTrue(self.window.prompt_find.bar.isHidden())  # not the search of the page behind it
        QTest.keyClicks(ui.metadataFindEdit, "foxglove")

        def marked():
            return [mark.cursor.selectedText().lower() for mark in view.extraSelections()]
        self.assertEqual((marked(), ui.metadataFindCount.text()), (["foxglove"] * 3, "Match 1 of 3"))
        QTest.keyClick(ui.metadataFindEdit, Qt.Key.Key_Return)  # the next one, and the window stays
        self.assertEqual((ui.isVisible(), ui.metadataFindCount.text()), (True, "Match 2 of 3"))
        QTest.keyClick(ui.metadataFindEdit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.click(ui.metadataFindPreviousButton)
        self.assertEqual(ui.metadataFindCount.text(), "Match 3 of 3")
        self.window.show_metadata(str(second))  # the search goes on in another file
        self.assertEqual(marked(), [])
        wait_for(lambda: ui.metadataFindCount.text() == "Match 1 of 1")
        ui.metadataFindEdit.setText("not there")
        self.assertEqual((marked(), ui.metadataFindCount.text()), ([], "No matches"))
        ui.metadataFindEdit.setText("foxglove")
        QTest.keyClick(ui.metadataFindEdit, Qt.Key.Key_Escape)  # closes the search, not the window
        self.assertTrue(ui.isVisible() and ui.metadataFindBar.isHidden() and not marked())
        self.assertFalse(ui.metadataSearchButton.isChecked())
        self.click(ui.metadataSearchButton)  # the words are still there
        self.assertEqual(marked(), ["foxglove"])
        self.click(ui.metadataSearchButton)
        self.assertTrue(ui.metadataFindBar.isHidden())

    def test_metadata_window_without_exiftool(self):
        with patch.object(exiftool, "EXIFTOOL", None):
            self.window.show_metadata(str(self.clip(extra=("-metadata", "title=Hello"))))
            view = self.window.metadata_window.ui.allMetadataView
            wait_for(lambda: "Hello" in view.toPlainText())
        self.assertIn("title: Hello", view.toPlainText())
        self.assertIn("FFmpeg", self.window.metadata_window.ui.metadataSourceLabel.text())
        self.window.show_metadata(str(self.dir / "gone.mp4"))
        wait_for(lambda: "no longer there" in view.toPlainText())

    def test_metadata_buttons_on_the_other_pages(self):
        shown = []
        with patch.object(kexvyn_app.MainWindow, "show_metadata", lambda _self, path: shown.append(Path(path).name)):
            self.assertFalse(self.ui.promptMetadataButton.isEnabled())
            picture = self.picture("fox.png", prompt=json.dumps(self.GRAPH))
            self.window.read_prompts(str(picture))
            self.click(self.ui.promptMetadataButton)
            self.open_gallery()
            self.gallery_add(picture)
            self.ui.galleryList.setCurrentRow(0)
            self.click(self.ui.galleryMetadataButton)
        self.assertEqual(shown, ["fox.png", "fox.png"])

    def test_videos_can_be_removed_one_by_one(self):
        clips = [self.clip(f"{n}.mp4", seconds=1, audio=False) for n in "abc"]
        self.add(*clips)
        files, delegate = self.ui.fileList, self.window.remove_buttons
        files.setCurrentRow(1)
        rect = files.visualItemRect(files.item(1))
        cross = delegate.button_rect(rect).center()
        QTest.mouseClick(files.viewport(), Qt.MouseButton.LeftButton, pos=cross)
        self.assertEqual([i.text() for i in self.window.items()], ["a.mp4", "c.mp4"])
        self.assertEqual(self.window.current, clips[2].as_posix())  # the next one is shown
        self.assertTrue(all(c.is_file() for c in clips))  # only taken off the list
        files.setFocus()
        files.setCurrentRow(0)
        QTest.keyClick(files, Qt.Key.Key_Delete)
        self.assertEqual([i.text() for i in self.window.items()], ["c.mp4"])
        delegate.set_enabled(False)  # as while saving
        QTest.mouseClick(files.viewport(), Qt.MouseButton.LeftButton, pos=delegate.button_rect(files.visualItemRect(files.item(0))).center())
        self.assertEqual(files.count(), 1)
        delegate.set_enabled(True)
        self.window.worker = object()  # saving
        self.window.remove_video(0)
        self.assertEqual(files.count(), 1)
        self.window.worker = None
        self.window.remove_video(0)
        self.assertEqual(files.count(), 0)
        self.assertEqual(self.window.current, "")

    def test_prompts_and_settings_can_be_copied(self):
        ui = self.ui
        for button in (ui.copyPositiveButton, ui.copyNegativeButton, ui.copySettingsButton):
            self.assertFalse(button.isEnabled())
        self.window.read_prompts(str(self.picture("fox.png", prompt=json.dumps(self.GRAPH))))
        wait_for(lambda: ui.copySettingsButton.isEnabled())
        self.click(ui.copyPositiveButton)
        self.assertEqual(ui.copyPositiveButton.text(), "Copied")
        wait_for(lambda: ui.copyPositiveButton.text() == "", 3)
        self.click(ui.copyNegativeButton)
        self.click(ui.copySettingsButton)
        self.assertEqual(self.copied[:2], ["a red fox, {snow}", "blurry"])
        self.assertIn("Seed: 1234567890123", self.copied[2].splitlines())
        self.assertIn("LoRA: style.safetensors", self.copied[2].splitlines())
        html = ui.promptSettingsView.toHtml()
        self.assertEqual(html.count('href="copy:'), 3)  # LoRA, Model and Seed only
        rows = widgets.shown_settings(ui.promptSettingsView)
        seed = next(i for i, (name, _value) in enumerate(rows) if name == "Seed")
        ui.promptSettingsView.anchorClicked.emit(QUrl(f"copy:{seed}"))
        self.assertEqual(self.copied[-1], "1234567890123")
        self.window.read_prompts(str(self.picture("plain.png")))
        wait_for(lambda: "No positive" in ui.positiveView.toPlainText())
        self.assertFalse(ui.copyPositiveButton.isEnabled())
        self.assertFalse(ui.copySettingsButton.isEnabled())

    def test_gallery_texts_can_be_copied(self):
        ui = self.ui
        self.open_gallery()
        self.gallery_add(self.picture("fox.png", prompt=json.dumps(self.GRAPH)))
        ui.galleryList.setCurrentRow(0)
        for button in (ui.galleryCopyPositiveButton, ui.galleryCopyNegativeButton, ui.galleryCopySettingsButton):
            self.click(button)
        self.assertEqual(self.copied[:2], ["a red fox, {snow}", "blurry"])
        self.assertIn("Seed: 1234567890123", self.copied[2])
        self.assertEqual(ui.gallerySettingsView.toHtml().count('href="copy:'), 3)

    def smooth_export(self, choice):
        clip = self.clip("move.mp4", seconds=1, extra=("-metadata", "title=Old"))
        self.add(clip)
        self.ui.useLogoCheck.setChecked(False)
        getattr(self.ui, f"smooth{choice}Button").click()
        self.export()
        info = video.probe(self.saved()[0])
        return info, self.window

    @unittest.skipUnless(video.RIFE, "RIFE is not in tools/rife")
    def test_smooth_motion_with_rife(self):
        engines = []
        real = video.Exporter.export

        def export(exporter, *args, **kwargs):
            real(exporter, *args, **kwargs)
            engines.append(exporter.engine)
        with patch.object(video.Exporter, "export", export):
            info, _ = self.smooth_export("2x")
        self.assertEqual(engines, ["RIFE"])
        self.assertAlmostEqual(info["fps"], 50, delta=0.1)
        self.assertAlmostEqual(info["duration"], 1, delta=0.1)
        self.assertTrue(info["audio_codec"])
        self.assertEqual(info["tags"].get("title"), "Old")  # the metadata still comes from the video

    def test_smooth_motion_with_ffmpeg_only(self):
        with patch.object(video, "RIFE", None):
            info, _ = self.smooth_export("60")
        self.assertAlmostEqual(info["fps"], 60, delta=0.1)
        self.assertAlmostEqual(info["duration"], 1, delta=0.1)
        self.assertEqual(info["tags"].get("title"), "Old")

    def test_smooth_motion_when_rife_fails(self):
        with patch.object(video, "RIFE", sys.executable):  # not RIFE: it stops with an error
            info, _ = self.smooth_export("4x")
        self.assertAlmostEqual(info["fps"], 100, delta=0.1)

    def engine_export(self, choice, engine, rife=None):
        """Smooth with the given Engine choice; the engine that was used, or the error box."""
        engines = []
        real = video.Exporter.export

        def export(exporter, *args, **kwargs):
            try:
                real(exporter, *args, **kwargs)
            finally:
                engines.append(exporter.engine)
        self.ui.smoothEngineCombo.setCurrentIndex(video.ENGINES.index(engine))
        with patch.object(video.Exporter, "export", export), patch.object(video, "RIFE", rife or video.RIFE):
            clip = self.clip("move.mp4", seconds=1)
            self.add(clip)
            self.ui.useLogoCheck.setChecked(False)
            getattr(self.ui, f"smooth{choice}Button").click()
            self.export()
        return engines

    def test_smooth_motion_engine_choices(self):
        ui = self.ui
        self.assertEqual(ui.smoothEngineCombo.currentText(), "Auto")
        self.assertEqual(self.engine_export("2x", "FFmpeg"), ["FFmpeg"])  # FFmpeg, though RIFE is there
        self.assertEqual(len(self.saved()), 1)
        self.assertFalse(ui.smoothModelCombo.isEnabled())  # RIFE's choices mean nothing then
        self.assertFalse(ui.smoothGpuCombo.isEnabled())
        for path in self.saved():
            path.unlink()
        self.assertEqual(self.engine_export("2x", "RIFE", rife=sys.executable), [""])  # chosen, and it fails:
        self.assertEqual(self.saved(), [])  # nothing saved, and it says why
        self.assertIn("RIFE could not smooth this video", self.boxes[-1])
        self.assertIn("Choose Auto or FFmpeg", self.boxes[-1])

    @unittest.skipUnless(video.RIFE, "RIFE is not in tools/rife")
    def test_smooth_motion_model_and_graphics_card(self):
        ui = self.ui
        wait_for(lambda: self.window.gpu_task is None, 60)
        cards = video.rife_gpus()
        self.assertTrue(cards)
        self.assertEqual([ui.smoothGpuCombo.itemText(i) for i in range(ui.smoothGpuCombo.count())],
                         ["Auto"] + [name for _number, name in cards])
        self.assertEqual(ui.smoothModelCombo.count(), len(video.rife_models()))
        ui.smoothGpuCombo.setCurrentIndex(1)
        ui.smoothModelCombo.setCurrentIndex(ui.smoothModelCombo.count() - 1)
        self.assertEqual(self.window.settings().gpu, cards[0][0])
        commands = []
        real = video.subprocess.Popen

        def popen(cmd, *args, **kwargs):
            commands.append(cmd)
            return real(cmd, *args, **kwargs)
        with patch.object(video.subprocess, "Popen", popen):
            self.assertEqual(self.engine_export("2x", "RIFE"), ["RIFE"])
        rife = next(cmd for cmd in commands if cmd[0] == video.RIFE)
        self.assertEqual(rife[rife.index("-g") + 1], str(cards[0][0]))
        self.assertEqual(Path(rife[rife.index("-m") + 1]).name,
                         video.RIFE_MODELS[ui.smoothModelCombo.currentData()])
        self.window.save_state()
        self.restart()
        wait_for(lambda: self.window.gpu_task is None, 60)
        self.assertEqual(self.ui.smoothEngineCombo.currentText(), "RIFE (graphics card)")
        self.assertEqual(self.ui.smoothGpuCombo.currentText(), cards[0][1])
        self.assertEqual(self.ui.smoothModelCombo.currentIndex(), self.ui.smoothModelCombo.count() - 1)

    # ----- Merge Clips
    def visible_tabs(self):
        tabs = self.ui.settingsTabs
        return [tabs.tabText(i).replace("&&", "&") for i in range(tabs.count()) if tabs.isTabVisible(i)]

    def names_in_list(self):
        return [self.ui.fileList.item(i).text() for i in range(self.ui.fileList.count())]

    def merge_clips(self, ask=False):
        if not ask:  # Merge saves next to the clips without asking
            self.enterContext(patch.object(kexvyn_app.MainWindow, "ask_where_to_merge", lambda _window, _chosen, _s: ""))
        clips = [self.clip("a.mp4", seconds=2, extra=("-metadata", "title=First")),
                 self.clip("b.mp4", size="360x640", seconds=2, audio=False),
                 self.clip("c.mp4", seconds=3)]
        self.click(self.ui.mergeIntoOneButton)
        self.add(*clips)
        self.ui.useLogoCheck.setChecked(False)
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 3)
        return [clip.as_posix() for clip in clips]  # as the file dialog gives them

    def right_click(self, rect):
        """Right-click the middle of a block or a gap on the timeline."""
        QTest.mouseClick(self.window.timeline.strip, Qt.MouseButton.RightButton, pos=rect.center().toPoint())

    def left_click(self, rect):
        """Click the middle of a block, or of one of a cut's dropdowns, on the timeline."""
        QTest.mouseClick(self.window.timeline.strip, Qt.MouseButton.LeftButton, pos=rect.center().toPoint())

    def choose_in_menu(self, *names):
        """Answer the timeline's menus: they pick each of the named entries in turn, and records what the menu offered."""
        offered, wanted = [], list(names)

        def fake(menu, *_args):
            actions = menu.actions() + [a for sub in menu.findChildren(QMenu) for a in sub.actions()]
            offered.append([a.text() for a in actions])
            if wanted:
                name = wanted.pop(0)
                next(a for a in actions if a.text() == name).trigger()
        return patch.object(kexvyn_app.MainWindow, "show_menu", lambda _window, menu, _where=None: fake(menu)), offered

    # ----- projects
    def save_project(self, name, copies=False):
        """Click Save project and fill in its window."""
        def ask(window):
            window.name.setText(name)
            self.click(window.copy_button if copies else window.link_button)
            self.assertTrue(window.save_button.isEnabled())
            return name, copies
        with patch.object(project_bar.NewProjectWindow, "ask", ask):
            self.click(self.ui.saveProjectButton)
        bar = self.window.projects
        wait_for(lambda: self.ui.saveProjectButton.isEnabled() and bar.project is not None and bar.project.name == name)

    def test_save_and_open_a_project(self):
        ui, window, bar = self.ui, self.window, self.window.projects
        self.assertTrue(ui.projectRow.isHidden())  # only with Merge / Edit
        self.click(ui.mergeIntoOneButton)
        self.click(ui.saveProjectButton)
        self.assertIn("Add some clips first", self.boxes.pop())
        a, b, c = self.merge_clips()
        song = self.clip("song.mp4")
        with patch.object(project_bar.ProjectBar, "where_dialog", lambda *_: "cancel"):
            self.click(ui.saveProjectButton)
        self.assertIsNone(bar.task)
        self.assertEqual(bar.chosen, "")
        # a split clip, a cut beside a piece, an unticked clip, a fitting, a logo, music, text and colour
        ui.fileList.setCurrentRow(0)
        key = window.new_row(a, a + "|piece7")
        ui.fileList.insertItem(1, key)
        window.set_span(ui.fileList.item(0), None, 1.0)
        window.set_span(key, 1.0, None)
        window.merge_cuts[(a, a + "|piece7")] = merging.Cut("Cut", 1.0, 12)
        window.merge_cuts[(a + "|piece7", b)] = merging.Cut("Wipe", 0.5, 12)
        ui.fileList.item(3).setCheckState(Qt.CheckState.Unchecked)
        window.clip_fill[b] = "Black"
        self.assertTrue(window.set_logo(self.logo.as_posix()))
        ui.useLogoCheck.setChecked(True)
        ui.captionEdit.setPlainText("Demo textbox")
        window.set_music(song.as_posix(), quiet=True)
        wait_for(lambda: window.facts_task is None)
        before = window.project_data()
        self.assertEqual(len(before["cuts"]), 2)
        with patch.object(project_bar.ProjectBar, "where_dialog", lambda *_: "choose"), \
                patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *_: str(self.dir / "Projects")):
            self.save_project("Trip & more")
        self.assertIn("Trip & more (linked files) · 3 clips", ui.mergeSummaryLabel.text())
        self.assertTrue((self.dir / "Projects/0001/picture.jpg").is_file())
        self.assertFalse(bar.unsaved())
        # Clear, other settings, and open it again: after a restart everything is as it was
        self.click(ui.clearButton)
        self.assertNotIn("Trip", ui.mergeSummaryLabel.text())
        ui.captionEdit.setPlainText("Something else")
        ui.useLogoCheck.setChecked(False)
        window.set_music("")
        self.restart()
        ui, window, bar = self.ui, self.window, self.window.projects
        self.assertEqual(bar.chosen, str(self.dir / "Projects"))
        self.click(ui.mergeIntoOneButton)
        slots = list(window.logo_slots)

        def pick(menu, *_):
            action = menu.actions()[0]
            self.assertIn("Trip && more", action.text())
            action.trigger()
        with patch.object(window, "show_menu", pick):
            self.click(ui.openProjectButton)
        self.assertEqual(window.project_data(), before)
        self.assertEqual(window.logo_slots, slots)  # the logo was found in its slot
        self.assertEqual(ui.captionEdit.toPlainText(), "Demo textbox")
        wait_for(lambda: window.facts_task is None and len(window.clip_facts) >= 2)  # the ticked ones
        self.assertFalse(bar.unsaved())  # reading the clips is no change
        self.assertEqual([gap.name for gap in window.timeline.strip.gaps], ["Cut", "Wipe"])
        self.assertEqual(self.boxes, [])
        # a new split gets a name no piece has
        self.assertGreaterEqual(window.piece_count, 7)

    def test_project_saved_again_missing_files_and_copies(self):
        ui, window, bar = self.ui, self.window, self.window.projects
        a, b, c = self.merge_clips()
        bar.set_root(self.dir / "Projects")
        self.save_project("Copies", copies=True)
        self.assertTrue(bar.copies)  # suggested the next time
        first = bar.project.folder
        self.assertEqual(sorted(p.name for p in (first / "files").iterdir()), ["a.mp4", "b.mp4", "c.mp4"])
        # Save again keeps its choice and its folder; Save as new makes another one
        window.set_cut(0, transition="Wipe")
        self.assertTrue(bar.unsaved())
        menus, offered = self.choose_in_menu("Save “Copies”")
        with menus:
            self.click(ui.saveProjectButton)
        wait_for(lambda: ui.saveProjectButton.isEnabled() and not bar.unsaved())
        self.assertEqual(offered, [["Save “Copies”", "Save as a new project…"]])
        self.assertEqual(len(list((first / "files").iterdir())), 3)
        self.assertEqual(projects.load(first).content["cuts"][0][2], "Wipe")
        menus, _ = self.choose_in_menu("Save as a new project…")
        with menus:
            self.save_project("Links")
        second = bar.project.folder
        self.assertNotEqual(first, second)
        # a missing clip is named, the rest opens, and the saved project keeps it
        window.let_go(b)
        self.delete_clip(b)
        with self.unsaved("cancel"):
            bar.open(second)  # the list was changed: Cancel keeps it
            self.assertEqual(self.boxes, [])
        listed, told = self.names_in_list(), []

        def answer(reply):
            return patch.object(project_bar.ProjectBar, "moved_dialog",
                                lambda _bar, _title, missing, _note, _can: told.append(missing) or reply)
        with self.unsaved("discard"):
            with answer("cancel"):
                self.assertFalse(bar.open(second))
            self.assertEqual(self.names_in_list(), listed)
            with answer("without"):
                self.assertTrue(bar.open(second))
        self.assertEqual(self.names_in_list(), ["a.mp4", "c.mp4"])
        self.assertEqual(told, [[b], [b]])
        self.assertEqual(len(projects.load(second).content["rows"]), 3)
        asked = []

        def no(*args):
            asked.append(args[2])
            return kexvyn_app.QMessageBox.StandardButton.No
        with patch.object(kexvyn_app.QMessageBox, "question", no):
            bar.save_again()
        self.assertIn("b.mp4", asked[0])
        self.assertEqual(len(projects.load(second).content["rows"]), 3)
        # the one with copies has everything, and the originals can even be gone
        bar.open(first)
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual(self.boxes, [])
        self.assertEqual(Path(ui.fileList.item(1).data(kexvyn_app.PATH_ROLE)).parent, first / "files")
        # it doesn't change the list while something is being saved
        window.worker = object()
        bar.open(second)
        window.worker = None
        self.assertEqual(len(self.names_in_list()), 3)
        shutil.rmtree(second)
        bar.open(second)
        self.assertIn("no longer there", self.boxes.pop())

    def unsaved(self, answer, asked=None):
        """Answer the question about a project's unsaved changes: "save", "discard" or "cancel"."""
        def reply(_bar, why):
            if asked is not None:
                asked.append(why)
            return answer
        return patch.object(project_bar.ProjectBar, "unsaved_dialog", reply)

    def test_unsaved_changes_to_a_project(self):
        ui, window, bar = self.ui, self.window, self.window.projects
        a, b, c = self.merge_clips()
        bar.set_root(self.dir / "Projects")
        asked = []

        def transition(folder):
            return next((cut[2] for cut in projects.load(folder).content["cuts"]), "")

        def saved():
            wait_for(lambda: not bar.busy and not bar.unsaved())
        with self.unsaved("cancel", asked):
            self.assertTrue(bar.may_close())  # never saved as a project: not asked
            self.save_project("One")
            first = bar.project.folder
            for button in (ui.imagesPageButton, ui.galleryPageButton, ui.videoPageButton, ui.saveEachButton,
                           ui.mergeIntoOneButton):
                self.click(button)
                self.assertTrue(bar.may_close())  # only looking around is no change
            self.assertEqual(asked, [])
            window.set_cut(0, transition="Wipe")
            changed = window.project_data()
            # Cancel: the window stays, and so do the clips
            self.assertFalse(ui.close())
            self.assertTrue(ui.isVisible())
            self.click(ui.clearButton)
            self.assertEqual((len(asked), bar.project.folder, window.project_data()), (2, first, changed))
            # from the Image page too; its own Clear doesn't touch the project
            self.click(ui.imagesPageButton)
            self.click(ui.clearButton)
            self.assertEqual((len(asked), bar.project.folder), (2, first))
            self.assertFalse(ui.close())
            self.assertEqual((len(asked), window.page_name(), window.project_data()), (3, "video", changed))
        self.click(ui.imagesPageButton)
        with self.unsaved("discard"):
            self.assertTrue(bar.may_close())
        self.assertEqual(window.page_name(), "images")  # remembered as the page used last
        window.worker = object()  # pictures are being saved: the project's list can't be looked at
        with self.unsaved("save"):
            self.assertTrue(bar.may_close())
        window.worker = None
        self.assertFalse(bar.busy)
        self.click(ui.videoPageButton)
        self.assertEqual(window.project_data(), changed)
        # Clear: Don't save, then Save
        with self.unsaved("discard"):
            self.click(ui.clearButton)
        self.assertEqual((self.names_in_list(), bar.project), ([], None))
        self.assertNotEqual(transition(first), "Wipe")
        bar.open(first)
        window.set_cut(0, transition="Wipe")
        with self.unsaved("save"):
            self.click(ui.clearButton)
            wait_for(lambda: bar.project is None)
        self.assertEqual((self.names_in_list(), transition(first)), ([], "Wipe"))
        # opening another project: the open one is saved first
        bar.open(first)
        menus, _ = self.choose_in_menu("Save as a new project…")
        with menus:
            self.save_project("Two")
        second = bar.project.folder
        window.set_cut(0, transition="Fade to black")
        with self.unsaved("save"):
            self.assertFalse(bar.open(first))
            wait_for(lambda: bar.is_open(first))
        self.assertEqual((transition(second), window.project_data()["cuts"][0][2]), ("Fade to black", "Wipe"))
        saved()
        # a save that fails: it is said, and nothing is closed
        window.set_cut(0, transition="Fade to white")
        with self.unsaved("save"), patch.object(projects, "save", side_effect=OSError("the drive is full")):
            self.assertFalse(ui.close())
            wait_for(lambda: not bar.busy)
        self.assertIn("the drive is full", self.boxes.pop())
        self.assertTrue(ui.isVisible() and bar.unsaved())
        # closing with Save: it closes by itself afterwards
        with self.unsaved("save"):
            self.assertFalse(ui.close())
            wait_for(lambda: not ui.isVisible())
        self.assertEqual(transition(first), "Fade to white")
        self.assertEqual(self.boxes, [])

    def test_project_finds_moved_clips(self):
        ui, window, bar = self.ui, self.window, self.window.projects
        a, b, c = self.merge_clips()
        bar.set_root(self.dir / "Projects")
        window.set_cut(0, transition="Wipe")
        self.save_project("Trip")
        folder, before = bar.project.folder, window.project_data()
        self.click(ui.clearButton)
        wait_for(lambda: window.facts_task is None and window.frames_task is None)  # nothing reads the clips any more
        for path in (a, b, c):
            window.let_go(path)
        new = self.dir / "moved"
        (new / "sub").mkdir(parents=True)

        def move(path, to):
            try:
                os.rename(path, to)
            except PermissionError:  # a clip just shown is held a moment longer
                return False
            return True
        for path, to in ((a, new / "a.mp4"), (b, new / "sub/b.mp4"), (c, self.dir / "Projects/c.mp4")):
            wait_for(lambda: move(path, to))
        asked, picks = [], ["", str(new), str(self.dir / "Projects")]

        def ask(_bar, _title, missing, note, can_leave_out):
            asked.append((len(missing), note.partition(" in")[0], can_leave_out))
            return "choose"
        with patch.object(project_bar.ProjectBar, "moved_dialog", ask), \
                patch.object(project_bar.QFileDialog, "getExistingDirectory", lambda *_: picks.pop(0)):
            self.assertTrue(bar.open(folder))
        # the folder window cancelled; two found, one of them in a subfolder; then the last one
        self.assertEqual(asked, [(3, "", True), (3, "", True), (1, "Found 2 of 3", True)])
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        now = window.project_data()
        self.assertEqual([cut[2] for cut in now["cuts"]], [cut[2] for cut in before["cuts"]])
        self.assertEqual(bar.missing, [])
        self.assertFalse(bar.unsaved())
        self.click(ui.clearButton)
        self.assertTrue(bar.open(folder))  # the new places are remembered: nothing is asked
        self.assertEqual(window.project_data(), now)
        self.assertEqual(self.boxes, [])

    def test_projects_page(self):
        ui, window, bar, page = self.ui, self.window, self.window.projects, self.window.projects_page
        yes, no = kexvyn_app.QMessageBox.StandardButton.Yes, kexvyn_app.QMessageBox.StandardButton.No
        asked = []

        def answer(button):
            return patch.object(kexvyn_app.QMessageBox, "question", lambda *a: asked.append(a[2]) or button)

        def cards():
            return [page.ui.projectsList.item(row).text().split("\n")[0] for row in range(page.ui.projectsList.count())]
        self.click(ui.projectsPageButton)
        self.assertFalse(page.ui.projectsEmptyLabel.isHidden())
        self.assertFalse(page.ui.projectOpenButton.isEnabled())
        page.delete(), page.rename(), page.open()  # the keys do nothing without a project
        self.click(ui.videoPageButton)
        a, b, c = self.merge_clips()
        # the first time, a folder in Documents is suggested, not the Gallery
        places = []
        window.gallery.folders = [str(self.dir)]
        with patch.object(project_bar.QStandardPaths, "writableLocation", lambda *_: str(self.dir / "Documents")), \
                patch.object(project_bar.ProjectBar, "where_dialog", lambda _bar, place: places.append(place) or "documents"):
            self.save_project("Trip")
        self.assertEqual(places, [self.dir / "Documents/Kexvyn Projects"])
        self.assertEqual(bar.chosen, str(places[0]))
        self.click(ui.projectsPageButton)
        self.assertEqual(cards(), ["Trip"])
        self.assertIn("3 clips · linked files", page.ui.projectsList.item(0).text())
        # rename: the open project on the Video page gets the new name too
        name = page.ui.projectNameEdit
        name.setText(" Journey ")
        QTest.keyClick(name, Qt.Key.Key_Return)
        self.assertEqual((cards(), bar.project.name), (["Journey"], "Journey"))
        self.assertIn("Journey", ui.mergeSummaryLabel.text())
        self.assertEqual((projects.load(bar.project.folder).name, name.text()), ("Journey", "Journey"))
        name.setText("  ")  # a project always has a name
        QTest.keyClick(name, Qt.Key.Key_Return)
        self.assertEqual((name.text(), cards()), ("Journey", ["Journey"]))
        page.rename()  # F2
        self.assertEqual(name.selectedText(), "Journey")
        # duplicate, and give the duplicate copies of the files
        self.click(page.ui.projectDuplicateButton)
        wait_for(lambda: not bar.busy)
        self.assertEqual(sorted(cards()), ["Journey", "Journey copy"])
        self.assertEqual(page.current().name, "Journey copy")
        with answer(no):
            self.click(page.ui.projectCopiesButton)
        self.assertFalse(bar.busy)
        with answer(yes):
            self.click(page.ui.projectCopiesButton)
            self.assertFalse(page.ui.projectDeleteButton.isEnabled())  # not while files are copied
            wait_for(lambda: not bar.busy)
        self.assertIn("MB", asked[-1])
        self.assertTrue(page.current().copies)
        self.assertFalse(page.ui.projectCopiesButton.isEnabled())
        with patch.object(bar, "free_space", lambda: 10):
            self.click(page.ui.projectDuplicateButton)
        self.assertIn("isn't enough room", self.boxes.pop())
        # open it with a double-click: in Merge / Edit, also when the Image page was used last
        self.click(ui.imagesPageButton)
        self.click(ui.projectsPageButton)
        copy = page.current().folder
        page.ui.projectsList.itemDoubleClicked.emit(page.ui.projectsList.currentItem())
        self.assertIs(ui.pages.currentWidget(), ui.videoPage)
        self.assertTrue(ui.videoPageButton.isChecked() and ui.mergeIntoOneButton.isChecked() and window.merging())
        self.assertEqual(bar.project.folder, copy)
        self.assertEqual({Path(item.data(kexvyn_app.PATH_ROLE)).parent for item in window.items()}, {copy / "files"})
        # a linked project made from it uses its copies: deleting says so
        menus, _ = self.choose_in_menu("Save as a new project…")
        with menus:
            self.save_project("User")
        bar.open(copy)
        window.logo_slots[4] = str(copy / "files/logo.png")
        self.click(ui.projectsPageButton)
        page.reload(copy)
        with answer(no):
            self.click(page.ui.projectDeleteButton)
        self.assertIn("will miss them: User", asked[-1])
        self.assertTrue(copy.is_dir())
        window.worker = object()
        with answer(yes):
            self.click(page.ui.projectDeleteButton)
        window.worker = None
        self.assertTrue(copy.is_dir())  # not while a video is being saved
        with answer(yes):
            self.click(page.ui.projectDeleteButton)
        self.assertFalse(copy.exists())
        self.assertTrue((self.bin / "$RTEST01/files/a.mp4").is_file())
        self.assertEqual((sorted(cards()), bar.project, self.names_in_list()), (["Journey", "User"], None, []))
        self.assertEqual(window.logo_slots[4], "")
        self.assertTrue(all(Path(clip).is_file() for clip in (a, b, c)))  # the user's own
        self.assertEqual(self.boxes, [])
        # Undo puts it back, whole; the next one is the delete before it
        self.assertFalse(page.ui.projectUndoButton.isHidden())
        box, timer = page.ui.projectsMessage, page.message.timer  # over the cards, as on the Feed
        self.assertTrue(box.isVisible() and page.ui.projectsCard.rect().contains(box.geometry()))
        self.assertIn("Moved “Journey copy” to the", page.ui.projectsStatusLabel.text())
        self.assertEqual(timer.interval(), window.gallery.undo_seconds * 1000)
        timer.timeout.emit()  # the time is up: only Ctrl+Z is left
        self.assertTrue(box.isHidden())
        page.reload(next(p.folder for p in page.projects if p.name == "User"))
        with answer(yes):
            self.click(page.ui.projectDeleteButton)
        copy.mkdir()  # a newer project has taken its number: nothing is overwritten
        self.click(page.ui.projectUndoButton)
        self.assertEqual((sorted(cards()), page.current().name), (["Journey", "User"], "User"))
        QTest.keyClick(page.ui.projectsList, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((sorted(cards()), page.current().name), (["Journey", "Journey copy", "User"], "Journey copy"))
        self.assertNotEqual(page.current().folder, copy)
        self.assertEqual(projects.for_opening(page.current())[1], [])
        self.assertEqual(list(copy.iterdir()), [])
        self.assertTrue(page.ui.projectUndoButton.isHidden())
        page.undo_delete()  # nothing left
        # gone from the Recycle Bin: said, and nothing else happens
        with answer(yes):
            self.click(page.ui.projectDeleteButton)
        shutil.rmtree(page.deleted[-1][0])
        self.click(page.ui.projectUndoButton)
        self.assertIn("no longer in the", self.boxes.pop())
        # a drive without a Recycle Bin: said before
        page.ui.projectsList.setCurrentRow(0)
        with answer(no), patch.object(gallery, "system_trash_usable", lambda _path: False):
            self.click(page.ui.projectDeleteButton)
        self.assertIn("for good", asked[-1])
        # Settings shows and changes the folder, and moves nothing
        window.show_app_settings()
        dialog, old, new = window.settings_dialog, Path(bar.chosen), self.dir / "other projects"
        self.assertEqual(dialog.projectsFolderPath.toolTip(), str(old))
        new.mkdir()
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *a: str(new)):
            self.click(dialog.projectsFolderChange)
        self.assertEqual((bar.chosen, dialog.projectsFolderPath.toolTip(), cards()), (str(new), str(new), []))
        self.assertEqual(len(projects.load_all(old)), 2)

    def test_deleting_the_open_project_empties_the_video_page(self):
        ui, window, bar, page = self.ui, self.window, self.window.projects, self.window.projects_page
        clips = self.merge_clips()
        bar.set_root(self.dir / "Projects")
        asked = []

        def delete(name):
            self.click(ui.projectsPageButton)
            page.reload(next(p.folder for p in page.projects if p.name == name))
            with patch.object(kexvyn_app.QMessageBox, "question",
                              lambda *a: asked.append(a[2]) or kexvyn_app.QMessageBox.StandardButton.Yes):
                self.click(page.ui.projectDeleteButton)
        for name in ("Other", "Open", "Last"):
            if name == "Open":
                bar.forget()
            menus, _ = self.choose_in_menu("Save as a new project…")
            with menus:
                self.save_project(name)
        delete("Open")  # not the open one: the list stays
        self.assertNotIn("Video page", asked[-1])
        self.assertEqual(len(self.names_in_list()), 3)
        delete("Last")
        self.assertIn("open on the Video page", asked[-1])
        self.assertEqual((self.names_in_list(), window.current, bar.project), ([], "", None))
        # the same when the Image page was used last: its own list stays
        bar.open(next(p.folder for p in page.projects if p.name == "Other"))
        self.assertEqual(len(self.names_in_list()), 3)
        self.click(ui.imagesPageButton)
        window.add_paths([self.logo.as_posix()])
        delete("Other")
        self.assertEqual(self.names_in_list(), ["logo å.png"])
        self.click(ui.videoPageButton)
        self.assertEqual(self.names_in_list(), [])
        self.assertTrue(all(Path(clip).is_file() for clip in clips))

    def test_project_right_click_menu(self):
        ui, bar, page = self.ui, self.window.projects, self.window.projects_page
        self.merge_clips()
        bar.set_root(self.dir / "Projects")
        self.save_project("One")
        bar.forget()
        self.save_project("Two", copies=True)
        self.click(ui.projectsPageButton)
        cards = page.ui.projectsList

        def project(name):
            return next(p for p in projects.load_all(bar.chosen) if p.name == name)

        def menu_of(name, *choose):
            """Right-click this project. Gives the menu's rows; choose: a row to click, or a menu and then its row."""
            rows = []
            card = next(cards.item(i) for i in range(cards.count()) if cards.item(i).text().split("\n")[0] == name)

            def answer(_page, menu):
                rows.extend("-" if action.isSeparator() else action.text().split("\t")[0] for action in menu.actions())
                for text in choose:
                    action = next(a for a in menu.actions() if a.text().split("\t")[0].strip() == text)
                    self.assertTrue(action.isEnabled(), text)
                    menu = action.menu() or action.trigger()
            with patch.object(type(page), "show_menu", answer):
                cards.customContextMenuRequested.emit(cards.visualItemRect(card).center())
            QTest.qWait(30)
            return rows

        def named(name):
            return patch.object(category_list.QInputDialog, "getText", lambda *a, **k: (name, True))
        # it is selected first. Save to Gallery needs a gallery folder, and Copy files into it a project with linked files
        self.assertEqual(menu_of("One"), ["Open", "-", "Rename", "Duplicate", "Move to category", "-",
                                          "Copy files into it…", "Show in folder", "-", "Delete project"])
        self.assertEqual(page.current().name, "One")
        self.assertNotIn("Copy files into it…", menu_of("Two"))
        self.open_gallery()
        self.click(ui.projectsPageButton)
        self.assertIn("Save to Gallery", menu_of("One"))
        # Move to category: a new one, one inside it, and back
        with named("Travel"):
            menu_of("One", "Move to category", "New category…")
        self.assertEqual((project("One").place, list(page.categories)), (("Travel", "", ""), ["Travel"]))
        self.assertTrue(page.change_categories(category_list.add_category, "Summer", "Travel"))
        page.fill()
        menu_of("Two", "Move to category", "Summer")
        self.assertEqual(project("Two").place, ("Travel", "Summer", ""))
        with named("travel"):  # already there, in another spelling
            menu_of("Two", "Move to category", "New category…")
        self.assertEqual((project("Two").place, list(page.categories)), (("Travel", "", ""), ["Travel"]))
        with named(""):
            menu_of("Two", "Move to category", "New category…")
        menu_of("Two", "Move to category", "Uncategorized")
        self.assertEqual(project("Two").place, ("", "", ""))
        # the rest do what the buttons do
        menu_of("Two", "Rename")
        self.assertEqual(page.ui.projectNameEdit.selectedText(), "Two")
        with patch.object(kexvyn_app.QMessageBox, "question", lambda *a: self.boxes.append(a[2])):
            menu_of("One", "Delete project")
        self.assertIn("Move the project “One”", self.boxes.pop())
        # while files are copied, only what changes nothing is left
        with patch.object(bar, "busy", True):
            page.show_buttons()
            self.assertEqual([row for row in menu_of("One") if row != "-"], ["Show in folder"])

    def test_project_categories_and_search(self):
        ui, window, bar, page = self.ui, self.window, self.window.projects, self.window.projects_page
        self.merge_clips()
        bar.set_root(self.dir / "Projects")
        self.save_project("One")
        bar.forget()
        self.save_project("Two")
        self.click(ui.projectsPageButton)
        tree, field = page.ui.projectCategoriesTree, page.ui.projectFindEdit
        row = page.ui.projectFindBar

        def cards():
            return [page.ui.projectsList.item(row).text().split("\n")[0] for row in range(page.ui.projectsList.count())]

        def lines():
            found = []
            for row in range(tree.topLevelItemCount()):
                top = tree.topLevelItem(row)
                found += [top.text(0), *("  " + top.child(i).text(0) for i in range(top.childCount()))]
            return found

        def named(name):
            return patch.object(category_list.QInputDialog, "getText", lambda *a, **k: (name, True))

        def pick(name):
            tree.setCurrentItem(tree.findItems(name + " (", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)[0])
            QTest.qWait(30)
        self.assertEqual(lines(), ["All (2)", "Uncategorized (2)"])
        self.assertEqual(cards(), ["Two", "One"])
        with named("Travel"):
            self.click(page.ui.newProjectCategoryButton)
        pick("Travel")
        with named("Summer"):
            self.click(page.ui.newProjectSubcategoryButton)
        self.assertEqual((cards(), lines()[2:]), ([], ["Travel (0)", "  Summer (0)"]))
        self.assertEqual(page.ui.projectsEmptyLabel.text(), "No projects in this category")
        # drag a card onto the subcategory
        pick("All")
        line = tree.findItems("Summer (", Qt.MatchFlag.MatchStartsWith | Qt.MatchFlag.MatchRecursive)[0]
        cards_list = page.ui.projectsList
        data = cards_list.model().mimeData([cards_list.currentIndex()])
        point = QPointF(tree.visualItemRect(line).center())
        args = (Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(tree.viewport(), QDragEnterEvent(point.toPoint(), *args))
        QApplication.sendEvent(tree.viewport(), QDropEvent(point, *args))
        QTest.qWait(50)
        two = projects.load(bar.chosen + os.sep + "0002")
        self.assertEqual((two.category, two.subcategory), ("Travel", "Summer"))
        self.assertEqual(lines()[2:], ["Travel (1)", "  Summer (1)"])
        # saved again from the Video page, it stays in its category
        self.click(ui.videoPageButton)
        window.projects.save_again()
        wait_for(lambda: not bar.busy)
        self.assertEqual(projects.load(bar.chosen + os.sep + "0002").subcategory, "Summer")
        self.click(ui.projectsPageButton)
        # the search icon opens the field; a search looks in every category
        pick("Uncategorized")
        self.assertEqual(cards(), ["One"])
        self.assertTrue(row.isHidden())
        self.click(ui.topSearchButton)
        self.assertEqual((row.isHidden(), ui.topSearchButton.isChecked()), (False, True))
        self.assertTrue(page.ui.projectFindAllButton.isChecked())
        field.setText("travel")
        self.assertEqual(cards(), ["Two"])
        QTest.keyClick(field, Qt.Key.Key_Escape)
        self.assertEqual((row.isHidden(), ui.topSearchButton.isChecked(), cards()),
                         (True, False, ["Two", "One"]))  # the one found stays selected
        # This project: the list stays, and the matches in the selected one's notes are stepped through
        marked = lambda view: [mark.cursor.selectedText() for mark in view.extraSelections()]
        box = page.ui.projectNotesEdit
        box.setPlainText("sun and sea, then sun again")
        self.click(ui.topSearchButton)
        self.click(page.ui.projectFindThisButton)
        field.setText("sun sea")
        self.assertEqual((cards(), marked(box)), (["Two", "One"], ["sun", "sea", "sun"]))
        self.assertEqual(page.ui.projectFindCount.text(), "Match 1 of 3")
        self.click(page.ui.projectFindNextButton)
        self.assertEqual(page.ui.projectFindCount.text(), "Match 2 of 3")
        field.setText("travel")  # its category: nothing to mark, but it is a match
        self.assertEqual(page.ui.projectFindCount.text(), "Found outside the notes")
        # All categories: after the last match, Next goes on to the next project
        field.setText("")
        self.click(page.ui.projectFindAllButton)
        field.setText("o")  # in both names
        self.assertEqual(cards(), ["Two", "One"])
        first = page.current().name
        for _ in range(len(page.finder.matches) or 1):
            self.click(page.ui.projectFindNextButton)
        self.assertNotEqual(page.current().name, first)
        self.click(ui.videoPageButton)  # leaving the page closes it
        self.assertTrue(row.isHidden())
        self.click(ui.projectsPageButton)
        # rename, then delete: the projects are kept
        pick("Travel")
        with named("Trips"):
            self.click(page.ui.renameProjectCategoryButton)
        self.assertEqual(projects.load(bar.chosen + os.sep + "0002").category, "Trips")
        yes = kexvyn_app.QMessageBox.StandardButton.Yes
        with patch.object(category_list.QMessageBox, "question", lambda *a: yes):
            self.click(page.ui.deleteProjectCategoryButton)
        self.assertEqual(lines(), ["All (2)", "Uncategorized (2)"])
        self.assertEqual(len(cards()), 2)

    def test_project_sort_sizes_and_the_line(self):
        ui, window, page = self.ui, self.window, self.window.projects_page
        self.merge_clips()
        window.projects.set_root(self.dir / "Projects")
        for name in ("b", "a"):
            self.save_project(name)
            window.projects.forget()
        self.click(ui.projectsPageButton)
        view, combo = page.ui.projectsList, page.ui.projectsSortCombo
        cards = lambda: [view.item(row).text().split("\n")[0] for row in range(view.count())]
        for key, order in (("newest", ["a", "b"]), ("oldest", ["b", "a"]), ("name", ["a", "b"]), ("name_back", ["b", "a"])):
            combo.setCurrentIndex(combo.findData(key))
            combo.activated.emit(combo.currentIndex())
            self.assertEqual(cards(), order)
        chosen = page.current().name
        self.click(page.ui.projectsSmallButton)
        self.assertEqual((view.iconSize().height(), page.current().name), (90, chosen))
        # the line around the pictures is the Gallery's, here, on the Prompts page and on the Feed
        edge = lambda: view.item(0).icon().pixmap(view.iconSize()).toImage().pixelColor(1, 40).name()
        window.show_thumb_frame = lambda: None  # its preview, in the Settings window, which is not open
        window.change_thumb_frame(colour="#ff8800", size=2)
        self.assertEqual(edge(), "#ff8800")
        self.assertIs(window.prompts.row.frame, window.gallery.frame)
        picture = QImage(300, 200, QImage.Format.Format_RGB32)
        picture.fill(QColor("#00ff00"))
        drawn = lambda: window.feed.draw_icon(picture, QSize(150, 100), "image").pixmap(150, 100).toImage()
        self.assertEqual([drawn().pixelColor(x, 50).name() for x in (2, 3, 5)], ["#ff8800", "#ff8800", "#00ff00"])
        window.change_thumb_frame(size=0)
        self.assertNotEqual(edge(), "#ff8800")
        self.assertEqual(drawn().pixelColor(0, 50).name(), "#00ff00")

    def test_larger_cards_do_not_overlap(self):
        """Also when something has the cards placed halfway, while some still have the old size: a program that reads the
        screen does."""
        ui, page = self.ui, self.window.projects_page
        self.merge_clips()
        self.window.projects.set_root(self.dir / "Projects")
        for name in "abc":
            self.save_project(name)
            self.window.projects.forget()
        self.click(ui.projectsPageButton)
        view, draw_card = page.ui.projectsList, page.draw_card
        self.click(page.ui.projectsSmallButton)
        QTest.qWait(50)

        def draw_and_place(item, project):
            draw_card(item, project)
            view.visualItemRect(item)  # places the cards now
        with patch.object(page, "draw_card", draw_and_place):
            self.click(page.ui.projectsMediumButton)
        QTest.qWait(50)
        places = [view.visualItemRect(view.item(row)) for row in range(view.count())]
        self.assertEqual(len(places), 3)
        for row, place in enumerate(places):
            self.assertFalse(any(place.intersects(other) for other in places[:row]), places)

    def test_project_notes(self):
        ui, window, bar, page = self.ui, self.window, self.window.projects, self.window.projects_page
        box = page.ui.projectNotesEdit
        self.merge_clips()
        bar.set_root(self.dir / "Projects")
        self.save_project("One")
        bar.forget()
        self.save_project("Two")
        one, two = bar.chosen + os.sep + "0001", bar.chosen + os.sep + "0002"

        def kept(folder):
            return projects.load(folder).notes
        self.click(ui.projectsPageButton)
        self.assertEqual(page.current().name, "Two")
        # the details on the right: its name and its files, also one that is gone
        files = page.ui.projectFilesList
        shown = lambda: [files.item(row).text() for row in range(files.count())]
        self.assertEqual((page.ui.projectNameEdit.text(), shown()), ("Two", ["a.mp4", "b.mp4", "c.mp4"]))
        page.current().content["rows"][1]["file"] = str(self.dir / "gone.mp4")
        page.show_files(page.current())
        self.assertEqual(shown(), ["a.mp4", "gone.mp4 (not found)", "c.mp4"])
        # a name typed, then another card: the right project gets it
        page.ui.projectNameEdit.setText("Two!")
        page.ui.projectsList.setCurrentRow(1)
        self.assertEqual((page.ui.projectNameEdit.text(), shown()), ("One", ["a.mp4", "b.mp4", "c.mp4"]))
        self.assertEqual((projects.load(one).name, projects.load(two).name), ("One", "Two!"))
        page.ui.projectsList.setCurrentRow(0)
        QTest.keyClicks(box, "Shorter end")
        self.assertEqual(kept(two), "")  # after a short pause
        wait_for(lambda: kept(two) == "Shorter end")
        self.assertIn("Shorter end", page.ui.projectsList.currentItem().toolTip())
        # another card: what was just typed is saved to the right project
        QTest.keyClicks(box, "!")
        page.ui.projectsList.setCurrentRow(1)
        self.assertEqual((box.toPlainText(), kept(two), kept(one)), ("", "Shorter end!", ""))
        QTest.keyClicks(box, "First")
        self.click(ui.videoPageButton)  # leaving the page saves too
        self.assertEqual(kept(one), "First")
        # saving the project again keeps them, also when they were typed just before
        bar.save_again()
        wait_for(lambda: not bar.busy)
        self.assertEqual(kept(two), "Shorter end!")
        self.click(ui.projectsPageButton)
        page.reload(two)
        QTest.keyClicks(box, "x")
        self.click(page.ui.projectDuplicateButton)
        self.assertTrue(box.isReadOnly())
        wait_for(lambda: not bar.busy)
        self.assertFalse(box.isReadOnly())
        self.assertEqual((page.current().name, box.toPlainText()), ("Two! copy", kept(two)))
        self.assertEqual(len(kept(two)), len("Shorter end!x"))
        # Ctrl+Z in the box is about the text; Undo of a delete brings the notes back
        QTest.keyClicks(box, "y")
        with patch.object(kexvyn_app.QMessageBox, "question", lambda *a: kexvyn_app.QMessageBox.StandardButton.Yes):
            self.click(page.ui.projectDeleteButton)
        QTest.keyClicks(box, "z")
        count = len(page.deleted)
        QTest.keyClick(box, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(page.deleted), count)
        self.click(page.ui.projectUndoButton)
        self.assertIn("y", box.toPlainText())
        self.assertEqual(page.current().name, "Two! copy")
        QTest.keyClicks(box, "q")
        folder = page.current().folder
        self.restart()  # closing Kexvyn saves what was just typed
        self.assertIn("q", kept(folder))
        self.assertEqual(self.boxes, [])

    def test_save_a_project_to_the_gallery(self):
        ui, window, bar, page = self.ui, self.window, self.window.projects, self.window.projects_page
        a, b = (self.clip(name, seconds=1).as_posix() for name in ("a.mp4", "b.mp4"))
        self.click(ui.mergeIntoOneButton)
        self.add(Path(a), Path(b))
        ui.useLogoCheck.setChecked(False)
        bar.set_root(self.dir / "Projects")
        self.save_project("Trip: part 2?")
        folder = bar.project.folder
        self.click(ui.projectsPageButton)
        self.assertFalse(page.ui.projectGalleryButton.isEnabled())  # no gallery folder yet
        root = self.open_gallery()
        self.click(ui.clearButton)
        seen = []

        def answer(button):
            def run(dialog):
                seen.append((dialog.findChild(QPushButton, "galleryButton").isChecked(), dialog.nameEdit.text()))
                dialog.findChild(QPushButton, button).click()
                return 0
            return patch.object(QDialog, "exec", run)
        self.click(ui.projectsPageButton)
        with answer("cancelButton"):
            self.click(page.ui.projectGalleryButton)
        self.assertEqual(seen, [(True, "Trip part 2")])  # the Gallery is chosen, and the project's name filled in
        self.assertIsNone(window.worker)
        self.assertFalse(bar.unsaved())
        # right after opening, before its clips are read
        self.click(ui.clearButton)
        window.clip_facts.clear()
        self.click(ui.projectsPageButton)
        with answer("mergeButton"), patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("Trips", "", ""), None)):
            self.click(page.ui.projectGalleryButton)
            self.assertIs(ui.pages.currentWidget(), ui.videoPage)  # where the progress is
            self.assertIsNotNone(window.worker)
            wait_for(lambda: window.worker is None)
            self.gallery_idle()
        items = window.gallery.data["items"]
        self.assertEqual([(item["file"], item["category"]) for item in items], [("Trip part 2.mp4", "Trips")])
        self.assertTrue((root / items[0]["id"] / "Trip part 2.mp4").is_file())
        self.assertFalse(list(Path(window.temp.name).glob("merged-*")))
        self.assertEqual(window.merge_where, "original")  # the usual place is not changed
        self.assertEqual(len(projects.load_all(bar.chosen)), 1)
        self.assertFalse(bar.unsaved())
        # a missing file: said, and nothing is opened or made
        window.let_go(b)
        with self.unsaved("discard"):  # a clip less on the list is a change
            self.click(ui.clearButton)
        self.delete_clip(b)
        self.click(ui.projectsPageButton)
        page.reload(folder)
        with patch.object(project_bar.ProjectBar, "moved_dialog", lambda *_: "cancel"):
            self.click(page.ui.projectGalleryButton)
        self.assertIsNone(window.worker)
        self.assertEqual(self.names_in_list(), [])
        self.assertEqual(self.boxes, [])

    def test_new_project_window(self):
        window = project_bar.NewProjectWindow(self.ui, "Trip", 3e9, 2e9, False)
        self.addCleanup(window.deleteLater)
        self.assertTrue(window.save_button.isEnabled())
        self.click(window.copy_button)  # no room for copies
        self.assertFalse(window.save_button.isEnabled())
        self.assertIn("3.0 GB", window.about.text())
        self.click(window.link_button)
        window.name.setText("  ")
        self.assertFalse(window.save_button.isEnabled())

    def test_video_page_has_no_merging(self):
        ui = self.ui
        self.assertNotIn("Merge", self.visible_tabs())
        self.assertTrue(ui.timelineCard.isHidden() and ui.mergeSummaryLabel.isHidden())
        self.assertTrue(ui.saveEachButton.isChecked())
        self.click(ui.mergeIntoOneButton)
        # no Merge tab: its settings are in the row above the timeline
        self.assertEqual(self.visible_tabs(), ["Logo", "Text", "Audio", "Color", "Metadata", "Quality & Motion", "Save"])
        self.assertFalse(hasattr(ui, "mergeTab"))
        self.assertFalse(ui.timelineCard.isHidden())
        for name in ("mergeTryButton", "mergePreviewAllButton", "mergeSizeCombo"):  # Play all does it now
            self.assertFalse(hasattr(ui, name), name)
        # Crossfade: in the control bar, right of Undo
        self.assertTrue(ui.controlBar.isAncestorOf(ui.mergeCrossfadeCheck))
        self.assertGreater(ui.mergeCrossfadeCheck.x(), ui.undoPiecesButton.x())
        self.click(ui.saveEachButton)
        self.click(ui.imagesPageButton)
        self.assertNotIn("Merge", self.visible_tabs())
        self.assertTrue(ui.timelineCard.isHidden())
        self.assertTrue(ui.saveEachButton.isHidden() and ui.mergeIntoOneButton.isHidden())  # pictures aren't merged

    def mouse_move(self, widget, x, y, buttons=Qt.MouseButton.NoButton):
        QApplication.sendEvent(widget, QMouseEvent(QEvent.Type.MouseMove, QPointF(x, y), QPointF(x, y),
                                                   Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier))

    def test_extra_tags_explain_themselves(self):
        ui = self.ui
        ui.settingsTabs.setCurrentWidget(ui.metadataTab)
        self.assertIn("name=value", ui.metaExtraHelpButton.toolTip())
        with patch.object(kexvyn_app, "QToolTip") as tip:
            self.click(ui.metaExtraHelpButton)
        self.assertEqual(tip.showText.call_args.args[1], kexvyn_app.EXTRA_TAGS_HELP)
        self.assertIn("comment=Made with ComfyUI", kexvyn_app.EXTRA_TAGS_HELP)

    def test_merge_edit_fits_a_small_window(self):
        ui, app = self.ui, QApplication.instance()
        ui.resize(*SMALLEST)
        QTest.qWait(50)
        size = ui.size()
        for tab in (ui.logoTab, ui.textTab, ui.colorTab, ui.metadataTab):  # Single / Batch: next to nothing to scroll (Text: 6 px, see TODO 77)
            ui.settingsTabs.setCurrentWidget(tab)
            app.processEvents()
            self.assertLess(tab.findChild(QScrollArea, "tabScroll").verticalScrollBar().maximum(), 10, tab.objectName())
        self.merge_clips()  # one of them has another size, so there is a warning too
        QTest.qWait(100)
        self.assertTrue(ui.mergeSizeWarning.isVisible())
        self.assertEqual(ui.size(), size)  # it doesn't make the window larger
        self.assertGreaterEqual(ui.fileList.height(), 4 * ui.fileList.sizeHintForRow(0))
        ui.fileList.setStyleSheet("QListWidget::item { padding: 7px; }")  # higher rows, as on a Mac
        self.window.refresh()
        QTest.qWait(100)
        self.assertGreater(ui.fileList.sizeHintForRow(0), 27)
        self.assertGreaterEqual(ui.fileList.viewport().height(), 4 * ui.fileList.sizeHintForRow(0))
        self.assertEqual(ui.size(), size)
        ui.fileList.setStyleSheet("")
        self.window.refresh()
        QTest.qWait(100)
        place = lambda part: part.mapTo(ui, QPoint())  # noqa: E731
        self.assertLessEqual(place(ui.settingsTabs).y() + ui.settingsTabs.height(), ui.height())  # none of it is cut off
        self.assertGreater(place(ui.startButton).y(), place(ui.previewButton).y())  # two rows
        for button in (ui.splitButton, ui.soundButton, ui.addAudioButton, ui.undoPiecesButton, ui.startButton):
            self.assertLessEqual(place(button).x() + button.width(), ui.width(), button.objectName())
            self.assertGreaterEqual(button.width(), button.minimumSizeHint().width(), button.objectName())
        ui.statusLabel.setText("A long message about something that was done just now, longer than there is room for")
        QTest.qWait(50)
        self.assertEqual((ui.size(), ui.statusLabel.toolTip()), (size, ui.statusLabel.text()))
        ui.statusLabel.setText("")
        ui.resize(1700, 900)
        QTest.qWait(100)
        self.assertEqual(place(ui.startButton).y(), place(ui.previewButton).y())  # room enough: one row
        ui.resize(*SMALLEST)
        QTest.qWait(100)
        self.click(ui.saveEachButton)
        QTest.qWait(100)
        self.assertEqual((ui.size(), place(ui.startButton).y()), (size, place(ui.previewButton).y()))

    def test_no_button_is_marked_at_the_start(self):
        self.window.start_page = "gallery"
        self.window.open_start_page()
        self.assertIs(self.ui.pages.currentWidget(), self.ui.galleryPage)
        self.assertIs(self.ui.focusWidget(), self.ui.centralWidget())  # or the Video button has a blue line around it

    def test_control_bar_between_preview_and_timeline(self):
        ui = self.ui
        self.merge_clips()
        for name in ("runCard", "progressBar", "timelineHint"):
            self.assertFalse(hasattr(ui, name), name)
        y = {name: getattr(ui, name).mapTo(ui, QPoint()).y() for name in ("previewCard", "controlBar", "timelineCard")}
        self.assertLess(y["previewCard"], y["controlBar"])
        self.assertLess(y["controlBar"], y["timelineCard"])
        bar = [ui.previewButton, ui.previewTimeLabel, ui.statusLabel, ui.startButton]
        self.assertEqual(sorted(bar, key=lambda widget: widget.mapTo(ui, QPoint()).x()), bar)  # left to right
        self.assertEqual((ui.previewButton.width(), ui.previewButton.text(), ui.startButton.text()), (32, "", "Merge"))
        self.assertTrue(ui.cancelButton.isHidden())
        self.assertIn("Drag a clip", ui.timelineCard.toolTip())

    def test_merge_words_and_place(self):
        ui = self.ui
        self.assertFalse(hasattr(ui, "mergePageButton"))  # merging is part of the Video page
        order = sorted((ui.videoPageButton, ui.imagesPageButton), key=lambda button: button.x())
        self.assertEqual([button.text() for button in order], ["Video", "Image"])
        self.assertEqual([ui.saveEachButton.text(), ui.mergeIntoOneButton.text()], ["Single / Batch", "Merge / Edit"])
        self.assertLess(ui.saveEachButton.mapTo(ui, QPoint()).y(), ui.fileList.mapTo(ui, QPoint()).y())
        self.click(ui.mergeIntoOneButton)
        self.assertEqual((ui.addVideoButton.text(), ui.startButton.text()), ("+  Add clips", "Merge"))
        self.assertTrue(ui.mergeSummaryLabel.isHidden())  # the empty list says what to do itself
        self.click(ui.imagesPageButton)
        self.assertEqual((ui.addVideoButton.text(), ui.startButton.text()), ("+  Add images", "Start"))
        self.click(ui.videoPageButton)  # back as it was left
        self.assertEqual((ui.addVideoButton.text(), ui.startButton.text()), ("+  Add clips", "Merge"))
        self.click(ui.saveEachButton)
        self.assertEqual((ui.addVideoButton.text(), ui.startButton.text()), ("+  Add video", "Start"))

    def test_timeline_names_and_scrolling(self):
        ui = self.ui
        a, b, c = self.merge_clips()
        self.assertFalse(ui.mergeSummaryLabel.isHidden())
        # transitions are chosen on the timeline; the Merge tab starts with Try transition, then the sound
        for name in ("mergeTransitionCombo", "mergeSecondsSlider", "mergeFramesSlider", "mergeHint"):
            self.assertFalse(hasattr(ui, name), name)
        strip = self.window.timeline.strip
        middle = strip.clip_rect(b).center()
        self.mouse_move(strip, middle.x(), middle.y())
        self.assertEqual(strip.toolTip(), "b.mp4\n0:02 long\nClick to show that moment. Drag to move it, or drag a side "
                                          "to trim it. Right-click for more.")
        middle = strip.gap_rect(0).center()
        self.mouse_move(strip, middle.x(), middle.y())
        self.assertTrue(strip.toolTip().startswith("Fade, 1.0 s"))
        # a narrow timeline scrolls while a clip is dragged towards its edge
        timeline = self.window.timeline
        timeline.setFixedWidth(220)
        QTest.qWait(50)
        bar = timeline.horizontalScrollBar()
        self.assertEqual(bar.value(), 0)
        self.assertGreater(bar.maximum(), 0)
        start = strip.clip_rect(a).center()
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start.toPoint())
        for x in (start.x() + 10, start.x() + 120, start.x() + 200):
            self.mouse_move(strip, x, start.y(), Qt.MouseButton.LeftButton)
        self.assertGreater(bar.value(), 0)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(start.x() + 200), round(start.y())))

    def test_split_trim_and_undo_pieces(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()  # 2 s, 2 s and 3 s, joined by 1 s fades
        strip = window.timeline.strip
        wait_for(lambda: ui.previewButton.isEnabled() and len(strip.frames) == 3)
        self.assertFalse(ui.splitButton.isHidden())
        # a click a quarter of the way into a shows that moment, with the playhead there
        rect = strip.clip_rect(a)
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(rect.left() + rect.width() / 4), round(rect.center().y())))
        wait_for(lambda: abs(window.player.position() - 500) < 80)
        wait_for(lambda: strip.playhead is not None and strip.playhead[0] == a)
        QTest.keyClick(ui.fileList, Qt.Key.Key_S)  # Split
        at = window.player.position() / 1000
        self.assertEqual(self.names_in_list(), [f"a.mp4  ·  0.0–{at:.1f} s", f"a.mp4  ·  from {at:.1f} s", "b.mp4", "c.mp4"])
        self.assertEqual([gap.name for gap in strip.gaps], ["Cut", "Fade", "Fade"])
        # drag the start of c one second to the right
        rect = strip.clip_rect(c)
        start = QPoint(round(rect.left() + 2), round(rect.center().y()))
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start)
        self.mouse_move(strip, start.x() + strip.per_second, start.y(), Qt.MouseButton.LeftButton)
        self.assertIsNotNone(strip.trim)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(start.x() + strip.per_second), start.y()))
        self.assertEqual(self.names_in_list()[3], "c.mp4  ·  from 1.0 s")
        self.assertAlmostEqual(strip.clips[3].seconds, 2.0, places=1)
        # the pieces stay when going to Images and back
        self.click(ui.imagesPageButton)
        self.click(ui.videoPageButton)
        self.assertEqual(self.names_in_list()[3], "c.mp4  ·  from 1.0 s")
        # merged: 0.5 + 1.5 + 2 + 2 seconds, less two 1 s fades
        self.click(ui.startButton)
        wait_for(lambda: window.worker is None, 120)
        self.assertEqual(self.boxes, [])
        self.assertAlmostEqual(video.probe(self.dir / "a_logo.mp4")["duration"], 4.0, delta=0.2)
        # Ctrl+Z undoes the trim, the Undo button the split; then there's nothing left to undo
        QTest.keyClick(ui.fileList, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.names_in_list()[3], "c.mp4")
        self.assertTrue(ui.undoPiecesButton.isEnabled())
        self.click(ui.undoPiecesButton)
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertFalse(ui.undoPiecesButton.isEnabled())
        self.assertEqual([gap.name for gap in strip.gaps], ["Fade", "Fade"])

    def average_level(self, path, start, end):
        """How loud a file is between two moments: the average of its samples, whatever their sign."""
        raw = subprocess.run([video.FFMPEG, "-v", "error", "-i", str(path), "-af", f"atrim={start}:{end}", "-ac", "1",
                              "-f", "s16le", "-"], capture_output=True, check=True).stdout
        samples = memoryview(raw).cast("h")
        return sum(map(abs, samples)) / max(1, len(samples))

    def sound_drag(self, start, end):
        """With the mouse on the timeline: press, move and let go."""
        strip = self.window.timeline.strip
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start.toPoint())
        self.mouse_move(strip, end.x(), end.y(), Qt.MouseButton.LeftButton)
        strip.grab()  # it can be drawn while dragging
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=end.toPoint())

    def test_sound_line(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()  # 2 s with sound, 2 s without, 3 s with sound
        strip = window.timeline.strip
        wait_for(lambda: ui.previewButton.isEnabled() and len(strip.frames) == 3)
        self.assertFalse(ui.soundButton.isHidden())
        before, whole = window.project_data(), window.merge_options()
        self.click(ui.soundButton)

        def place(index, seconds, level):
            rect = strip.block_rects[index]
            return QPointF(rect.left() + seconds / strip.clips[index].seconds * rect.width(), strip.sound_y(rect, level))
        # 10% at the start, 100% at the end of c, as drawn by the mouse
        self.sound_drag(place(2, 0.02, 100), place(2, 0.02, 10))
        line = window.item_of(c).data(kexvyn_app.SOUND_ROLE)
        self.assertEqual([(round(at, 1), level) for at, level in line], [(0.0, 10), (3.0, 100)])  # the end stays
        self.assertEqual(window.current_key(), c)  # selected, to hear it
        self.sound_drag(place(2, 2.98, 100), place(2, 1.0, 40))  # the first and the last only go up and down
        self.assertEqual([(round(at, 1), level) for at, level in strip.clips[2].sound], [(0.0, 10), (3.0, 40)])
        self.sound_drag(place(2, 2.98, 40), place(2, 2.98, 101))  # close to 100% is 100%
        strip.grab()

        def points():
            return [(round(at, 1), level) for at, level in strip.clips[2].sound]
        self.assertEqual(points(), [(0.0, 10), (3.0, 100)])
        self.assertEqual(strip.clips[0].sound, ())
        # the mouse doesn't move or trim clips now; beside the line a click shows that moment
        self.sound_drag(place(0, 1.0, 180), place(2, 1.0, 180))
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual(points(), [(0.0, 10), (3.0, 100)])
        # a third point, and away with it: right-click. On the line itself the clip's menu opens
        self.sound_drag(place(2, 1.5, 55), place(2, 1.5, 180))
        self.assertEqual(len(points()), 3)
        with patch.object(window, "show_menu") as menu:
            QTest.mouseClick(strip, Qt.MouseButton.RightButton, pos=place(2, *points()[1]).toPoint())
            self.assertEqual((points(), menu.called), ([(0.0, 10), (3.0, 100)], False))
            QTest.mouseClick(strip, Qt.MouseButton.RightButton, pos=place(2, 2.98, 100).toPoint())
            self.assertEqual((points(), menu.call_count), ([(0.0, 10), (3.0, 100)], 1))  # an end point always stays
            QTest.mouseClick(strip, Qt.MouseButton.RightButton, pos=place(2, 1.5, 150).toPoint())
            self.assertEqual(menu.call_count, 2)
        self.click(ui.undoPiecesButton)
        self.assertEqual(len(points()), 3)
        self.click(ui.undoPiecesButton)
        self.assertEqual(points(), [(0.0, 10), (3.0, 100)])
        # a clip dragged back to 100% at both ends is as it was before
        self.sound_drag(place(0, 0.02, 100), place(0, 0.02, 60))
        self.assertTrue(strip.clips[0].sound)
        self.sound_drag(place(0, 0.02, 60), place(0, 0.02, 100))
        self.assertEqual(strip.clips[0].sound, ())
        for _ in range(2):
            self.click(ui.undoPiecesButton)
        # heard while playing: the player follows the line
        ui.fileList.setCurrentItem(window.item_of(c))
        wait_for(lambda: ui.previewButton.isEnabled() and not window.loading)
        heard = []
        self.click(ui.previewButton)
        wait_for(lambda: heard.append(window.audio.volume()) or (window.playing and window.player.position() > 1500))
        window.stop_playback()
        self.assertLess(min(heard), 0.2)
        self.assertGreater(max(heard), 0.45)
        self.assertEqual(heard, sorted(heard))
        # split: both parts keep their place on the line; pages, copies and Image and back too
        window.still_ms = 1500
        window.show_still()
        wait_for(lambda: abs(window.player.position() - 1500) < 80)
        window.split_piece()
        at = strip.clips[2].seconds
        for index, level in ((2, 10 + 90 * at / 3), (3, 100)):
            clip = strip.clips[index]
            self.assertAlmostEqual(sound_line.level_at(clip.sound, clip.seconds), level, delta=1.5)
        self.assertAlmostEqual(sound_line.level_at(strip.clips[3].sound, 0), 10 + 90 * at / 3, delta=1.5)
        split = window.project_data()
        self.click(ui.imagesPageButton)
        self.click(ui.videoPageButton)
        self.assertEqual(window.project_data(), split)
        window.copy_piece(c)
        window.paste_piece()
        self.assertEqual(window.item_of(window.current_key()).data(kexvyn_app.SOUND_ROLE),
                         window.item_of(c).data(kexvyn_app.SOUND_ROLE))
        self.click(ui.undoPiecesButton)
        self.click(ui.undoPiecesButton)
        # kept in a project
        window.projects.set_root(self.dir / "Projects")
        self.save_project("Glide")
        saved = window.project_data()
        self.assertEqual(saved["rows"][2]["sound"], [[0.0, 10], [3.0, 100]])
        self.assertEqual([row for row in saved["rows"] if "sound" not in row], before["rows"][:2])
        folder = window.projects.project.folder
        self.click(ui.clearButton)
        window.projects.open(folder)
        self.assertEqual(window.project_data(), saved)
        wait_for(lambda: window.facts_task is None)
        self.assertFalse(window.projects.unsaved())
        # merged, with plain cuts: c starts at 10% and ends at 100%, and the first clip is as it was
        for key in (a, b):
            window.merge_cuts[(key, {a: b, b: c}[key])] = merging.Cut("Cut", 1.0, 4)
        options = window.merge_options()
        self.assertEqual([name for name, _line in options.sounds], [c])
        self.assertEqual(whole.sounds, ())
        merging.Merger().merge([a, b, c], self.dir / "out.mp4", replace(window.settings(), smooth="Off"), options)
        out = self.dir / "out.mp4"
        full = self.average_level(out, 0.5, 1.5)  # of the first clip, which has no line
        self.assertGreater(full, 500)
        for moment in (0.25, 1.5, 2.75):  # into c, which starts after 4 seconds
            self.assertAlmostEqual(self.average_level(out, 4 + moment - 0.05, 4 + moment + 0.05) / full,
                                   0.1 + 0.9 * moment / 3, delta=0.05)
        # Sound off: the clips can be trimmed again, and only the changed one shows its line
        self.click(ui.soundButton)
        strip.grab()
        self.assertFalse(strip.sounding)
        self.assertEqual(self.boxes, [])

    def test_sound_shortcuts(self):
        """Right-click on a clip: Fade in, Fade out, Set volume… and Reset sound."""
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        strip = window.timeline.strip
        wait_for(lambda: ui.previewButton.isEnabled() and len(strip.frames) == 3)

        def choose(key, text):
            """Pick that line of the clip's menu. False when it is grey."""
            found = []

            def pick(menu, _where=None):
                found.extend(action for action in menu.actions() if action.text() == text)
                found[0].trigger()  # does nothing when grey
                found[0] = found[0].isEnabled()
            with patch.object(window, "show_menu", pick):
                window.clip_menu(key)
            return found[0]

        def points(index=2):
            return [(round(at, 1), level) for at, level in strip.clips[index].sound]
        self.assertFalse(choose(c, "Reset sound"))  # nothing to reset
        self.assertTrue(choose(c, "Fade in"))
        self.assertEqual(points(), [(0.0, 0), (1.0, 100), (3.0, 100)])
        steps = len(window.piece_undo)
        choose(c, "Fade in")  # already there: no change, and nothing more to undo
        self.assertEqual((points(), len(window.piece_undo)), ([(0.0, 0), (1.0, 100), (3.0, 100)], steps))
        choose(c, "Fade out")
        self.assertEqual(points(), [(0.0, 0), (1.0, 100), (2.0, 100), (3.0, 0)])
        self.click(ui.undoPiecesButton)
        self.assertEqual(points(), [(0.0, 0), (1.0, 100), (3.0, 100)])
        # one level for the whole clip; a fade goes to that level. Cancel changes nothing
        with patch.object(kexvyn_app.QInputDialog, "getInt", return_value=(50, True)):
            choose(c, "Set volume…")
        self.assertEqual(points(), [(0.0, 50), (3.0, 50)])
        choose(c, "Fade out")
        self.assertEqual(points(), [(0.0, 50), (2.0, 50), (3.0, 0)])
        with patch.object(kexvyn_app.QInputDialog, "getInt", return_value=(70, False)) as ask:
            choose(c, "Set volume…")
        self.assertEqual((ask.call_args.args[3], points()[0]), (50, (0.0, 50)))
        # a part of a clip: the fade is at that part's own start, and the other clips stay as they are
        ui.fileList.setCurrentItem(window.item_of(c))
        wait_for(lambda: ui.previewButton.isEnabled() and not window.loading)
        window.still_ms = 1500
        window.show_still()
        wait_for(lambda: abs(window.player.position() - 1500) < 80)
        window.split_piece()
        second, first_line = strip.clips[3], strip.clips[2].sound
        half = min(1.0, second.seconds / 2)
        choose(second.path, "Fade in")
        line = sound_line.part(strip.clips[3].sound, second.seconds)[1]
        self.assertEqual(line[0], (0.0, 0))
        self.assertAlmostEqual(line[1][0], half, delta=0.01)
        self.assertEqual(strip.clips[2].sound, first_line)
        self.assertEqual((strip.clips[0].sound, strip.clips[1].sound), ((), ()))
        self.assertTrue(choose(second.path, "Reset sound"))
        self.assertEqual(strip.clips[3].sound, ())
        with patch.object(window, "worker", object()):  # grey while saving
            self.assertFalse(choose(c, "Fade in"))
        self.assertEqual(self.boxes, [])

    def test_volume_is_left_alone_while_a_clip_loads(self):
        """Changing it then could freeze Kexvyn for good on Linux: Qt's sound thread and Python waited for each other."""
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        wait_for(lambda: ui.previewButton.isEnabled())
        window.item_of(b).setData(kexvyn_app.SOUND_ROLE, ((0.0, 30), (3.0, 30)))
        changed = []  # (loading, the volume) at each change
        window.audio.volumeChanged.connect(lambda level: changed.append((window.loading, round(level, 2))))
        with patch.object(window, "set_volume", wraps=window.set_volume) as wanted:
            ui.fileList.setCurrentItem(window.item_of(b))
            self.assertTrue(window.loading)
            self.assertEqual((wanted.call_count, changed), (0, []))
            window.refresh()  # as a change on a tab does
            self.assertEqual(changed, [])
            wait_for(lambda: not window.loading)
        wait_for(lambda: changed)
        self.assertEqual(changed, [(False, 0.3)])  # the clip's own level, once it is ready

    def test_sound_line_levels(self):
        level = sound_line.level_at
        self.assertEqual(level((), 5), 100)
        self.assertEqual([level(((1, 40),), at) for at in (0, 1, 9)], [40, 40, 40])
        jump = ((0, 10), (2, 50), (2, 200), (4, 100))
        self.assertEqual([level(jump, at) for at in (-1, 1, 1.5, 2, 3, 9)], [10, 30, 40, 200, 150, 100])
        self.assertEqual(sound_line.tidy([[3, 50], [1, 900], ["x", 1], [1], None, [float("nan"), 5], [2, True]]), ((1, 200), (3, 50)))
        self.assertEqual(sound_line.tidy("no line"), ())
        # the part of a line inside a clip has a point at each end, and keeps the points outside it
        self.assertEqual(sound_line.part((), 3), ((), ((0.0, 100), (3, 100)), ()))
        self.assertEqual(sound_line.part(((-2, 0), (2, 80), (6, 0)), 4), (((-2, 0),), ((0.0, 40), (2, 80), (4, 40)), ((6, 0),)))
        # fades: they take half of a short clip, keep the line's own level and the rest of the line
        self.assertEqual(sound_line.faded((), 1), ((0.0, 0), (0.5, 100), (1, 100)))
        self.assertEqual(sound_line.faded(((0, 40), (4, 80)), 4, at_end=True), ((0, 40), (3.0, 70), (4, 0)))
        self.assertEqual(sound_line.faded(((-2, 60), (0.5, 60), (3, 60), (9, 60)), 4), ((-2, 60), (0.0, 0), (1.0, 60), (3, 60), (4, 60), (9, 60)))
        # FFmpeg's filter gives the same levels, also for a piece from the middle of the line, and a jump
        ffmpeg("-f", "lavfi", "-i", "sine=duration=5", self.dir / "tone.wav")
        for line in (jump, sound_line.moved(jump, -1), ((-3, 0), (6, 90))):
            ffmpeg("-i", self.dir / "tone.wav", "-af", "aformat=sample_fmts=fltp," + sound_line.audio_filter(line), self.dir / "line.wav")
            full = self.average_level(self.dir / "tone.wav", 1, 4)
            for at in (0.5, 1.5, 2.5, 4.5):
                self.assertAlmostEqual(self.average_level(self.dir / "line.wav", at - 0.05, at + 0.05) / full,
                                       level(line, at) / 100, delta=0.05)

    def test_play_all_plays_the_pieces_in_order(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        self.assertFalse(ui.playAllButton.isHidden())
        wait_for(lambda: ui.previewButton.isEnabled())
        window.item_of(b).setCheckState(Qt.CheckState.Unchecked)  # left out: skipped
        ui.fileList.setCurrentRow(0)
        wait_for(lambda: not window.loading and ui.previewButton.isEnabled())
        played = []
        window.player.sourceChanged.connect(lambda url: url.isLocalFile() and played.append(Path(url.toLocalFile()).name))
        self.click(ui.playAllButton)
        self.assertEqual(ui.playAllButton.toolTip()[:8], "Play all")
        wait_for(lambda: window.playing and ui.fileList.currentRow() == 0)
        wait_for(lambda: window.playing and ui.fileList.currentRow() == 2, 15)
        wait_for(lambda: not window.playing and not window.playing_all, 15)
        self.assertEqual(played, ["c.mp4", "a.mp4"])  # a was open already; at the end the line goes back to it

    def test_play_all_keeps_the_added_audio_in_time(self):
        """A transition lies over two clips. Play all shows a plain cut, and what was heard isn't played once more after it."""
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()  # a and b: 2 s, with the usual transition of 1 s
        self.assertEqual([window.clip_starts[key] for key in (a, b, c)], [0, 1, 2])
        wait_for(lambda: ui.previewButton.isEnabled())
        tone = self.dir / "tone.wav"
        ffmpeg("-f", "lavfi", "-i", "sine=duration=9", tone)
        window.audio_blocks = (audio_track.Block(1, str(tone), 0.0, 0.0, 2.0),)  # as long as the first clip
        places, heard = {a: [], b: [], c: []}, []

        def moved(at):
            if window.playing and not window.loading and at:
                places[window.current_key()].append(at)
                if window.block_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                    heard.append(window.current_key())
        window.player.positionChanged.connect(moved)
        self.click(ui.playAllButton)
        wait_for(lambda: not window.playing_all, 20)
        self.assertEqual(set(heard), {a})
        self.assertLess(min(places[a]), 500)
        for key in (b, c):
            self.assertGreaterEqual(min(places[key]), 990)
            self.assertLess(min(places[key]), 1500)
        # started on a clip itself, or after a plain cut: from its very beginning
        window.pick_transition("Cut")
        for key in (b, c):
            places[key].clear()
        ui.fileList.setCurrentRow(1)
        self.click(ui.playAllButton)
        wait_for(lambda: not window.playing_all, 20)
        self.assertLess(max(min(places[b]), min(places[c])), 500)

    def test_play_all_starts_at_the_line(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        rows, player = window.items(), window.player

        def put(row, seconds=None):
            """Select this clip, and drag the line to a moment in it."""
            ui.fileList.setCurrentRow(row)
            wait_for(lambda: not window.loading and ui.previewButton.isEnabled())
            if seconds is not None:
                window.timeline_clip(window.current_key(), seconds / (3 if row == 2 else 2))

        def start():
            first, at = window.play_all_start([item for item in rows if item.checkState() == Qt.CheckState.Checked])
            return rows.index(first), at and round(at, 1)
        for row, seconds, expected in ((0, None, (0, None)), (1, None, (1, None)), (1, 1.5, (1, 1.5)), (1, 2, (2, None)),
                                       (2, 1, (2, 1.0)), (2, 3, (0, None))):  # at a clip's end: the next; at the very end: the first
            put(row, seconds)
            self.assertEqual(start(), expected, (row, seconds))
        rows[1].setCheckState(Qt.CheckState.Unchecked)
        put(1, 0.5)
        self.assertEqual(start(), (2, None))  # not ticked: the next one that is
        rows[1].setCheckState(Qt.CheckState.Checked)
        # it plays from there, goes on to the next clip, and then the line is back where it was
        put(1, 1.2)
        place, heard = window.still_ms, []
        player.positionChanged.connect(lambda at: window.playing and window.current_key() == b and heard.append(at))
        self.click(ui.playAllButton)
        wait_for(lambda: window.playing and window.current_key() == c, 15)
        self.assertGreater(min(heard), 1000)
        wait_for(lambda: not window.playing_all and window.current_key() == b and not window.loading, 15)
        self.assertEqual((window.still_ms, window.playing), (place, False))
        wait_for(lambda: abs(player.position() - place) < 80)

    def test_merge_keeps_a_large_workflow(self):
        """A ComfyUI workflow can be longer than a whole command may be on Windows (about 32,000 characters)."""
        plain, second = self.clip("plain.mp4", seconds=1), self.clip("second.mp4", seconds=1)
        workflow = json.dumps({"nodes": ["a = b; #c \\ d"] * 6000})
        tags, first = self.dir / "tags.txt", self.dir / "first.mp4"
        escaped = "".join("\\" + c if c in "=;#\\\n" else c for c in workflow)
        tags.write_text(f";FFMETADATA1\ntitle=First\nworkflow={escaped}\n", encoding="utf-8")
        subprocess.run([video.FFMPEG, "-y", "-v", "error", "-i", str(plain), "-i", str(tags), "-map", "0",
                        "-map_metadata", "1", "-c", "copy", "-movflags", "+use_metadata_tags", str(first)], check=True)
        self.assertEqual(video.read_tags(first)["workflow"], workflow)
        self.click(self.ui.mergeIntoOneButton)
        self.add(first, second)
        self.ui.useLogoCheck.setChecked(False)
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 2)
        settings, merged = self.window.settings(), self.dir / "merged.mp4"
        clips = self.window.ticked()
        merging.Merger().merge(clips, merged, settings, self.window.merge_options())
        kept = video.read_tags(merged)
        self.assertEqual((kept["title"], kept["workflow"]), ("First", workflow))
        removed = replace(settings, metadata=replace(settings.metadata, mode="Remove"))
        merging.Merger().merge(clips, merged, removed, self.window.merge_options())
        self.assertNotIn("workflow", video.read_tags(merged))  # Remove still removes it

    def test_preview_with_transitions(self):
        ui, window = self.ui, self.window
        self.merge_clips()
        button, preview = ui.previewTransitionsButton, window.transitions
        self.assertFalse(button.isHidden())
        self.assertNotIn("Merge tab", ui.playAllButton.toolTip())  # that tab is gone
        with patch.object(merge_preview, "LONGEST_SIDE", 320):
            self.click(button)
            player = preview.window
            self.assertTrue(player.isVisible())
            self.assertIn("Making the preview", player.canvas.message)
            wait_for(lambda: preview.ready is not None or preview.task is None, 60)
            first = preview.ready[1]
            info = video.probe(first)
            self.assertEqual((info["width"], info["height"]), (320, 180))  # small, so it is quick
            self.assertAlmostEqual(info["duration"], 5.0, delta=0.1)  # 2 + 2 + 3, less two 1 s fades
            self.assertTrue(info["audio_codec"])
            wait_for(lambda: player.is_playing() and not player.canvas.image.isNull(), 15)  # it plays by itself
            player.close()
            self.assertTrue(player.player.source().isEmpty())  # the file is let go
            self.click(button)  # nothing changed: played again at once, not made again
            self.assertIsNone(preview.task)
            self.assertEqual(preview.ready[1], first)
            window.pick_transition("Cut")  # changed: made again, and the old file goes
            self.click(button)
            self.assertIsNotNone(preview.task)
            wait_for(lambda: preview.task is None, 60)
            self.assertAlmostEqual(video.probe(preview.ready[1])["duration"], 7.0, delta=0.1)
            self.assertFalse(first.exists())
            window.pick_transition("Wipe")
            self.click(button)
            player.close()  # closed while it is being made: cancelled
            self.assertIsNone(preview.task)
            wait_for(lambda: not preview.tasks, 30)
            self.assertIsNone(preview.ready)
        self.assertEqual(self.boxes, [])
        self.assertEqual(self.saved(), [])  # nothing is saved beside the clips
        self.assertFalse((self.dir / "a_logo.mp4").exists())
        for row in (1, 2):
            ui.fileList.item(row).setCheckState(Qt.CheckState.Unchecked)
        self.assertTrue(button.isEnabled())  # one clip too: to hear it with the timeline's audio
        ui.fileList.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(button.isEnabled())
        self.click(ui.saveEachButton)
        self.assertTrue(button.isHidden())  # only with Merge / Edit

    def test_play_handle_and_scissors(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        strip = window.timeline.strip
        wait_for(lambda: ui.previewButton.isEnabled() and strip.playhead is not None)
        handle = strip.handle_rect()
        self.assertFalse(handle.isEmpty())
        self.assertLess(handle.top(), strip.clip_rect(a).top())  # on top of the clip
        # dragged to the middle of a: the preview follows
        middle = strip.clip_rect(a).center()
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=handle.center().toPoint())
        self.mouse_move(strip, middle.x(), handle.center().y(), Qt.MouseButton.LeftButton)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(middle.x()), round(handle.center().y())))
        wait_for(lambda: abs(window.player.position() - 1000) < 80)
        self.assertEqual(len(self.names_in_list()), 3)  # moving it doesn't split
        self.assertAlmostEqual(strip.handle_rect().center().x(), middle.x(), delta=3)
        # the arrow keys move it: a second with Shift, a frame (1/25 s) without
        self.assertTrue(strip.hasFocus())
        QTest.keyClick(strip, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        wait_for(lambda: abs(window.player.position() - window.still_ms) < 30 and window.still_ms < 100)
        QTest.keyClick(strip, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        for _ in range(5):
            QTest.keyClick(strip, Qt.Key.Key_Right)
        self.assertAlmostEqual(window.still_ms, 1200, delta=25)
        wait_for(lambda: abs(window.player.position() - 1200) < 80)
        # it is a play handle: a click plays from there, another stops
        self.assertFalse(strip.cutting or ui.splitButton.isChecked())
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.handle_rect().center().toPoint())
        self.assertTrue(window.playing and strip.playing)
        self.assertGreater(window.player.position(), 1000)  # from the line, not from the start
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.handle_rect().center().toPoint())
        self.assertFalse(window.playing or strip.playing)
        self.assertEqual(len(self.names_in_list()), 3)
        wait_for(lambda: not window.loading and ui.previewButton.isEnabled())
        window.still_ms = 1200
        window.show_still()
        wait_for(lambda: abs(window.player.position() - 1200) < 80)
        # Split on: the handle is scissors, and a click on it splits there
        self.click(ui.splitButton)
        self.assertTrue(ui.splitButton.isChecked() and strip.cutting)
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip.handle_rect().center().toPoint())
        at = window.player.position() / 1000
        self.assertEqual(self.names_in_list()[:2], [f"a.mp4  ·  0.0–{at:.1f} s", f"a.mp4  ·  from {at:.1f} s"])
        self.click(ui.splitButton)  # off again: the play handle
        self.assertFalse(strip.cutting)
        # dragged over a cut into the next clip: that clip is selected, at that moment
        wait_for(lambda: not window.loading and strip.handle_rect().isValid())
        handle = strip.handle_rect()
        target = strip.clip_rect(b).center()
        QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=handle.center().toPoint())
        self.mouse_move(strip, target.x(), handle.center().y(), Qt.MouseButton.LeftButton)
        QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(target.x()), round(handle.center().y())))
        self.assertEqual(window.current_key(), b)
        wait_for(lambda: not window.loading and abs(window.player.position() - 1000) < 80)
        self.assertEqual(len(self.names_in_list()), 4)  # dragging doesn't split

    def test_drag_handle_makes_the_timeline_taller(self):
        ui, window = self.ui, self.window
        ui.resize(1300, 900)
        a, _b, _c = self.merge_clips()
        QTest.qWait(50)
        splitter, strip = ui.previewSplitter, window.timeline.strip
        handle = splitter.handle(1)
        self.assertTrue(handle.isEnabled())
        before_preview, before_block = ui.previewCard.height(), strip.clip_rect(a).height()
        self.assertEqual(before_block, 62)  # as small as they go
        def drag(up):  # the handle follows the mouse on the screen
            middle = handle.rect().center()
            QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=middle)
            to = QPointF(middle.x(), middle.y() - up)
            QApplication.sendEvent(handle, QMouseEvent(QEvent.Type.MouseMove, to, QPointF(handle.mapToGlobal(to.toPoint())),
                                                       Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                                       Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=to.toPoint())
            QTest.qWait(50)
        # dragged 100 px up: a taller timeline with bigger blocks, a smaller preview
        drag(100)
        self.assertAlmostEqual(ui.previewCard.height(), before_preview - 100, delta=4)
        self.assertAlmostEqual(strip.clip_rect(a).height(), before_block + 100, delta=4)
        # no further than the biggest blocks
        drag(500)
        self.assertEqual(strip.clip_rect(a).height(), 180)
        tallest = window.timeline_height
        # Single / Batch: only the control bar, and nothing to drag; back to Merge / Edit: as tall as it was
        self.click(ui.saveEachButton)
        QTest.qWait(50)
        self.assertFalse(handle.isEnabled())
        self.assertEqual(ui.previewSplitter.sizes()[1], ui.controlBar.height())  # the bar right above the footer
        self.assertLessEqual(ui.timelinePane.height(), ui.controlBar.height() + 2)
        self.click(ui.mergeIntoOneButton)
        QTest.qWait(50)
        self.assertEqual(ui.previewSplitter.sizes()[1], tallest)
        # and after a restart
        self.restart()
        self.assertEqual(self.window.timeline_height, tallest)
        self.click(self.ui.mergeIntoOneButton)
        QTest.qWait(50)
        self.assertEqual(self.ui.previewSplitter.sizes()[1], tallest)

    def test_copy_paste_and_delete_pieces(self):
        ui, window = self.ui, self.window
        a, b, c = self.merge_clips()
        strip = window.timeline.strip
        window.set_cut(0, transition="Wipe")  # a.mp4 to b.mp4
        # Ctrl+C on a, Ctrl+V twice: two copies right after it; the Wipe moves on to after the last copy
        ui.fileList.setCurrentRow(0)
        strip.setFocus()
        QTest.keyClick(strip, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(window.copied_piece, (a, None, None))
        QTest.keyClick(strip, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(strip, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.names_in_list(), ["a.mp4", "a.mp4", "a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual(ui.fileList.currentRow(), 2)  # the newest copy is selected
        self.assertEqual([gap.name for gap in strip.gaps], ["Fade", "Fade", "Wipe", "Fade"])
        wait_for(lambda: window.facts_task is None)
        self.assertEqual(ui.mergeSummaryLabel.text(), "5 clips · 0:07 in all · drag them into order")  # 11 s, four fades
        # a split piece is copied with its part of the file
        window.undo_pieces()
        window.undo_pieces()
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual([gap.name for gap in strip.gaps], ["Wipe", "Fade"])
        ui.fileList.setCurrentRow(2)
        window.set_span(ui.fileList.item(2), 1.0, 2.0)
        window.copy_piece()
        ui.fileList.setCurrentRow(0)
        window.paste_piece()
        self.assertEqual(self.names_in_list(), ["a.mp4", "c.mp4  ·  1.0–2.0 s", "b.mp4", "c.mp4  ·  1.0–2.0 s"])
        # Delete on the timeline takes the selected piece off; Ctrl+Z brings it back. The file stays.
        ui.fileList.setCurrentRow(2)
        strip.setFocus()
        QTest.keyClick(strip, Qt.Key.Key_Delete)
        self.assertEqual(self.names_in_list(), ["a.mp4", "c.mp4  ·  1.0–2.0 s", "c.mp4  ·  1.0–2.0 s"])
        self.assertTrue(Path(b).is_file())
        self.assertTrue(ui.undoPiecesButton.isEnabled())
        self.click(ui.undoPiecesButton)
        self.assertEqual(self.names_in_list(), ["a.mp4", "c.mp4  ·  1.0–2.0 s", "b.mp4", "c.mp4  ·  1.0–2.0 s"])
        # the right-click menu does the same
        patcher, _offered = self.choose_in_menu("Delete\tDel")
        with patcher:
            self.right_click(strip.clip_rect(window.key_of(ui.fileList.item(0))))
        self.assertEqual(self.names_in_list(), ["c.mp4  ·  1.0–2.0 s", "b.mp4", "c.mp4  ·  1.0–2.0 s"])
        # with Single / Batch, Ctrl+V doesn't add anything
        self.click(ui.saveEachButton)
        ui.fileList.setFocus()
        QTest.keyClick(ui.fileList, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(ui.fileList.count(), 3)

    def test_save_each_and_merge_share_the_list(self):
        ui = self.ui
        clips = self.merge_clips()
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual(ui.mergeSummaryLabel.text(), "3 clips · 0:05 in all · drag them into order")  # 7 s, two 1 s fades
        # b.mp4 is 360x640, the first 640x360: a ⚠ in its row and a warning under the list
        self.assertEqual([ui.fileList.item(i).data(widgets.WARN_ROLE) for i in range(3)], [None, (360, 640), None])
        self.assertFalse(ui.mergeSizeWarning.isHidden())
        self.assertIn("1 clip isn’t the size of the first (640 × 360)", ui.mergeSizeWarning.text())
        self.assertEqual(ui.mergeNameExample.text(), "Saved as  a_logo.mp4")
        self.assertEqual([clip.name for clip in self.window.timeline.strip.clips], ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual([gap.name for gap in self.window.timeline.strip.gaps], ["Fade", "Fade"])
        # the order: Alt+Down moves the selected clip, and the timeline follows
        ui.fileList.setCurrentRow(0)
        QTest.keyClick(ui.fileList, Qt.Key.Key_Down, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.names_in_list(), ["b.mp4", "a.mp4", "c.mp4"])
        self.assertEqual([clip.name for clip in self.window.timeline.strip.clips], ["b.mp4", "a.mp4", "c.mp4"])
        # a clip dropped on the page is added to it
        self.drop(self.clip("d.mp4"))
        self.assertEqual(self.names_in_list(), ["b.mp4", "a.mp4", "c.mp4", "d.mp4"])
        # Single / Batch keeps the same list, in the same order, and so does coming back
        self.click(ui.saveEachButton)
        self.assertEqual(self.names_in_list(), ["b.mp4", "a.mp4", "c.mp4", "d.mp4"])
        self.assertFalse(self.window.remove_buttons.numbered)
        self.click(ui.imagesPageButton)  # the Image page has a list of its own
        self.assertEqual(self.names_in_list(), [])
        self.click(ui.videoPageButton)
        self.click(ui.mergeIntoOneButton)
        self.assertEqual(self.names_in_list(), ["b.mp4", "a.mp4", "c.mp4", "d.mp4"])
        self.assertEqual([clip.name for clip in self.window.timeline.strip.clips], ["b.mp4", "a.mp4", "c.mp4", "d.mp4"])
        self.assertEqual(len(clips), 3)

    def test_a_clip_of_another_size_gets_a_warning_button(self):
        ui, window = self.ui, self.window
        clips = self.merge_clips()
        delegate = window.remove_buttons
        view = ui.fileList
        box = delegate.warn_rect(view.visualItemRect(view.item(1)))
        menu, offered = self.choose_in_menu("Fill, cut off the edges")
        with menu:
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=box.center())
        self.assertEqual(offered[0][0], "b.mp4 is 360 × 640, the merged video is 640 × 360")
        self.assertIn("Fit, blurred background  (default)", offered[0])
        self.assertEqual(window.clip_fill, {clips[1]: "Fill"})
        self.assertEqual(merging.fill_of(window.merge_options(), clips[1]), "Fill")
        self.assertEqual(view.currentRow(), 0)  # the click didn't select the row, nor untick it
        self.assertEqual(view.item(1).checkState(), Qt.CheckState.Checked)
        # back to the default; and when b.mp4 is first, the others don't match it
        window.set_fill(clips[1], "Blurred")
        self.assertEqual(window.clip_fill, {})
        view.setCurrentRow(1)
        window.move_video(-1)
        self.assertEqual([view.item(i).data(widgets.WARN_ROLE) for i in range(3)], [None, (640, 360), (640, 360)])
        self.assertIn("2 clips aren’t the size of the first (360 × 640)", ui.mergeSizeWarning.text())
        # Single / Batch has no warning
        self.click(ui.saveEachButton)
        self.assertTrue(ui.mergeSizeWarning.isHidden())

    def test_old_merge_page_settings_move_to_the_video_page(self):
        # saved when Merge Clips was a page of its own: its Merge tab settings are kept, its logo isn't
        self.window.shut_down()
        self.ui.close()
        self.state_file.write_text(json.dumps({"size": 30, "merge_name": "x", "merge_page": {
            "size": 70, "merge_name": "joined", "merge_transition": "Wipe", "merge_crossfade": False}}), encoding="utf-8")
        self.open_window()
        ui = self.ui
        self.assertEqual(ui.sizeSlider.value(), 30)
        self.assertEqual(ui.mergeNameEdit.text(), "joined")
        self.assertFalse(ui.mergeCrossfadeCheck.isChecked())
        self.assertEqual(self.window.merge_default.transition, "Wipe")
        self.window.save_state()
        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertNotIn("merge_page", saved)
        self.assertEqual((saved["merge_name"], saved["video_merge"]), ("joined", False))

    def test_each_cut_has_its_own_transition(self):
        ui = self.ui
        a, b, c = self.merge_clips()
        strip = self.window.timeline.strip
        # the cut's name is a dropdown of the transitions
        patcher, offered = self.choose_in_menu("Wipe")
        with patcher:
            self.left_click(strip.gap_parts(0)[0])
        self.assertIn("Seamless cut", offered[0])
        self.assertEqual([gap.name for gap in strip.gaps], ["Wipe", "Fade"])  # the other cut keeps the default
        self.assertEqual(self.window.merge_selected, (a, b))  # and it is the one Try transition makes
        patcher, offered = self.choose_in_menu("Circle")  # from More, in the right-click menu
        with patcher:
            self.right_click(strip.gap_rect(1))
        self.assertEqual([gap.name for gap in strip.gaps], ["Wipe", "Circle"])
        patcher, offered = self.choose_in_menu("0.5 s")
        with patcher:
            self.right_click(strip.gap_rect(1))
        self.assertIn("Length", offered[0])
        self.assertEqual([gap.detail for gap in strip.gaps], ["1.0 s", "0.5 s"])
        self.assertEqual(ui.mergeSummaryLabel.text(), "3 clips · 0:06 in all · drag them into order")  # 7 - 1 - 0.5 = 5.5 s
        # the length under the name is a dropdown too: seconds, or frames for a Seamless cut
        patcher, offered = self.choose_in_menu("2 s")
        with patcher:
            self.left_click(strip.gap_parts(1)[1])
        self.assertEqual(offered[0], ["0.3 s", "0.5 s", "1 s", "1.5 s", "2 s", "3 s"])
        self.assertEqual([gap.detail for gap in strip.gaps], ["1.0 s", "2.0 s"])
        self.assertEqual(self.window.merge_default.transition, "Fade")
        self.window.set_cut(1, transition=merging.SEAMLESS)
        patcher, offered = self.choose_in_menu("8 frames")
        with patcher:
            self.left_click(strip.gap_parts(1)[1])
        self.assertEqual(offered[0], ["2 frames", "4 frames", "6 frames", "8 frames", "12 frames"])
        self.assertEqual([gap.detail for gap in strip.gaps], ["1.0 s", "8 frames"])
        self.window.set_cut(1, transition="Circle")
        self.window.set_cut(1, seconds=2.0)
        self.window.set_cut(0, transition="Cut")  # a plain cut has no length to choose
        self.assertEqual(strip.gaps[0].detail, "")
        patcher, offered = self.choose_in_menu()
        with patcher:
            self.left_click(strip.gap_parts(0)[1])
        self.assertIn("Wipe", offered[0])  # the transitions, not lengths
        self.window.set_cut(0, transition="Wipe")
        # clicking a clip selects it, and no cut
        self.left_click(strip.clip_rect(c))
        self.assertIsNone(self.window.merge_selected)
        self.assertEqual(self.window.current, c)
        # the default changes the cuts that have no choice of their own, "all cuts" resets the rest
        self.window.pick_transition("Fade to black")
        self.assertEqual([gap.name for gap in strip.gaps], ["Wipe", "Circle"])
        self.window.select_cut(0)  # its Wipe, for every cut: from the menu between two clips
        patcher, offered = self.choose_in_menu("Use this for all cuts")
        with patcher:
            self.right_click(strip.gap_rect(0))
        self.assertEqual((self.window.merge_cuts, [gap.name for gap in strip.gaps]), ({}, ["Wipe", "Wipe"]))
        # a cut keeps its transition when the clips are moved, and it is remembered
        self.window.set_cut(0, transition="Slide")
        self.window.move_clip(c, 0)
        self.assertEqual(self.names_in_list(), ["c.mp4", "a.mp4", "b.mp4"])
        self.assertEqual([gap.name for gap in strip.gaps], ["Wipe", "Slide"])
        self.window.save_state()
        self.restart()
        self.assertTrue(self.ui.mergeIntoOneButton.isChecked())  # the Video page opens as it was left
        options = self.window.merge_options()
        self.assertEqual((options.transition, options.cuts), ("Wipe", ((a, b, "Slide", 1.0, 4),)))

    def test_clips_are_dragged_on_the_timeline(self):
        ui = self.ui
        a, b, c = self.merge_clips()
        strip = self.window.timeline.strip

        def drag(path, to):
            start = strip.clip_rect(path).center()
            QTest.mousePress(strip, Qt.MouseButton.LeftButton, pos=start.toPoint())
            for x in (start.x() + 10, to.x()):
                QApplication.sendEvent(strip, QMouseEvent(QEvent.Type.MouseMove, QPointF(x, start.y()), QPointF(x, start.y()),
                                                          Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            QTest.mouseRelease(strip, Qt.MouseButton.LeftButton, pos=QPoint(round(to.x()), round(start.y())))

        drag(a, strip.clip_rect(c).center() + QPointF(20, 0))  # past the last clip
        self.assertEqual(self.names_in_list(), ["b.mp4", "c.mp4", "a.mp4"])
        self.assertEqual([clip.name for clip in strip.clips], ["b.mp4", "c.mp4", "a.mp4"])
        drag(a, strip.clip_rect(b).center() - QPointF(20, 0))  # before the first
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        self.assertEqual(self.window.current, a)
        start = strip.clip_rect(b).center()  # a click is not a drag
        QTest.mouseClick(strip, Qt.MouseButton.LeftButton, pos=start.toPoint())
        self.assertEqual(self.names_in_list(), ["a.mp4", "b.mp4", "c.mp4"])
        patcher, offered = self.choose_in_menu("Copy path")
        with patcher:
            self.right_click(strip.clip_rect(b))
        self.assertEqual(self.copied.pop(), f'"{Path(b)}"')
        # unticked clips are not on the timeline, and a clip menu can leave one out
        patcher, offered = self.choose_in_menu("Leave out of the merge")
        with patcher:
            self.right_click(strip.clip_rect(b))
        self.assertEqual(offered[0], ["Show in folder", "Copy path", "Leave out of the merge", "", "Copy\tCtrl+C", "Paste after\tCtrl+V",
                                      "Delete\tDel",
                                     "", "Fade in", "Fade out", "Set volume…", "Reset sound"])
        self.assertEqual([clip.name for clip in strip.clips], ["a.mp4", "c.mp4"])
        self.assertEqual(ui.fileList.item(1).checkState(), Qt.CheckState.Unchecked)

    def test_merge_into_one_video(self):
        ui = self.ui
        clips = self.merge_clips()
        self.export()
        dst = self.dir / "a_logo.mp4"
        self.assertEqual(self.saved(), [dst, dst, dst])  # every merged clip shows the result
        self.assertTrue(ui.fileList.item(1).toolTip().startswith(f"Merged into {dst}"))
        info = video.probe(dst)
        self.assertEqual((info["width"], info["height"]), (640, 360))  # the first clip's size
        self.assertAlmostEqual(info["duration"], 5.0, delta=0.1)  # 2 + 2 + 3, less two 1 s fades
        self.assertTrue(info["audio_codec"])
        self.assertEqual(info["tags"].get("title"), "First")  # Keep: the first clip's metadata
        self.assertTrue(all(Path(clip).is_file() for clip in clips))
        ui.fileList.item(2).setCheckState(Qt.CheckState.Unchecked)  # no longer what was merged
        self.assertEqual(self.saved(), [])
        self.window.pick_transition("Cut")
        ui.mergeNameEdit.setText("Holiday")
        self.export()
        self.assertEqual(self.saved(), [self.dir / "Holiday.mp4"] * 2)
        self.assertAlmostEqual(video.probe(self.dir / "Holiday.mp4")["duration"], 4.0, delta=0.1)
        ui.mergeNameEdit.setText("a:b")
        self.click(ui.startButton)
        self.assertIn("can't contain", self.boxes.pop())
        ui.mergeNameEdit.setText("")
        for row in (0, 1):  # one clip would be enough; none is not
            ui.fileList.item(row).setCheckState(Qt.CheckState.Unchecked)
        self.click(ui.startButton)
        self.assertEqual(self.boxes.pop(), "Tick at least one clip.")

    def test_merge_clips_of_nearly_the_same_size(self):
        # fitting 416x608 or 608x416 into 540x540 leaves pixels that aren't quite square: they must match the rest
        self.enterContext(patch.object(kexvyn_app.MainWindow, "ask_where_to_merge", lambda _window, _chosen, _s: ""))
        clips = [self.clip("a.mp4", size="540x540"), self.clip("b.mp4", size="416x608"), self.clip("c.mp4", size="608x416")]
        self.click(self.ui.mergeIntoOneButton)
        self.add(*clips)
        self.ui.useLogoCheck.setChecked(False)
        wait_for(lambda: self.window.facts_task is None and len(self.window.clip_facts) == 3)
        for fill in merging.FILLS:
            self.window.set_cut(0, transition="Cut")
            self.window.set_cut(1, transition="Cut")
            for row in (1, 2):
                self.window.set_fill(kexvyn_app.file_of(self.window.key_of(self.ui.fileList.item(row))), fill)
            self.export()
            self.assertEqual(self.boxes, [], fill)
            info = video.probe(self.dir / "a_logo.mp4")
            self.assertEqual((info["width"], info["height"]), (540, 540))
            self.assertAlmostEqual(info["duration"], 6.0, delta=0.1)

    def test_merge_with_a_transition_for_each_cut(self):
        self.merge_clips()
        self.window.set_cut(0, transition="Cut")  # a.mp4 and b.mp4: straight
        self.window.set_cut(1, transition="Circle", seconds=1.0)  # b.mp4 and c.mp4
        self.assertEqual(self.ui.mergeSummaryLabel.text(), "3 clips · 0:06 in all · drag them into order")
        self.export()
        self.assertAlmostEqual(video.probe(self.dir / "a_logo.mp4")["duration"], 6.0, delta=0.1)
        self.window.set_cut(0, transition="Wipe", seconds=0.5)
        self.window.set_cut(1, transition="Cut")
        self.export()
        self.assertAlmostEqual(video.probe(self.dir / "a_logo.mp4")["duration"], 6.5, delta=0.1)

    @unittest.skipUnless(video.RIFE, "RIFE is not there")
    def test_merge_with_seamless_cut_and_a_fade(self):
        self.merge_clips()
        self.window.set_cut(0, transition="Seamless cut", frames=6)  # keeps its length
        self.window.set_cut(1, transition="Fade", seconds=1.0)  # 7 s, less the fade
        self.export()
        self.assertAlmostEqual(video.probe(self.dir / "a_logo.mp4")["duration"], 6.0, delta=0.1)
        self.window.set_cut(1, transition="Seamless cut", frames=6)
        self.export()
        frames = video.ffprobe(self.dir / "a_logo.mp4")["streams"][0]
        self.assertEqual(int(frames.get("nb_frames", 0)), 175)  # 7 s at 25 frames a second: the same length

    def test_merge_asks_where_to_save(self):
        ui = self.ui
        self.merge_clips(ask=True)
        self.assertTrue(ui.outputFolderEdit.isHidden())  # the Save tab's folder is asked for by Merge instead
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        seen = []

        def answer(*buttons, name=None):
            def run(dialog):
                seen.append((dialog.findChild(QPushButton, "lastButton"), dialog.nameEdit.text(),
                             [button.isChecked() for button in (dialog.originalButton, dialog.customButton)]))
                if name is not None:
                    dialog.nameEdit.setText(name)
                for name_ in buttons:
                    dialog.findChild(QPushButton, name_).click()
                return 0
            return patch.object(QDialog, "exec", run)

        with answer("cancelButton"):
            self.click(ui.startButton)
        self.assertIsNone(self.window.worker)
        self.assertFalse((self.dir / "a_logo.mp4").exists())
        self.assertEqual(seen[-1], (None, "a_logo", [True, False]))  # next to the clips; two choices
        with answer("mergeButton"):
            self.export()
        self.assertTrue((self.dir / "a_logo.mp4").is_file())
        with patch.object(kexvyn_app.QFileDialog, "getExistingDirectory", lambda *_args: elsewhere.as_posix()), \
                answer("customButton", "mergeButton"):
            self.export()
        self.assertTrue((elsewhere / "a_logo.mp4").is_file())
        with answer("mergeButton"):  # the chosen folder was remembered
            self.export()
        self.assertEqual(seen[-1][2], [False, True])
        with answer("mergeButton", name="Holiday.mp4"):  # renamed in the popup
            self.export()
        self.assertTrue((elsewhere / "Holiday.mp4").is_file())
        self.assertEqual(ui.mergeNameEdit.text(), "Holiday")  # the Merge tab shows the same name
        with answer("cancelButton"):
            self.click(ui.startButton)
        self.assertEqual(seen[-1][1], "Holiday")
        with answer("mergeButton", name="a:b"):  # not a name Windows allows: the popup stays and says why
            self.click(ui.startButton)
        self.assertIsNone(self.window.worker)
        self.assertIn("can't contain", self.boxes.pop())
        self.assertEqual(ui.mergeNameEdit.text(), "Holiday")
        with answer("mergeButton", name=""):  # empty: the suggested name again
            self.export()
        self.assertEqual(ui.mergeNameEdit.text(), "")
        self.assertTrue((elsewhere / "a_logo.mp4").is_file())
        self.window.save_state()
        self.restart()
        self.assertEqual((self.window.merge_where, Path(self.window.merge_custom_folder)), ("custom", elsewhere))
        self.click(self.ui.saveEachButton)
        self.assertFalse(self.ui.outputFolderEdit.isHidden())

    def test_ffmpeg_errors_show_the_cause_first(self):
        lines = ["[Parsed_xfade_3 @ 01] First input link main timebase do not match the second",
                 "[fc#0 @ 02] Error while filtering: Invalid argument",
                 *[f"[vost#0:0 @ 03] Terminating thread with error: Invalid argument {i}" for i in range(9)]]
        text = video.error_text(lines)
        self.assertTrue(text.startswith("[Parsed_xfade_3 @ 01] First input link"))
        self.assertLess(len(text.splitlines()), 7)
        generic = [f"Terminating thread with error {i}" for i in range(12)]
        self.assertEqual(video.error_text(generic).splitlines(), generic[-8:])  # nothing better to show

    def test_merge_failure_marks_every_clip(self):
        ui = self.ui
        self.merge_clips()
        broken = self.dir / "broken.mp4"
        broken.write_text("not a video")
        self.add(broken)
        with patch.object(kexvyn_app.QMessageBox, "warning") as warned:
            self.export()
        marks = [ui.fileList.item(i).data(widgets.MARK_ROLE)[0] for i in range(ui.fileList.count())]
        self.assertEqual(marks, ["failed"] * 4)
        self.assertEqual(warned.call_count, 1)
        self.assertTrue(warned.call_args.args[2].startswith("The merged video was not saved"))
        self.assertFalse((self.dir / "a_logo.mp4").exists())

    def test_quality_and_smooth_motion_are_separate_choices(self):
        ui = self.ui
        tabs = [ui.settingsTabs.tabText(i).replace("&&", "&") for i in range(ui.settingsTabs.count())
                if ui.settingsTabs.isTabVisible(i)]
        self.assertEqual(tabs, ["Logo", "Text", "Audio", "Color", "Metadata", "Quality & Motion", "Save"])
        self.assertTrue(ui.motionTab.isAncestorOf(ui.qualityHighButton) and ui.motionTab.isAncestorOf(ui.smoothOffButton))
        self.assertTrue(ui.qualityHighButton.isChecked() and ui.smoothOffButton.isChecked())  # one of each to start
        ui.qualityBalancedButton.click()
        for button in (ui.smooth2xButton, ui.smoothOffButton, ui.smooth60Button):
            button.click()  # once took Quality's choice away, and High was used
            self.assertTrue(ui.qualityBalancedButton.isChecked())
        ui.qualityBalancedButton.click()  # the chosen one stays chosen
        self.assertEqual([b.isChecked() for b in self.window.quality_buttons.values()], [False, False, True, False])
        self.assertEqual([b.isChecked() for b in self.window.smooth_buttons.values()], [False, False, False, True])
        s = self.window.settings()
        self.assertEqual((s.crf, s.smooth), (video.QUALITY["Balanced"], "60 fps"))
        self.window.save_state()
        self.restart()
        self.assertTrue(self.ui.qualityBalancedButton.isChecked() and self.ui.smooth60Button.isChecked())

    def test_smooth_motion_choices(self):
        self.assertEqual(video.smooth_rate("Off", 25), 0)
        self.assertEqual(video.smooth_rate("2x", 25), 50)
        self.assertEqual(video.smooth_rate("4x", 30), 120)
        self.assertEqual(video.smooth_rate("60 fps", 24), 60)
        self.assertEqual(video.smooth_rate("60 fps", 60), 0)  # already smooth
        ui = self.ui
        self.assertFalse(ui.smoothSampleButton.isEnabled())
        ui.smooth4xButton.click()
        self.assertEqual(self.window.settings().smooth, "4x")
        self.window.save_state()
        self.restart()
        self.assertTrue(self.ui.smooth4xButton.isChecked())

    def test_smooth_motion_sample(self):
        ui = self.ui
        opened = []
        self.add(self.clip("long.mp4", seconds=5))
        ui.useLogoCheck.setChecked(False)
        self.assertFalse(ui.smoothSampleButton.isEnabled())  # nothing to smooth while Off
        ui.smooth2xButton.click()
        self.assertTrue(ui.smoothSampleButton.isEnabled())
        with patch.object(kexvyn_app.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile())):
            self.click(ui.smoothSampleButton)
            self.assertFalse(ui.smoothSampleButton.isEnabled())
            wait_for(lambda: self.window.sample is None, 600)  # RIFE is slow without a graphics card
        info = video.probe(opened[0])
        self.assertAlmostEqual(info["duration"], 3, delta=0.15)
        self.assertAlmostEqual(info["fps"], 50, delta=0.1)
        self.assertIn("Playing", ui.smoothSampleStatus.text())
        self.assertTrue(ui.smoothSampleButton.isEnabled())

    def release(self, version="99.0.0", good=True):
        """A release on a pretend GitHub, made of local files."""
        setup = self.dir / "Kexvyn-Setup.exe"
        setup.write_bytes(b"installer " * 5000)
        digest = updates.sha256(setup) if good else "0" * 64
        (self.dir / "Kexvyn-Setup.exe.sha256").write_text(f"{digest}  Kexvyn-Setup.exe\n")
        return {"version": version, "name": f"v{version}", "notes": "## New\n\n- A [better](https://example.com) thing",
                "page": "https://github.com/MadJokerAI/Kexvyn/releases/tag/v" + version,
                "installer": setup.as_uri(), "checksum": (self.dir / "Kexvyn-Setup.exe.sha256").as_uri()}

    def small_release(self, version="99.0.0", files=None, good=True, inside=None):
        """The same release with a small update too. files: others than it should have."""
        packed = self.dir / updates.SMALL
        with zipfile.ZipFile(packed, "w") as file:
            for name, text in (files or {"kexvyn/__init__.py": "", "kexvyn/app.py": "new", "kexvyn/ui/a.ui": "å"}).items():
                file.writestr(name, text)
            file.writestr("update.json", json.dumps(inside or {"version": version, "base": kexvyn_app.starter.BASE}))
        digest = updates.sha256(packed) if good else "0" * 64
        (self.dir / f"{updates.SMALL}.sha256").write_text(f"{digest}  {updates.SMALL}\n")
        return self.release(version) | {"small": packed.as_uri(), "small_checksum": (self.dir / f"{updates.SMALL}.sha256").as_uri(),
                                        "small_size": 800_000, "installer_size": 138_324_772}

    def test_small_update_is_unpacked(self):
        place, starter = self.dir / "local" / "updates", kexvyn_app.starter
        with patch.object(starter, "folder", lambda: place):
            self.assertFalse(updates.is_small(self.release()))
            self.assertTrue(updates.is_small(self.small_release()))
            # what is wrong is never used, and nothing is left where the updates are
            wrong = [({"good": False}, "did not match"), ({"files": {"kexvyn/app.py": "", "../out.py": ""}}, "belong"),
                     ({"files": {"kexvyn/app.py": "", "kexvyn/../../out.py": ""}}, "belong"),
                     ({"files": {"other/app.py": ""}}, "belong"), ({"files": {"kexvyn/__init__.py": ""}}, "not the update"),
                     ({"inside": {"version": "98.0.0", "base": starter.BASE}}, "not the update"),
                     ({"inside": {"version": "99.0.0", "base": starter.BASE + 1}}, "not the update")]
            for how, said in wrong:
                with self.assertRaisesRegex(updates.UpdateError, said):
                    updates.download_small(self.small_release(**how))
                self.assertEqual((starter.updates(place), [path.name for path in self.dir.rglob("out.py")]), ([], []))
            # half an update of an earlier try goes
            for name in ("99.0.0", "99.0.0.new", "98.0.0.new"):
                (place / name / "kexvyn").mkdir(parents=True, exist_ok=True)
            (place / "mine.new").mkdir()
            release = self.small_release()
            found = updates.download_small(release)
            self.assertEqual((found, (found / "kexvyn" / "app.py").read_text()), (place / "99.0.0", "new"))
            self.assertEqual(sorted(path.name for path in place.iterdir()), ["99.0.0", "mine.new"])
            self.assertEqual(starter.choose(place, __version__), ("99.0.0", found))
            # it isn't downloaded again, and one that could not start here isn't offered: the whole installer is
            with patch.object(updates, "download_file", side_effect=AssertionError):
                self.assertEqual(updates.download_small(release), found)
            starter.failed(place, "99.0.0")
            self.assertFalse(updates.is_small(release))
        self.assertFalse(updates.is_small(release))  # run from source, or on a Mac or Linux

    def test_small_update_in_the_window(self):
        window, starter, place, quits = self.window, kexvyn_app.starter, self.dir / "updates", []
        with patch.object(starter, "folder", lambda: place), patch.object(updates, "latest", lambda: self.small_release()), \
                patch.object(updates, "can_install", lambda: True), patch.object(starter, "again", False), \
                patch.object(updates, "run_installer", side_effect=AssertionError), \
                patch("kexvyn.update_window.QApplication.quit", lambda: quits.append(starter.again)):
            window.updater.check()
            wait_for(lambda: window.updater.dialog is not None and window.updater.dialog.isVisible())
            update = window.updater.dialog
            self.assertEqual(update.updateVersionLabel.text(), f"You have version {__version__}. The download is 0.8 MB.")
            self.click(update.installButton)
            wait_for(lambda: quits)
            self.assertEqual((quits, [name for name, _folder in starter.updates(place)]), ([True], ["99.0.0"]))
            # it stayed open, as Cancel was picked: it doesn't start again whenever it is closed
            wait_for(lambda: not starter.again)
            # that version failed here: now the whole installer
            starter.failed(place, "99.0.0")
            window.updater.show_release(self.small_release())
            self.assertIn("The download is 138 MB.", update.updateVersionLabel.text())
            self.assertFalse(window.updater.small)

    def test_update_versions_and_checksums(self):
        self.assertTrue(updates.newer("v0.3.10", "0.3.9"))
        self.assertTrue(updates.newer("1.0", "0.9.9"))
        self.assertFalse(updates.newer("0.3.0", "0.3"))
        self.assertFalse(updates.newer("v0.2.99", "0.3.0"))
        self.assertEqual(updates.expected_checksum("A" * 64 + " *Kexvyn-Setup.exe"), "a" * 64)
        self.assertEqual(updates.expected_checksum("b" * 64), "b" * 64)
        with self.assertRaises(updates.UpdateError):
            updates.expected_checksum("c" * 64 + "  something-else.exe")
        answer = {"tag_name": "v0.4.0", "body": "Notes", "html_url": "https://github.com/x",
                  "assets": [{"name": "Kexvyn-Setup.exe", "browser_download_url": "https://dl/setup"},
                             {"name": "Kexvyn-Setup.exe.sha256", "browser_download_url": "https://dl/sum"},
                             {"name": updates.SMALL, "browser_download_url": "https://dl/small", "size": 5},
                             {"name": "Kexvyn-Update-base999.zip", "browser_download_url": "https://dl/other", "size": 6}]}
        with patch.object(updates, "fetch", lambda url: json.dumps(answer).encode()):
            release = updates.latest()
        self.assertEqual((release["version"], release["installer"], release["checksum"]), ("0.4.0", "https://dl/setup", "https://dl/sum"))
        self.assertEqual((release["small"], release["small_size"], release["small_checksum"], release["installer_size"]),
                         ("https://dl/small", 5, None, 0))

        def missing(url):
            raise updates.urllib.error.HTTPError(url, 404, "Not Found", None, None)
        with patch.object(updates, "fetch", missing), self.assertRaisesRegex(updates.UpdateError, "No releases"):
            updates.latest()
        path = updates.download(self.release())
        self.assertEqual(path.read_bytes(), b"installer " * 5000)
        with self.assertRaisesRegex(updates.UpdateError, "did not match"):
            updates.download(self.release(good=False))

    def test_badge_colours_and_sizes(self):
        window = self.window
        window.show_app_settings()
        for kind, name in (("merge", "badge"), ("edit", "editBadge")):
            dialog, page = window.settings_dialog, window.gallery
            part = lambda end: getattr(dialog, name + end)  # noqa: E731
            self.assertEqual(page.badges[kind], gallery_page.BADGE_DEFAULT)
            self.assertFalse(part("DefaultButton").isEnabled())  # already the default
            before = part("Preview").pixmap().toImage()
            middle = range(before.width() // 4, before.width() * 3 // 4)  # it is square
            blue = any(before.pixelColor(x, y).blue() > 200 for x in middle for y in middle)
            self.assertTrue(blue, kind)  # the symbol is drawn, in the K's blue
            with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *_args: QColor("#ff0000")):
                self.click(part("RingButton"))
            with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *_args: QColor()):  # the picker cancelled
                self.click(part("MarkButton"))
            part("SizeCombo").setCurrentIndex(0)
            part("SizeCombo").activated.emit(0)
            self.assertEqual(page.badges[kind], gallery_page.BADGE_DEFAULT | {"ring": "#ff0000", "size": 22})
            self.assertNotEqual(part("Preview").pixmap().toImage(), before)
            self.assertEqual(part("Preview").pixmap().size(), before.size())  # the row doesn't move
            self.assertTrue(part("DefaultButton").isEnabled())
        self.click(window.settings_dialog.badgeDefaultButton)  # each has its own
        self.assertEqual(window.gallery.badges["merge"], gallery_page.BADGE_DEFAULT)
        window.save_state()
        self.restart()
        self.assertEqual(self.window.gallery.badges["merge"], gallery_page.BADGE_DEFAULT)  # remembered
        self.assertEqual(self.window.gallery.badges["edit"], gallery_page.BADGE_DEFAULT | {"ring": "#ff0000", "size": 22})

    def outline(self, view):
        """The rows of a list: a divider as "- its name", an item as its text's first line."""
        rows = [view.item(number) for number in range(view.count())]
        return [f"- {row.data(dividers.DIVIDER_ROLE)}" if dividers.is_divider(row) else row.text().split("\n")[0] for row in rows]

    def gallery_in_groups(self):
        """Animals: 0003 directly in it, 0002 and 0006 in birds, 0004 in birds > Parrots, 0001 and 0005 in Cats."""
        root = self.open_gallery()
        for name, sub, third in (("a", "Cats", ""), ("b", "birds", ""), ("c", "", ""), ("d", "birds", "Parrots"),
                                 ("e", "Cats", ""), ("f", "birds", "")):
            self.gallery_add(self.picture(f"{name}.png"), category="Animals", sub=sub, third=third)
        self.gallery_add(self.picture("g.png"), category="Cars")
        return root

    def test_dividers_in_the_gallery(self):
        ui, window, page, view = self.ui, self.window, self.window.gallery, self.ui.galleryList
        self.gallery_in_groups()
        self.choose_category("Animals")
        plain = ["0001", "0002", "0003", "0004", "0005", "0006"]
        self.assertEqual(self.outline(view), plain)  # off until it is turned on
        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertFalse(dialog.dividersColourButton.isEnabled())
        dialog.dividersCheck.setChecked(True)
        divided = ["0003", "- birds", "0002", "0006", "- birds › Parrots", "0004", "- Cats", "0001", "0005"]
        self.assertEqual(self.outline(view), divided)
        self.assertEqual(ui.galleryCountLabel.text(), "6 files")  # a divider is no file
        self.sort_gallery("Name Z–A")  # within each group
        self.assertEqual(self.outline(view), ["0003", "- birds", "0006", "0002", "- birds › Parrots", "0004", "- Cats", "0005", "0001"])
        self.sort_gallery("Oldest")
        for line, rows in (("All", [*plain, "0007"]), ("Cars", ["0007"]), ("Cats", ["0001", "0005"]), ("Parrots", ["0004"]),
                           ("birds", ["0002", "0006", "- Parrots", "0004"]), ("Animals", divided)):
            self.choose_category(line)
            self.assertEqual(self.outline(view), rows, line)

        # each on a row of its own, as wide as the list, also after the window gets another size
        for width in (1500, 1150):
            ui.resize(width, 900)
            QTest.qWait(150)
            for number, name in enumerate(self.outline(view)):
                if name.startswith("- "):
                    place = view.visualItemRect(view.item(number))
                    self.assertGreater(place.width(), view.viewport().width() - 60)
                    above, below = (view.visualItemRect(view.item(other)) for other in (number - 1, number + 1))
                    self.assertTrue(above.bottom() < place.top() and place.bottom() < below.top(), name)
            self.assertEqual(view.horizontalScrollBar().maximum(), 0)

        # the mouse and the keys: only items are selected
        dividing = view.item(1)
        view.setCurrentRow(0)
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualItemRect(dividing).center())
        QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualItemRect(dividing).center())
        self.assertEqual(page.current()["id"], "0003")
        for key, name in ((Qt.Key.Key_Down, "0002"), (Qt.Key.Key_Down, "0004"), (Qt.Key.Key_Left, "0006"), (Qt.Key.Key_Right, "0004"), (Qt.Key.Key_Down, "0001"),
                          (Qt.Key.Key_Right, "0005"), (Qt.Key.Key_Up, "0006"), (Qt.Key.Key_Home, "0003"), (Qt.Key.Key_End, "0005")):
            QTest.keyClick(view, key)
            self.assertEqual(page.current()["id"], name, key)

        # the colour, seen in the list, and remembered
        with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *_args: QColor("#ff0000")):
            self.click(dialog.dividersColourButton)
        place = view.visualItemRect(view.item(1))
        shot = view.viewport().grab().toImage()
        ratio = shot.devicePixelRatio()
        self.assertEqual(shot.pixelColor(round((place.right() - 30) * ratio), round((place.center().y() + 1) * ratio)).name(), "#ff0000")
        # the name on the left, in the middle or on the right: the line is drawn where the name is not
        def line_at():
            place, shot = view.visualItemRect(view.item(1)), view.viewport().grab().toImage()
            y = round((place.center().y() + 1) * ratio)
            red = lambda x: all(shot.pixelColor(round((x + step) * ratio), y).name() == "#ff0000" for step in range(20))  # noqa: E731
            return red(place.left() + 6), red(place.center().x() - 10), red(place.right() - 30)
        combo = dialog.dividersTextCombo
        self.assertEqual([combo.itemText(row) for row in range(combo.count())], ["Left", "Centered", "Right"])
        for row, lines in ((0, (False, True, True)), (1, (True, False, True)), (2, (True, True, False))):
            combo.setCurrentIndex(row)
            combo.activated.emit(row)
            self.assertEqual(line_at(), lines, combo.currentText())
        window.show_section(dialog.thumbnailsSection)
        QTest.qWait(50)
        sample = dialog.dividersPreview
        self.assertGreaterEqual(sample.width(), sample.pixmap().deviceIndependentSize().width())  # not cut off
        self.click(dialog.dividersDefaultButton)
        self.assertEqual((window.dividers.look, combo.currentText()), (dividers.DEFAULT | {"on": True}, "Left"))
        self.assertFalse(dialog.dividersDefaultButton.isEnabled())
        # the background behind each subcategory, in the empty space at the right. The items' own colours stay
        def behind():
            QTest.qWait(30)
            shot, x = view.viewport().grab().toImage(), round((view.viewport().width() - 12) * ratio)
            return [shot.pixelColor(x, round(view.visualItemRect(view.item(row)).center().y() * ratio)).name() for row in (0, 2, 5, 7)]
        # the four places: in no subcategory, birds, birds > Parrots, Cats
        box = dialog.dividersBackgroundCombo
        self.assertEqual([box.itemText(row) for row in range(box.count())], ["None", "Shaded", "Colored"])
        for mode in ("Dark", "Light"):
            window.pick_theme(mode)
            window.change_dividers(background="none")
            plain, = set(behind())
            box.setCurrentIndex(1)
            box.activated.emit(1)
            first, birds, parrots, cats = behind()
            self.assertEqual((first, parrots, cats), (plain, plain, birds), mode)
            self.assertNotEqual(birds, plain)
            box.setCurrentIndex(2)
            box.activated.emit(2)
            self.assertEqual(behind()[0], plain)
            self.assertEqual(len(set(behind())), 4, mode)
        self.choose_category("Cats")
        QTest.qWait(30)
        shot = view.viewport().grab().toImage()
        self.assertEqual(shot.pixelColor(shot.width() - 12, 60).name(), plain)  # no subcategories in it: no background
        self.choose_category("Animals")
        window.pick_theme("Dark")
        window.change_dividers(on=False)
        self.assertFalse(box.isEnabled())
        chosen = {"on": True, "colour": "#ff0000", "text": "right", "background": "colored"}
        window.change_dividers(**chosen)
        window.save_state()
        self.restart()
        self.assertEqual(self.window.dividers.look, chosen)
        for bad in ({"on": 1, "colour": "no colour", "text": "up", "background": "pink"}, {"text": ["left"], "background": 1}, "broken"):
            self.window.dividers.restore(bad)
        self.assertEqual(self.window.dividers.look, chosen)  # a bad one is left out

    def test_dividers_leave_search_viewer_and_moving_alone(self):
        ui, page, view = self.ui, self.window.gallery, self.ui.galleryList
        root = self.gallery_in_groups()
        self.window.dividers.set_look(on=True)
        self.choose_category("Animals")
        self.assertEqual([item["id"] for item in page.list_items()], ["0003", "0002", "0006", "0004", "0001", "0005"])
        # the viewer goes through the items in the order they are shown, and the list follows it
        opened = []
        with patch.object(page, "open_in_viewer", lambda *found, **_named: opened.append(found) or True):
            view.setCurrentRow(0)
            page.show_in_viewer(page.gallery.media(page.current()))
        paths, _start, kept = opened[0][:3]
        self.assertEqual([Path(path).name for path in paths], ["c.png", "b.png", "f.png", "d.png", "a.png", "e.png"])
        kept.follow(paths[4])
        self.assertEqual(page.current()["id"], "0001")
        # a dragged item leaves for another category: the next item is selected, never a divider
        for item_id, after in (("0004", "0001"), ("0006", "0001"), ("0005", "0001")):
            row = next(row for row in dividers.cards(view) if row.data(gallery_page.ROLE)["id"] == item_id)
            view.setCurrentItem(row)
            page.move_to(row.data(gallery_page.ROLE), ("Cars", "", ""))
            self.assertEqual(page.current()["id"], after)
        self.assertEqual(self.outline(view), ["0003", "- birds", "0002", "- Cats", "0001"])
        # files dropped on a divider are new items, not added to one
        data, taken = QMimeData(), []
        data.setUrls([QUrl.fromLocalFile(str(self.picture("new.png")))])
        with patch.object(page, "add", taken.append), patch.object(page, "add_to", lambda *a: self.fail("added to an item")):
            spot = QPointF(view.visualItemRect(view.item(1)).center())
            page.hold_over(spot.toPoint())
            self.assertFalse(page.item_mark.isVisible())
            page.drag_on_list(QDropEvent(spot, Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
            wait_for(lambda: taken)
        # a title is written into the right row
        QTest.keyClicks(ui.galleryNameEdit, "Tabby")  # for the selected item, 0001
        page.save_text_now()
        self.assertEqual(self.outline(view)[-1], "Tabby · 0001")
        self.assertTrue(all((root / number).is_dir() for number in ("0001", "0002", "0003", "0004", "0005", "0006")))

    def test_the_wheel_stops_at_dividers(self):
        view = QListWidget()
        self.addCleanup(view.deleteLater)
        view.setViewMode(QListWidget.ViewMode.IconMode)
        view.setResizeMode(QListWidget.ResizeMode.Adjust)
        view.setItemDelegate(dividers.DividerDelegate(view, lambda: dividers.DEFAULT))
        view.setSpacing(8)
        for name in ("", "Birds", "Cats"):
            dividers.add(view, name)
            for number in range(6):
                row = QListWidgetItem(f"{name}{number}", view)
                row.setSizeHint(QSize(100, 120))
        view.resize(400, 300)
        view.show()
        QTest.qWait(50)
        wheel = widgets.RowWheel(view)
        bar, seen = view.verticalScrollBar(), []
        while bar.value() < bar.maximum() and len(seen) < 20:
            wheel.step(down=True)
            top = min(view.visualItemRect(view.item(i)).top() for i in range(view.count()) if view.visualItemRect(view.item(i)).top() >= 0)
            seen.append(next(view.item(i).data(dividers.DIVIDER_ROLE) or view.item(i).text() for i in range(view.count())
                             if view.visualItemRect(view.item(i)).top() == top))
        self.assertEqual(seen[:4], ["3", "Birds", "Birds3", "Cats"])
        self.assertLess(len(seen), 20)
        for _notch in range(len(seen)):
            wheel.step(down=False)
        self.assertEqual(bar.value(), 0)

    def test_dividers_on_prompts_projects_and_audio(self):
        ui, window = self.ui, self.window
        places = {"one": ("Animals", "Cats", ""), "two": ("Animals", "", ""), "three": ("Animals", "birds", "Parrots"), "four": ("Cars", "", "")}
        self.merge_clips()
        window.projects.set_root(self.dir / "Projects")
        for name in places:
            self.save_project(name)
            window.projects.forget()
        window.prompts.set_root(self.dir / "Prompts")
        self.click(ui.promptsPageButton)
        for name in places:
            prompt = window.prompts.new()
            prompt.title = name
            prompt.save()
        self.click(ui.projectsPageButton)
        self.click(ui.audioPageButton)
        window.audio_page.set_root(self.dir / "audio")
        with patch.object(window.audio_page, "ask_how", lambda paths: "copy"):
            window.audio_page.add_files([str(self.music(f"{name}.wav")) for name in places])
        window.storyboards.set_root(self.dir / "boards")
        for name in places:
            storyboards.new_storyboard(self.dir / "boards", name, True)
        window.dividers.set_look(on=True)
        for page, button, sort in ((window.prompts, ui.promptsPageButton, "promptsSortCombo"),
                                   (window.projects_page, ui.projectsPageButton, "projectsSortCombo"),
                                   (window.storyboards, ui.storyboardsPageButton, "storyboardsSortCombo"),
                                   (window.audio_page, ui.audioPageButton, "audioSortCombo")):
            with self.subTest(page.NOUN):
                self.click(button)
                view, combo = getattr(page.ui, page.CARDS), getattr(page.ui, sort)
                combo.setCurrentIndex(combo.findData("name"))
                for item in page.listed():
                    name = page.name_of(item)
                    item.place = places[name]
                    item.save()
                page.reread_items()
                page.fill()
                self.assertEqual(self.outline(view), ["four", "one", "three", "two"])  # All
                page.view = page.view_before = "Animals", "", ""
                page.fill()
                self.assertEqual(self.outline(view), ["two", "- birds › Parrots", "three", "- Cats", "one"])
                self.assertFalse(dividers.is_divider(view.currentItem()))
                dividers.select(view, 0)
                names = []
                for direction in (1, 1, 1, -1, -1):  # round the list, forwards and back
                    dividers.step(view, direction)
                    names.append(page.name_of(page.shown_item()))
                self.assertEqual(names, ["three", "one", "two", "one", "three"])
                self.assertEqual(page.name_of(page.shown_item()), "three")
                page.move_item(("Cars", "", ""))
                self.assertEqual(self.outline(view), ["two", "- Cats", "one"])
                self.assertEqual(page.name_of(page.shown_item()), "one")
                window.dividers.set_look(on=False)
                page.fill()
                self.assertEqual(self.outline(view), ["one", "two"])
                window.dividers.set_look(on=True)

    def test_undo_of_a_new_category_on_each_page(self):
        window = self.window
        window.audio_page.set_root(self.dir / "audio")
        window.storyboards.set_root(self.dir / "storyboards")
        window.projects.set_root(self.dir / "projects")
        for page, button in ((window.audio_page, "audioUndoButton"), (window.storyboards, "storyboardUndoButton"),
                             (window.projects_page, "projectUndoButton")):
            names = iter(("Nature", "Rain"))
            with patch.object(page, "ask_name", lambda *_a: next(names)):
                page.new_category()
                page.new_category("Nature")
            self.assertEqual(page.categories, {"Nature": {"Rain": {}}}, button)
            undo = getattr(page.ui, button)
            for left in ({"Nature": {}}, {}):
                self.assertFalse(undo.isHidden(), button)
                undo.click()
                self.assertEqual(page.categories, left, button)
            self.assertTrue(undo.isHidden(), button)
        self.assertEqual(self.boxes, [])

    def test_the_hint_about_dividers_comes_once(self):
        ui, window, page = self.ui, self.window, self.window.gallery
        self.open_gallery()
        shown = []
        for owner in (page, window.prompts, window.projects_page, window.audio_page):
            self.enterContext(patch.object(owner.message, "show", lambda text, seconds=5, _percent=None: shown.append((text, seconds))))
        hints = lambda: [found for found in shown if found[0] == dividers.HINT]  # noqa: E731
        names = iter(("Animals", "Cats", "Birds"))
        with patch.object(page, "ask_name", lambda *_a: next(names)):
            page.new_category()
            self.assertEqual(hints(), [])  # a category is no subcategory
            page.new_category("Animals")
            self.assertEqual(hints(), [(dividers.HINT, 15)])
            page.new_category("Animals")
        self.assertEqual(len(hints()), 1)
        # once in all, not once on each page
        window.audio_page.set_root(self.dir / "audio")
        names = iter(("Nature", "Rain", "Wind"))
        with patch.object(window.audio_page, "ask_name", lambda *_a: next(names)):
            window.audio_page.new_category()
            window.audio_page.new_category("Nature")
            self.assertEqual(len(hints()), 1)
            window.dividers.hinted, window.dividers.look["on"] = False, True
            window.audio_page.new_category("Nature")
            self.assertEqual(len(hints()), 1)  # they are on already
            window.dividers.look["on"] = False
        names = iter(("Snow",))
        with patch.object(window.audio_page, "ask_name", lambda *_a: next(names)):
            window.audio_page.new_category("Nature")
        self.assertEqual(len(hints()), 2)
        window.save_state()
        self.restart()
        self.assertTrue(self.window.dividers.hinted)  # remembered

    def test_thumbnail_frame(self):
        window = self.window
        window.show_app_settings()
        dialog, page = window.settings_dialog, window.gallery
        self.assertEqual(page.frame, {"colour": "#3e88ff", "size": 1})
        self.assertFalse(dialog.frameDefaultButton.isEnabled())
        before = dialog.framePreview.pixmap().toImage()
        with patch.object(kexvyn_app.QColorDialog, "getColor", lambda *_args: QColor("#ff0000")):
            self.click(dialog.frameColourButton)
        dialog.frameSizeCombo.setCurrentIndex(3)
        dialog.frameSizeCombo.activated.emit(3)
        self.assertEqual(page.frame, {"colour": "#ff0000", "size": 3})
        self.assertNotEqual(dialog.framePreview.pixmap().toImage(), before)
        window.save_state()
        self.restart()
        page = self.window.gallery
        self.assertEqual(page.frame, {"colour": "#ff0000", "size": 3})
        page.restore({"gallery_frame_colour": "no colour", "gallery_frame_size": 99})
        self.assertEqual(page.frame, {"colour": "#ff0000", "size": 3})  # a bad one is left out
        # around the thumbnail: the colour just inside the edge, the height as before, nothing when Off
        self.ui.gallerySizeSlider.setValue(100)
        page.gallery = gallery.Gallery(self.dir)
        item = {"id": "0001", "file": "a.png"}
        picture = page.picture(item).toImage()
        ratio = self.ui.devicePixelRatioF()
        self.assertEqual(picture.height(), round(100 * ratio))
        middle = picture.width() // 2
        self.assertEqual(picture.pixelColor(middle, round(ratio) + 1).name(), "#ff0000")
        page.frame["size"] = 0
        self.assertNotEqual(page.picture(item).toImage().pixelColor(middle, round(ratio) + 1).name(), "#ff0000")

    def test_badge_settings_from_0_8_0_and_bad_ones(self):
        page = self.window.gallery
        page.restore({"merge_badge_ring": "#00ff00", "merge_badge_mark": "#112233"})  # all that 0.8.0 saved
        self.assertEqual(page.badges["merge"], {"ring": "#00ff00", "mark": "#112233", "size": 44})
        page.restore({"edit_badge_ring": "no colour", "edit_badge_size": 5000})
        self.assertEqual(page.badges["edit"], gallery_page.BADGE_DEFAULT)

    def test_badges_leave_the_picture_in_sight(self):
        """Both badges together never fill a small thumbnail, whatever their size."""
        page = self.window.gallery
        item = {"merged": True, "edits": [{"path": "a"}] * 12}
        for width, height in ((50, 50), (89, 50), (178, 100), (533, 300)):
            image = QImage(width, height, QImage.Format.Format_RGB32)
            image.fill(QColor("#ffffff"))
            painter = QPainter(image)
            page.draw_badges(painter, item, width, height, 1.0)
            painter.end()
            dark = [(x, y) for x in range(width) for y in range(height) if image.pixelColor(x, y).lightness() < 250]
            self.assertTrue(dark)
            self.assertLess(max(y for _x, y in dark), height * 0.65)
            self.assertGreaterEqual(min(x for x, _y in dark), 0)
            self.assertTrue(all(image.pixelColor(0, y).lightness() > 250 for y in range(height)))  # room on the left

    def test_logo_and_text_light_up_after_edit(self):
        self.open_gallery()
        ui, window, preview = self.ui, self.window, self.ui.preview
        self.gallery_add(self.clip())
        self.gallery_add(self.picture("fox.png"))
        seen = []  # (how strong, is the Logo tab lit, is the Text tab lit)
        preview.glowChanged.connect(lambda strength: seen.append(
            (strength, window.tab_glows["logo"].isVisible(), window.tab_glows["text"].isVisible())))

        def edit(row):
            seen.clear()
            ui.galleryPageButton.click()
            ui.galleryList.setCurrentRow(row)
            self.click(ui.galleryEditButton)

        def lit():
            wait_for(lambda: seen and preview.glowing.state() == preview.glowing.State.Stopped)
            self.assertEqual(max(strength for strength, *_ in seen), 1)
            self.assertEqual((seen[-1], preview.glow), ((0, False, False), 0))  # and gone again
            return tuple(any(lit) for lit in list(zip(*seen))[1:])
        edit(0)
        wait_for(lambda: not preview.frame.isNull())
        QTest.qWait(100)
        self.assertEqual(seen, [])  # nothing is on
        self.add_logo()
        QTest.qWait(50)
        self.assertEqual(seen, [])  # only after Edit
        edit(0)
        self.assertTrue(preview.glow_waits or preview.glowing.state() == preview.glowing.State.Running)
        self.assertEqual(lit(), (True, False))
        seen.clear()
        ui.galleryPageButton.click()
        ui.videoPageButton.click()  # only switching pages
        QTest.qWait(100)
        self.assertEqual(seen, [])
        edit(1)  # the Image page: its own settings, at first the same as the Video page's
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("Demo textbox")
        edit(1)
        self.assertEqual(lit(), (True, True))
        # the frame itself is drawn around the logo
        preview.set_glow(0)
        plain = preview.grab().toImage()
        preview.set_glow(1)
        self.assertNotEqual(preview.grab().toImage(), plain)

    def test_show_in_gallery_after_editing_one_file(self):
        self.open_gallery()
        ui, window = self.ui, self.window
        self.gallery_add(self.clip())
        self.gallery_add(self.picture("fox.png"))
        self.gallery_add(self.picture("owl.png"))
        page, button = window.gallery, ui.showInGalleryButton
        ui.galleryList.setCurrentRow(1)
        self.click(ui.galleryEditButton)
        self.add_logo()
        self.assertTrue(button.isHidden())
        self.save_from_gallery("item")
        self.assertFalse(button.isHidden())
        self.assertIs(ui.pages.currentWidget(), ui.videoPage)  # the setting is off: it stays here
        page.selected = None
        ui.galleryEditedCheck.setChecked(True)
        self.click(button)
        self.assertIs(ui.pages.currentWidget(), ui.galleryPage)
        self.assertEqual(page.current()["id"], "0002")
        self.assertEqual(ui.galleryVersionsList.count(), 2)  # with the new version there
        self.assertFalse(ui.galleryEditedCheck.isChecked())
        # another file selected: the button goes
        ui.galleryList.setCurrentRow(2)
        self.click(ui.galleryEditButton)
        self.assertTrue(button.isHidden())
        # two files: no button, and it never goes to the Gallery by itself
        window.back_to_gallery, window.when_done = True, "folder"
        with patch.object(kexvyn_app, "show_in_folder") as folder:
            for item in window.items():
                item.setCheckState(Qt.CheckState.Checked)
            self.save_from_gallery("item")
            self.assertTrue(button.isHidden())
            self.assertIs(ui.pages.currentWidget(), ui.videoPage)
            self.assertEqual(folder.call_count, 1)
            # one, with the setting on: the Gallery, in place of the folder
            window.items()[0].setCheckState(Qt.CheckState.Unchecked)
            self.save_from_gallery("item")
            self.assertIs(ui.pages.currentWidget(), ui.galleryPage)
            self.assertEqual((page.current()["id"], folder.call_count), ("0003", 1))
            # a save that fails stays where it is
            self.click(ui.imagesPageButton)
            with patch.object(kexvyn_app.images.Exporter, "export", side_effect=RuntimeError("The disk is full.")):
                self.save_from_gallery("item")
            self.assertIs(ui.pages.currentWidget(), ui.videoPage)
            self.assertTrue(button.isHidden())
            self.boxes.clear()
            # gone to another page while it saves: it stays there
            with patch.object(type(window.gallery), "show_item") as shown:
                started = window.start

                def start_and_leave():
                    started()
                    ui.notesPageButton.click()
                with patch.object(self, "click", lambda b: start_and_leave() if b is ui.startButton else b.click()):
                    self.save_from_gallery("item")
                shown.assert_not_called()
            self.assertIs(ui.pages.currentWidget(), window.notes.ui)
        # the setting is remembered
        window.save_state()
        self.restart()
        self.assertTrue(self.window.back_to_gallery)
        self.window.show_app_settings()
        self.assertTrue(self.window.settings_dialog.backToGalleryCheck.isChecked())
        self.window.settings_dialog.backToGalleryCheck.click()
        self.assertFalse(self.window.back_to_gallery)

    def test_update_check_and_install(self):
        ui, window = self.ui, self.window
        ran, quits = [], []
        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertFalse(dialog.checkUpdatesAtStartCheck.isChecked())  # off unless chosen
        with patch.object(updates, "latest", lambda: self.release(__version__)):
            self.click(dialog.checkUpdatesButton)
            wait_for(lambda: "newest" in dialog.updatesStatusLabel.text())
            # the answer comes a moment before its thread has ended, and until then another click does nothing
            wait_for(lambda: not any(task.isRunning() for task in window.updater.tasks))
        with patch.object(updates, "latest", lambda: self.release()), patch.object(updates, "can_install", lambda: True), \
                patch.object(updates, "run_installer", ran.append), \
                patch("kexvyn.update_window.QApplication.quit", lambda: quits.append(1)):
            self.click(dialog.checkUpdatesButton)
            wait_for(lambda: window.updater.dialog is not None and window.updater.dialog.isVisible())
            update = window.updater.dialog
            self.assertIn("99.0.0", update.updateTitleLabel.text())
            self.assertIn("A better thing", update.releaseNotesView.toPlainText())
            window.worker = object()  # saving a video: not now
            self.click(update.installButton)
            self.assertIn("Wait until", update.updateStatusLabel.text())
            window.worker = None
            self.click(update.installButton)
            wait_for(lambda: quits)
        self.assertEqual(ran[0].read_bytes(), b"installer " * 5000)
        self.assertIn("Installing", update.updateStatusLabel.text())
        dialog.checkUpdatesAtStartCheck.click()  # its middle can be past its text
        window.save_state()
        self.assertTrue(json.loads(self.state_file.read_text())["check_updates_at_start"])

    def test_update_from_a_copy_run_from_source(self):
        window = self.window
        opened = []
        with patch.object(updates, "latest", lambda: self.release()), \
                patch("kexvyn.update_window.QDesktopServices.openUrl", lambda url: opened.append(url.toString())):
            window.updater.check()
            wait_for(lambda: window.updater.dialog is not None and window.updater.dialog.isVisible())
            update = window.updater.dialog
            self.assertEqual(update.installButton.text(), "Open release page")
            self.click(update.installButton)
        self.assertIn("/releases/tag/v99.0.0", opened[0])

    def test_about_icons_open_their_pages(self):
        self.click(self.ui.aboutButton)
        about, opened = self.window.about_dialog, []
        self.assertFalse(about.githubIconButton.icon().isNull())
        self.assertFalse(about.supportIconButton.icon().isNull())
        with patch.object(kexvyn_app.QDesktopServices, "openUrl", lambda url: opened.append(url.toString())):
            self.click(about.githubIconButton)
            self.click(about.supportIconButton)
        self.assertEqual(opened, ["https://github.com/MadJokerAI/Kexvyn", "https://buymeacoffee.com/madjokerai"])

    def test_find_on_the_metadata_page(self):
        ui = self.ui
        ui.metadataPageButton.click()
        self.window.read_prompts(str(self.picture("fox.png", prompt=json.dumps(self.GRAPH))))
        wait_for(lambda: ui.copySettingsButton.isEnabled())
        QTest.keySequence(ui, QKeySequence(QKeySequence.StandardKey.Find))
        self.assertFalse(ui.promptFindBar.isHidden())
        self.assertTrue(ui.topSearchButton.isChecked())
        QTest.keyClicks(ui.promptFindEdit, "SAFETENSORS")  # case is ignored
        self.assertEqual(ui.promptFindCount.text(), "Match 1 of 2")
        self.assertEqual(len(ui.promptSettingsView.extraSelections()), 2)
        QTest.keyClick(ui.promptFindEdit, Qt.Key.Key_Return)
        self.assertEqual(ui.promptFindCount.text(), "Match 2 of 2")
        QTest.keyClick(ui.promptFindEdit, Qt.Key.Key_Return)
        self.assertEqual(ui.promptFindCount.text(), "Match 1 of 2")
        QTest.keyClick(ui.promptFindEdit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(ui.promptFindCount.text(), "Match 2 of 2")
        ui.promptFindEdit.setText("fox")
        self.assertEqual(ui.promptFindCount.text(), "Match 1 of 1")
        self.assertEqual(len(ui.positiveView.extraSelections()), 1)
        ui.promptFindEdit.setText("zebra")
        self.assertEqual(ui.promptFindCount.text(), "No matches")
        self.assertTrue(ui.promptFindEdit.property("noMatch"))
        QTest.keyClick(ui.promptFindEdit, Qt.Key.Key_Escape)
        self.assertTrue(ui.promptFindBar.isHidden())
        self.assertFalse(ui.topSearchButton.isChecked())
        self.assertEqual(ui.positiveView.extraSelections(), [])
        self.click(ui.topSearchButton)  # opens it again, with the same words
        self.assertEqual(ui.promptFindEdit.text(), "zebra")
        self.click(ui.topSearchButton)
        self.assertTrue(ui.promptFindBar.isHidden())

    def test_find_in_the_gallery(self):
        ui = self.ui
        self.open_gallery()
        fox = self.picture("fox.png", prompt=json.dumps(self.GRAPH))
        self.gallery_add(fox, self.picture("plain.png"), fox, category="X")
        self.click(ui.topSearchButton)
        self.assertFalse(ui.galleryFindThisButton.isChecked())
        self.assertEqual(ui.galleryFindScopeCombo.currentText(), "All files")
        QTest.keyClicks(ui.galleryFindEdit, "Fox")
        self.assertEqual(self.rows(), ["0001", "0003"])
        self.assertEqual(ui.galleryList.currentItem().text(), "0003")  # still selected, as it matches
        self.assertEqual(ui.galleryFindCount.text(), "Match 2 of 2 · in 2 of 3 items")
        self.assertTrue(ui.galleryPositiveView.extraSelections())  # with its matches marked
        QTest.keyClick(ui.galleryFindEdit, Qt.Key.Key_Return)  # the next match is in the next item, round to the first
        self.assertEqual(ui.galleryList.currentItem().text(), "0001")
        self.assertEqual(ui.galleryFindCount.text(), "Match 1 of 2 · in 2 of 3 items")
        ui.galleryFindEdit.setText("safetensors")  # twice in each of the two items
        current = lambda: (ui.galleryList.currentItem().text(), ui.galleryFindCount.text())  # noqa: E731
        self.assertEqual(current(), ("0001", "Match 1 of 4 · in 2 of 3 items"))
        steps = []
        for _ in range(4):
            QTest.keyClick(ui.galleryFindEdit, Qt.Key.Key_Return)
            steps.append(current())
        self.assertEqual(steps, [("0001", "Match 2 of 4 · in 2 of 3 items"), ("0003", "Match 3 of 4 · in 2 of 3 items"),
                                 ("0003", "Match 4 of 4 · in 2 of 3 items"), ("0001", "Match 1 of 4 · in 2 of 3 items")])
        self.click(ui.galleryFindPreviousButton)  # back round, to the last match of the last item
        self.assertEqual(current(), ("0003", "Match 4 of 4 · in 2 of 3 items"))
        self.click(ui.galleryFindPreviousButton)
        self.assertEqual(current(), ("0003", "Match 3 of 4 · in 2 of 3 items"))
        self.click(ui.galleryFindPreviousButton)
        self.assertEqual(current(), ("0001", "Match 2 of 4 · in 2 of 3 items"))
        self.click(ui.galleryFindNextButton)
        self.assertEqual(current(), ("0003", "Match 3 of 4 · in 2 of 3 items"))
        ui.galleryFindEdit.setText("fox")
        ui.galleryList.setCurrentRow(-1)
        ui.galleryFindEdit.setText("fo")
        ui.galleryFindEdit.setText("fox")
        self.assertEqual(ui.galleryList.currentRow(), 0)  # with nothing selected, the first match is shown
        self.assertEqual(self.tree(), ["All (2)", "X (2)"])
        QApplication.processEvents()
        bar = ui.galleryFindBar
        place = lambda: [w.geometry() for w in (ui.galleryFindEdit, ui.galleryFindPreviousButton,  # noqa: E731
                                                ui.galleryFindCloseButton)]
        before = place()
        shot = os.environ.get("KEXVYN_SHOT")
        if shot:
            bar.grab().save(shot + "-all.png")
        self.click(ui.galleryFindThisButton)
        QApplication.processEvents()
        if shot:
            bar.grab().save(shot + "-this.png")
        self.assertEqual(place(), before)  # nothing moves or changes size
        left = ui.galleryFindIcon.geometry().left()
        right = bar.width() - ui.galleryFindCloseButton.geometry().right() - 1
        self.assertGreater(left, 20)
        self.assertLessEqual(abs(left - right), 2)  # centred
        self.scope("All files")
        ui.galleryFindEdit.setText("1234567890123")  # a seed
        self.assertEqual(self.rows(), ["0001", "0003"])
        ui.galleryFindEdit.setText("plain.png")  # a file name: shown, though nothing in the boxes can be marked
        self.assertEqual(self.rows(), ["0002"])
        self.assertEqual(ui.galleryFindCount.text(), "In 1 of 3 items")
        ui.galleryFindEdit.setText("nothing like this")
        self.assertEqual(self.rows(), [])
        self.assertIn("Nothing matches", ui.galleryEmptyLabel.text())
        ui.galleryFindEdit.setText("fox")
        self.click(ui.galleryFindThisButton)
        self.assertEqual(len(self.rows()), 3)  # This file leaves the list alone
        ui.galleryList.setCurrentRow(0)
        self.assertEqual(ui.galleryFindCount.text(), "Match 1 of 1")
        QTest.keyClick(ui.galleryFindEdit, Qt.Key.Key_Escape)
        self.assertEqual(len(self.rows()), 3)
        self.assertEqual(ui.galleryPositiveView.extraSelections(), [])
        ui.videoPageButton.click()
        QTest.keySequence(ui, QKeySequence(QKeySequence.StandardKey.Find))  # nothing to search on the Video page
        self.assertTrue(ui.galleryFindBar.isHidden() and ui.promptFindBar.isHidden())
        self.assertFalse(ui.topSearchButton.isEnabled())  # grey there
        ui.galleryPageButton.click()
        self.assertTrue(ui.topSearchButton.isEnabled())
        self.assertFalse(ui.topSearchButton.isChecked())
        self.click(ui.topSearchButton)
        ui.metadataPageButton.click()  # changing page ends the search
        self.assertFalse(ui.topSearchButton.isChecked())
        self.assertTrue(ui.galleryFindBar.isHidden())
        ui.galleryPageButton.click()
        self.assertTrue(ui.galleryFindBar.isHidden())
        self.assertFalse(ui.topSearchButton.isChecked())
        self.assertEqual(len(self.rows()), 3)  # and the whole list is back
        # Notes & Ideas has its field already: the cursor goes there
        for button, page, field in ((ui.notesPageButton, self.window.notes, "notesSearchEdit"),):
            with patch.object(type(page), "shown", lambda self: None):  # no question about a folder
                button.click()
            edit = getattr(page.ui, field)
            edit.setText("old words")
            self.click(ui.topSearchButton)
            self.assertIs(QApplication.focusWidget(), edit)
            self.assertEqual(edit.selectedText(), "old words")
            self.assertFalse(ui.topSearchButton.isChecked())
            ui.startButton.setFocus()
            QTest.keySequence(ui, QKeySequence(QKeySequence.StandardKey.Find))
            self.assertIs(QApplication.focusWidget(), edit)

    # ----- Image page
    def photo(self, name="photo.jpg", size=(300, 200), color="#00ff00", **tags):
        """A JPEG with EXIF tags written by ExifTool, e.g. **{"Orientation#": "6"} (stored on its side)."""
        image = QImage(*size, QImage.Format.Format_RGB32)
        image.fill(QColor(color))
        path = self.dir / name
        self.assertTrue(image.save(str(path), quality=95))
        if tags:
            subprocess.run([exiftool.EXIFTOOL, "-q", "-overwrite_original", *(f"-{k}={v}" for k, v in tags.items()),
                            str(path)], check=True, creationflags=video.NO_WINDOW)
        return path

    def tags(self, path, *names):
        done = subprocess.run([exiftool.EXIFTOOL, "-s3", "-f", "-charset", "UTF8", *(f"-{n}" for n in names), str(path)],
                              capture_output=True, encoding="utf-8", creationflags=video.NO_WINDOW)
        return dict(zip(names, done.stdout.splitlines()))

    def open_images(self, *paths):
        self.click(self.ui.imagesPageButton)
        with patch.object(kexvyn_app.QFileDialog, "getOpenFileNames", lambda *a: ([str(p) for p in paths], "")):
            self.click(self.ui.addVideoButton)

    def size_of(self, path):
        info = video.ffprobe(path)["streams"][0]
        return info["width"], info["height"]

    def test_images_page(self):
        ui = self.ui
        self.open_images()
        tabs = [ui.settingsTabs.tabText(i).replace("&&", "&") for i in range(ui.settingsTabs.count())
                if ui.settingsTabs.isTabVisible(i)]
        self.assertEqual(tabs, ["Logo", "Text", "Color", "Metadata", "Format & Size", "Save"])
        self.assertEqual((ui.useLogoCheck.text(), ui.addVideoButton.text()), ("Add logo to images", "+  Add images"))
        self.assertTrue(ui.moveCombo.currentText() == "Still" and ui.movePicker.isHidden())  # a picture can't move
        self.assertTrue(ui.previewButton.isHidden())
        self.click(ui.videoPageButton)
        self.assertEqual((ui.useLogoCheck.text(), ui.addVideoButton.text()), ("Add logo to videos", "+  Add video"))
        self.assertFalse(ui.movePicker.isHidden() or ui.settingsTabs.isTabVisible(ui.settingsTabs.indexOf(ui.imageTab)))

    @unittest.skipUnless(exiftool.EXIFTOOL, "ExifTool is not there")
    def test_images_are_saved_upright_with_logo_and_metadata(self):
        ui = self.ui
        photo = self.photo(**{"Orientation#": "6"}, GPSLatitude="59.3", GPSLatitudeRef="N", Artist="Me",
                           DateTimeOriginal="2026:01:02 03:04:05")
        ai = self.picture("fox.png", prompt=json.dumps(self.GRAPH), workflow=json.dumps(self.WORKFLOW))
        self.open_images(photo, ai)
        self.assertEqual(ui.preview.video_size, (200, 300))  # turned upright, as viewers show it
        self.add_logo()
        self.export()
        saved = self.saved()
        self.assertEqual([p.name for p in saved], ["photo_logo.jpg", "fox_logo.png"])
        self.assertEqual(self.size_of(saved[0]), (200, 300))
        image = QImage(str(saved[0]))
        self.assertEqual(image.size().toTuple(), (200, 300))  # no turning left for viewers to do
        x, y, w, h = video.logo_layer(self.window.settings(), 200, 300).box()
        self.assertGreater(image.pixelColor(x + w // 2, y + h // 2).red(), 200)  # the red logo, bottom right
        self.assertGreater(image.pixelColor(20, 20).green(), 200)
        tags = self.tags(saved[0], "Orientation", "GPSLatitude", "Artist", "DateTimeOriginal")
        self.assertEqual(tags["Orientation"], "Horizontal (normal)")
        self.assertEqual((tags["Artist"], tags["DateTimeOriginal"]), ("Me", "2026:01:02 03:04:05"))
        self.assertNotEqual(tags["GPSLatitude"], "-")
        png = QImage(str(saved[1]))
        self.assertEqual(json.loads(png.text("prompt")), self.GRAPH)  # ComfyUI's prompt and workflow stay
        self.assertEqual(json.loads(png.text("workflow")), self.WORKFLOW)

        # without the location; then everything removed; then replaced
        ui.settingsTabs.setCurrentWidget(ui.metadataTab)
        ui.dropLocationCheck.setChecked(True)
        ui.fileList.item(1).setCheckState(Qt.CheckState.Unchecked)
        self.export()
        tags = self.tags(self.saved()[0], "GPSLatitude", "Artist")
        self.assertEqual(tags, {"GPSLatitude": "-", "Artist": "Me"})
        ui.metadataRemoveButton.click()
        self.export()
        self.assertEqual(self.tags(self.saved()[0], "Artist", "DateTimeOriginal", "Make"),
                         {"Artist": "-", "DateTimeOriginal": "-", "Make": "-"})
        ui.metadataReplaceButton.click()
        ui.metaTitleEdit.setText("Fjäll")
        ui.metaArtistEdit.setText("Åsa")
        ui.metaExtraEdit.setPlainText("Keywords=fox")
        self.export()
        self.assertEqual(self.tags(self.saved()[0], "Title", "XPTitle", "Artist", "Keywords", "DateTimeOriginal", "GPSLatitude"),
                         {"Title": "Fjäll", "XPTitle": "Fjäll", "Artist": "Åsa", "Keywords": "fox",
                          "DateTimeOriginal": "2026:01:02 03:04:05", "GPSLatitude": "-"})

    def test_formats_this_ffmpeg_cant_make_are_greyed_out(self):
        with patch.object(images, "_encoders", " V..... libaom-av1  AV1 "):  # an FFmpeg without WebP
            self.restart()
            ui = self.ui
            self.assertFalse(ui.imageFormatWebpButton.isEnabled())
            self.assertIn("can't save WebP", ui.imageFormatWebpButton.toolTip())
            self.assertTrue(ui.imageFormatAvifButton.isEnabled() and ui.imageFormatJpegButton.isEnabled())

    def test_image_format_size_and_canvas(self):
        ui = self.ui
        big = self.photo("big.jpg", size=(2400, 1200), color="#0000ff")
        self.open_images(big)
        ui.useLogoCheck.setChecked(False)
        ui.imageSizeCombo.setCurrentIndex(images.SIZES.index(1600))
        ui.imageCanvasCombo.setCurrentIndex(list(images.CANVASES).index("4:5"))
        ui.imageFillWhiteButton.click()
        ui.imageFormatPngButton.click()
        ui.imageSharpenLightButton.click()
        self.assertEqual(ui.preview.video_size, (1600, 2000))
        self.export()
        image = QImage(str(self.saved()[0]))
        self.assertEqual((self.saved()[0].name, image.width(), image.height()), ("big_logo.png", 1600, 2000))
        self.assertEqual(image.pixelColor(5, 5).name(), "#ffffff")  # the canvas
        self.assertGreater(image.pixelColor(800, 1000).blue(), 200)  # the picture, in the middle
        ui.imageFillBlurredButton.click()
        ui.imageCanvasCombo.setCurrentIndex(list(images.CANVASES).index("1:1"))
        for button, ext in ((ui.imageFormatJpegButton, ".jpg"), (ui.imageFormatWebpButton, ".webp"),
                            (ui.imageFormatAvifButton, ".avif")):
            if not button.isEnabled():  # this FFmpeg can't make the format
                continue
            button.click()
            self.assertIn(f"photo_logo{ext}", ui.suffixExample.text())
            self.export()
            self.assertTrue(self.saved(), f"{ext} was not saved: {self.window.failures}")
            self.assertEqual(self.saved()[0].suffix, ext)
            self.assertEqual(self.size_of(self.saved()[0]), (1600, 1600))
        sizes = {}
        detail = self.dir / "detail.jpg"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=size=800x600", "-frames:v", "1", "-q:v", "1", detail)
        self.click(ui.clearButton)
        self.open_images(detail)
        ui.imageFormatJpegButton.click()
        for button in (ui.imageQualityHighButton, ui.imageQualitySmallButton):
            button.click()
            self.export()
            sizes[button.text()] = self.saved()[0].stat().st_size
        self.assertLess(sizes["Small file"], sizes["High"])

    def test_images_and_videos_keep_their_own_settings(self):
        ui = self.ui
        clip = self.clip()
        self.add(clip)
        ui.sizeSlider.setValue(33)
        ui.suffixEdit.setText("_v")
        photo = self.photo()
        self.open_images(photo)
        self.assertEqual((ui.sizeSlider.value(), ui.suffixEdit.text()), (33, "_v"))  # started from the Video page's
        self.assertEqual([ui.fileList.item(i).text() for i in range(ui.fileList.count())], ["photo.jpg"])
        ui.sizeSlider.setValue(50)
        ui.suffixEdit.setText("_i")
        ui.imageCanvasCombo.setCurrentIndex(1)
        self.click(ui.videoPageButton)
        self.assertEqual((ui.sizeSlider.value(), ui.suffixEdit.text()), (33, "_v"))
        self.assertEqual([ui.fileList.item(i).text() for i in range(ui.fileList.count())], ["clip.mp4"])
        self.click(ui.imagesPageButton)
        self.assertEqual((ui.sizeSlider.value(), ui.suffixEdit.text()), (50, "_i"))
        self.window.save_state()
        self.restart()
        ui = self.ui
        self.assertEqual((ui.sizeSlider.value(), ui.suffixEdit.text()), (33, "_v"))  # it starts on the Video page
        self.click(ui.imagesPageButton)
        self.assertEqual((ui.sizeSlider.value(), ui.suffixEdit.text(), ui.imageCanvasCombo.currentIndex()), (50, "_i", 1))

    def scope(self, text):
        """Choose in the search's dropdown, as a click would."""
        combo = self.ui.galleryFindScopeCombo
        combo.setCurrentText(text)
        combo.activated.emit(combo.currentIndex())

    def test_gallery_search_looks_in_every_category(self):
        ui = self.ui
        self.open_gallery()
        fox = self.picture("fox.png", prompt=json.dumps(self.GRAPH))
        self.gallery_add(fox, category="A")
        self.gallery_add(self.picture("plain.png"), category="B")
        self.gallery_add(self.clip("fox clip.mp4"), category="B")
        tree = ui.galleryTree
        tree.setCurrentItem(tree.findItems("A (1)", Qt.MatchFlag.MatchExactly)[0])
        self.assertEqual(self.rows(), ["0001"])
        self.click(ui.topSearchButton)
        QTest.keyClicks(ui.galleryFindEdit, "fox")
        self.assertEqual([row.split(" ")[0] for row in self.rows()], ["0001", "0003"])  # from both categories
        self.assertEqual(self.tree(), ["All (2)", "A (1)", "B (1)"])
        self.assertEqual(tree.currentItem().text(0), "All (2)")
        self.assertIn("in 2 of 3 items", ui.galleryFindCount.text())
        self.assertFalse(ui.galleryImagesCheck.isEnabled())  # the dropdown chooses while searching
        self.assertTrue(ui.galleryFindScopeCombo.property("active"))
        self.scope("Images")
        self.assertEqual(self.rows(), ["0001"])
        self.assertIn("in 1 of 2 images", ui.galleryFindCount.text())
        shot = os.environ.get("KEXVYN_SHOT")
        if shot:
            QApplication.processEvents()
            ui.galleryFindBar.grab().save(shot + "-images.png")
        self.scope("Videos")
        self.assertEqual([row.split(" ")[0] for row in self.rows()], ["0003"])
        self.assertEqual(ui.galleryFindCount.text(), "In 1 of 1 video")
        ui.galleryFindEdit.setText("plain")
        self.assertEqual(self.rows(), [])
        self.assertIn("No videos match", ui.galleryEmptyLabel.text())
        ui.galleryFindEdit.setText("fox")
        self.click(ui.galleryFindThisButton)  # searches the shown item; back in category A
        self.assertFalse(ui.galleryFindScopeCombo.property("active"))
        self.assertEqual(self.rows(), ["0001"])
        self.assertTrue(ui.galleryImagesCheck.isEnabled())
        self.scope("All files")  # the dropdown turns This file off
        self.assertFalse(ui.galleryFindThisButton.isChecked())
        self.assertTrue(ui.galleryFindScopeCombo.property("active"))
        self.assertEqual(len(self.rows()), 2)
        tree.setCurrentItem(tree.findItems("B (1)", Qt.MatchFlag.MatchExactly)[0])  # narrows the matches
        self.assertEqual([row.split(" ")[0] for row in self.rows()], ["0003"])
        QTest.keyClick(ui.galleryFindEdit, Qt.Key.Key_Escape)  # closing goes back to where the search began
        self.assertEqual(tree.currentItem().text(0), "A (1)")
        self.assertEqual(self.rows(), ["0001"])


if __name__ == "__main__":
    unittest.main()
