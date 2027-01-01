"""The fingerprints of the models in the user's models folder (kexvyn/model_files.py). The files are small stand-ins."""
import hashlib
import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_civitai  # its stand-in for Civitai and its window
from kexvyn import civitai, comfy, model_files, widgets
from kexvyn.model_files import models
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog

wait_for, names = test_civitai.wait_for, civitai.names


def print_of(data):
    return hashlib.sha256(data).hexdigest()[:10]


class ModelFilesTest(unittest.TestCase):
    close, open, tip = test_civitai.CivitaiTest.close, test_civitai.CivitaiTest.open, test_civitai.CivitaiTest.tip

    def setUp(self):
        test_civitai.CivitaiTest.setUp(self)
        self.folder, self.kept = self.dir / "models", self.dir / "s.models.json"
        self.addCleanup(models.start, "", self.dir / "off.json")

    picture = test_civitai.CivitaiTest.picture

    def model(self, name, data):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def ask(self, name):
        """The answer, once it is there."""
        wait_for(lambda: models.fingerprint(name)[1] != model_files.HINT_READING)
        return models.fingerprint(name)

    def test_found_once_and_kept(self):
        big = os.urandom(model_files.BLOCK + 5)
        path = self.model("checkpoints/SDXL/Big.safetensors", big)
        self.model("loras/a.safetensors", b"same")
        self.model("loras/copy/a.safetensors", b"same")
        self.model("loras/b.safetensors", b"one")
        self.model("loras/copy/b.safetensors", b"two")
        self.model("loras/copy/c.safetensors", b"another size")
        self.model("loras/c.safetensors", b"size")
        before = {file: (file.read_bytes(), file.stat().st_mtime_ns) for file in self.folder.rglob("*.*")}
        models.start(str(self.folder), self.kept)
        self.assertEqual(models.fingerprint("big.safetensors"), ("", model_files.HINT_READING))
        self.assertEqual(self.ask("big.safetensors"), (print_of(big), ""))
        self.assertEqual(self.ask("a.safetensors"), (print_of(b"same"), ""))  # a copy of the same file
        self.assertEqual(self.ask("b.safetensors"), ("", model_files.HINT_SEVERAL))
        self.assertEqual(self.ask("c.safetensors"), ("", model_files.HINT_SEVERAL))
        self.assertEqual(self.ask("gone.gguf"), ("", model_files.HINT_MISSING))
        for other in ("none active", "", "euler", "dreamshaper_8", "Civitai ID 5"):
            self.assertEqual(models.fingerprint(other), ("", ""))
        self.assertEqual({file: (file.read_bytes(), file.stat().st_mtime_ns) for file in self.folder.rglob("*.*")}, before)
        # another day: not read again, unless it was changed
        models.start(str(self.folder), self.kept)
        expected = print_of(big), ""
        with patch.object(model_files.hashlib, "sha256", side_effect=OSError("read again")):
            self.assertEqual(self.ask("big.safetensors"), expected)
        path.write_bytes(b"new")
        models.start(str(self.folder), self.kept)
        self.assertEqual(self.ask("big.safetensors"), (print_of(b"new"), ""))
        for damaged in ("{", "[1]", '{"a": 5, "b": [1, 2, 3]}'):
            self.kept.write_text(damaged, encoding="utf-8")
            models.start(str(self.folder), self.kept)
            self.assertEqual(models.prints, {}, damaged)

    def test_added_later(self):
        self.model("a.safetensors", b"a")
        models.start(str(self.folder), self.kept)
        with patch.object(model_files, "LOOK_AGAIN", 0.05):
            self.assertEqual(self.ask("b.safetensors")[0], "")
            self.model("b.safetensors", b"b")
            wait_for(lambda: models.fingerprint("b.safetensors")[0])
        self.assertEqual(models.fingerprint("b.safetensors"), (print_of(b"b"), ""))

    def test_a_network_drive_that_is_gone(self):
        """The folder is looked for once, not for each model, and nothing waits for it: not the window, not the end."""
        models.start(str(self.dir / "not there"), self.kept)
        self.assertEqual(self.ask("a.safetensors"), ("", model_files.HINT_NO_FOLDER))
        answers, looks = threading.Event(), []

        def slow(*_):
            looks.append(1)
            answers.wait(10)
        self.addCleanup(answers.set)
        with patch.object(model_files, "model_places", slow):
            models.start("X", self.kept)
            begun = time.monotonic()
            for name in "abc":
                self.assertEqual(models.fingerprint(f"{name}.safetensors"), ("", model_files.HINT_READING))
            old = models.thread
            self.assertLess(time.monotonic() - begun, 0.5)
            wait_for(lambda: looks)  # the thread is looking now. Stopped sooner, it wouldn't look at all
            begun = time.monotonic()
            models.shut_down()
            self.assertLess(time.monotonic() - begun, 0.5)
            answers.set()
            old.join(5)
            self.assertEqual((models.known, self.kept.exists()), ({}, False))  # its late answer isn't used
            models.start("X", self.kept)
            for name in "abc":
                models.fingerprint(f"{name}.safetensors")
            self.assertEqual({self.ask(f"{name}.safetensors")[1] for name in "abc"}, {model_files.HINT_NO_FOLDER})
        self.assertEqual(len(looks), 2)

    def test_stopped_while_reading(self):
        self.model("a.safetensors", b"x" * 100)
        with patch.object(model_files, "BLOCK", 1):
            models.start(str(self.folder), self.kept)
            models.fingerprint("a.safetensors")
            thread = models.thread
            models.shut_down()
            thread.join(5)
        self.assertFalse(thread.is_alive() or self.kept.exists())

    def test_fingerprints_from_a_save_node(self):
        """Some of ComfyUI's save nodes also write Automatic1111's text, with fingerprints: no models folder is needed."""
        graph = {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sub\\Big.v2.safetensors"}},
                 "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "Mine.safetensors", "strength_model": 1}},
                 "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "other.safetensors", "strength_model": 1}},
                 "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}}}
        start = "a red fox\nNegative prompt: \nSteps: 20, Sampler: euler, "
        names = [("LoRA", "Mine.safetensors"), ("LoRA strength", "1"), ("LoRA", "other.safetensors"), ("LoRA strength", "1"),
                 ("Model", "Big.v2.safetensors")]
        whole = names[:2] + [("LoRA hash", "0123456789")] + names[2:] + [("Model hash", "ABCDEF1234")]
        texts = {  # as three of them write it: Image Saver, Prompt Reader Node, SaveImageWithMetaData
            'Model hash: ABCDEF1234, Model: Big.v2, Hashes: {"LORA:mine":"0123456789","model":"ABCDEF1234"}, Version: ComfyUI': whole,
            'Model hash: ABCDEF1234, Model: Big.v2, Lora hashes: "Mine: 0123456789", Version: ComfyUI': whole,
            'Model: sub\\Big.v2.safetensors, Model hash: ABCDEF1234, Lora_0 Model name: Mine.safetensors, '
            'Lora_0 Model hash: 0123456789, Hashes: {"model": "ABCDEF1234", "lora:Mine": "0123456789"}': whole,
            "Model hash: ABCDEF1234, Model: another": names,  # not the model that ComfyUI used
            "Model hash: 7460a6fa, Model: Big.v2": names,  # the old kind, which several models share
            "Model hash: N/A, Model: Big.v2": names}
        for text, rows in texts.items():
            with self.subTest(text):
                path = self.picture("a.png", prompt=json.dumps(graph), parameters=start + text)
                found = comfy.read_all(path)
                self.assertEqual((found[0], [(name, str(value)) for name, value in found[2]][:len(rows)]), ("a red fox", rows))
                self.assertEqual(sum(name.endswith("hash") for name, _value in found[2]), len(rows) - len(names))
                self.assertIn("prompt", found[3])
        graph["5"] = {"class_type": "UNETLoader", "inputs": {"unet_name": "second.safetensors"}}
        path = self.picture("b.png", prompt=json.dumps(graph), parameters=start + next(iter(texts)))
        self.assertNotIn("Model hash", dict(comfy.read(path)[2]))  # two models: it isn't said whose it is

        test_civitai.ANSWERS["by-hash/abcdef1234"] = (200, {"id": 9, "name": "v2", "model": {"name": "Krea"}})
        test_civitai.ANSWERS["by-hash/0123456789"] = (404, {})
        window = self.open()
        window.go_to_page("metadata")
        window.show_app_settings()
        window.settings_dialog.civitaiNamesCheck.click()
        del graph["5"]
        window.read_prompts(str(self.picture("c.png", prompt=json.dumps(graph), parameters=start + next(iter(texts)))))
        view = window.ui.promptSettingsView
        wait_for(lambda: "civitai:9" in view.toHtml() and self.tip(view, "Mine") == civitai.HINT_UNKNOWN)
        self.assertIn("Krea v2", self.tip(view, "Big"))
        self.assertEqual((models.folder, models.thread), ("", None))
        self.assertEqual({path for path, _headers in self.asked}, {"/by-hash/abcdef1234", "/by-hash/0123456789"})

    def test_in_the_window(self):
        self.model("diffusion_models/big.safetensors", b"big")
        self.model("loras/mine.safetensors", b"mine")
        graph = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "sub\\big.safetensors"}},
                 "2": {"class_type": "LoraLoader", "inputs": {"lora_name": "mine.safetensors", "strength_model": 1}},
                 "3": {"class_type": "LoraLoader", "inputs": {"lora_name": "other.safetensors", "strength_model": 1}},
                 "4": {"class_type": "CLIPTextEncode", "inputs": {"text": "a red fox"}}}
        test_civitai.ANSWERS[f"by-hash/{print_of(b'big')}"] = (200, {"id": 7, "name": "v2", "model": {"name": "Krea"}})
        test_civitai.ANSWERS[f"by-hash/{print_of(b'mine')}"] = (404, {})
        window = self.open()
        window.go_to_page("metadata")
        window.read_prompts(str(self.picture("a.png", prompt=json.dumps(graph))))
        view = window.ui.promptSettingsView
        wait_for(lambda: "big.safetensors" in view.toPlainText())
        window.show_app_settings()
        dialog = window.settings_dialog
        self.assertFalse(dialog.modelsFolderChange.isEnabled())
        dialog.civitaiNamesCheck.click()
        self.assertTrue(dialog.modelsFolderChange.isEnabled())
        QTest.qWait(150)
        self.assertEqual((self.asked, models.thread, dialog.modelsFolderNone.isHidden()), ([], None, True))  # no folder yet
        # while a model is read, a circle turns in front of its name
        go_on, read = threading.Event(), model_files.ModelFiles.read
        self.addCleanup(go_on.set)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.folder)), \
                patch.object(model_files.ModelFiles, "read", lambda *args: go_on.wait(10) and read(*args)):
            dialog.modelsFolderChange.click()
            wait_for(lambda: "kexvyn:circle" in view.toHtml())
            circle = view.findChild(widgets.TextCircle)
            angle = circle.angle
            wait_for(lambda: circle.angle != angle)
            self.assertEqual(self.tip(view, "big"), model_files.HINT_READING)
            go_on.set()
            wait_for(lambda: "kexvyn:circle" not in view.toHtml())
        self.assertFalse(circle.timer.isActive())
        # a model that is missing has a crossed-out link behind its name, with the same hint, and the others have none
        wait_for(lambda: self.tip(view, "other") == model_files.HINT_MISSING)
        self.assertEqual(view.toHtml().count("link-missing"), 1)
        self.assertEqual(view.toHtml().count("link-none"), 1)  # mine: Civitai doesn't know it
        cursor = view.document().find("other.safetensors")
        cursor.setPosition(cursor.selectionEnd() + 3)  # behind the two spaces and the picture
        self.assertTrue(cursor.charFormat().isImageFormat())
        self.assertEqual(cursor.charFormat().toolTip(), model_files.HINT_MISSING)
        wait_for(lambda: "civitai:7" in view.toHtml() and self.tip(view, "mine") == civitai.HINT_UNKNOWN
                 and self.tip(view, "other") == model_files.HINT_MISSING)
        self.assertIn("Krea v2", self.tip(view, "big"))
        self.assertEqual({path for path, _headers in self.asked},
                         {f"/by-hash/{print_of(b'big')}", f"/by-hash/{print_of(b'mine')}"})  # nothing but the fingerprints
        self.assertIn("big.safetensors", view.toPlainText())
        self.open()  # remembered
        self.assertEqual((models.folder, len(models.prints)), (str(self.folder), 2))
        self.window.show_app_settings()
        self.window.settings_dialog.modelsFolderNone.click()
        self.assertEqual(models.folder, "")
        self.open()
        self.assertEqual(models.folder, "")
        self.assertTrue((self.folder / "loras/mine.safetensors").exists())


if __name__ == "__main__":
    unittest.main()
