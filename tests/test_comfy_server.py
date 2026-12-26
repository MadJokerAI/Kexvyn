"""ComfyUI's addresses and the online sign. A small web server in the test plays ComfyUI; the real one is never asked."""
import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import quiet  # noqa: F401  no sound, and no questions to the real ComfyUI
from kexvyn import app as kexvyn_app, comfy_server, websites

APP = QApplication.instance() or QApplication([])


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        QTest.qWait(20)


class ComfyServerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "state.json"
        self.window = None
        self.addCleanup(self.close)

    def close(self):
        if self.window is not None:
            self.window.shut_down()
            self.window.ui.close()
            self.window = None

    def comfy(self, answer=None, status=200, delay=0.0, pause=0.0):
        """A server on a free port. Returns its address and the list of what it was asked. delay: seconds before it
        answers. pause: seconds between the start of its answer and the rest."""
        asked = []
        if answer is None:
            answer = json.dumps({"system": {"comfyui_version": "0.47.0"}, "devices": []})

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append((self.path, self.headers.get("User-Agent")))
                time.sleep(delay)
                try:
                    self.send_response(status)
                    self.end_headers()
                    time.sleep(pause)
                    self.wfile.write(answer.encode())
                except OSError:
                    pass  # Kexvyn didn't wait for it

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def end():
            server.shutdown()
            server.server_close()
        self.addCleanup(end)
        return f"http://127.0.0.1:{server.server_port}/", asked, end

    def open(self, servers=None, chosen=None):
        self.close()
        if servers is not None:
            prompts_folder = self.state.parent / "Prompts"  # or the page asks for one when it is opened
            prompts_folder.mkdir(exist_ok=True)
            self.state.write_text(json.dumps({"comfy_on": True, "comfy_servers": servers, "comfy_server": chosen,
                                              "prompts_folder": str(prompts_folder)}), encoding="utf-8")
        self.window = kexvyn_app.MainWindow(self.state)
        self.window.ui.show()
        return self.window.prompts.comfy

    def test_addresses(self):
        for typed, kept in (("127.0.0.1:8188", "http://127.0.0.1:8188/"), (" http://192.168.10.202:8188 ", "http://192.168.10.202:8188/"),
                            ("localhost:8188/", "http://localhost:8188/"), ("https://box.lan/comfy/", "https://box.lan/comfy/"),
                            ("http://127.0.0.1:8188/?a=1#b", "http://127.0.0.1:8188/"), ("mypc", "http://mypc/"),
                            ("", ""), ("a b", ""), ("ftp://x", ""), ("http://", ""), ("http://x:99999", "")):
            self.assertEqual(comfy_server.fix_address(typed), kept, typed)
        self.assertEqual(comfy_server.tidy(None), comfy_server.DEFAULT)  # settings from before this
        self.assertEqual(comfy_server.tidy([]), [])  # all removed by the user: stays so
        self.assertEqual(comfy_server.tidy([5, {"name": "x"}, {"name": " A ", "address": "10.0.0.2:8188"}]),
                         [{"name": "A", "address": "http://10.0.0.2:8188/"}])

    def test_online_and_offline(self):
        address, asked, end = self.comfy()
        picker = self.open([{"name": "Here", "address": address}, {"name": "Gone", "address": "http://127.0.0.1:9/"}])
        ui = self.window.prompts.ui
        QTest.qWait(200)
        self.assertEqual((asked, picker.timer.isActive()), ([], False))  # nothing is asked before the page is shown
        self.window.go_to_page("prompts")
        wait_for(lambda: picker.online)
        self.assertTrue(picker.timer.isActive())
        self.assertEqual({path for path, _agent in asked}, {"/system_stats"})
        self.assertNotIn("kexvyn", (asked[0][1] or "").lower())
        self.assertIn("Here: Online: ComfyUI 0.47.0", ui.comfyStatusButton.toolTip())
        ui.comfyCombo.setCurrentIndex(1)
        ui.comfyCombo.activated.emit(1)
        self.assertIsNone(picker.online)  # not known yet
        wait_for(lambda: picker.online is False)
        self.assertIn("--listen", ui.comfyStatusButton.toolTip())
        ui.comfyCombo.setCurrentIndex(0)
        ui.comfyCombo.activated.emit(0)
        wait_for(lambda: picker.online)
        end()  # ComfyUI is closed: seen at the next question
        ui.comfyStatusButton.click()
        wait_for(lambda: picker.online is False)
        self.window.go_to_page("video")
        self.assertFalse(picker.timer.isActive())

    def test_off_until_it_is_turned_on(self):
        address, asked, _end = self.comfy()
        servers = [{"name": "Here", "address": address}]
        self.open(servers)
        self.close()  # this saves the settings
        saved = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertIs(saved.pop("comfy_on"), True)
        self.state.write_text(json.dumps(saved), encoding="utf-8")  # as for everyone who hasn't chosen
        self.window = kexvyn_app.MainWindow(self.state)
        self.window.ui.show()
        prompts, feed = self.window.prompts, self.window.feed.ui
        shown = lambda: (prompts.ui.comfyCombo.isHidden(), prompts.ui.comfyStatusButton.isHidden(), feed.feedGenerateButton.isHidden())  # noqa: E731
        self.window.go_to_page("prompts")
        self.window.show_comfy_settings()
        dialog = self.window.settings_dialog
        self.assertEqual((shown(), dialog.comfyOnCheck.isChecked(), dialog.comfyTestButton.isEnabled()), ((True,) * 3, False, False))
        QTest.qWait(300)
        self.assertEqual((asked, prompts.comfy.timer.isActive()), ([], False))  # not contacted
        dialog.comfyOnCheck.click()
        wait_for(lambda: prompts.comfy.online)
        self.assertEqual((shown(), dialog.comfyTestButton.isEnabled(), prompts.comfy.timer.isActive()), ((False,) * 3, True, True))
        dialog.comfyOnCheck.click()
        count = len(asked)
        QTest.qWait(200)
        self.assertEqual((shown(), len(asked), prompts.comfy.timer.isActive()), ((True,) * 3, count, False))
        self.assertEqual(prompts.comfy.servers, servers)  # kept
        self.window.save_state()
        self.assertIs(json.loads(self.state.read_text(encoding="utf-8"))["comfy_on"], False)

    def test_too_slow_once_is_not_offline(self):
        # no answer in time, and one that is begun but not finished. Many seconds, or a slow computer sees it as in time
        for slow in ({"delay": 30}, {"pause": 30}):
            address, _asked, _end = self.comfy(**slow)
            with self.subTest(slow), patch.object(comfy_server, "PATIENCE", 0.2):
                picker = self.open([{"name": "Busy", "address": address}])
                picker.online = True
                self.window.go_to_page("prompts")
                wait_for(lambda: picker.misses == 1)
                self.assertTrue(picker.online, picker.said)
                picker.check()
                wait_for(lambda: picker.online is False)
                self.assertEqual(picker.said, comfy_server.NO_ANSWER)

    def test_something_else_answers(self):
        for answer, status in (("<html>", 200), ("[]", 200), ('{"system": 5}', 200), ("no", 404), ("", 401)):
            address, _asked, _end = self.comfy(answer, status)
            found = []
            manager = comfy_server.new_manager(APP)
            comfy_server.ask_server(manager, address, lambda *said: found.append(said))
            wait_for(lambda: found)
            self.assertFalse(found[0][0], answer)
            self.assertIn("isn't ComfyUI", found[0][1])

    def test_the_list_in_settings_and_the_dropdown(self):
        address, _asked, _end = self.comfy()
        picker = self.open()
        self.window.show_comfy_settings()
        self.window.settings_dialog.comfyOnCheck.setChecked(True)
        self.window.settings_dialog.close()
        combo = self.window.prompts.ui.comfyCombo
        rows = lambda: [combo.itemText(row) for row in range(combo.count())]  # noqa: E731
        self.assertEqual(rows(), ["This PC", "Addresses…"])
        combo.activated.emit(1)  # opens Settings at the right place
        dialog = self.window.settings_dialog
        self.assertTrue(dialog.comfyAddButton.isVisible())
        self.assertEqual(combo.currentIndex(), 0)
        answers = [{"name": "Big", "address": address}, {"name": "Bigger", "address": address}]
        with patch.object(websites, "ask", lambda *_: answers.pop(0)):
            dialog.comfyAddButton.click()
            self.assertEqual((rows(), combo.currentText()), (["This PC", "Big", "Addresses…"], "This PC"))
            combo.activated.emit(1)
            self.assertEqual(picker.chosen["name"], "Big")
            dialog.comfyChangeButton.click()  # another name: it stays the chosen one
        self.assertEqual((rows(), combo.currentText()), (["This PC", "Bigger", "Addresses…"], "Bigger"))
        dialog.comfyTestButton.click()
        wait_for(lambda: "Online" in dialog.comfyTestLabel.text())
        self.assertEqual(dialog.comfyTestLabel.text(), "Bigger: Online: ComfyUI 0.47.0")
        dialog.comfyUpButton.click()
        self.assertEqual((rows()[0], combo.currentText(), dialog.comfyTestLabel.text()), ("Bigger", "Bigger", ""))
        self.window.save_state()
        picker = self.open()  # remembered
        self.assertEqual(picker.chosen, {"name": "Bigger", "address": address})
        self.window.show_comfy_settings()
        dialog = self.window.settings_dialog
        for _ in range(2):
            dialog.comfyRemoveButton.click()
        combo, button = self.window.prompts.ui.comfyCombo, self.window.prompts.ui.comfyStatusButton
        self.assertEqual((combo.currentIndex(), combo.count(), picker.chosen, button.isEnabled()), (-1, 1, None, False))
        self.assertFalse(dialog.comfyTestButton.isEnabled())
        self.window.save_state()
        self.assertEqual(self.open().servers, [])  # not put back

    def test_the_window_for_an_address(self):
        self.open()

        def fill(dialog):
            self.assertEqual((dialog.windowTitle(), dialog.addressEdit.placeholderText()), ("ComfyUI address", "127.0.0.1:8188"))
            dialog.nameEdit.setText("Other PC")
            dialog.addressEdit.setText("a b")
            self.assertFalse(dialog.saveButton.isEnabled())
            dialog.addressEdit.setText("192.168.10.202:8188")
            self.assertTrue(dialog.saveButton.isEnabled())
            return 1
        self.window.show_comfy_settings()
        self.window.settings_dialog.comfyOnCheck.setChecked(True)
        with patch.object(websites.QDialog, "exec", fill):
            self.window.settings_dialog.comfyAddButton.click()
        self.assertEqual(self.window.prompts.comfy.servers[-1], {"name": "Other PC", "address": "http://192.168.10.202:8188/"})


if __name__ == "__main__":
    unittest.main()
