"""Generate again: a window with a file's prompts and seed, which sends its workflow back to ComfyUI with your changes.
Send to ComfyUI on the Prompts page: the same window for a saved prompt, with the workflow kept with it.

The file or the saved prompt itself is only read. ComfyUI makes a new one and saves it where it always does.
"""
import json
import random
import threading
from pathlib import Path

import shiboken6
from PySide6.QtCore import QObject, QRegularExpression, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest

from . import comfy, comfy_boxes, comfy_jobs, comfy_server
from .queue_window import QueueWindow, show_progress
from .widgets import load_ui

NEW, SAME, OWN = range(3)  # the lines of the seed's dropdown
LARGEST_NEW = 2 ** 32 - 1  # some nodes take no larger seed
LARGEST = 2 ** 64 - 1  # ComfyUI's own limit
PATIENCE = 30  # seconds: ComfyUI looks through the whole workflow before it answers
MANY = 4  # so many of ComfyUI's complaints are shown


def complaints(answer):
    """What ComfyUI says is wrong with a workflow, as lines of text."""
    lines = []
    nodes = answer.get("node_errors")
    for node in nodes.values() if isinstance(nodes, dict) else []:
        for error in node.get("errors") or []:
            words = [str(error.get(key) or "").strip() for key in ("message", "details")]
            lines.append(f"{node.get('class_type')}: " + ": ".join(word for word in words if word))
    error = answer.get("error")
    if not lines and error:
        lines.append(str(error.get("message") or error) if isinstance(error, dict) else str(error))
    lines = list(dict.fromkeys(lines))
    return "\n".join(lines[:MANY] + ([f"and {len(lines) - MANY} more"] if len(lines) > MANY else []))


def send(manager, address, client, graphs, done):
    """Put a workflow in ComfyUI's queue. done(the job's number or "", what ComfyUI said about it) is called later.
    client: whom ComfyUI tells how far it is (comfy_jobs.py)."""
    body = {"prompt": graphs["prompt"], "client_id": client}
    if graphs.get("workflow"):  # goes into the new file, as when ComfyUI's own page sends it
        body["extra_data"] = {"extra_pnginfo": {"workflow": graphs["workflow"]}}
    request = QNetworkRequest(QUrl(address + "prompt"))
    request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
    request.setTransferTimeout(int(PATIENCE * 1000))
    reply = manager.post(request, json.dumps(body).encode())

    def finished():
        reply.deleteLater()
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        kinds = QNetworkReply.NetworkError
        try:
            answer = json.loads(bytes(reply.readAll().data()))
            said = complaints(answer)
        except (ValueError, AttributeError, TypeError):
            answer, said = {}, ""
        if reply.error() == kinds.NoError and "prompt_id" in answer:
            done(str(answer["prompt_id"]), said)
        elif said:
            done("", f"ComfyUI didn't take it:\n{said}")
        elif status:
            done("", f"It wasn't taken (answer {status}). Is this address ComfyUI's?")
        elif reply.error() == kinds.ConnectionRefusedError:
            done("", comfy_server.NO_ANSWER)
        else:  # it may have arrived
            done("", "No answer. Look in ComfyUI's queue before you send it again: it may be there.")
    reply.finished.connect(finished)


