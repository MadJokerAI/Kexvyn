"""Share copy: a clean copy of a picture or clip, without the prompt, the workflow or other hidden data.

Nothing is encoded again, so the copy looks and sounds exactly like the original:
- PNG: a PNG file is a row of blocks ("chunks"). Only the ones that draw the picture are copied.
  ComfyUI keeps its workflow in text blocks, which are left out.
- JPEG, WebP and GIF: ExifTool removes every tag, except which way up the picture is and its colour profile.
- Clips: FFmpeg copies the picture and sound as they are into a new file, without the tags.

clean_copy() does the work. ShareCopy asks for the folder the first time and runs it in the background.
"""
import os
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from . import video
from .gallery import free_path, inside_a_gallery, is_video
from .gallery_page import Task
from .images import png_chunks
from .video import NO_WINDOW

ENDING = "_share"
# the PNG blocks that draw the picture: size, colours, transparency, pixels, and the frames of a moving PNG
PNG_PICTURE = (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"sBIT",
               b"bKGD", b"pHYs", b"mDCV", b"cLLI", b"acTL", b"fcTL", b"fdAT")


def clean_copy(src, folder):
    """Make the clean copy in folder and return its path. Never overwrites. Raises OSError or RuntimeError."""
    src = Path(src)
    target = free_path(folder, f"{src.stem}{ENDING}{src.suffix}")
    part = target.with_name(f"{target.stem}.kexvyn-part{target.suffix}")  # gets its real name when it is finished
    try:
        if is_video(src):
            clean_clip(src, part)
        elif src.suffix.lower() == ".png":
            clean_png(src, part)
        else:
            shutil.copyfile(src, part)
            if src.suffix.lower() != ".bmp":  # a BMP has no room for hidden data
                clean_with_exiftool(part)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return target


def clean_png(src, dst):
    data = src.read_bytes()
    chunks = png_chunks(data) if data.startswith(b"\x89PNG") else []
    if not chunks or not any(kind == b"IEND" for kind, _body in chunks):
        raise RuntimeError("This isn't a complete PNG picture.")
    with open(dst, "wb") as file:
        file.write(data[:8])
        for kind, body in chunks:
            if kind in PNG_PICTURE:
                file.write(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body)))
            if kind == b"IEND":
                break  # whatever comes after the picture's end isn't part of it


def clean_with_exiftool(path):
    from .exiftool import EXIFTOOL  # read when needed: tests may point it elsewhere

    if not EXIFTOOL:
        raise RuntimeError("Cleaning this kind of picture needs ExifTool, which was not found.")
    wanted = ["-all=", "--icc_profile:all", "-tagsFromFile", "@", "-Orientation#", "-overwrite_original", "-m", str(path)]
    run([EXIFTOOL, "-charset", "filename=UTF8", "-@", "-"], "ExifTool", "\n".join(wanted) + "\n")


def clean_clip(src, dst):
    streams = video.ffprobe(src)["streams"]
    codec = next((stream.get("codec_name") for stream in streams if stream.get("codec_type") == "video"), "")
    # x264 writes its settings into the H.264 picture stream: left out. What can remain is only the name of the
    # program that encoded the sound or an HEVC picture; taking that out would mean encoding again.
    notes = ["-bsf:v", "filter_units=remove_types=6"] if codec == "h264" else []
    run([video.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-map", "0:V:0", "-map", "0:a?",  # the picture and the sound; no cover pictures, subtitles or data
         "-c", "copy", "-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1",
         "-map_chapters", "-1", "-fflags", "+bitexact",  # bitexact: FFmpeg adds no note about itself
         *notes, *(["-movflags", "+faststart"] if dst.suffix.lower() in (".mp4", ".mov", ".m4v") else []), str(dst)], "FFmpeg")


def run(command, what, text=None):
    done = subprocess.run(command, input=text if text is not None else "", capture_output=True, text=True,
                          encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if done.returncode != 0:
        said = (done.stderr.strip() or done.stdout.strip()).splitlines()
        raise RuntimeError("\n".join(said[-6:]) or f"{what} stopped with code {done.returncode}")


class ShareCopy(QObject):
    """Behind the Share copy buttons on the Feed, in the viewer and in the Gallery."""
    changed = Signal()  # the folder was chosen: worth remembering

    def __init__(self, ui):
        super().__init__(ui)
        self.ui = ui
        self.folder = ""  # where the copies go
        self.tasks = []

    def choose_folder(self, parent=None):
        """The folder picker. True when a folder was chosen."""
        folder = QFileDialog.getExistingDirectory(parent or self.ui, "Choose the folder for your Share copies",
                                                  self.folder or str(Path.home()))
        if not folder:
            return False
        if inside_a_gallery(folder):  # the gallery would take the copies for files of its own
            QMessageBox.warning(parent or self.ui, "Share copy", "Choose a folder outside the gallery folder.")
            return False
        self.folder = str(Path(folder))
        self.changed.emit()
        return True

    def start(self, paths, report):
        """Make clean copies of these files. report(text, state) is told how it goes: "busy", then "done" or "failed"."""
        window = QApplication.activeWindow() or self.ui
        if not Path(self.folder or "?").is_dir() and not self.choose_folder(window):
            return
        paths, folder = list(paths), self.folder

        def work():
            made, failed = [], []
            for path in paths:
                try:
                    made.append(clean_copy(path, folder))
                except (OSError, RuntimeError, ValueError) as exc:
                    failed.append(f"{Path(path).name}: {exc}")
            return made, failed

        report("Making a clean copy…" if len(paths) == 1 else f"Making {len(paths)} clean copies…", "busy")
        task = Task(work, self)
        self.tasks = [known for known in self.tasks if not known.isFinished()] + [task]
        task.done.connect(lambda done: self.finished(done, report))
        task.start()

    def finished(self, task, report):
        made, failed = task.result or ([], [task.error])
        where = Path(made[0]).parent.name if made else ""
        text = (f"Saved {made[0].name} in {where}, without hidden data." if len(made) == 1 else
                f"Saved {len(made)} clean copies in {where}." if made else "No copy was made.")
        report(text, "failed" if failed else "done")
        if failed:
            QMessageBox.warning(QApplication.activeWindow() or self.ui, "Share copy",
                                "No clean copy could be made of:\n\n" + "\n".join(failed[:10]))

    def shut_down(self):
        for task in self.tasks:
            task.wait()
