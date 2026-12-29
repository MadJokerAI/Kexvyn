"""What the Feed's search has read: for each file, its name, prompts and settings as one text.

Reading them is the slow part of a search, above all for clips. Normally they are only kept while Kexvyn runs.
With "Remember what has been read" in the main Settings (off at first) they are also written to a file beside
Kexvyn's own settings, so each file is read once. That file is only a copy: without it, the files are read
again. Turning the choice off deletes it.
"""
import json
import os
from pathlib import Path

# Written with the texts. One higher when Kexvyn learns to read more from the files: they are then all read again.
# 2: the prompts of Automatic1111, Forge and Civitai
READS = 2


class SearchTexts:
    def __init__(self):
        self.known = {}  # file key -> (time changed, text)
        self.file = None  # where they are written when remember is on
        self.remember = False
        self.unsaved = False

    def get(self, key, changed):
        """None when it isn't read yet, or the file has changed since."""
        found = self.known.get(key)
        return found[1] if found and found[0] == changed else None

    def put(self, key, changed, text):
        self.known[key] = (changed, text)
        self.unsaved = True

    def set_remember(self, on):
        self.remember = on
        if on:
            self.load()
            self.unsaved = True
        elif self.file:
            for path in (self.file, Path(f"{self.file}.part")):
                path.unlink(missing_ok=True)

    def load(self):
        """Add what was written last time to what has been read since."""
        if not self.file or not self.remember:
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if data.pop("", [1])[0] != READS:  # no file is called "", so that is where the number is
                return
            saved = {key: (float(changed), str(text)) for key, (changed, text) in data.items()}
        except (OSError, ValueError, TypeError, AttributeError, LookupError):
            return  # not there yet, or damaged: the files are read again
        self.known = saved | self.known

    def save(self, keep=None):
        """keep: says for a file key whether its file may still exist; the others are forgotten."""
        if keep is not None:
            kept = {key: found for key, found in self.known.items() if keep(key)}
            self.unsaved = self.unsaved or len(kept) != len(self.known)
            self.known = kept
        if not self.remember or not self.file or not self.unsaved:
            return
        part = Path(f"{self.file}.part")  # written beside it first, so a half-written file never takes its place
        try:
            part.write_text(json.dumps({"": (READS, "")} | self.known, ensure_ascii=False), encoding="utf-8")
            os.replace(part, self.file)
            self.unsaved = False
        except OSError:
            pass  # they are read again next time
