"""The jobs Kexvyn has sent to ComfyUI: where they are in its queue, how far they are, and Cancel.

What a job's state is comes only from ComfyUI's own lists: /queue (waiting and running) and /history (finished), asked
every few seconds. In between, ComfyUI tells over a web socket which step it is on and how far. Both only happen while
one of Kexvyn's jobs is waiting or running. Only jobs in this list are ever cancelled, each by its own number.
"""
import json
import re
import time
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QAbstractSocket, QNetworkReply, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket

from . import comfy_server

WAITING, RUNNING, DONE, FAILED, CANCELLED, GONE = "waiting", "running", "done", "failed", "cancelled", "gone"
EVERY = 2  # seconds between two looks at the queue
LARGE, SELDOM = 1_000_000, 10  # a queue of this many bytes (it holds whole workflows) is looked at less often
PATIENCE = 10  # seconds
CAN_STOP_ONE = (0, 3, 60)  # from this version on, ComfyUI can be told to stop one given job. Before: whatever is running
LONGEST = 500  # letters of an error that are shown


@dataclass(eq=False)
class Job:
    id: str  # the number ComfyUI gave it
    path: str  # the file or saved prompt it was sent from
    name: str  # what that is called
    server: dict  # {"name", "address"}
    titles: dict = field(default_factory=dict)  # the workflow's node ids and their names
    sent: str = field(default_factory=lambda: time.strftime("%H:%M"))
    state: str = WAITING
    before: int = 0  # how many are ahead of it, running ones too
    step: str = ""  # the name of the node ComfyUI is on
    value: int = 0  # how far that step is, out of most; most 0: not known
    most: int = 0
    error: str = ""
    note: str = ""  # why it couldn't be cancelled
    lost: bool = False  # ComfyUI didn't answer the last time
    cancelling: bool = False
    stopping: bool = False  # ComfyUI was told to stop it

    def active(self):
        return self.state in (WAITING, RUNNING)

    def words(self):
        """Where it is, in words."""
        if self.state == DONE:
            return "Done."
        if self.state == CANCELLED:
            return "Cancelled."
        if self.state == FAILED:
            return f"ComfyUI stopped with an error:\n{self.error}"
        if self.state == GONE:
            return "ComfyUI no longer has this job. It was removed there, or ComfyUI was restarted."
        if self.lost:
            return f"No contact with {self.server['name']}. Trying again…"
        if self.cancelling:
            return "Cancelling…" + (" ComfyUI stops when the step it is on allows it." if self.state == RUNNING else "")
        if self.state == WAITING:
            text = f"Waiting, {self.before} before it" if self.before else "Waiting"
        else:
            text = "Generating" + (f": {self.step}" if self.step else "")
            text += f", {self.value} of {self.most}" if self.most else ""
        return text + (f"\n{self.note}" if self.note else "")


def titles_of(graph):
    return {str(name): str((node.get("_meta") or {}).get("title") or node.get("class_type") or "")
            for name, node in graph.items() if isinstance(node, dict)}


