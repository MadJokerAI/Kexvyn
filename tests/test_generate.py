"""Generate again: finding the prompts and the seed in a workflow, and the window that sends it. A small web server in
the test plays ComfyUI, so nothing is ever generated."""
import copy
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
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import quiet  # noqa: F401  no sound, and no questions to the real ComfyUI
from kexvyn import app as kexvyn_app, comfy, comfy_boxes, gallery_page, generate
from test_comfy_server import wait_for

APP = QApplication.instance() or QApplication([])

RAN = {
    "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "x.safetensors"}},
    "2": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": "a red fox\n"}},
    "3": {"class_type": "CLIPTextEncode", "inputs": {"text": ["2", 0], "clip": ["1", 1]}},
    "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry", "clip": ["1", 1]}},
    "5": {"class_type": "Seed (rgthree)", "inputs": {"seed": 123456789012345}},
    "6": {"class_type": "KSampler", "is_changed": ["x"], "inputs": {"seed": ["5", 0], "steps": 20, "cfg": 7.0,
          "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0, "model": ["1", 0], "positive": ["3", 0],
          "negative": ["4", 0], "latent_image": ["8", 0]}},
    "7:1": {"class_type": "FaceDetailer", "inputs": {"seed": 99, "image": ["6", 0]}},
    "9": {"class_type": "SaveImage", "inputs": {"images": ["7:1", 0]}},
}
DRAWN = {"nodes": [{"id": 2, "type": "PrimitiveStringMultiline", "widgets_values": ["a red fox\n"]},
                   {"id": 4, "type": "CLIPTextEncode", "widgets_values": ["blurry"]},
                   {"id": 5, "type": "Seed (rgthree)", "widgets_values": [123456789012345, "", ""]},
                   {"id": 7, "type": "sub", "widgets_values": []}],
         "definitions": {"subgraphs": [{"id": "sub", "nodes": [{"id": 1, "type": "FaceDetailer", "widgets_values": [99]}]}]}}


class BoxesTest(unittest.TestCase):
    def find(self, **changed):
        graph = copy.deepcopy(RAN)
        for name, node in changed.items():
            graph[name.lstrip("n")] = node
        return graph, comfy_boxes.find(graph)

    def test_finds_and_fills(self):
        graph, (positive, negative, seed) = self.find()
        self.assertEqual((positive.value, positive.places), ("a red fox\n", [("2", "value")]))
        self.assertEqual((negative.value, negative.places), ("blurry", [("4", "text")]))
        self.assertEqual((seed.value, seed.places), (123456789012345, [("5", "seed")]))  # not the face detailer's
        new, follows = comfy_boxes.fill({"prompt": graph, "workflow": DRAWN}, [(positive, "a cat"), (seed, 7)])
        self.assertTrue(follows)
        self.assertEqual(graph["2"]["inputs"]["value"], "a red fox\n")  # the one given is not changed
        self.assertEqual((new["prompt"]["2"]["inputs"]["value"], new["prompt"]["5"]["inputs"]["seed"]), ("a cat", 7))
        self.assertEqual(new["prompt"]["4"], graph["4"])
        self.assertNotIn("is_changed", new["prompt"]["6"])
        self.assertEqual([node["widgets_values"] for node in new["workflow"]["nodes"]], [["a cat"], ["blurry"], [7, "", ""], []])

    def test_inside_a_subgraph_and_a_drawing_that_cannot_follow(self):
        box = comfy_boxes.Box(99, [("7:1", "seed")])
        new, follows = comfy_boxes.fill({"prompt": RAN, "workflow": DRAWN}, [(box, 5)])
        self.assertEqual((follows, new["prompt"]["7:1"]["inputs"]["seed"]), (True, 5))
        self.assertEqual(new["workflow"]["definitions"]["subgraphs"][0]["nodes"][0]["widgets_values"], [5])
        self.assertFalse(comfy_boxes.fill({"prompt": RAN, "workflow": {"nodes": [{"id": 1}]}}, [(box, 5)])[1])
        self.assertTrue(comfy_boxes.fill({"prompt": RAN}, [(box, 5)])[1])

    def test_not_sure_is_locked(self):
        text = {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox", "clip": ["1", 1]}}
        _graph, (positive, negative, _seed) = self.find(n10=text, n11={"class_type": "Other", "inputs": {"a": ["10", 0]}})
        self.assertEqual((positive.value, positive.places), ("a red fox", []))  # typed in two nodes
        self.assertIn("can't tell", positive.problem)
        self.assertTrue(negative.places)
        joined = {"class_type": "Join", "inputs": {"a": ["12", 0], "b": ["13", 0]}}
        part = lambda words: {"class_type": "Words", "inputs": {"value": words}}  # noqa: E731
        _graph, (positive, _negative, _seed) = self.find(n2=joined, n12=part("a red fox"), n13=part("in the snow"))
        self.assertEqual((positive.value, positive.places), ("a red fox\n\nin the snow", []))

    def test_negative_empty_or_missing(self):
        empty = {"class_type": "CLIPTextEncode", "inputs": {"text": "", "clip": ["1", 1]}}
        _graph, (_positive, negative, _seed) = self.find(n4=empty)
        self.assertEqual((negative.value, negative.places), ("", [("4", "text")]))  # one can be typed
        zero = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}}
        _graph, (positive, negative, _seed) = self.find(n4=zero)
        self.assertTrue(positive.places)
        self.assertFalse(negative.places)  # it is made from the positive one

    def test_seeds(self):
        first = {"class_type": "KSamplerAdvanced", "inputs": {"noise_seed": 0, "add_noise": "disable"}}
        second = {"class_type": "KSamplerAdvanced", "inputs": {"noise_seed": 42, "add_noise": "enable", "latent_image": ["1", 0]}}
        nodes = {"1": first, "2": second, "3": {"class_type": "VAEDecode", "inputs": {"samples": ["2", 0]}}}
        self.assertEqual(comfy_boxes.find(nodes)[2].places, [("2", "noise_seed")])
        self.assertIn("no seed", comfy_boxes.find({"1": {"class_type": "A", "inputs": {"seed": True}}})[2].problem)


class GenerateWindowTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.sent, self.answer, self.wait = [], (200, {"prompt_id": "a", "number": 1, "node_errors": {}}), None
        test = self

        class Handler(BaseHTTPRequestHandler):
            def say(self, status, answer):
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())

            def do_GET(self):
                self.say(200, {"system": {"comfyui_version": "0.47.0"}})

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.sent.append((self.path, self.headers["Content-Type"], json.loads(body)))
                if test.wait:
                    test.wait.wait(5)
                try:
                    self.say(*test.answer)
                except OSError:
                    pass  # no longer waited for

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.address = f"http://127.0.0.1:{server.server_port}/"
        (self.temp / "state.json").write_text('{"comfy_on": true}', encoding="utf-8")
        self.window = kexvyn_app.MainWindow(self.temp / "state.json")
        self.addCleanup(self.close)
        self.window.prompts.set_servers([{"name": "Here", "address": self.address}, {"name": "Gone", "address": "http://127.0.0.1:19/"}])
        self.window.ui.show()

    def close(self):
        self.window.shut_down()
        self.window.ui.close()

    def picture(self, name, **texts):
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor("red"))
        for key, graph in texts.items():
            image.setText(key, json.dumps(graph))
        path = self.temp / name
        image.save(str(path))
        return str(path)

    def open(self, path):
        self.window.generate_again(path)
        made = self.window.generator.windows[-1]
        wait_for(lambda: made.picker.online is not None)
        return made

    def send(self, made):
        count = len(self.sent)
        made.ui.generateButton.click()
        wait_for(lambda: len(self.sent) > count and not made.sending)
        return self.sent[-1][2]

    def test_sends_the_changes(self):
        path = self.picture("a.png", prompt=RAN, workflow=DRAWN)
        before = Path(path).read_bytes()
        made = self.open(path)
        ui = made.ui
        self.assertEqual((ui.generatePositiveEdit.toPlainText(), ui.generateNegativeEdit.toPlainText()), ("a red fox\n", "blurry"))
        self.assertTrue(ui.generateButton.isEnabled())
        self.assertFalse(ui.generateSeedEdit.isEnabled())
        ui.generatePositiveEdit.setPlainText("en räv – 狐")
        body = self.send(made)
        self.assertEqual(self.sent[0][:2], ("/prompt", "application/json"))
        self.assertEqual(set(body), {"prompt", "extra_data", "client_id"})  # nothing about the user or the file
        ran = body["prompt"]
        self.assertEqual((ran["2"]["inputs"]["value"], ran["4"]["inputs"]["text"], ran["7:1"]["inputs"]["seed"]), ("en räv – 狐", "blurry", 99))
        seed = ran["5"]["inputs"]["seed"]
        self.assertTrue(0 <= seed <= generate.LARGEST_NEW)
        self.assertEqual(body["extra_data"]["extra_pnginfo"]["workflow"]["nodes"][0]["widgets_values"], ["en räv – 狐"])
        self.assertIn(f"Sent to Here, with seed {seed}.", ui.generateMessage.text())
        self.assertNotEqual(self.send(made)["prompt"]["5"]["inputs"]["seed"], seed)  # New: another one each time
        ui.generateSeedCombo.setCurrentIndex(generate.SAME)
        self.assertEqual(self.send(made)["prompt"]["5"]["inputs"]["seed"], 123456789012345)
        ui.generateButton.click()  # the same once more
        self.assertIn("Nothing is different", ui.generateMessage.text())
        ui.generateSeedCombo.setCurrentIndex(generate.OWN)
        ui.generateSeedEdit.setText("18446744073709551616")  # one more than there is
        self.assertFalse(ui.generateButton.isEnabled())
        ui.generateSeedEdit.setText("18446744073709551615")
        self.assertEqual(self.send(made)["prompt"]["5"]["inputs"]["seed"], 2 ** 64 - 1)
        self.assertEqual((len(self.sent), Path(path).read_bytes() == before), (4, True))

    def test_same_as_the_file_is_not_sent(self):
        made = self.open(self.picture("a.png", prompt=RAN))
        made.ui.generateSeedCombo.setCurrentIndex(generate.SAME)
        made.ui.generateButton.click()
        self.assertIn("Nothing is different from this file", made.ui.generateMessage.text())
        self.assertEqual(self.sent, [])

    def test_comfyui_refuses(self):
        made = self.open(self.picture("a.png", prompt=RAN))
        self.answer = (400, {"error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation"},
                             "node_errors": {"1": {"class_type": "CheckpointLoaderSimple", "errors": [
                                 {"message": "Value not in list", "details": "ckpt_name: 'x.safetensors' not in []"}]}}})
        self.assertNotIn("extra_data", self.send(made))
        self.assertIn("CheckpointLoaderSimple: Value not in list: ckpt_name: 'x.safetensors'", made.ui.generateMessage.text())
        self.answer = (400, {"error": {"type": "missing_node_type", "message": "Node 'X' not found."}, "node_errors": {}})
        self.send(made)
        self.assertIn("Node 'X' not found.", made.ui.generateMessage.text())
        self.answer = (200, {})
        self.send(made)
        self.assertNotIn("Sent to", made.ui.generateMessage.text())
        self.assertTrue(made.ui.generateButton.isEnabled())

    def test_no_answer_and_closing_while_sending(self):
        self.wait = threading.Event()
        self.addCleanup(self.wait.set)
        made = self.open(self.picture("a.png", prompt=RAN))
        with patch.object(generate, "PATIENCE", 0.3):
            made.ui.generateButton.click()
            self.assertFalse(made.ui.generateButton.isEnabled())  # not twice
            wait_for(lambda: not made.sending)
        self.assertIn("Look in ComfyUI's queue", made.ui.generateMessage.text())
        made.ui.generateButton.click()
        wait_for(lambda: len(self.sent) == 2)
        ui = made.ui
        ui.close()
        wait_for(lambda: not shiboken6.isValid(ui))
        self.wait.set()
        kexvyn_app.QTimer.singleShot(300, lambda: self.sent.append("later"))
        wait_for(lambda: self.sent[-1] == "later")

    def test_choice_of_comfyui_is_shared(self):
        made = self.open(self.picture("a.png", prompt=RAN))
        made.ui.generateComfyCombo.activated.emit(1)
        self.assertEqual(self.window.prompts.comfy.chosen["name"], "Gone")
        wait_for(lambda: made.picker.online is False)
        self.assertFalse(made.ui.generateButton.isEnabled())
        self.window.prompts.ui.comfyCombo.activated.emit(0)
        wait_for(lambda: made.picker.online)
        self.assertEqual(made.ui.generateComfyCombo.currentText(), "Here")
        self.window.prompts.set_servers([{"name": "Renamed", "address": self.address}])
        self.assertEqual(made.ui.generateComfyCombo.itemText(0), "Renamed")
        self.window.pick_theme("Light")
        self.assertNotIn("#2a2e37", made.ui.styleSheet())  # the dark colour
        self.window.pick_theme("Dark")
        self.assertIn("#2a2e37", made.ui.styleSheet())
        self.window.show_comfy_settings()
        self.window.settings_dialog.comfyOnCheck.click()  # turned off: its windows close
        self.assertFalse(made.ui.isVisible())

    def test_locked_prompt_still_goes_with_a_new_seed(self):
        graph = copy.deepcopy(RAN)
        graph["10"] = {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}}
        graph["11"] = {"class_type": "Other", "inputs": {"a": ["10", 0]}}
        made = self.open(self.picture("a.png", prompt=graph))
        self.assertTrue(made.ui.generatePositiveEdit.isReadOnly())
        self.assertTrue(made.ui.generatePositiveNote.isVisible())
        self.assertEqual(self.send(made)["prompt"]["2"]["inputs"]["value"], "a red fox\n")

    def test_in_the_gallery(self):
        window, page = self.window, self.window.gallery
        button, view = window.ui.galleryGenerateButton, window.ui.galleryList
        good, plain = self.picture("a.png", prompt=RAN, workflow=DRAWN), self.picture("b.png")
        root = self.temp / "Gallery"
        root.mkdir()
        idle = lambda: wait_for(lambda: all(task.isFinished() for task in page.tasks) and not page.waiting)  # noqa: E731
        with patch.object(gallery_page.QFileDialog, "getExistingDirectory", lambda *a: str(root)):
            page.choose_folder()
        window.go_to_page("gallery")
        with patch.object(gallery_page.AddDialog, "ask", lambda dialog: (("", "", ""), None)):
            for path in (good, plain):
                page.add([path])
                idle()
        wait_for(lambda: view.count() == 2)
        row = {view.item(at).text(): at for at in range(2)}
        view.setCurrentRow(row["0001"])
        wait_for(button.isEnabled)
        button.click()
        made = window.generator.windows[-1]
        self.assertTrue(Path(made.path).is_relative_to(root))  # the gallery's copy
        self.assertEqual(made.ui.generatePositiveEdit.toPlainText(), "a red fox\n")
        self.assertIs(made.ui.parent(), window.ui)
        wait_for(lambda: made.picker.online)
        self.send(made)
        view.setCurrentRow(row["0002"])
        self.assertFalse(button.isEnabled())
        wait_for(lambda: window.generator.finder.known["gallery"][1] is False)
        self.assertFalse(button.isEnabled())
        view.setCurrentRow(row["0001"])
        wait_for(button.isEnabled)
        window.show_comfy_settings()
        window.settings_dialog.comfyOnCheck.click()  # off
        self.assertTrue(button.isHidden())
        with patch.object(window.generator.finder, "has") as asked:
            view.setCurrentRow(row["0002"])
            self.assertFalse(asked.called)  # and no file is read for it

    def test_in_the_viewer(self):
        window = self.window
        good, plain = self.picture("a.png", prompt=RAN, workflow=DRAWN), self.picture("b.png")
        viewer = window.feed.new_viewer([good, plain], 0)
        button = viewer.generate_button
        self.assertFalse(button.isHidden())
        wait_for(button.isEnabled)
        button.click()
        made = window.generator.windows[-1]
        self.assertIs(made.ui.parent(), viewer)  # so it stays in front of it
        wait_for(lambda: made.picker.online)
        viewer.step(1)
        self.assertFalse(button.isEnabled())
        wait_for(lambda: window.generator.finder.known[id(viewer)][1] is False)
        self.assertFalse(button.isEnabled())
        self.assertEqual((made.path, made.ui.isVisible()), (good, True))  # still about the first file
        self.send(made)
        window.show_comfy_settings()
        window.settings_dialog.comfyOnCheck.click()
        self.assertEqual((button.isHidden(), made.ui.isVisible()), (True, False))
        window.settings_dialog.comfyOnCheck.click()
        self.assertFalse(button.isHidden())
        viewer.step(-1)
        wait_for(button.isEnabled)
        button.click()
        ui = window.generator.windows[-1].ui
        viewer.close()  # takes its window along
        wait_for(lambda: not shiboken6.isValid(ui))
        window.generate_again(good)  # and it can be opened again from the Feed
        self.assertIs(window.generator.windows[-1].ui.parent(), window.ui)

    def test_a_saved_prompt(self):
        page, button = self.window.prompts, self.window.prompts.ui.promptSendButton
        page.set_root(self.temp / "Prompts")
        self.window.go_to_page("prompts")
        self.enterContext(patch.object(page, "ask_category", lambda _paths: ("", "", "")))
        page.new()
        self.assertFalse(button.isEnabled())  # no workflow
        page.new_from_files([self.picture("a.png", prompt=RAN, workflow=DRAWN)])
        self.assertTrue(button.isVisible() and button.isEnabled())
        before = {path.name: path.read_bytes() for path in page.prompt.folder.iterdir() if path.is_file()}
        button.click()
        made = self.window.generator.windows[-1]
        ui = made.ui
        wait_for(lambda: made.picker.online)
        self.assertEqual((ui.windowTitle(), ui.generateFileLabel.text()), ("Send to ComfyUI", "a red fox"))
        ui.generateSeedCombo.setCurrentIndex(generate.SAME)
        sent = self.send(made)  # just as it is: the picture may be gone
        self.assertEqual((sent["prompt"]["2"], sent["prompt"]["5"]), (RAN["2"], RAN["5"]))
        ui.generateButton.click()
        self.assertIn("what you sent last", ui.generateMessage.text())
        # typed in the window: it stays when the button is clicked again, until the prompt itself is changed
        ui.generatePositiveEdit.setPlainText("a blue fox")
        button.click()
        self.assertEqual((len(self.window.generator.windows), ui.generatePositiveEdit.toPlainText()), (1, "a blue fox"))
        self.assertEqual({path.name: path.read_bytes() for path in page.prompt.folder.iterdir() if path.is_file()}, before)
        page.ui.promptPositiveEdit.setPlainText("a green fox")  # not saved yet
        page.ui.promptNegativeEdit.setPlainText("")
        button.click()
        self.assertEqual(ui.generatePositiveEdit.toPlainText(), "a green fox")
        sent = self.send(made)
        self.assertEqual((sent["prompt"]["2"]["inputs"]["value"], sent["prompt"]["4"]["inputs"]["text"]), ("a green fox", ""))
        self.assertEqual(sent["extra_data"]["extra_pnginfo"]["workflow"]["nodes"][0]["widgets_values"], ["a green fox"])
        ui.close()
        page.prompt.path("workflow_api.json").write_text("{", encoding="utf-8")
        with patch.object(kexvyn_app.QMessageBox, "information") as told:
            button.click()
        self.assertIn("damaged or missing", told.call_args.args[2])
        self.window.show_comfy_settings()
        self.window.settings_dialog.comfyOnCheck.click()
        self.assertTrue(button.isHidden())

    def test_a_saved_prompt_whose_text_has_no_box(self):
        graph = copy.deepcopy(RAN)
        graph["10"] = {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}}
        graph["11"] = {"class_type": "Other", "inputs": {"a": ["10", 0]}}
        page = self.window.prompts
        page.set_root(self.temp / "Prompts")
        self.enterContext(patch.object(page, "ask_category", lambda _paths: ("", "", "")))
        page.new_from_files([self.picture("a.png", prompt=graph)])
        self.window.send_prompt(page.prompt)
        ui = self.window.generator.windows[-1].ui
        self.assertNotIn("not sent", ui.generatePositiveNote.text())  # it is what the workflow has
        page.prompt.text = "a green fox"
        self.window.send_prompt(page.prompt)
        self.assertIn("is different, and is not sent", ui.generatePositiveNote.text())
        self.assertEqual(ui.generatePositiveEdit.toPlainText(), "a red fox")  # what is sent

    def test_the_button_on_the_feed(self):
        good, plain = self.picture("a.png", prompt=RAN, workflow=DRAWN), self.picture("b.png")
        drawn = self.picture("c.png", workflow=DRAWN)
        feed, button = self.window.feed, self.window.feed.ui.feedGenerateButton
        asked = []
        feed.generateWanted.disconnect()
        feed.generateWanted.connect(lambda path, viewer: asked.append((path, viewer)))
        for path, on in ((good, True), (plain, False), (drawn, False), (good, True)):
            with patch.object(feed, "current", lambda path=path: path), patch.object(feed, "chosen", lambda path=path: [path]):
                feed.show_buttons()
                feed.show_details()
                self.assertEqual(button.isEnabled(), on, path)
                button.click()
        self.assertEqual(asked, [(good, None), (good, None)])
        with patch.object(feed, "current", lambda: good), patch.object(feed, "chosen", lambda: [good, plain]):
            feed.show_buttons()
            self.assertFalse(button.isEnabled())
        with patch.object(kexvyn_app.QMessageBox, "information") as told:
            self.window.generate_again(drawn)
        self.assertIn("no ComfyUI workflow", told.call_args.args[2])
        self.assertEqual(self.window.generator.windows, [])
        self.assertEqual(comfy.read_all(good)[3], {"prompt": RAN, "workflow": DRAWN})


if __name__ == "__main__":
    unittest.main()