class GenerateWindow(QObject):
    """One window, for one file or saved prompt. It stays open after sending, so another version can be sent."""

    def __init__(self, parent, path, name, graphs, jobs, texts=None):
        """path: the file, or the saved prompt's folder. texts: a saved prompt's (positive, negative), which take the
        place of the workflow's own."""
        self.ui = ui = load_ui("generate.ui", parent)
        super().__init__(ui)
        self.path, self.graphs, self.jobs, self.texts = path, graphs, jobs, texts
        self.job = jobs.last(path)  # the one shown: sent from this window, or before it was closed and opened again
        self.positive, self.negative, self.seed = comfy_boxes.find(graphs["prompt"])
        self.sent = None  # the prompts and seed that were sent last, and where to
        self.sending = False
        ui.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if texts is not None:
            ui.setWindowTitle("Send to ComfyUI")
        self.fill(name, texts)
        ui.generateSeedCombo.addItems(["New", "Same", "My own"])
        ui.generateSeedEdit.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{1,20}"), self))
        ui.generateSeedCombo.currentIndexChanged.connect(self.show_seed)
        self.picker = comfy_server.ServerPicker(ui.generateComfyCombo, ui.generateStatusButton)
        self.picker.known.connect(self.show_button)
        ui.generateSeedEdit.textChanged.connect(self.show_button)
        ui.generateButton.clicked.connect(self.generate)
        ui.generateCloseButton.clicked.connect(ui.close)
        ui.finished.connect(self.picker.stop)
        ui.generateCancelButton.clicked.connect(lambda: self.job and self.jobs.cancel(self.job))
        jobs.changed.connect(self.show_job)
        self.show_job(self.job)
        self.show_seed()

    def fill(self, name, texts):
        """Show the prompts: the saved prompt's texts, or else those in the workflow."""
        ui, self.texts, self.ui_name = self.ui, texts, name
        ui.generateFileLabel.setText(name)
        for box, view, note, text in zip((self.positive, self.negative), (ui.generatePositiveEdit, ui.generateNegativeEdit),
                                         (ui.generatePositiveNote, ui.generateNegativeNote), texts or (None, None)):
            same = text is None or text.strip() == box.value.strip()
            view.setPlainText(box.value if same or not box.places else text)
            view.setReadOnly(not box.places)
            view.setTabChangesFocus(True)
            view.setVisible(bool(box.places or box.value))
            problem = box.problem
            if problem and not same:
                problem += " The text saved with your prompt is different, and is not sent."
            note.setText(problem)
            note.setVisible(bool(problem))

    def show_seed(self, *_):
        ui, choice = self.ui, self.ui.generateSeedCombo.currentIndex()
        ui.generateSeedCombo.setEnabled(bool(self.seed.places))
        ui.generateSeedEdit.setEnabled(bool(self.seed.places) and choice == OWN)
        ui.generateSeedEdit.setPlaceholderText(self.seed.problem or ("A new number each time" if choice == NEW else ""))
        if not self.seed.places or choice == NEW:
            ui.generateSeedEdit.clear()
        elif choice == SAME or not ui.generateSeedEdit.text():
            ui.generateSeedEdit.setText(str(self.seed.value))
        if choice == OWN and ui.generateSeedEdit.isEnabled():
            ui.generateSeedEdit.setFocus()
            ui.generateSeedEdit.selectAll()
        self.show_button()

    def typed_seed(self):
        """The seed to send, None when the number typed can't be one."""
        choice, typed = self.ui.generateSeedCombo.currentIndex(), self.ui.generateSeedEdit.text()
        if not self.seed.places or choice == SAME:
            return self.seed.value
        if choice == NEW:
            return random.randint(0, LARGEST_NEW)
        return int(typed) if typed.isdigit() and int(typed) <= LARGEST else None

    def show_button(self, *_):
        ui = self.ui
        seed_fits = not self.seed.places or self.typed_seed() is not None
        ui.generateButton.setEnabled(self.picker.online is True and not self.sending and seed_fits)
        ui.generateButton.setToolTip(
            "Wait for ComfyUI's answer" if self.sending else "This number is too large for a seed, or there is none"
            if not seed_fits else "Send it to ComfyUI, which makes a new file. "
            + ("This one is not changed" if self.texts is None else "Your saved prompt is not changed")
            if self.picker.online else "The chosen ComfyUI isn't online. Point at the monitor to see more")

    def show_job(self, job):
        """How far the job is that was sent last."""
        if job is not self.job:
            return
        ui = self.ui
        ui.generateJob.setVisible(job is not None)
        if job is not None:
            show_progress(job, ui.generateJobLabel, ui.generateJobBar, ui.generateCancelButton)

    def say(self, text):
        self.ui.generateMessage.setText(text)

    def generate(self):
        texts = [box.value if not box.places or view.toPlainText() == box.value else view.toPlainText()
                 for box, view in ((self.positive, self.ui.generatePositiveEdit),
                                   (self.negative, self.ui.generateNegativeEdit))]
        seed, server = self.typed_seed(), self.picker.chosen
        wanted = (*texts, seed)
        made = self.job is None or self.job.active() or self.job.state == comfy_jobs.DONE  # not cancelled or failed
        again = made and self.sent == (wanted, server)
        # a saved prompt may be sent just as it is: its file may be gone, and this makes it again
        if again or self.texts is None and wanted == (self.positive.value, self.negative.value, self.seed.value):
            self.say("Nothing is different from " + ("what you sent last" if again else "this file")
                     + ", so ComfyUI would have nothing new to make. Change a prompt or the seed.")
            return
        changes = [(box, new) for box, new in zip((self.positive, self.negative, self.seed), wanted)
                   if box.places and new != box.value]
        graphs, follows = comfy_boxes.fill(self.graphs, changes)
        self.sending = True
        self.show_button()
        self.say(f"Sending to {server['name']}…")

        stops = self.jobs.stops

        def done(number, said):
            if self.jobs.stops != stops:
                return  # Connect to ComfyUI was turned off in the meantime
            job = comfy_jobs.Job(number, self.path, self.ui_name, server, comfy_jobs.titles_of(graphs["prompt"])) if number else None
            if job:
                self.jobs.add(job)  # also when the window was closed in the meantime
            if not shiboken6.isValid(self.ui):
                return  # closed in the meantime
            self.sending = False
            if job:
                self.job = job
                self.show_job(job)
                self.sent = (wanted, server)
                lines = [f"Sent to {server['name']}" + (f", with seed {seed}." if self.seed.places else ".")
                         + " The new file shows on the Feed if the Feed watches ComfyUI's output folder."]
                if said:
                    lines.append(f"ComfyUI can't run all of it:\n{said}")
                if not follows:
                    lines.append("The workflow drawing in the new file may still show the old text or seed.")
                said = "\n".join(lines)
            self.say(said)
            self.show_button()
        send(self.jobs.manager, server["address"], self.jobs.client, graphs, done)


