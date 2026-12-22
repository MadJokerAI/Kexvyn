"""Only one Kexvyn at a time for each settings file, so two can never write the same settings or gallery list.

The first one holds a lock file beside its settings and listens for others (QLocalServer: a private line between
programs on this computer, not the network). A second start asks the first to show its window, or to open the file it
was started with, and closes.
--settings FILE gives another settings file, so a test copy of Kexvyn runs beside your own.
"""
import getpass
import hashlib
import json
import os
import sys
import time

from PySide6.QtCore import QLockFile, QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket

PATIENCE = 15  # seconds to wait for a Kexvyn that is starting or closing


def line_name(settings):
    """A name for the line that is the same for the same user and settings file."""
    key = f"{getpass.getuser()}\n{os.path.normcase(os.path.abspath(settings))}"
    return "kexvyn-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


class OnlyOne(QObject):
    """claim() says whether this start goes on. If so: listen(show) once the window is there, and release() at the end.
    file: the picture or clip this start is to open, "" for none."""

    def __init__(self, settings, file=""):
        super().__init__()
        self.file = file
        self.name = line_name(settings)
        self.lock = QLockFile(f"{os.path.abspath(settings)}.lock")
        self.lock.setStaleLockTime(0)  # it may be held for days; one left by a crash is still noticed
        self.server = None
        self.answered = False  # claim() was False because the other one has shown its window

    def claim(self, patience=PATIENCE):
        """True: this is the only one. False: another one has answered, or holds the lock without answering."""
        end = time.monotonic() + patience
        while not self.lock.tryLock(0):
            if self.lock.error() != QLockFile.LockError.LockFailedError:
                return True  # no lock file can be made there: better to run without one than not at all
            if self.hand_over():
                self.answered = True
                return False
            if time.monotonic() > end:
                return False
            time.sleep(0.1)  # it is starting or closing
        QLocalServer.removeServer(self.name)  # left behind by a crash (Mac and Linux)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)  # this user only
        self.server.listen(self.name)
        return True

    def hand_over(self):
        """Ask the one that runs to show itself, or the file. True when it says it has."""
        line = QLocalSocket()
        line.connectToServer(self.name)
        if not line.waitForConnected(500) or not line.waitForReadyRead(5000):
            return False
        number = bytes(line.readLine()).strip()
        if sys.platform == "win32" and number.isdigit():
            import ctypes  # Windows only lets the program just started bring a window to the front, so it passes that on
            ctypes.windll.user32.AllowSetForegroundWindow(int(number))
        line.write((json.dumps({"open": self.file}) + "\n").encode())
        line.flush()
        answered = line.waitForReadyRead(5000) and bytes(line.readLine()).strip() == b"ok"
        line.disconnectFromServer()
        return answered

    def listen(self, show):
        """show(file) is called each time another start asks: file is what it wants opened, "" for only the window."""
        if self.server is None:
            return

        def greet():
            while self.server.hasPendingConnections():
                line = self.server.nextPendingConnection()
                line.readyRead.connect(lambda line=line: answer(line))
                line.disconnected.connect(line.deleteLater)
                line.write(f"{os.getpid()}\n".encode())
                line.flush()

        def answer(line):
            if not line.canReadLine():
                return
            try:
                file = str(json.loads(bytes(line.readLine()))["open"])
            except (ValueError, KeyError, TypeError):
                return  # not from Kexvyn
            show(file)
            line.write(b"ok\n")
            line.flush()
        self.server.newConnection.connect(greet)
        greet()  # one may have knocked while the window was being made

    def stop_listening(self):
        """Kexvyn is closing: a new start now waits for it to be gone, instead of asking it."""
        if self.server is not None:
            self.server.close()

    def release(self):
        self.stop_listening()
        self.lock.unlock()