class Jobs(QObject):
    """All jobs sent since Kexvyn started. They go on in ComfyUI when Kexvyn is closed; it just stops looking."""
    changed = Signal(object)  # this job
    cleared = Signal()  # some were taken off the list

    def __init__(self, parent):
        super().__init__(parent)
        self.manager = comfy_server.new_manager(self)
        self.client = uuid.uuid4().hex  # who sent it: ComfyUI tells the steps to this one. New each time, says nothing
        self.jobs = []
        self.stops = 0  # how often stop() was called: a job sent before that is not followed
        self.sockets = {}  # address: QWebSocket
        self.asking = set()  # the addresses being asked for their queue
        self.waits = {}  # address: seconds until it is asked again
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.tick)

    def add(self, job):
        self.jobs.append(job)
        self.waits[job.server["address"]] = 0
        self.timer.start()
        self.tick()
        self.changed.emit(job)

    def last(self, path):
        """The job last sent from this file or saved prompt that is still going on, or None."""
        return next((job for job in reversed(self.jobs) if job.path == path and job.active()), None)

    def active(self, address):
        return [job for job in self.jobs if job.active() and job.server["address"] == address]

    def clear_finished(self):
        self.jobs = [job for job in self.jobs if job.active()]
        self.cleared.emit()

    def stop(self):
        """Stop looking and listening, and forget the jobs. In ComfyUI they go on."""
        self.stops += 1
        self.jobs.clear()
        self.timer.stop()
        for address in list(self.sockets):
            self.hang_up(address)

    # ----- asking
    def ask(self, address, page, done, body=None):
        """done(ComfyUI's answer or None when there is none, how large it is) is called later. body: something to do."""
        request = QNetworkRequest(QUrl(address + page))
        request.setTransferTimeout(PATIENCE * 1000)
        if body is None:
            reply = self.manager.get(request)
        else:
            request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            reply = self.manager.post(request, json.dumps(body).encode())

        def finished():
            reply.deleteLater()
            data = bytes(reply.readAll().data())
            answer = None
            if reply.error() == QNetworkReply.NetworkError.NoError:
                try:
                    answer = json.loads(data) if body is None else {}
                except ValueError:
                    pass
            done(answer if isinstance(answer, dict) else None, len(data))
        reply.finished.connect(finished)

    def tick(self):
        """Every second: look at the queues whose turn it is, and listen where a job is going on."""
        addresses = {job.server["address"] for job in self.jobs if job.active()}
        for address in list(self.sockets):
            if address not in addresses:
                self.hang_up(address)
        if not addresses:
            self.timer.stop()
        for address in addresses:
            self.listen(address)
            self.waits[address] = self.waits.get(address, 0) - 1
            if self.waits[address] < 0:
                self.look(address)

    def look(self, address):
        """Where the jobs are, from the queue. One that isn't there any more is looked up among the finished ones."""
        if address in self.asking:
            return
        self.asking.add(address)
        asked_about = self.active(address)  # not one that is sent while the answer is on its way

        def answered(queue, size):
            self.asking.discard(address)
            self.waits[address] = (SELDOM if size > LARGE else EVERY) - 1
            places = self.places(queue)
            for job in asked_about:
                if not job.active() or job not in self.jobs:
                    continue
                job.lost = places is None
                if places is not None and job.id in places:
                    self.place(job, places[job.id])
                elif places is not None:
                    self.look_up(job)
                self.changed.emit(job)
        self.ask(address, "queue", answered)

    @staticmethod
    def places(queue):
        """{job number: how many are before it, or None while it is running}. None when this isn't a queue."""
        try:
            running = [item[1] for item in queue["queue_running"]]
            waiting = [item[1] for item in sorted(queue["queue_pending"], key=lambda item: item[0])]
        except (TypeError, KeyError, IndexError):
            return None
        return dict.fromkeys(running) | {name: len(running) + at for at, name in enumerate(waiting)}

    def place(self, job, before):
        if before is None:
            job.state = RUNNING
            if job.cancelling and not job.stopping:  # it began just before it was to be taken out of the queue
                self.cancel(job)
        else:
            job.before = before

    def look_up(self, job):
        """Not in the queue: finished, or gone."""
        def answered(history, _size):
            if not job.active() or job not in self.jobs:
                return
            if history is None:
                job.lost = True
            elif job.id not in history:
                job.state = CANCELLED if job.cancelling else GONE
            else:
                status = (history[job.id] or {}).get("status") or {}
                messages = {message[0]: message[1] for message in status.get("messages") or []}
                if "execution_interrupted" in messages:
                    job.state = CANCELLED
                elif status.get("status_str") == "error" or "execution_error" in messages:
                    job.state = FAILED
                    job.error = self.error_text(messages.get("execution_error") or {})
                else:
                    job.state = DONE
            self.changed.emit(job)
        self.ask(job.server["address"], f"history/{job.id}", answered)

    @staticmethod
    def error_text(error):
        said = str(error.get("exception_message") or "").strip() or "It gave no reason. Look in ComfyUI's own window."
        said = said if len(said) <= LONGEST else said[:LONGEST] + "…"
        return f"{error['node_type']}: {said}" if error.get("node_type") else said

    # ----- listening
    def listen(self, address):
        socket = self.sockets.get(address)
        if socket is None:
            socket = self.sockets[address] = QWebSocket(parent=self)
            socket.setProxy(self.manager.proxy())
            socket.textMessageReceived.connect(lambda text: self.told(address, text))
        if socket.state() == QAbstractSocket.SocketState.UnconnectedState:  # also when the line was cut
            socket.open(QUrl(re.sub("^http", "ws", address) + f"ws?clientId={self.client}"))

    def hang_up(self, address):
        socket = self.sockets.pop(address)
        socket.textMessageReceived.disconnect()
        socket.abort()
        socket.deleteLater()

    def told(self, address, text):
        """ComfyUI says something. Only how far a job is, is taken from it; that one is finished is looked up."""
        try:
            message = json.loads(text)
            kind, data = message["type"], message["data"]
            job = next((job for job in self.active(address) if job.id == data.get("prompt_id")), None)
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        if job is None:
            return
        if kind in ("execution_success", "execution_error", "execution_interrupted"):
            self.waits[address] = 0  # look at the next tick
            return
        if kind not in ("executing", "progress") or data.get("node") is None:
            return
        job.state, job.lost = RUNNING, False
        step = job.titles.get(str(data["node"]), "")
        if kind == "progress" and type(data.get("value")) in (int, float) and type(data.get("max")) in (int, float):
            job.value, job.most = int(data["value"]), int(data["max"])
        elif step != job.step:
            job.value = job.most = 0
        job.step = step
        self.changed.emit(job)

    # ----- cancelling
    def cancel(self, job):
        """Take it out of the queue, or stop it when it is running. Where it is, is asked right before that."""
        if not job.active() or job not in self.jobs:
            return
        address = job.server["address"]
        job.cancelling, job.note = True, ""
        self.changed.emit(job)

        def cannot(why):
            job.cancelling, job.stopping, job.note = False, False, why
            self.changed.emit(job)

        def told(answer, _size):
            if answer is None:
                cannot("Couldn't cancel it: ComfyUI didn't answer.")
            self.waits[address] = 0

        def version_known(system, _size):
            try:
                found = re.match(r"v?(\d+)\.(\d+)\.(\d+)", system["system"]["comfyui_version"])
                can_stop = tuple(map(int, found.groups())) >= CAN_STOP_ONE
            except (TypeError, KeyError, AttributeError):
                can_stop = False
            self.ask(address, "queue", lambda queue, _size: queue_known(queue, can_stop))

        def queue_known(queue, can_stop):
            if not job.active() or job not in self.jobs:
                return
            places = self.places(queue)
            if places is None:
                cannot("Couldn't cancel it: ComfyUI didn't answer.")
            elif job.id not in places:
                self.waits[address] = 0  # finished in the meantime
            elif places[job.id] is not None:
                self.ask(address, "queue", told, {"delete": [job.id]})
            elif can_stop:
                job.stopping = True
                self.ask(address, "interrupt", told, {"prompt_id": job.id})
            else:
                cannot("This ComfyUI is too old to stop one given job. Stop it in ComfyUI itself.")
        self.ask(address, "system_stats", version_known)
