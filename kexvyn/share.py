"""Share: a clean copy of a picture or clip, without the prompt, the workflow or other hidden data.

Nothing is encoded again, so the copy looks and sounds exactly like the original:
- PNG: a PNG file is a row of blocks ("chunks"). Only the ones that draw the picture are copied.
  ComfyUI keeps its workflow in text blocks, which are left out.
- JPEG, WebP and GIF: ExifTool removes every tag, except which way up the picture is and its colour profile.
- Clips: FFmpeg copies the picture and sound as they are into a new file, without the tags.

clean_copy() does the work. ShareCopy shows the Share menu and runs the choice in the background:
- Save a copy...: asks where to save, and under which name.
- Copy: the copy is made in a temporary folder and put on the clipboard, to paste with Ctrl+V. It has to stay there
  for as long as somebody may paste it, also after Kexvyn is closed, so it is cleared away a day later.
- E-mail... and the user's own websites (websites.py): the same as Copy, then a new e-mail or the website is opened,
  to paste into. Kexvyn uploads nothing itself.
With "Keep the prompt and workflow" ticked, the copy is exactly the same file, with everything in it.
With "With a thumbnail" ticked (in the Gallery), a window first makes a thumbnail picture (thumbnail.py), and it goes
together with the copy: beside it, or on the clipboard with it.
"""
import os
import shutil
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path

from PySide6.QtCore import QMimeData, QObject, QPoint, QStandardPaths, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QCheckBox, QFileDialog, QMenu, QMessageBox, QWidgetAction

from . import menus, thumbnail, video, websites
from .gallery import free_path, in_a_gallery, is_video
from .gallery_page import Task
from .images import png_chunks
from .video import NO_WINDOW
from .widgets import over

ENDING = "_share"
COPIES = Path(tempfile.gettempdir()) / "Kexvyn copies"  # the files on the clipboard
DAY = 24 * 60 * 60  # seconds
# the PNG blocks that draw the picture: size, colours, transparency, pixels, and the frames of a moving PNG
PNG_PICTURE = (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"iCCP", b"cICP", b"sBIT",
               b"bKGD", b"pHYs", b"mDCV", b"cLLI", b"acTL", b"fcTL", b"fdAT")


def copy_name(path):
    """fox.png -> fox_share.png"""
    path = Path(path)
    return f"{path.stem}{ENDING}{path.suffix}"


def clean_copy(src, target, keep=False):
    """Make the clean copy and return its path. Raises OSError or RuntimeError.
    keep: with the prompt, the workflow and everything else in it, so the same file."""
    src, target = Path(src), Path(target)
    if target.exists() and target.samefile(src):
        raise ValueError("The copy can't replace the original. Give it another name.")
    part = target.with_name(f"{target.stem}.kexvyn-part{target.suffix}")  # gets its real name when it is finished
    try:
        if keep:
            shutil.copyfile(src, part)
        elif is_video(src):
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


def clipboard_folder():
    """A new, empty folder for the files to put on the clipboard. Those from more than a day ago are cleared away."""
    COPIES.mkdir(parents=True, exist_ok=True)
    for old in COPIES.iterdir():
        try:
            if time.time() - old.stat().st_mtime > DAY:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass  # in use: next time
    return Path(tempfile.mkdtemp(dir=COPIES))