class WorkflowFinder(QObject):
    """Finds out in the background whether a file has the workflow that ComfyUI ran, for the button in the Gallery and
    the viewers. The file is only read once it has been shown for a moment, so going through many files stays quick."""
    found = Signal()  # an answer came: ask has() again
    answered = Signal(object, str, bool)  # from the thread that reads

    def __init__(self, parent):
        super().__init__(parent)
        self.known = {}  # who asks: (the file, True or False, or None while it isn't known yet)
        self.waiting = {}  # who asks: the file
        self.thread_now = None
        self.timer = QTimer(self, singleShot=True, interval=150)
        self.timer.timeout.connect(self.next)
        self.answered.connect(self.take)

    def has(self, who, path):
        """Whether this file has one, False until it is known. who: anything that tells one asker from another."""
        if self.known.get(who, (None,))[0] != path:
            self.known[who] = path, None
            self.waiting[who] = path
            self.timer.start()
        return self.known[who][1] is True

    def next(self):
        if self.thread_now is None and self.waiting:
            self.thread_now = threading.Thread(target=self.look, args=self.waiting.popitem(), daemon=True)
            self.thread_now.start()

    def look(self, who, path):
        try:
            has = "prompt" in comfy.read_all(path)[3]
        except Exception:  # noqa: BLE001  gone, being written, or not one ComfyUI made
            has = False
        self.answered.emit(who, path, has)

    def take(self, who, path, has):
        self.thread_now = None
        if self.known.get(who, (None,))[0] == path:  # else another file is shown by now
            self.known[who] = path, has
            self.found.emit()
        self.next()

    def shut_down(self):
        self.timer.stop()
        self.waiting.clear()
        if self.thread_now is not None:
            self.thread_now.join(5)


