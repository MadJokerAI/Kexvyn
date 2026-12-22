"""Opening a picture or clip with Kexvyn from outside: "py main.py picture.png", or a file opened from the computer's
file manager. Then only the viewer shows, with the folder's other pictures and clips. What the program does with its
hidden window meanwhile is in app.py (open_outside and on).
"""
import os
import re
from pathlib import Path

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from .gallery import is_image, is_video


def is_media(path):
    return (is_image(path) or is_video(path)) and Path(path).is_file()


def read_arguments(arguments, usual_settings):
    """(settings file, file to open) from what Kexvyn was started with: [--settings FILE] [picture or clip].
    The file to open is "" when there is none, or it isn't a picture or clip."""
    settings = usual_settings
    if arguments[:1] == ["--settings"] and len(arguments) > 1:
        settings, arguments = Path(arguments[1]), arguments[2:]
    file = arguments[0] if arguments else ""
    return settings, os.path.abspath(file) if file and is_media(file) else ""


class KexvynApp(QApplication):
    """Qt's application, which also takes files opened on a Mac: Finder doesn't start Kexvyn with the file's name
    but sends it an event (QFileOpenEvent), also while it is running."""
    opened = ""  # a file that came before there was a window to show it
    show_opened = None  # once there is one: called with each file

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen:
            self.file_opened(event.file())
            return True
        return super().event(event)

    def file_opened(self, path):
        if not path or not is_media(path):
            return
        if self.show_opened is None:
            self.opened = os.path.abspath(path)
        else:
            self.show_opened(os.path.abspath(path))


def name_order(path):
    """For sorting by name the way people count: 2 before 10, and capitals don't matter."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", Path(path).name.casefold())]


def files_beside(path):
    """(the pictures and clips in this file's folder in name order, where this one is among them)."""
    path = os.path.abspath(path)
    try:
        files = [str(other) for other in Path(path).parent.iterdir() if is_media(other)]
    except OSError:
        files = []  # a folder that can't be listed
    here = os.path.normcase(path)
    if not any(os.path.normcase(other) == here for other in files):
        files.append(path)
    files.sort(key=name_order)
    return files, next(i for i, other in enumerate(files) if os.path.normcase(other) == here)
