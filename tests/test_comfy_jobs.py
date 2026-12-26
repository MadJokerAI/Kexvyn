"""Following and cancelling jobs in ComfyUI. A small server in the test plays ComfyUI, with its queue, history and web
socket, so nothing is ever generated or cancelled for real."""
import base64
import hashlib
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import quiet  # noqa: F401  no sound, and no questions to the real ComfyUI
from kexvyn import app as kexvyn_app, comfy_jobs
from kexvyn.comfy_jobs import CANCELLED, DONE, FAILED, GONE, RUNNING, WAITING, Job
from test_comfy_server import wait_for
from test_generate import DRAWN, RAN

APP = QApplication.instance() or QApplication([])


class Comfy:
    """Plays ComfyUI: running and waiting are lists of job numbers, history is what /history says about the finished."""

    def __init__(self):
        self.running, self.waiting, self.history, self.version = [], [], {}, "0.47.0"
        self.done, self.asked, self.lines, self.sent = [], [], [], 0  # done: what it was told to do
        self.up = True
        comfy = self

        class Handler(BaseHTTPRequestHandler):
            def say(self, answer, status=200):
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())

            def do_GET(self):
                comfy.asked.append(self.path)
                if not comfy.up:
                    self.close_connection = True
                    return
                if self.path.startswith("/ws"):
                    self.talk()
                elif self.path == "/queue":
                    item = lambda at, name: [at, name, {}, {}, []]  # noqa: E731
                    waiting = [item(at + 10, name) for at, name in enumerate(comfy.waiting)]
                    self.say({"queue_running": [item(0, name) for name in comfy.running],
                              "queue_pending": waiting[::-1]})  # not in order, as in ComfyUI
                elif self.path.startswith("/history/"):
                    name = self.path.split("/")[-1]
                    self.say({name: comfy.history[name]} if name in comfy.history else {})
                else:
                    self.say({"system": {"comfyui_version": comfy.version}})

            def talk(self):
                key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                self.wfile.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                  "Sec-WebSocket-Accept: " + base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
                                  + "\r\n\r\n").encode())
                comfy.lines.append(self.wfile)
                try:
                    self.rfile.read(1)  # until Kexvyn hangs up
                except OSError:
                    pass
                comfy.lines.remove(self.wfile)
                self.close_connection = True

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/prompt":
                    comfy.sent += 1
                    comfy.waiting.append(f"job{comfy.sent}")
                    comfy.client = body["client_id"]
                    self.say({"prompt_id": f"job{comfy.sent}", "number": 1, "node_errors": {}})
                    return
                comfy.done.append((self.path, body))
                if self.path == "/queue":
                    comfy.waiting = [name for name in comfy.waiting if name not in body["delete"]]
                elif self.path == "/interrupt" and body["prompt_id"] in comfy.running:
                    comfy.finish(body["prompt_id"], "error", ["execution_interrupted", {}])
                self.send_response(200)
                self.end_headers()

            def log_message(self, *_):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.address = f"http://127.0.0.1:{self.server.server_port}/"

    def run(self, name):
        self.waiting.remove(name)
        self.running.append(name)

    def finish(self, name, status="success", *messages):
        self.history[name] = {"outputs": {}, "status": {"status_str": status, "messages": [["execution_start", {}], *messages]}}
        self.running.remove(name)

    def tell(self, kind, **data):
        text = json.dumps({"type": kind, "data": data}).encode()
        head = bytes([0x81, len(text)]) if len(text) < 126 else bytes([0x81, 126]) + len(text).to_bytes(2, "big")
        for line in self.lines:
            line.write(head + text)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.comfy = Comfy()
        self.addCleanup(self.comfy.close)
        self.parent = QObject()
        self.jobs = comfy_jobs.Jobs(self.parent)
        self.addCleanup(self.jobs.stop)

    def add(self, name, waiting=True):
        (self.comfy.waiting if waiting else self.comfy.running).append(name)
        job = Job(name, "a.png", "a.png", {"name": "Here", "address": self.comfy.address}, {"6": "KSampler", "9": "Save"})
        self.jobs.add(job)
        return job

    def test_from_waiting_to_done(self):
        self.comfy.running, self.comfy.waiting = ["theirs"], ["theirs2"]
        job = self.add("mine")
        wait_for(lambda: job.before == 2)
        self.assertEqual((job.state, job.words()), (WAITING, "Waiting, 2 before it"))
        wait_for(lambda: self.comfy.lines)
        self.comfy.finish("theirs")
        self.comfy.waiting.remove("theirs2")
        self.comfy.run("mine")
        self.comfy.tell("executing", node="6", prompt_id="mine")
        wait_for(lambda: job.state == RUNNING)
        self.assertEqual(job.words(), "Generating: KSampler")
        self.comfy.tell("progress", value=5, max=20, node="6", prompt_id="mine")
        self.comfy.tell("progress", value=9, max=9, node="6", prompt_id="another")  # not ours
        self.comfy.tell("crystools.monitor", cpu=5)
        self.comfy.tell("status", status={"exec_info": {"queue_remaining": 1}})
        wait_for(lambda: job.most)
        QTest.qWait(100)
        self.assertEqual(job.words(), "Generating: KSampler, 5 of 20")
        self.comfy.tell("executing", node="9", prompt_id="mine")
        wait_for(lambda: job.step == "Save")
        self.assertEqual(job.most, 0)  # a new step begins from nothing
        self.comfy.finish("mine")
        self.comfy.tell("execution_success", prompt_id="mine")
        wait_for(lambda: job.state == DONE)
        wait_for(lambda: not self.comfy.lines)  # nothing going on: no longer listening, or asking
        count = len(self.comfy.asked)
        QTest.qWait(2500)
        self.assertEqual((len(self.comfy.asked), self.jobs.timer.isActive()), (count, False))

    def test_an_error_and_a_job_that_is_gone(self):
        failed, gone = self.add("bad", waiting=False), self.add("gone")
        self.comfy.finish("bad", "error", ["execution_error", {"node_type": "KSampler", "exception_message": "Out of memory\n" + "x" * 900}])
        self.comfy.waiting.clear()  # removed in ComfyUI
        wait_for(lambda: not failed.active() and not gone.active())
        self.assertEqual((failed.state, gone.state), (FAILED, GONE))
        self.assertTrue(failed.words().startswith("ComfyUI stopped with an error:\nKSampler: Out of memory"))
        self.assertLess(len(failed.words()), 600)

    def test_no_contact_is_never_done(self):
        job = self.add("mine", waiting=False)
        wait_for(lambda: job.state == RUNNING)
        self.comfy.up = False
        wait_for(lambda: job.lost)
        self.assertIn("No contact with Here", job.words())
        self.assertTrue(job.active())
        self.comfy.up = True
        wait_for(lambda: not job.lost)
        self.assertEqual(job.state, RUNNING)

    def test_cancel_only_ones_own(self):
        self.comfy.running, self.comfy.waiting = ["theirs"], ["theirs2"]
        waiting = self.add("mine")
        wait_for(lambda: waiting.before == 2)
        self.jobs.cancel(waiting)
        self.assertTrue(waiting.cancelling)
        wait_for(lambda: waiting.state == CANCELLED)
        self.assertEqual(self.comfy.done, [("/queue", {"delete": ["mine"]})])
        self.assertEqual((self.comfy.running, self.comfy.waiting), (["theirs"], ["theirs2"]))
        self.comfy.finish("theirs")
        running = self.add("mine2", waiting=False)
        wait_for(lambda: running.state == RUNNING)
        self.jobs.cancel(running)
        wait_for(lambda: running.state == CANCELLED)
        self.assertEqual(self.comfy.done[1:], [("/interrupt", {"prompt_id": "mine2"})])
        self.jobs.cancel(running)  # not twice
        QTest.qWait(200)
        self.assertEqual(len(self.comfy.done), 2)

    def test_cancel_when_it_has_just_finished(self):
        job = self.add("mine", waiting=False)
        wait_for(lambda: job.state == RUNNING)
        self.comfy.finish("mine")
        self.comfy.running.append("theirs")
        self.jobs.cancel(job)
        wait_for(lambda: not job.active())
        self.assertEqual((job.state, self.comfy.done, self.comfy.running), (DONE, [], ["theirs"]))

    def test_cancel_just_as_it_begins(self):
        job = self.add("mine")
        wait_for(lambda: "/queue" in self.comfy.asked)
        real = self.jobs.places

        def begins(queue):  # right after ComfyUI said that it is waiting
            found = real(queue)
            if job.cancelling and "mine" in self.comfy.waiting:
                self.comfy.run("mine")
            return found
        with patch.object(self.jobs, "places", begins):
            self.jobs.cancel(job)
            wait_for(lambda: job.state == CANCELLED)
        self.assertEqual(self.comfy.done[-1], ("/interrupt", {"prompt_id": "mine"}))

    def test_an_old_comfyui(self):
        self.comfy.version = "0.3.40"  # it would stop whatever is running
        job = self.add("mine", waiting=False)
        wait_for(lambda: job.state == RUNNING)
        self.jobs.cancel(job)
        wait_for(lambda: job.note)
        self.assertEqual((job.cancelling, self.comfy.done), (False, []))
        self.assertIn("too old", job.words())


class WindowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.comfy = comfy = Comfy()
        self.addCleanup(comfy.close)
        folder = Path(temp.name)
        (folder / "state.json").write_text(json.dumps({"comfy_on": True, "comfy_servers": [
            {"name": "Here", "address": comfy.address}]}), encoding="utf-8")
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.setText("prompt", json.dumps(RAN))
        image.setText("workflow", json.dumps(DRAWN))
        self.path = str(folder / "a.png")
        image.save(self.path)
        self.window = window = kexvyn_app.MainWindow(folder / "state.json")
        self.addCleanup(window.ui.close)
        self.addCleanup(window.shut_down)
        window.ui.show()

    def test_the_queue_window(self):
        comfy, window, jobs = self.comfy, self.window, self.window.generator.jobs
        window.prompts.ui.comfyQueueButton.click()
        queue = window.generator.queue
        ui = queue.ui
        self.assertTrue(ui.isVisible() and ui.queueEmptyLabel.isVisible())
        self.assertFalse(ui.queueClearButton.isEnabled())
        comfy.waiting = ["theirs"]
        for name in ("one", "two", "a very long name " * 20):
            comfy.waiting.append(name)
            jobs.add(Job(name, name, name, {"name": "Here", "address": comfy.address}, {"6": "KSampler"}))
        rows = queue.rows
        self.assertEqual([row.job.id for row in rows][:2], ["one", "two"])
        QTest.qWait(50)
        self.assertGreater(rows[0].y(), rows[1].y())  # the newest is at the top
        self.assertEqual((ui.queueEmptyLabel.isVisible(), ui.width()), (False, 560))  # a long name makes nothing wider
        wait_for(lambda: rows[1].label.text() == "Waiting, 2 before it")
        comfy.waiting.remove("theirs")
        comfy.run("one")
        wait_for(lambda: comfy.lines)
        comfy.tell("progress", value=5, max=20, node="6", prompt_id="one")
        wait_for(lambda: rows[0].bar.isVisible())
        self.assertEqual((rows[0].label.text(), rows[0].bar.value(), rows[1].bar.isVisible()), ("Generating: KSampler, 5 of 20", 5, False))
        rows[1].button.click()
        wait_for(lambda: rows[1].label.text() == "Cancelled.")
        self.assertEqual(comfy.done, [("/queue", {"delete": ["two"]})])  # that one only
        self.assertTrue(rows[1].button.isHidden() and rows[0].button.isVisible())
        ui.queueClearButton.click()
        self.assertEqual([row.job.id for row in queue.rows][0], "one")
        self.assertEqual((len(queue.rows), len(jobs.jobs), ui.queueClearButton.isEnabled()), (2, 2, False))
        window.prompts.ui.comfyQueueButton.click()  # the same window, not another
        self.assertIs(window.generator.queue, queue)
        window.pick_theme("Light")
        self.assertNotIn("#1d2027", ui.styleSheet())  # the dark colour of a row
        window.pick_theme("Dark")
        self.assertIn("#1d2027", ui.styleSheet())
        # from a viewer's window: it goes with that viewer
        viewer = window.feed.new_viewer([self.path], 0)
        window.generate_again(self.path, viewer)
        window.generator.windows[-1].ui.generateQueueButton.click()
        ui = window.generator.queue.ui
        self.assertEqual((ui.parent() is viewer, len(window.generator.queue.rows)), (True, 2))
        viewer.close()
        self.assertFalse(shiboken6.isValid(ui) and ui.isVisible())
        window.prompts.ui.comfyQueueButton.click()
        ui = window.generator.queue.ui
        self.assertIs(ui.parent(), window.ui)
        window.show_comfy_settings()
        window.settings_dialog.comfyOnCheck.click()
        self.assertFalse(shiboken6.isValid(ui) and ui.isVisible())
        self.assertTrue(window.prompts.ui.comfyQueueButton.isHidden())

    def test_in_the_generate_window(self):
        comfy, window, path = self.comfy, self.window, self.path
        window.generate_again(path)
        made = window.generator.windows[-1]
        ui = made.ui
        self.assertTrue(ui.generateJob.isHidden())  # nothing sent yet
        wait_for(ui.generateButton.isEnabled)
        ui.generateButton.click()
        wait_for(lambda: comfy.lines)
        self.assertIn(comfy.client, next(page for page in comfy.asked if page.startswith("/ws")))
        self.assertEqual((ui.generateJobLabel.text(), ui.generateJobBar.isHidden()), ("Waiting", True))
        comfy.run("job1")
        comfy.tell("progress", value=5, max=20, node="6", prompt_id="job1")
        wait_for(lambda: ui.generateJobBar.isVisible())
        self.assertEqual((ui.generateJobBar.value(), ui.generateJobBar.maximum()), (5, 20))
        self.assertEqual(ui.generateJobLabel.text(), "Generating: KSampler, 5 of 20")
        self.assertIsNotNone(made.sent)
        ui.close()  # the job goes on, and is there again
        window.generate_again(path)
        ui = window.generator.windows[-1].ui
        self.assertIn("5 of 20", ui.generateJobLabel.text())
        ui.generateCancelButton.click()
        self.assertFalse(ui.generateCancelButton.isEnabled())
        wait_for(lambda: ui.generateJobLabel.text() == "Cancelled.")
        self.assertTrue(ui.generateCancelButton.isHidden() and ui.generateJobBar.isHidden())
        wait_for(ui.generateButton.isEnabled)
        ui.generateSeedCombo.setCurrentIndex(2)  # a seed of one's own
        ui.generateSeedEdit.setText("7")
        ui.generateButton.click()
        wait_for(lambda: "job2" in comfy.waiting and ui.generateCancelButton.isVisible())
        ui.generateButton.click()
        self.assertIn("Nothing is different", ui.generateMessage.text())
        ui.generateCancelButton.click()
        wait_for(lambda: ui.generateJobLabel.text() == "Cancelled.")
        ui.generateButton.click()  # the same once more: the cancelled one made nothing
        wait_for(lambda: comfy.lines and "job3" in comfy.waiting)
        window.show_comfy_settings()
        window.settings_dialog.comfyOnCheck.click()  # off: no contact, and the job is left alone
        wait_for(lambda: not comfy.lines)
        count = len(comfy.asked)
        QTest.qWait(2300)
        self.assertEqual((len(comfy.asked), comfy.waiting), (count, ["job3"]))


if __name__ == "__main__":
    unittest.main()