class Generator(QObject):
    """Opens the windows, and keeps their ComfyUI dropdowns the same as the one on the Prompts page."""

    def __init__(self, parent, picker):
        super().__init__(parent)
        self.parent_ui, self.picker = parent, picker  # picker: the Prompts page's
        self.jobs = comfy_jobs.Jobs(self)  # not a window's: closing one doesn't stop what is being sent or followed
        self.windows = []
        self.queue = None  # the Queue window
        self.finder = WorkflowFinder(self)

    def open(self, path, viewer=None):
        """The window for this file. Returns "" or why there is none. viewer: the one it was asked for in. The window
        then belongs to that viewer: it stays in front of it, and closes with it."""
        window = self.opened(path)
        if window is None:
            try:
                graphs = comfy.read_all(path)[3]
            except OSError as exc:
                return f"Couldn't read {Path(path).name}: {exc.strerror or exc}"
            if "prompt" not in graphs:
                return f"There is no ComfyUI workflow in {Path(path).name} that can be sent again."
            window = self.add(GenerateWindow(viewer or self.parent_ui, path, Path(path).name, graphs, self.jobs))
            if viewer is not None:
                viewer.finished.connect(lambda *_: shiboken6.isValid(window.ui) and window.ui.close())
        self.bring_forward(window)
        return ""

    def open_prompt(self, prompt):
        """The window for a saved prompt (prompts.py). Returns "" or why there is none."""
        path, texts = str(prompt.folder), (prompt.text, prompt.negative)
        window = self.opened(path)
        if window is None:
            graphs = prompt.workflow()
            if "prompt" not in graphs:
                return "The workflow kept with this prompt is damaged or missing, so it can't be sent."
            window = self.add(GenerateWindow(self.parent_ui, path, prompt.name(), graphs, self.jobs, texts))
        elif window.texts != texts:  # changed on the Prompts page since; else what was typed in the window stays
            window.fill(prompt.name(), texts)
        self.bring_forward(window)
        return ""

    def opened(self, path):
        """The window that is open for this file or saved prompt, or None."""
        self.windows = [window for window in self.windows if shiboken6.isValid(window.ui)]
        return next((window for window in self.windows if window.path == path and window.ui.isVisible()), None)

    def add(self, window):
        window.picker.show(self.picker.servers, self.picker.chosen)
        window.picker.addressesWanted.connect(self.picker.addressesWanted)
        window.picker.changed.connect(lambda: self.chosen_in(window))
        window.ui.generateQueueButton.clicked.connect(lambda: self.show_queue(window.ui.parent()))
        self.windows.append(window)
        return window

    def show_queue(self, parent=None):
        """The Queue window. parent: the viewer or main window it is asked for from, which it stays in front of."""
        parent = parent or self.parent_ui
        if self.queue is not None and shiboken6.isValid(self.queue.ui):
            if self.queue.ui.parent() is not parent:
                self.queue.ui.close()
        if self.queue is None or not shiboken6.isValid(self.queue.ui) or not self.queue.ui.isVisible():
            self.queue = queue = QueueWindow(parent, self.jobs)
            if parent is not self.parent_ui:
                parent.finished.connect(lambda *_: shiboken6.isValid(queue.ui) and queue.ui.close())
        self.bring_forward(self.queue)

    def dialogs(self):
        """All its windows that are open."""
        return [window.ui for window in (*self.windows, self.queue) if window is not None and shiboken6.isValid(window.ui)]

    def bring_forward(self, window):
        window.ui.show()
        window.ui.raise_()
        window.ui.activateWindow()

    def chosen_in(self, window):
        """Another ComfyUI was chosen in a window: the Prompts page takes it over, and remembers it."""
        self.picker.show(self.picker.servers, window.picker.chosen)
        self.picker.changed.emit()

    def follow(self):
        """The list or the choice was changed on the Prompts page or in Settings."""
        for window in self.windows:
            if shiboken6.isValid(window.ui):
                window.picker.show(self.picker.servers, self.picker.chosen)

    def redraw(self):
        """After a change of theme."""
        for window in self.windows:
            if shiboken6.isValid(window.ui):
                window.picker.show_state()
                window.show_job(window.job)
        if self.queue is not None and shiboken6.isValid(self.queue.ui):
            self.queue.redraw()

    def close_windows(self):
        for dialog in self.dialogs():
            dialog.close()

    def turn_off(self):
        """Connect to ComfyUI was turned off: no windows, and no contact. Jobs that were sent go on in ComfyUI."""
        self.close_windows()
        self.jobs.stop()

    def shut_down(self):
        self.turn_off()
        self.finder.shut_down()
