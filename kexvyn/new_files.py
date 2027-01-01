"""The Feed's notifications: a sound, a message from the computer, or both, when new files come into a folder.

Each watched folder has its own choice (Choice), made in notify_window.py. Only the folders with notifications on are
looked at here, also while another page is shown or Kexvyn is minimized: the Feed itself only looks while it is in view.

How a file is noticed:
- The first time a folder is looked at, everything in it is known already, so old files never notify.
- When the folder changes, it is read again in the background. What isn't known yet is new.
- A new file is often still being written. It waits until it has stopped growing (and for an MP4, until its table of
  contents is there), so the sound comes when it is finished.
- Files that come together are told together, with one sound.
"""
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QSystemTrayIcon

from . import sounds
from .gallery import is_video
from .gallery_page import Task

ICON_FILE = Path(__file__).resolve().parent / "assets" / "app.ico"
LOOK_PAUSE = 700  # ms to wait after a change before reading the folders: files often arrive in a burst
RETRY = 30_000  # ms: a folder that isn't there, such as an unplugged drive, is looked for this often
QUIET_PICTURE, QUIET_CLIP = 1.0, 3.0  # seconds a file must have stayed the same to be finished
HOLD = 10.0  # seconds finished files wait, at most, for others in the same folder that are still being written
GAP = 5.0  # seconds between two notifications of the same folder, at least
GIVE_UP = 600.0  # seconds: a file that stays unfinished this long, such as a broken clip, is left out
MOST_WATCHED = 300  # subfolders watched for changes, at most: the newest ones


@dataclass
class Choice:
    """What one folder does when new files come."""
    on: bool = False
    sound: str = "chime"  # one of sounds.NOTICES, an own sound's file name, or sounds.OFF
    volume: int = 60  # percent
    message: bool = True


def read_choice(data):
    """A Choice from the settings file, with the usual value for what is missing or damaged."""
    choice = Choice()
    for name, usual in asdict(choice).items():
        value = data.get(name) if isinstance(data, dict) else None
        if type(value) is type(usual):
            setattr(choice, name, value)
    choice.volume = max(1, min(100, choice.volume))
    return choice


def is_whole(path):
    """Whether this file can be read, and if it's an MP4 or MOV, has its table of contents ("moov"). That is written last,
    so without it the clip is still being made. Only the parts' sizes are read, so it is quick for a large clip too."""
    try:
        with open(path, "rb") as file:
            if Path(path).suffix.lower() not in (".mp4", ".mov", ".m4v"):
                return True
            end, at = os.fstat(file.fileno()).st_size, 0
            while at + 8 <= end:
                file.seek(at)
                head = file.read(16)
                size, kind = int.from_bytes(head[:4], "big"), head[4:8]
                if kind == b"moov":
                    return size >= 8 and at + size <= end
                if size == 1:  # a part of over 4 GB has its size after its name
                    size = int.from_bytes(head[8:16], "big")
                if size < 8:  # 0: the rest of the file
                    return False
                at += size
    except OSError:  # gone, or held by the program that writes it
        pass
    return False


def say_files(paths, name):
    """(title, text) of the message about these new files in the folder called name."""
    name = name if len(name) <= 30 else name[:29] + "…"
    title = f"{len(paths)} new files in {name}" if len(paths) > 1 else f"New {'clip' if is_video(paths[0]) else 'picture'} in {name}"
    text = "\n".join(Path(path).name[:60] for path in paths[:3])
    return title, text + (f"\nand {len(paths) - 3} more" if len(paths) > 3 else "")


@dataclass
class Waiting:
    """A new file that may still be being written."""
    path: str
    folder: str
    state: tuple  # its time and size when last looked at
    since: float  # since when it is like that


