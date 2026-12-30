"""The error log: what goes wrong unexpectedly is written to a text file beside Kexvyn's settings.

The installed app has no black window where Python shows its errors, so without this they would be gone without a trace.
Nothing is sent anywhere. Settings has a button that opens the file, for a user who wants to report a problem.

There are two kinds of errors:
- An error in Kexvyn's own code: Python calls the hooks below, and Kexvyn goes on running.
- A crash that ends the program at once, in Qt say. Then no Python code can run any more, but Python's faulthandler still
  writes a few lines to a file of its own. It also does that for some harmless things in Windows, so the file only counts
  when Kexvyn didn't get to close as usual: the next start then finds it and adds it to the log.
"""
import faulthandler
import os
import platform
import re
import sys
import threading
import time
import traceback
from pathlib import Path

from . import __version__

LARGEST = 200_000  # bytes. A file over this loses its oldest half
MOST = 50  # different errors written each time Kexvyn runs
TOP = "Kexvyn's error log. Kexvyn doesn't send this anywhere. It can contain names of your files.\n\n"
LINE = "-" * 80


class ErrorLog:
    def __init__(self):
        self.file = None  # not started
        self.seen = set()  # the errors written already: one that comes back every second is written once
        self.lock = threading.Lock()  # an error can come from any thread
        self.crash_file = None  # open while Kexvyn runs, as faulthandler can't open it in the middle of a crash

    def start(self, file):
        """From now on errors are written to this file."""
        self.file, self.seen = Path(file), set()
        crashed = self.file.with_suffix(".crash")
        try:
            left = crashed.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            left = ""  # closed as usual
        if really_crashed(left):
            self.write(f"Kexvyn closed unexpectedly the last time it was used.\n{left}")
        try:
            self.crash_file = open(crashed, "w", encoding="utf-8")
            faulthandler.enable(self.crash_file)
        except OSError:
            pass  # the log is a help, never a reason not to start
        self.hooks = sys.excepthook, threading.excepthook
        sys.excepthook = self.python_error
        threading.excepthook = lambda args: self.thread_error(args)

    def stop(self):
        """Kexvyn closes as usual."""
        if self.file is None:
            return
        sys.excepthook, threading.excepthook = self.hooks
        if self.crash_file:
            faulthandler.disable()
            self.crash_file.close()
            self.crash_file = None
            self.file.with_suffix(".crash").unlink(missing_ok=True)
        self.file = None

    def python_error(self, kind, error, trace):
        if not issubclass(kind, KeyboardInterrupt):
            self.write("".join(traceback.format_exception(kind, error, trace)))
        self.hooks[0](kind, error, trace)  # and as always, in the black window when there is one

    def thread_error(self, args):
        if not issubclass(args.exc_type, SystemExit):
            self.write("".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
        self.hooks[1](args)

    def write(self, text):
        if self.file is None:  # not started, as in the tests
            return
        text = without_home(text.strip())
        with self.lock:
            if text in self.seen or len(self.seen) >= MOST:
                return
            self.seen.add(text)
            try:
                old = self.file.read_text(encoding="utf-8", errors="replace") if self.file.exists() else TOP
                if len(old) > LARGEST:
                    old = TOP + old[-LARGEST // 2:].partition(f"{LINE}\n")[2]  # from the first whole error on
                about = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  Kexvyn {__version__}, {platform.platform()}"
                self.file.write_text(f"{old}{about}\n{text}\n{LINE}\n", encoding="utf-8")
            except OSError:
                pass  # no room on the disk, say. An error about an error helps nobody

    def has_errors(self):
        return self.file is not None and self.file.exists()


def really_crashed(text):
    """Windows' own programs use errors with codes from 0x80000000 on as messages to each other, when a file is dragged
    for example. faulthandler writes those down too, though nothing went wrong. Then Kexvyn was only stopped, by Windows
    shutting down say."""
    starts = [line for line in text.splitlines() if "atal exception:" in line or "Fatal Python error:" in line]
    return any(not re.search(r"code 0x8[0-9a-f]{7}\b", line) for line in starts)


def without_home(text):
    """The user's folder is often called after their real name, so ~ is written for it."""
    home = str(Path.home())
    for form in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:  # the last as Python writes it in messages
        text = replace_any_case(text, form) if os.name == "nt" else text.replace(form, "~")
    return text


def replace_any_case(text, form):
    lower, small, parts, at = text.lower(), form.lower(), [], 0
    if len(lower) != len(text):  # a rare letter that gets longer in lower case
        return text.replace(form, "~")
    while (found := lower.find(small, at)) >= 0:
        parts += [text[at:found], "~"]
        at = found + len(form)
    return "".join(parts) + text[at:]


log = ErrorLog()
