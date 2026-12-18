"""Share copy: a clean copy of a picture or clip, without the prompt, the workflow or other hidden data.

Nothing is encoded again, so the copy looks and sounds exactly like the original:
- PNG: a PNG file is a row of blocks ("chunks"). Only the ones that draw the picture are copied.
  ComfyUI keeps its workflow in text blocks, which are left out.
- JPEG, WebP and GIF: ExifTool removes every tag, except which way up the picture is and its colour profile.
- Clips: FFmpeg copies the picture and sound as they are into a new file, without the tags.

clean_copy() does the work. ShareCopy asks where to save (and under which name) and runs it in the background.
"""
import os
import shutil
import struct
import subprocess
import zlib
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from . import video
from .gallery import free_path, in_a_gallery, is_video
from .gallery_page import Task
from .images import png_chunks
from .video import NO_WINDOW

ENDING = "_share"
# the PNG blocks that draw the picture: size, colours, transparency, pixels, and the frames of a moving PNG
PNG_PICTURE = (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"sBIT",
               b"bKGD", b"pHYs", b"mDCV", b"cLLI", b"acTL", b"fcTL", b"fdAT")


def copy_name(path):
    """fox.png -> fox_share.png"""
    path = Path(path)
    return f"{path.stem}{ENDING}{path.suffix}"


def clean_copy(src, target):
    """Make the clean copy and return its path. Raises OSError or RuntimeError."""
    src, target = Path(src), Path(target)
    if target.exists() and target.samefile(src):
        raise ValueError("The copy can't replace the original. Give it another name.")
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
    changed = Signal()  # another folder was used: worth remembering

    def __init__(self, ui):
        super().__init__(ui)
        self.ui = ui
        self.folder = ""  # where the last copies went: the next window opens there
        self.tasks = []

    def ask_where(self, paths, window):
        """Where the copies go, as (file, copy) pairs; none when the user cancels.
        One file: the Save as window, with its name to change. Several: a folder, and each gets its own name."""
        start = self.folder if Path(self.folder or "?").is_dir() else \
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        if len(paths) > 1:
            folder = QFileDialog.getExistingDirectory(window, f"Save {len(paths)} clean copies in", start)
            return [(path, Path(folder) / copy_name(path)) for path in paths] if folder else []
        source = Path(paths[0])
        typed, _kind = QFileDialog.getSaveFileName(window, "Save a clean copy as", str(free_path(start, copy_name(source))),
                                                   f"{source.suffix[1:].upper()} file (*{source.suffix})")
        if not typed:
            return []
        target = Path(typed)
        if target.suffix.lower() != source.suffix.lower():  # the copy is the same kind of file as the original
            target = free_path(target.parent, target.name + source.suffix)
        return [(paths[0], target)]

    def start(self, paths, report):
        """Make clean copies of these files. report(text, state) is told how it goes: "busy", then "done" or "failed"."""
        window = QApplication.activeWindow() or self.ui
        pairs = self.ask_where(list(paths), window)
        if not pairs:
            return
        if in_a_gallery(pairs[0][1]):  # beside an item's own file, the gallery could take it for the item
            QMessageBox.warning(window, "Share copy", "This folder belongs to an item in a gallery. Choose another folder.")
            return

        def work():
            made, failed = [], []
            for path, target in pairs:
                try:
                    made.append(clean_copy(path, target if len(pairs) == 1 else free_path(target.parent, target.name)))
                except PermissionError:
                    failed.append(f"{Path(path).name}: not allowed to save in {target.parent}. Choose another folder.")
                except (OSError, RuntimeError, ValueError) as exc:
                    failed.append(f"{Path(path).name}: {exc}")
            return made, failed

        report("Making a clean copy…" if len(pairs) == 1 else f"Making {len(pairs)} clean copies…", "busy")
        task = Task(work, self)
        self.tasks = [known for known in self.tasks if not known.isFinished()] + [task]
        task.done.connect(lambda done: self.finished(done, report))
        task.start()

    def finished(self, task, report):
        made, failed = task.result or ([], [task.error])
        if made:  # only a folder that worked is remembered
            self.folder = str(made[0].parent)
            self.changed.emit()
        where = (made[0].parent.name or str(made[0].parent)) if made else ""
        text = (f"Saved {made[0].name} in {where}, without hidden data." if len(made) == 1 else
                f"Saved {len(made)} clean copies in {where}." if made else "No copy was made.")
        report(text, "failed" if failed else "done")
        if failed:
            QMessageBox.warning(QApplication.activeWindow() or self.ui, "Share copy",
                                "No clean copy could be made of:\n\n" + "\n".join(failed[:10]))

    def shut_down(self):
        for task in self.tasks:
            task.wait()
