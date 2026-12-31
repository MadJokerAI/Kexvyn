"""Kexvyn --self-test FILE: checks a packaged app from the inside, and writes what it found to FILE.

Code that runs from source can still fail once packaged, when a plugin or a file was left out.
"""
import ast
import importlib
import json
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QPoint
from PySide6.QtGui import QColor, QImage, QImageReader
from PySide6.QtWidgets import QApplication

import starter

from . import __version__, comfy, exiftool, images, video
from .app import MainWindow
from .gallery import THUMBS, Gallery
from .merge import MergeOptions, Merger
from .widgets import MARK_ROLE


def saved(ui):
    """The files the last Start saved, from the marks in the list."""
    marks = [ui.fileList.item(i).data(MARK_ROLE) for i in range(ui.fileList.count())]
    return [mark[1] for mark in marks if mark and mark[0] == "saved"]


def wait_for(condition, what, seconds=60):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise TimeoutError(what)
        QApplication.processEvents()
        time.sleep(0.01)


def run(report):
    lines = [f"Kexvyn {__version__}, packaged: {getattr(sys, 'frozen', False)}{', a small update' if starter.running else ''}",
             f"FFmpeg: {video.FFMPEG}",
             f"FFprobe: {video.FFPROBE}", f"ExifTool: {exiftool.EXIFTOOL}", f"RIFE: {video.RIFE}"]

    def say(line):  # written at once, so a step that hangs can be told from one that failed
        lines.append(line)
        Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory(prefix="kexvyn-test-", ignore_cleanup_errors=True) as folder:
            check(Path(folder), say)
        lines.append("ALL OK")
    except Exception:  # noqa: BLE001  the report is the only way to see it
        lines.append(traceback.format_exc())
    Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if lines[-1] == "ALL OK" else 1


def modules():
    """Every module Kexvyn's own files use, with what they take from it, also those only loaded when they are needed. An installed program has just
    the ones its own version used, so a small update may ask for one that isn't there."""
    found = {}
    for path in Path(__file__).parent.glob("*.py"):
        for part in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(part, ast.Import):
                for name in part.names:
                    found.setdefault(name.name, set())
            elif isinstance(part, ast.ImportFrom) and not part.level:
                found.setdefault(part.module, set()).update(name.name for name in part.names)
    return found


