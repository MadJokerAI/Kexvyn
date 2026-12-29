"""The names of Civitai's models. Files from its generator often have only a number for a model or LoRA.

With "Look up model names on Civitai" in the main Settings (off at first), Kexvyn asks civitai.com for the name of each
number it shows. Only the number is sent. The names are kept in a file beside Kexvyn's own settings, so each is asked for
once. That file is only a copy: turning the choice off deletes it.

Files from Automatic1111 and Forge have the model's name, and often its fingerprint (hash): a short number calculated from
the model's file, so the same file always has the same one. Civitai knows those of its models, and tells which it is.

The files, the Gallery and saved prompts keep the number. The name takes its place only where it is shown, copied or
searched, so nothing of the user's is changed. Everything uses the one Names object at the end, called names.
"""
import json
import os
import re
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

ADDRESS = "https://civitai.com/api/v1/model-versions/"  # and then the number
SITES = ("civitai.com", "civitai.red")  # its two websites, for the links. The names always come from the first one
# as parameters.py writes it, and the longer address that is in files from Civitai's ComfyUI
NUMBER = re.compile(r"\bCivitai ID (\d{1,12})\b|\burn:air:[\w.:-]*?civitai:\d+@(\d{1,12})\b", re.IGNORECASE)
# a fingerprint in one of the lengths that belong to one file only. The oldest kind, of 8, is shared by several models
HASH = re.compile(r"[0-9a-f]{10}|[0-9a-f]{12}|[0-9a-f]{64}")
BY_HASH = "by-hash/"  # goes before a fingerprint, in the question to Civitai and in what is kept
AT_A_TIME = 3  # questions on their way
PATIENCE = 15  # seconds to wait for an answer
REST = 300  # seconds before Civitai is asked again after it didn't answer
MANY = 5  # numbers that Civitai had trouble with, before all of them are left alone for a while
HINT_OFF = "The file has only a number for this. To see the name, turn on Look up model names on Civitai in Settings"
HINT_ASKING = "Asking Civitai for the name…"
HINT_UNKNOWN = "Civitai doesn't know this model's file"
HINT_GONE = "Civitai has no name for this number. The model may have been removed"
HINT_NO_ANSWER = "Civitai didn't answer. Kexvyn asks again later"


