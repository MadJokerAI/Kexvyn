"""The names of Civitai's models (kexvyn/civitai.py). A small web server in the test plays Civitai; the real one is never
asked."""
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

import shiboken6
from PySide6.QtCore import QPoint, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTextBrowser

import test_parameters
import quiet  # noqa: F401  no sound, and no questions to the real Civitai
from kexvyn import app as kexvyn_app, civitai, feed_page, prompts, widgets
from kexvyn.widgets import copy_setting, settings_text, shown_settings

APP = QApplication.instance() or QApplication([])
names = civitai.names
ANSWERS = {"128713": (200, {"id": 128713, "name": "8", "model": {"name": "DreamShaper", "type": "Checkpoint"}}),
           "555": (200, {"id": 555, "name": "v1.0", "model": {"name": "Winter's <style>", "type": "LORA"}}),
           "by-hash/879db523c3": (200, {"id": 128713, "name": "8", "model": {"name": "DreamShaper"}}),
           "by-hash/7c6bad76eb54": (404, {"error": "No model"}),
           "404": (404, {"error": "No model"}), "500": (500, {}), "200": (200, ["strange"])}
TEXT = """a red fox
Steps: 25, Seed: 42, Civitai resources: [{"type":"checkpoint","modelVersionId":128713},\
{"type":"lora","weight":0.6,"modelVersionId":555}]"""


def wait_for(check, seconds=10):
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        QTest.qWait(20)


class CivitaiTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.state, self.window = self.dir / "state.json", None
        self.asked = asked = []

        class Handler(BaseHTTPRequestHandler):
            # the connection stays open, as with Civitai. When a server closes it after each answer, Qt now and then sends
            # a question a second time by itself, and the count of what was asked is wrong
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                asked.append((self.path, dict(self.headers)))
                status, answer = ANSWERS[self.path.strip("/")]
                self.send_response(status)
                self.send_header("Set-Cookie", "who=you")
                body = json.dumps(answer).encode()
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = patch.object(civitai, "ADDRESS", f"http://127.0.0.1:{server.server_port}/")
        address.start()
        self.addCleanup(address.stop)
        self.addCleanup(lambda: names.start(False, self.dir / "off.json"))
        self.addCleanup(lambda: names.set_site("civitai.com"))
        self.addCleanup(self.close)

    picture = test_parameters.ParametersTest.picture

    def close(self):
        if self.window is not None:
            self.window.shut_down()
            self.window.ui.close()
            self.window = None
            widgets._shown.clear()  # or the next test would ask for this window's names too

    def open(self):
        self.close()
        self.window = kexvyn_app.MainWindow(self.state)
        self.window.ui.show()
        return self.window

    def tip(self, view, words):
        """What is shown when the mouse is over these words."""
        return view.document().find(words).charFormat().toolTip()

    def paths(self):
        return sorted(path for path, _headers in self.asked)

    def test_off_asks_nothing(self):
        names.start(False, self.dir / "names.json")
        self.assertEqual(names.named("Civitai ID 555", ask=True), "Civitai ID 555")
        self.assertEqual(names.with_names("civitai id 555"), "civitai id 555")
        self.assertEqual((names.hint("Civitai ID 555"), names.hint("Euler a")), (civitai.HINT_OFF, ""))
        QTest.qWait(200)
        self.assertEqual((self.asked, list(self.dir.iterdir())), ([], []))

    def test_names_are_asked_for_once_and_kept(self):
        file = self.dir / "names.json"
        names.start(True, file)
        both = "Civitai ID 128713\nurn:air:sdxl:lora:civitai:77@555"
        self.assertEqual(names.named(both, ask=True), both)
        self.assertEqual(names.hint("Civitai ID 555"), civitai.HINT_ASKING)
        names.named(both, ask=True)  # shown again before the answer
        wait_for(lambda: len(names.known) == 2 and file.exists())
        self.assertEqual(names.named(both), "DreamShaper 8\nWinter's <style> v1.0")
        self.assertEqual(names.with_names("civitai id 128713"), "civitai id 128713\ndreamshaper 8")
        self.assertEqual(self.paths(), ["/128713", "/555"])
        names.start(True, file)  # another day
        self.assertEqual(names.named(both, ask=True), "DreamShaper 8\nWinter's <style> v1.0")
        QTest.qWait(200)
        self.assertEqual(len(self.asked), 2)
        for _path, headers in self.asked:  # nothing but the number
            self.assertEqual(set(headers) - {"Host", "User-Agent", "Accept-Encoding", "Accept-Language", "Connection"}, set())
        names.set_on(False)  # turned off: the number again, and the file is gone
        self.assertEqual((names.named(both), file.exists()), (both, False))

    def test_no_name(self):
        names.start(True, self.dir / "names.json")
        for number in ("404", "200"):
            names.named(f"Civitai ID {number}", ask=True)
            wait_for(lambda: number in names.gone)
            names.named(f"Civitai ID {number}", ask=True)
            self.assertEqual((names.hint(f"Civitai ID {number}"), names.page(f"Civitai ID {number}")), (civitai.HINT_GONE, ""))
        names.named("Civitai ID 500", ask=True)
        wait_for(lambda: names.later)
        names.named("Civitai ID 500", ask=True)  # left alone for a while, but not the others
        self.assertEqual((names.hint("Civitai ID 500"), names.rest_until), (civitai.HINT_NO_ANSWER, 0.0))
        with patch.object(civitai, "MANY", 1):  # Civitai is down: all are
            names.later = {}
            names.named("Civitai ID 500", ask=True)
            wait_for(lambda: names.rest_until)
        names.named("Civitai ID 555", ask=True)
        self.assertEqual(names.hint("Civitai ID 555"), civitai.HINT_NO_ANSWER)
        QTest.qWait(100)
        self.assertEqual(self.paths(), ["/200", "/404", "/500", "/500"])
        names.rest_until = 0.0
        names.named("Civitai ID 555", ask=True)
        wait_for(lambda: names.known)
        self.assertFalse((self.dir / "names.json").with_suffix(".json.part").exists())

    def test_fingerprints(self):
        rows = [("LoRA", "mine"), ("LoRA strength", "1"), ("LoRA hash", "7C6BAD76EB54"), ("LoRA", "old"), ("LoRA hash", "7460a6fa"),
                ("LoRA", "none"), ("Model", "dream_v8"), ("Model hash", "879db523c3"), ("Seed", "5")]
        self.assertEqual(civitai.hashes(rows), ["7C6BAD76EB54", "", "", "7460a6fa", "", "", "879db523c3", "", ""])
        view = QTextBrowser()
        self.addCleanup(shiboken6.delete, view)  # or it would be drawn again in the other tests
        names.start(False, self.dir / "names.json")
        widgets.show_settings(view, rows)
        QTest.qWait(100)
        self.assertEqual(self.asked, [])  # off
        names.start(True, self.dir / "names.json")
        names.found.connect(widgets.redraw_settings)
        self.addCleanup(names.found.disconnect, widgets.redraw_settings)
        widgets.show_settings(view, rows)
        wait_for(lambda: names.gone and "civitai:128713" in view.toHtml())
        self.assertEqual(self.paths(), ["/by-hash/7c6bad76eb54", "/by-hash/879db523c3"])  # not the old kind, of 8
        self.assertEqual(self.tip(view, "dream_v8"), "DreamShaper 8\nOpen the model's page on civitai.com in your browser")
        self.assertEqual((self.tip(view, "mine"), view.toHtml().count("civitai:")), ("", 1))
        self.assertEqual(shown_settings(view), rows)  # the file's own names stay
        names.start(True, self.dir / "names.json")  # another day: known
        self.assertEqual(names.of_hash("879DB523C3", ask=True), ("128713", "DreamShaper 8"))
        QTest.qWait(100)
        self.assertEqual(len(self.asked), 2)

    def test_damaged_file_and_no_internet(self):
        file = self.dir / "names.json"
        for text in ("{", "[1]", '{"5": 7, "x": "y", "6": ""}'):
            file.write_text(text, encoding="utf-8")
            names.start(True, file)
            self.assertEqual(names.known, {}, text)
        with patch.object(civitai, "ADDRESS", "http://127.0.0.1:9/"):
            names.named("Civitai ID 555", ask=True)
            wait_for(lambda: names.rest_until)
        self.assertEqual(names.named("Civitai ID 555"), "Civitai ID 555")
        names.named("Civitai ID 555", ask=True)

    def test_in_the_window(self):
        window = self.open()
        self.assertFalse(names.on)  # off from the start
        path = self.picture("a.png", parameters=TEXT)
        window.go_to_page("metadata")
        window.read_prompts(str(path))
        view = window.ui.promptSettingsView
        wait_for(lambda: "Civitai ID 128713" in view.toPlainText())
        self.assertEqual(self.tip(view, "Civitai ID 128713"), civitai.HINT_OFF)
        self.assertEqual(self.asked, [])
        copy_setting(view, QUrl("names:"))  # a click on the number
        dialog = window.settings_dialog
        self.assertTrue(dialog.isVisible() and dialog.civitaiNamesCheck.isVisible())
        self.assertFalse(dialog.civitaiNamesCheck.isChecked())
        glow = dialog.names_glow  # around the setting for a moment, and a click goes through it
        wait_for(lambda: glow.isVisible() and glow.strength == 1)
        self.assertTrue(glow.geometry().contains(dialog.civitaiNamesCheck.geometry()))
        self.assertIsNot(dialog.childAt(dialog.civitaiNamesCheck.mapTo(dialog, QPoint(8, 8))), glow)
        glow.fade.setCurrentTime(glow.fade.duration() - 1)
        wait_for(lambda: not glow.isVisible())
        dialog.civitaiNamesCheck.click()
        wait_for(lambda: "DreamShaper 8" in view.toPlainText() and "Winter's <style> v1.0" in view.toPlainText())
        self.assertNotIn("Civitai ID", view.toPlainText())
        # the names are links to the models' pages, and only a click opens one
        self.assertIn('href="civitai:128713"', view.toHtml())
        self.assertEqual(self.tip(view, "DreamShaper"), "Open the model's page on civitai.com in your browser")
        with patch.object(widgets.QDesktopServices, "openUrl") as opened:
            copy_setting(view, QUrl("civitai:128713"))
            opened.assert_called_once_with(QUrl("https://civitai.com/model-versions/128713"))
        # the other website, chosen in Settings
        combo = dialog.civitaiSiteCombo
        self.assertTrue(combo.isEnabled())
        combo.setCurrentIndex(combo.findData("civitai.red"))
        combo.activated.emit(combo.currentIndex())
        self.assertIn("civitai.red", self.tip(view, "DreamShaper"))
        with patch.object(widgets.QDesktopServices, "openUrl") as opened:
            copy_setting(view, QUrl("civitai:128713"))
            opened.assert_called_once_with(QUrl("https://civitai.red/model-versions/128713"))
        self.assertEqual({path for path, _headers in self.asked}, {"/128713", "/555"})  # it isn't asked for names
        self.assertIn("Model: DreamShaper 8", settings_text(shown_settings(view)))
        self.assertTrue(feed_page.has_words(feed_page.searchable(path), "fox dreamshaper"))
        window = self.open()  # remembered
        self.assertTrue(names.on)
        self.assertEqual((len(names.known), names.site), (2, "civitai.red"))
        window.show_app_settings()
        self.assertEqual(window.settings_dialog.civitaiSiteCombo.currentText(), "civitai.red (adult)")
        window.settings_dialog.civitaiNamesCheck.click()
        self.assertFalse(window.settings_dialog.civitaiSiteCombo.isEnabled())
        self.assertFalse(names.on or self.state.with_suffix(".civitai.json").exists())
        self.open()
        self.assertFalse(names.on)

    def test_gallery_and_prompts_keep_the_number(self):
        folder, prompts_folder = self.dir / "Gallery", self.dir / "Prompts"
        folder.mkdir()
        prompts_folder.mkdir()
        self.state.write_text(json.dumps({"gallery": str(folder), "gallery_folders": [str(folder)], "prompts_folder": str(prompts_folder),
                                          "civitai_names": True}), encoding="utf-8")
        prompt = prompts.new_prompt(prompts_folder)
        prompt.text, prompt.settings = "a fox", [["Model", "Civitai ID 128713"]]
        prompt.save()
        window = self.open()
        gallery = window.gallery
        item = gallery.gallery.add(self.picture("a.png", parameters=TEXT))
        info = folder / item / "info.json"
        before = info.read_bytes()
        window.go_to_page("gallery")
        gallery.refresh()
        gallery.ui.galleryModelsButton.setChecked(True)
        wait_for(lambda: gallery.ui.galleryModelsList.item(0).text() == "DreamShaper 8  (1)")
        self.assertIn("dreamshaper 8", gallery.search_text(gallery.data["items"][0]))
        self.assertEqual(info.read_bytes(), before)
        window.go_to_page("prompts")
        page = window.prompts
        page.ui.promptsList.setCurrentRow(0)
        wait_for(lambda: page.ui.promptSettingsTable.rowCount() == 1)
        cell = page.ui.promptSettingsTable.item(0, 1)
        self.assertEqual((cell.text(), cell.toolTip()), ("Civitai ID 128713", "DreamShaper 8"))
        self.assertEqual(page.ui.promptSettingsTable.itemDelegate().displayText(cell.text(), None), "DreamShaper 8")
        self.assertTrue(page.prompt.matches("dreamshaper fox"))
        page.save_now()
        self.assertEqual(prompts.load(prompt.folder).settings, [["Model", "Civitai ID 128713"]])


if __name__ == "__main__":
    unittest.main()