class NewFiles(QObject):
    openWanted = Signal(str)  # the message was clicked: show this folder in the Feed. "": only Kexvyn

    def __init__(self, feed, scan):
        """scan: the Feed's function that finds the files in folders."""
        super().__init__(feed)
        self.feed, self.scan = feed, scan
        self.choices = {}  # a watched folder -> its Choice
        self.sounds_folder = None  # where the user's own sounds are kept: set by app.py
        self.sound = sounds.Notice(self)
        self.started = self.closing = False
        self.known = {}  # a folder -> the files seen in it
        self.waiting = {}  # a file -> its Waiting
        self.ready = {}  # a folder -> (when the first was finished, the finished files to tell about)
        self.told = {}  # a folder -> when it last notified
        self.task, self.once_more, self.turn = None, False, 0
        self.icon, self.message_folder = None, ""
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _folder: self.look_timer.start())
        self.look_timer = QTimer(self, singleShot=True, interval=LOOK_PAUSE)
        self.look_timer.timeout.connect(self.look)
        self.retry_timer = QTimer(self, singleShot=True, interval=RETRY)
        self.retry_timer.timeout.connect(self.look)
        self.wait_timer = QTimer(self, interval=500)  # runs only while there are files to wait for or tell about
        self.wait_timer.timeout.connect(self.check_waiting)

    # ----- what each folder does
    def choice(self, folder):
        return self.choices.get(folder) or Choice()

    def save(self):
        return {folder: asdict(choice) for folder, choice in self.choices.items()}

    def restore(self, data):
        if isinstance(data, dict):
            self.choices = {folder: read_choice(choice) for folder, choice in data.items() if folder in self.feed.folders}

    def set_choice(self, folder, choice):
        self.choices[folder] = choice
        self.refresh()

    def tip(self, folder):
        """What the folder's tip in the Feed says about it, "" when it has no notifications."""
        choice = self.choice(folder)
        if not choice.on:
            return ""
        sound = sounds.name_of(choice.sound) if choice.sound != sounds.OFF else ""
        return "Notifies about new files: " + " and ".join(filter(None, (sound, "message" if choice.message else "")))

    # ----- looking for new files
    def start(self):
        """Kexvyn's own window is shown. (Not when only the viewer was opened from outside.)"""
        if not self.started:
            self.started = True
            self.refresh()

    def folders_on(self):
        return [folder for folder in self.feed.folders if self.choice(folder).on] if self.started and not self.closing else []

    def refresh(self, again=()):
        """The folders or their choices changed. again: folders to start over with, as other files are looked at now."""
        self.turn += 1  # a look that is going on now is about the old choices
        on = self.folders_on()
        gone = {folder for folder in self.known if folder not in on} | set(again)
        for folder in gone:
            self.known.pop(folder, None)
            self.ready.pop(folder, None)
        self.waiting = {key: file for key, file in self.waiting.items() if file.folder not in gone}
        if not on and self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.show_icon(any(self.choice(folder).message for folder in on))
        self.look()

    def look(self):
        """Read the folders in the background."""
        folders, alone, turn = self.folders_on(), list(self.feed.alone), self.turn
        if not folders:
            return
        if self.task is not None:
            self.once_more = True
            return

        def work():
            there = [folder for folder in folders if os.path.isdir(folder)]
            files, inside = self.scan(there, alone=alone)
            if len(inside) > MOST_WATCHED:
                inside = sorted(inside, key=lambda folder: os.path.getmtime(folder) if os.path.isdir(folder) else 0, reverse=True)
            # one that went away meanwhile wasn't read: else all its files would be new when it is back
            return turn, [folder for folder in there if os.path.isdir(folder)], files, inside[:MOST_WATCHED]
        self.task = Task(work, self)
        self.task.done.connect(self.looked)
        self.task.start()

    def looked(self, task):
        task.wait()
        task.deleteLater()
        self.task = None
        once_more, self.once_more = self.once_more, False
        if self.closing:
            return
        if task.error or task.result[0] != self.turn:  # the choices changed meanwhile
            self.look_timer.start()
            return
        _turn, there, files, inside = task.result
        found = {folder: {} for folder in there}
        for path, folder, changed, size in files:
            if folder in found:
                found[folder][self.feed.key(path)] = Waiting(path, folder, (changed, size), time.monotonic())
        # a file in a folder inside another one is told about once: by the folder nearest to it
        for folder in sorted(there, key=len, reverse=True):
            known = self.known.get(folder)
            if known is None:
                self.known[folder] = set(found[folder])
                continue
            for key in found[folder].keys() - known:
                self.waiting.setdefault(key, found[folder][key])
            known.update(found[folder])
        if self.waiting:
            self.wait_timer.start()
        if self.watch(there + inside) or once_more:
            self.look_timer.start()  # something may have come before it was watched
        if len(there) < len(self.folders_on()):
            self.retry_timer.start()

    def watch(self, folders):
        """Let the computer tell when one of these changes. True when there are new ones among them."""
        key = self.feed.key
        wanted, now = {key(folder): folder for folder in folders}, {key(folder): folder for folder in self.watcher.directories()}
        gone, new = [now[k] for k in now.keys() - wanted.keys()], [wanted[k] for k in wanted.keys() - now.keys()]
        if gone:
            self.watcher.removePaths(gone)
        return bool(new) and len(self.watcher.addPaths(new)) < len(new)

    # ----- waiting until they are finished, and telling
    def check_waiting(self):
        now = time.monotonic()
        for key, file in list(self.waiting.items()):
            try:
                found = os.stat(file.path)
            except OSError:  # it is gone again
                del self.waiting[key]
                continue
            state = (found.st_mtime, found.st_size)
            if state != file.state:
                file.state, file.since = state, now
            elif now - file.since > GIVE_UP:
                del self.waiting[key]
            elif now - file.since >= (QUIET_CLIP if is_video(file.path) else QUIET_PICTURE) and found.st_size and is_whole(file.path):
                del self.waiting[key]
                self.ready.setdefault(file.folder, (now, []))[1].append(file.path)
        busy = {file.folder for file in self.waiting.values()}
        for folder, (since, paths) in list(self.ready.items()):
            if (folder not in busy or now - since >= HOLD) and now - self.told.get(folder, -GAP) >= GAP:
                del self.ready[folder]
                self.told[folder] = now
                self.tell(folder, paths)
        if not self.waiting and not self.ready:
            self.wait_timer.stop()

    def tell(self, folder, paths):
        choice = self.choice(folder)
        self.sound.play(choice.sound, choice.volume, self.sounds_folder)
        if choice.message:
            self.message_folder = folder
            self.show_message(*say_files(paths, self.feed.folder_name(folder)))

    # ----- the message, and the K beside the clock that it needs
    def show_icon(self, on):
        if on and self.icon is None and QSystemTrayIcon.isSystemTrayAvailable():
            self.icon = QSystemTrayIcon(QIcon(str(ICON_FILE)), self)
            self.icon.setToolTip("Kexvyn tells about new files in the Feed")
            self.icon.messageClicked.connect(lambda: self.openWanted.emit(self.message_folder))
            self.icon.activated.connect(lambda _how: self.openWanted.emit(""))
            self.icon.show()
        elif not on and self.icon is not None:
            self.icon.hide()
            self.icon.deleteLater()
            self.icon = None

    def show_message(self, title, text):
        if self.icon is None:
            return
        if sys.platform == "win32":
            from . import win_message
            if win_message.show(title, text, ICON_FILE):
                return
        self.icon.showMessage(title, text, QIcon(str(ICON_FILE)))

    def shut_down(self):
        self.closing = True
        for timer in (self.look_timer, self.retry_timer, self.wait_timer):
            timer.stop()
        self.show_icon(False)
        if self.task is not None:
            self.task.wait()
