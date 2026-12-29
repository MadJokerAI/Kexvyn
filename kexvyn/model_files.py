"""The fingerprints of the models on the user's own computer, to find ComfyUI's models on Civitai.

A file from ComfyUI has only the names of its model and LoRAs, and a name doesn't say which model it really is. So Kexvyn
looks for the model's own file in the folder chosen in Settings, and calculates its fingerprint (SHA-256, which is
the same for everyone with that file). civitai.py then asks Civitai which model that is.

A model can be many GB, and the folder can be on another computer in the network. So all of it happens in a thread of its
own: one file at a time, only for models that are shown, and the last one shown first. The fingerprints are kept in a
file beside Kexvyn's own settings, so a model is read only once, unless it changes. The models are only ever read.
"""
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

ENDINGS = (".safetensors", ".sft", ".gguf", ".ckpt", ".pt", ".pth", ".bin")
BLOCK = 4 << 20  # bytes read at a time. Between them the thread can be told to stop
MOST_WAITING = 12  # models. When the user goes through many files, those passed long ago aren't worth reading
LOOK_AGAIN = 60  # seconds before the folder is looked through again for a model that wasn't there
SHORT = 10  # letters of the fingerprint: what Civitai calls AutoV2

HINT_READING = "Reading the model's file, to find it on Civitai. This can take minutes the first time, and is then remembered"
HINT_MISSING = "This model is missing from your models folder, so Kexvyn can't look it up on Civitai"
HINT_SEVERAL = "Several different files in your models folder have this name, so it isn't known which one was used"
HINT_NO_FOLDER = "The models folder can't be reached. Kexvyn tries again later"
HINT_UNREADABLE = "The model's file could not be read"


class ModelFiles(QObject):
    found = Signal()  # something is known about a model that was asked for: draw what is shown again

    def __init__(self):
        super().__init__()
        self.folder = ""
        self.file = None  # where the fingerprints are kept
        self.prints = {}  # path -> [size, time changed, fingerprint]
        self.lock = threading.Lock()  # for what both threads change: prints, and the five below
        self.known = {}  # a model's name in small letters -> (its fingerprint or "", what to say when there is none)
        self.again = {}  # the same, for those that weren't found -> when to look again
        self.gone_until = 0.0  # the folder couldn't be reached: no model is looked for before this
        self.waiting = []  # names to look for, the last one first
        self.stop = threading.Event()  # tells the thread at work to end. Each thread has its own
        self.thread = None

    def start(self, folder, file):
        """When Kexvyn starts."""
        self.shut_down()
        self.folder, self.file, self.prints = folder if isinstance(folder, str) else "", Path(file), {}
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self.prints = {path: kept for path, kept in data.items() if isinstance(kept, list) and len(kept) == 3
                           and isinstance(kept[2], str)}
        except (OSError, ValueError, AttributeError):
            pass  # not there yet, or damaged: the models are read again

    def set_folder(self, folder):
        self.shut_down()
        self.folder = folder
        self.found.emit()

    def shut_down(self):
        """Stop, without waiting: a network drive that is gone can keep the thread busy for a long time."""
        self.stop.set()
        with self.lock:
            self.thread, self.known, self.again, self.waiting, self.gone_until = None, {}, {}, [], 0.0

    def fingerprint(self, name):
        """(the fingerprint, what to say while there is none) of the model with this file name. It is looked for in the
        background, and found tells when there is more to say. ("", "") when it isn't a model's file name."""
        key = name.strip().lower()
        if not self.folder or not key.endswith(ENDINGS):
            return "", ""
        with self.lock:
            answer = self.known.get(key)
            if answer and time.monotonic() < self.again.get(key, float("inf")):
                return answer
            if time.monotonic() < self.gone_until:
                return "", HINT_NO_FOLDER
            if key in self.waiting:
                self.waiting.remove(key)
            self.waiting.insert(0, key)
            del self.waiting[MOST_WAITING:]
            if self.thread is None:
                self.stop = threading.Event()
                # daemon: Kexvyn can end while it is still reading
                self.thread = threading.Thread(target=self.work, args=(self.folder, self.stop), daemon=True)
                self.thread.start()
        return answer or ("", HINT_READING)

    # ----- in the thread
    def work(self, folder, stop):
        places, looked = {}, None  # a model's name in small letters -> the files with that name
        while True:
            with self.lock:
                if stop.is_set():
                    return
                if not self.waiting:
                    self.thread = None
                    return
                key = self.waiting[0]  # stays there while it is read, so it isn't asked for twice
            if looked is None or key not in places and time.monotonic() > looked + LOOK_AGAIN:
                places, looked = model_places(folder, stop), time.monotonic()
            if places is None:
                answer, places, looked = ("", HINT_NO_FOLDER), {}, None
            elif key not in places:
                answer = "", HINT_MISSING
            else:
                answer = self.read(places[key], stop)
            with self.lock:
                if stop.is_set():
                    return
                self.known[key] = answer
                self.again.pop(key, None)
                if answer[1] in (HINT_NO_FOLDER, HINT_MISSING, HINT_UNREADABLE):
                    self.again[key] = time.monotonic() + LOOK_AGAIN
                if answer[1] == HINT_NO_FOLDER:  # the same goes for the others: not one long wait for each
                    self.gone_until = self.again[key]
                    self.waiting.clear()
                if key in self.waiting:
                    self.waiting.remove(key)
            self.found.emit()

    def read(self, paths, stop):
        """The answer for a model with these files. Copies of the same file are fine."""
        try:
            stats = [os.stat(path) for path in paths]
            if len({stat.st_size for stat in stats}) > 1:
                return "", HINT_SEVERAL  # different files, without reading them
            prints = {self.print_of(path, stat, stop) for path, stat in zip(paths, stats)}
        except OSError:
            return "", HINT_UNREADABLE
        return (prints.pop()[:SHORT], "") if len(prints) == 1 else ("", HINT_SEVERAL)

    def print_of(self, path, stat, stop):
        kept = self.prints.get(path)
        if kept and kept[:2] == [stat.st_size, stat.st_mtime_ns]:
            return kept[2]
        digest = hashlib.sha256()
        with open(path, "rb", buffering=0) as file:
            while block := file.read(BLOCK):
                if stop.is_set():
                    return ""
                digest.update(block)
        after = os.stat(path)
        if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
            raise OSError("The file changed while it was read.")  # still being downloaded, say
        with self.lock:
            if not stop.is_set():
                self.prints[path] = [stat.st_size, stat.st_mtime_ns, digest.hexdigest()]
                self.save()
        return digest.hexdigest()

    def save(self):
        part = Path(f"{self.file}.part")  # written beside it first, so a half-written file never takes its place
        try:
            part.write_text(json.dumps(self.prints, ensure_ascii=False), encoding="utf-8")
            os.replace(part, self.file)
        except OSError:
            pass  # the model is read again next time


def model_places(folder, stop):
    """{a model's name in small letters: [the files with that name]} in the folder and everything in it, or None when the
    folder can't be reached."""
    places = {}
    problems = []
    # links to other folders are followed, as many have their models elsewhere; seen: never the same folder twice
    seen = set()
    for place, folders, files in os.walk(folder, onerror=problems.append, followlinks=True):
        real = os.path.realpath(place)
        if stop.is_set() or real in seen:
            folders.clear()
            continue
        seen.add(real)
        for name in files:
            if name.lower().endswith(ENDINGS):
                places.setdefault(name.lower(), []).append(os.path.join(place, name))
    return None if not seen and problems else places


models = ModelFiles()