def check(folder, say):
    if starter.running:
        for name, parts in modules().items():
            module = importlib.import_module(name)
            for part in parts:
                if not hasattr(module, part):  # a module of its own, such as ctypes.wintypes
                    importlib.import_module(f"{name}.{part}")
        say("modules: ok")
    formats = {bytes(name).decode() for name in QImageReader.supportedImageFormats()}
    missing = {"png", "jpg", "webp", "gif", "bmp", "ico"} - formats
    assert not missing, f"picture formats missing: {missing}"
    say("picture formats: ok")
    # the build runs this off-screen, so check that the plugin for real windows came along too
    native = {"win32": "qwindows", "darwin": "qcocoa"}.get(sys.platform, "qxcb")
    platforms = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms"
    assert any(platforms.glob(f"{native}.*")) or any(platforms.glob(f"lib{native}.*")), f"{native} is missing"
    say("window plugin: ok")

    clip = folder / "clip.mp4"
    subprocess.run([video.FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=#206020:s=640x360:d=2:r=25",
                    "-f", "lavfi", "-i", "sine=d=2", "-c:a", "aac", "-metadata", "title=Old", str(clip)],
                   check=True, stdin=subprocess.DEVNULL, capture_output=True, creationflags=video.NO_WINDOW)
    logo = QImage(200, 100, QImage.Format.Format_ARGB32)
    logo.fill(QColor("#ff0000"))
    logo.setText("prompt", json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red box"}}}))
    logo.save(str(folder / "logo.png"))

    window = MainWindow(folder / "state.json")
    ui = window.ui
    try:
        assert not ui.windowIcon().isNull(), "no window icon"
        ui.show()
        window.audio.setMuted(True)
        window.add_paths([str(clip)])
        wait_for(lambda: ui.preview.frame is not None and not ui.preview.frame.isNull(), "no picture in the preview")
        ui.previewButton.click()
        wait_for(lambda: window.player.position() > 500, "the preview does not play")
        ui.previewButton.click()
        say("preview: ok")

        assert window.set_logo(str(folder / "logo.png")), "the logo could not be opened"
        ui.useLogoCheck.setChecked(True)
        ui.useTextCheck.setChecked(True)
        ui.captionEdit.setPlainText("Hello")
        ui.metadataRemoveButton.click()
        ui.startButton.click()
        wait_for(lambda: window.worker is None, "the export did not finish")
        assert len(saved(ui)) == 1, f"nothing was saved: {ui.statusLabel.text()}"
        output, = [path for path in folder.glob("*.mp4") if path != clip]
        info = video.probe(output)
        assert (info["width"], info["height"], info["audio_codec"], info["tags"]) == (640, 360, "aac", {}), info
        subprocess.run([video.FFMPEG, "-v", "error", "-i", str(output), "-frames:v", "1", str(folder / "frame.png")],
                       check=True, stdin=subprocess.DEVNULL, capture_output=True, creationflags=video.NO_WINDOW)
        x, y, w, h = video.logo_layer(window.settings(), 640, 360).box()
        color = QImage(str(folder / "frame.png")).pixelColor(QPoint(int(x + w / 2), int(y + h / 2)))
        assert color.red() > 180, f"no logo in the export: {color.name()}"
        say("export: ok")

        assert comfy.read(folder / "logo.png")[0] == "a red box", "the prompt could not be read"
        (folder / "gallery").mkdir()
        gallery = Gallery(folder / "gallery")
        item = gallery.add(clip, "Test")
        assert all((gallery.root / item / name).is_file() for name in THUMBS), "thumbnails are missing"
        window.gallery.gallery = gallery
        ui.galleryPageButton.click()
        wait_for(lambda: ui.galleryList.count() == 1 and not window.gallery.waiting, "the gallery is empty")
        say("prompts and gallery: ok")

        exporter = video.Exporter()
        exporter.export(clip, folder / "smooth.mp4", video.Settings(use_logo=False, smooth="2x"))
        info = video.probe(folder / "smooth.mp4")
        assert abs(info["fps"] - 50) < 0.1 and abs(info["duration"] - 2) < 0.15, info
        say(f"smooth motion: ok, with {exporter.engine}")

        merger = Merger()
        merger.merge([clip, folder / "smooth.mp4"], folder / "merged.mp4", video.Settings(use_logo=False),
                    MergeOptions(transition="Fade", seconds=1.0))
        info = video.probe(folder / "merged.mp4")
        assert abs(info["duration"] - 3) < 0.15 and info["audio_codec"], info
        say("merge: ok")

        if exiftool.EXIFTOOL:
            named = folder / "klipp å.mp4"
            named.write_bytes(clip.read_bytes())
            text = exiftool.read_all(named)
            assert "klipp å.mp4" in text and "Title" in text and "Old" in text, text[:500]
            say("ExifTool: ok")

        # pictures: turned upright, every format, the logo on top, the metadata kept
        photo = QImage(300, 200, QImage.Format.Format_RGB32)
        photo.fill(QColor("#00ff00"))
        photo.save(str(folder / "photo.jpg"), quality=95)
        if exiftool.EXIFTOOL:
            subprocess.run([exiftool.EXIFTOOL, "-q", "-overwrite_original", "-Orientation#=6", "-Artist=Me",
                            str(folder / "photo.jpg")], check=True, capture_output=True, creationflags=video.NO_WINDOW)
        ui.imagesPageButton.click()
        window.add_paths([str(folder / "photo.jpg")])
        ui.metadataKeepButton.click()
        missing = [fmt for fmt in images.ENCODERS if not images.can_save(fmt)]
        # the program as built must make every format; FFmpeg from elsewhere may lack some
        assert not (missing and getattr(sys, "frozen", False)), f"this FFmpeg can't save {missing}"
        for button, ext in ((ui.imageFormatJpegButton, ".jpg"), (ui.imageFormatWebpButton, ".webp"),
                            (ui.imageFormatAvifButton, ".avif"), (ui.imageFormatPngButton, ".png")):
            if not button.isEnabled():
                continue
            button.click()
            ui.startButton.click()
            wait_for(lambda: window.worker is None, f"the {ext} picture was not saved")
            picture = folder / f"photo_logo{ext}"
            assert saved(ui) == [str(picture)] and picture.is_file(), f"no {ext} picture: {window.failures}"
            stream = video.ffprobe(picture)["streams"][0]
            upright = (200, 300) if exiftool.EXIFTOOL else (300, 200)
            assert (stream["width"], stream["height"]) == upright, (ext, stream["width"], stream["height"])
        picture = QImage(str(folder / "photo_logo.png"))
        x, y, w, h = video.logo_layer(window.settings(), picture.width(), picture.height()).box()
        assert picture.pixelColor(QPoint(x + w // 2, y + h // 2)).red() > 180, "no logo on the picture"
        if exiftool.EXIFTOOL and images.can_save("AVIF"):
            text = exiftool.read_all(folder / "photo_logo.avif")
            assert "Artist" in text and "Me" in text, text[:500]
        say("pictures: ok" + (f" (without {', '.join(missing)}: not in this FFmpeg)" if missing else ""))
    finally:
        window.shut_down()
        ui.close()