class ShareCopy(QObject):
    """Behind the Share buttons on the Feed, in the viewer and in the Gallery."""
    changed = Signal()  # another folder was used: worth remembering

    def __init__(self, ui):
        super().__init__(ui)
        self.ui = ui
        self.folder = ""  # where the last copies went: the next window opens there
        self.tasks = []
        self.keep = False  # Keep the prompt and workflow: off each time Kexvyn starts, so it is never left on by mistake
        self.menu = None
        self.thumbnail = False  # With a thumbnail: remembered
        self.thumbnail_kind = "PNG"  # or "JPEG": as it was saved last
        self.thumbnail_settings = {}  # what ThumbnailWindow.ask() gives to remember: its text, layout and logo
        self.logo_slots = lambda: [""] * 5  # the Logo tab's five logos, and how to change them: app.py sets both
        self.set_logo_slots = lambda slots: None
        self.websites = []  # the user's own, changed in Settings (Sharing)

    def show_menu(self, button, find_files, report, thumbnails=False):
        """The Share menu under its button. find_files() gives the files once something is chosen (the viewer may have to
        save an edited picture first). report(text, state) is told how it goes: "saving" or "copying", then "saved",
        "copied" or "failed". thumbnails: whether the menu offers a thumbnail with the copy."""
        self.menu = menu = QMenu(button)
        menu.aboutToHide.connect(menu.deleteLater)
        self.fill_menu(menu, button.window(), find_files, report, thumbnails)
        menus.dress(menu)
        menu.popup(button.mapToGlobal(QPoint(0, button.height() + 2)))

    def fill_menu(self, menu, window, find_files, report, thumbnails=False):
        """Put the rows of the Share menu in this menu: the button's own, or the one inside a right-click menu."""
        menu.setToolTipsVisible(True)
        save = menu.addAction("Save a copy…", lambda: self.save(find_files(), report, thumbnails and self.thumbnail))
        save.setToolTip("Choose where to save it")
        copy = menu.addAction("Copy", lambda: self.copy(find_files(), report, (), thumbnails and self.thumbnail))
        copy.setToolTip("Then press Ctrl+V in Discord, a chat, an e-mail or a folder")
        send = "Opens it in your browser. Paste the copy there with Ctrl+V"
        mail = menu.addAction("E-mail…", lambda: self.send(find_files, report, ["mailto:"], thumbnails and self.thumbnail))
        mail.setToolTip("Opens a new e-mail. Paste the copy into it with Ctrl+V")
        menu.addSeparator()
        for site in self.websites:
            row = menu.addAction(site["name"].replace("&", "&&"),  # a single & would only underline a letter
                                 lambda a=site["address"]: self.send(find_files, report, [a], thumbnails and self.thumbnail))
            row.setToolTip(f"{send}\n{site['address']}")
            row.setProperty("icon_name", "globe")  # also when its name is that of another menu's row
        if len(self.websites) > 1:
            every = [site["address"] for site in self.websites]
            menu.addAction("Open all", lambda: self.send(find_files, report, every, thumbnails and self.thumbnail)).setToolTip(send)
        if not self.websites:
            add = menu.addAction("Add a website…", lambda: self.add_website(window))
            add.setToolTip("A site you share on, to open from this menu")
        menu.addSeparator()
        self.add_tick(menu, "Keep the prompt and workflow", self.keep, self.set_keep,
                      "Off: the copy has no prompt, workflow or other hidden data.\n"
                      "On: the copy is exactly the same file, with everything in it.")
        if thumbnails:
            self.add_tick(menu, "With a thumbnail", self.thumbnail, self.set_thumbnail,
                          "On: first choose a thumbnail picture, which is saved or copied together with the file.\n"
                          "Off: only the file.")

    @staticmethod
    def add_tick(menu, text, on, changed, hint):
        tick = QCheckBox(text)  # a real tick box, so the menu stays open when it is clicked
        tick.setToolTip(hint)
        tick.setChecked(on)
        tick.toggled.connect(changed)
        row = QWidgetAction(menu)
        row.setDefaultWidget(tick)
        menu.addAction(row)

    def send(self, find_files, report, addresses, with_thumbnail=False):
        """E-mail... and the websites: copy the files, then open these addresses to paste them into."""
        self.copy(find_files(), report, addresses, with_thumbnail)

    def add_website(self, window):
        site = websites.ask(window)
        if site:
            self.set_websites(self.websites + [site])

    def set_websites(self, sites):
        self.websites = sites
        self.changed.emit()

    def set_keep(self, on):
        self.keep = on

    def set_thumbnail(self, on):
        self.thumbnail = on
        self.changed.emit()

    def ask_thumbnail(self, path):
        """The thumbnail window: (picture, "PNG" or "JPEG"), or None when the user cancels. It belongs to Kexvyn's window
        and not to the active one: that may be something small that goes away, and takes this window with it."""
        answer = thumbnail.ThumbnailWindow(over(self.ui), path, self.thumbnail_kind, slots=self.logo_slots(),
                                           **self.thumbnail_settings).ask()
        if not answer:
            return None
        image, self.thumbnail_kind, self.thumbnail_settings, slots = answer
        self.set_logo_slots(slots)
        self.changed.emit()
        return image, self.thumbnail_kind

    def ask_where(self, paths, window):
        """Where the copies go, as (file, copy) pairs; none when the user cancels.
        One file: the Save as window, with its name to change. Several: a folder, and each gets its own name."""
        start = self.folder if Path(self.folder or "?").is_dir() else \
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        if len(paths) > 1:
            folder = QFileDialog.getExistingDirectory(window, f"Save {len(paths)} {self.kind(True)} in", start)
            return [(path, Path(folder) / copy_name(path)) for path in paths] if folder else []
        source = Path(paths[0])
        typed, _kind = QFileDialog.getSaveFileName(window, f"Save a {self.kind()} as", str(free_path(start, copy_name(source))),
                                                   f"{source.suffix[1:].upper()} file (*{source.suffix})")
        if not typed:
            return []
        target = Path(typed)
        if target.suffix.lower() != source.suffix.lower():  # the copy is the same kind of file as the original
            target = free_path(target.parent, target.name + source.suffix)
        return [(paths[0], target)]

    def kind(self, many=False):
        return ("" if self.keep else "clean ") + ("copies" if many else "copy")

    def save(self, paths, report, with_thumbnail=False):
        """Save a copy...: ask where, and make the copies there. The thumbnail is chosen first: Cancel there stops it all."""
        if not paths:
            return
        window = QApplication.activeWindow() or over(self.ui)
        made = self.ask_thumbnail(paths[0]) if with_thumbnail else None
        if with_thumbnail and not made:
            return
        pairs = self.ask_where(list(paths), window)
        if not pairs:
            return
        if in_a_gallery(pairs[0][1]):  # beside an item's own file, the gallery could take it for the item
            QMessageBox.warning(window, "Share", "This folder belongs to an item in a gallery. Choose another folder.")
            return
        self.start(pairs, report, "saved", thumb=made)

    def copy(self, paths, report, then_open=(), with_thumbnail=False):
        """Copy: make the copies in a temporary folder and put them on the clipboard. then_open: addresses to open
        once they are there."""
        if not paths:
            return
        made = self.ask_thumbnail(paths[0]) if with_thumbnail else None
        if with_thumbnail and not made:
            return
        try:
            folder = clipboard_folder()
        except OSError as exc:
            QMessageBox.warning(QApplication.activeWindow() or over(self.ui), "Share", f"The copy could not be made:\n\n{exc}")
            return
        self.start([(path, folder / copy_name(path)) for path in paths], report, "copied", then_open, made)

    def start(self, pairs, report, how, then_open=(), thumb=None):
        """Make the copies in the background. how: "saved" or "copied". thumb: the thumbnail to put beside the copy, as
        (picture, "PNG" or "JPEG")."""
        keep = self.keep  # as it was when this was chosen

        def work():
            made, failed = [], []
            for path, target in pairs:
                try:
                    made.append(clean_copy(path, target if len(pairs) == 1 else free_path(target.parent, target.name), keep))
                except PermissionError:
                    failed.append(f"{Path(path).name}: not allowed to save in {target.parent}. Choose another folder.")
                except (OSError, RuntimeError, ValueError) as exc:
                    failed.append(f"{Path(path).name}: {exc}")
            extra = []
            if thumb and made:
                image, kind = thumb
                target = free_path(made[0].parent, f"{made[0].stem}_thumbnail{thumbnail.KINDS[kind]}")  # never overwrites
                try:
                    thumbnail.save(image, target, kind)
                    extra.append(target)
                except OSError as exc:
                    failed.append(f"{target.name}: {exc}")
            return made, failed, extra

        report(f"Making a {self.kind()}…" if len(pairs) == 1 else f"Making {len(pairs)} {self.kind(True)}…",
               "saving" if how == "saved" else "copying")
        task = Task(work, self)
        self.tasks = [known for known in self.tasks if not known.isFinished()] + [task]
        task.done.connect(lambda done: self.finished(done, report, how, keep, then_open))
        task.start()

    def finished(self, task, report, how, keep, then_open=()):
        made, failed, extra = task.result or ([], [task.error], [])
        what = made[0].name if len(made) == 1 else f"{len(made)} {'copies' if keep else 'clean copies'}"
        what += " and its thumbnail" if extra else ""
        with_it = "with its prompt and workflow" if keep else "without hidden data"
        if not made:
            text = "No copy was made."
        elif how == "saved":
            self.folder = str(made[0].parent)  # only a folder that worked is remembered
            self.changed.emit()
            where = made[0].parent.name or str(made[0].parent)
            text = f"Saved {what} in {where}" + (f", {with_it}." if len(made) == 1 else ".")
        else:
            files = QMimeData()
            files.setUrls([QUrl.fromLocalFile(str(path)) for path in made + extra])
            QApplication.clipboard().setMimeData(files)
            text = f"Copied {what}" + (f", {with_it}" if len(made) == 1 else "") + ". Paste with Ctrl+V."
        report(text, "failed" if failed else how)
        if made:
            for address in then_open:
                QDesktopServices.openUrl(QUrl(address))
        if failed:
            QMessageBox.warning(QApplication.activeWindow() or over(self.ui), "Share",
                                "No copy could be made of:\n\n" + "\n".join(failed[:10]))

    def shut_down(self):
        for task in self.tasks:
            task.wait()