class Names(QObject):
    found = Signal()  # names came in, or the choice was changed: what is shown must be drawn again
    settingsWanted = Signal()  # a number was clicked while the choice is off

    def __init__(self):
        super().__init__()
        self.on = False
        self.site = SITES[0]  # which website the links open
        self.file = None  # where the names are kept
        self.known = {}  # number -> name, and "by-hash/" and a fingerprint -> number
        # below, a number can also be "by-hash/" and a fingerprint
        self.gone = set()  # numbers that Civitai doesn't have. Not written down: asked again next time Kexvyn runs
        self.waiting, self.asking = [], {}  # numbers to ask for, and number -> the question that is on its way
        self.later = {}  # number -> when it may be asked for again: Civitai had trouble with just this one
        self.rest_until = 0.0  # the same for all of them
        self.manager = None  # made when it is first needed: with the choice off, nothing here touches the network
        self.tell_timer = QTimer(self, singleShot=True, interval=200)  # several names at once are drawn once
        self.tell_timer.timeout.connect(self.tell)

    def start(self, on, file):
        """When Kexvyn starts."""
        self.shut_down()
        self.on, self.file, self.known, self.gone, self.later, self.rest_until = on, Path(file), {}, set(), {}, 0.0
        if on:
            try:
                data = json.loads(self.file.read_text(encoding="utf-8"))
                self.known = {number: name for number, name in data.items()
                              if isinstance(name, str) and name and (number.isdigit() or number.startswith(BY_HASH) and name.isdigit())}
            except (OSError, ValueError, AttributeError):
                pass  # not there yet, or damaged: asked for again

    def set_on(self, on):
        if on == self.on:
            return
        self.shut_down()
        self.on, self.gone, self.later, self.rest_until = on, set(), {}, 0.0
        if not on:
            self.known = {}
            if self.file:
                self.file.unlink(missing_ok=True)
        self.found.emit()

    # ----- for the pages
    def named(self, text, ask=False):
        """The text with names in place of the numbers that are known. ask: it is being shown, so ask for the others."""
        if not self.on:
            return text

        def name(match):
            number = match[1] or match[2]
            if ask and number not in self.known:
                self.ask(number)
            return self.known.get(number, match[0])
        return NUMBER.sub(name, text)

    def with_names(self, text):
        """The text and the names it stands for, in small letters: a search finds both. Asks nothing."""
        if not self.on:
            return text
        names = [self.known.get(match[1] or match[2], "") for match in NUMBER.finditer(text)]
        return "\n".join([text, *names]).casefold() if any(names) else text

    def hint(self, text):
        """What to say about a text that still shows a number, or "" when there is none."""
        match = NUMBER.search(text)
        number = match and (match[1] or match[2])
        if not match or number in self.known:
            return ""
        if not self.on:
            return HINT_OFF
        if number in self.gone:
            return HINT_GONE
        return HINT_ASKING if number in self.asking or number in self.waiting else HINT_NO_ANSWER

    def page(self, text):
        """The number whose page on Civitai a text can link to, or "". Not one that Civitai doesn't have."""
        match = NUMBER.search(text) if self.on else None
        number = (match[1] or match[2]) if match else ""
        return "" if number in self.gone else number

    def of_hash(self, fingerprint, ask=False):
        """(number, name) of the model with this fingerprint, or ("", "") while it isn't known. ask: as in named()."""
        key = BY_HASH + fingerprint.strip().lower()
        if not self.on or not HASH.fullmatch(key.removeprefix(BY_HASH)):
            return "", ""
        number = self.known.get(key, "")
        if ask and not number:
            self.ask(key)
        return number, self.known.get(number, "")

    def hash_hint(self, fingerprint):
        """What to say about a fingerprint without a link."""
        key = BY_HASH + fingerprint.strip().lower()
        if key in self.gone:
            return HINT_UNKNOWN
        return HINT_ASKING if key in self.asking or key in self.waiting else HINT_NO_ANSWER

    def page_hint(self):
        return f"Open the model's page on {self.site} in your browser"

    def address(self, number):
        """The address of a model's page. Civitai leads the browser on from here to the page itself."""
        return f"https://{self.site}/model-versions/{number}"

    def set_site(self, site):
        self.site = site if site in SITES else SITES[0]
        self.found.emit()  # the tips say which website it is

    # ----- asking Civitai
    def ask(self, number):
        if (number in self.gone or number in self.asking or number in self.waiting
                or time.monotonic() < max(self.rest_until, self.later.get(number, 0.0))):
            return
        self.waiting.append(number)
        QTimer.singleShot(0, self, self.send)  # after the page is drawn

    def send(self):
        while self.on and self.waiting and len(self.asking) < AT_A_TIME:
            number = self.waiting.pop(0)
            request = QNetworkRequest(QUrl(ADDRESS + number))
            request.setTransferTimeout(PATIENCE * 1000)
            request.setRawHeader(b"User-Agent", b"Kexvyn-model-names")
            for cookies in (QNetworkRequest.Attribute.CookieLoadControlAttribute,
                            QNetworkRequest.Attribute.CookieSaveControlAttribute):  # nothing to recognise the user by
                request.setAttribute(cookies, QNetworkRequest.LoadControl.Manual)
            if self.manager is None:
                self.manager = QNetworkAccessManager(self)
            reply = self.asking[number] = self.manager.get(request)
            reply.finished.connect(lambda number=number, reply=reply: self.answered(number, reply))

    def answered(self, number, reply):
        reply.deleteLater()
        if self.asking.get(number) is not reply:
            return  # stopped meanwhile
        del self.asking[number]
        name, its_number = "", ""
        if reply.error() == QNetworkReply.NetworkError.NoError:
            name, its_number = name_in(bytes(reply.readAll().data()))
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if name and not number.startswith(BY_HASH):
            self.known[number] = name
        elif name and its_number:
            self.known[number], self.known[its_number] = its_number, name
        elif status in (200, 400, 401, 403, 404, 410):
            self.gone.add(number)
        else:
            self.later[number] = time.monotonic() + REST
            if status in (None, 429) or len(self.later) >= MANY:  # no internet, too many questions, or Civitai is down
                self.rest_until, self.later = self.later[number], {}
                self.waiting.clear()
        self.tell_timer.start()
        self.send()

    def tell(self):
        self.save()
        self.found.emit()

    def save(self):
        if not self.on or not self.file or not self.known:
            return
        part = Path(f"{self.file}.part")  # written beside it first, so a half-written file never takes its place
        try:
            part.write_text(json.dumps(self.known, ensure_ascii=False), encoding="utf-8")
            os.replace(part, self.file)
        except OSError:
            pass  # asked for again next time

    def shut_down(self):
        if self.tell_timer.isActive():  # names that came in just now
            self.tell_timer.stop()
            self.save()
        asking, self.asking = self.asking, {}
        self.waiting.clear()
        for reply in asking.values():
            reply.abort()


def hashes(rows):
    """For each settings row, the fingerprint of its model or LoRA, or "". It is in a row such as "Model hash", somewhere
    among the rows right after it that are about the same one."""
    found = []
    for at, (label, _value) in enumerate(rows):
        fingerprint = ""
        for other, value in rows[at + 1:] if label in ("Model", "LoRA") else ():
            if not other.startswith(label + " "):
                break
            if other == label + " hash":
                fingerprint = value
        found.append(fingerprint)
    return found


def name_in(answer):
    """The model's name and its version, such as "DreamShaper 8", and its number, from Civitai's answer. ("", "") when
    they aren't there."""
    try:
        data = json.loads(answer)
        names = [data["model"]["name"], data.get("name")]
    except (ValueError, KeyError, TypeError, AttributeError):
        return "", ""
    number = data.get("id")
    return (" ".join(" ".join(name.split()) for name in names if isinstance(name, str) and name.strip()),
            str(number) if type(number) is int else "")


names = Names()
