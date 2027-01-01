"""Finding the prompts in the data that ComfyUI stores in a file: which text counts as positive and which as negative."""
import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtGui import QImage

from kexvyn import comfy, comfy_boxes


def node(kind, title="", **inputs):
    return {"class_type": kind, "_meta": {"title": title}, "inputs": inputs}


class ComfyTest(unittest.TestCase):
    def found(self, **nodes):
        """(positives, negatives) of a graph of these nodes; n1 is node "1"."""
        return comfy._settings_from_prompt({name[1:]: value for name, value in nodes.items()})[1:]

    def test_positive_goes_before_text(self):
        sampler = node("KSampler", positive=["1", 0], negative=["1", 1])
        linked = node("String", string="linked")
        for name, inputs, expected in (
                ("both typed", {"text": "text", "positive": "yes"}, (["yes"], ["text"])),
                ("positive linked", {"text": "text", "positive": ["3", 0]}, (["linked"], ["text"])),
                ("only the two boxes", {"positive": "yes", "negative": "no"}, (["yes"], ["no"])),
                ("the text is not the empty negative", {"text": "text", "positive": "yes", "negative": ""}, (["yes"], [])),
                ("an empty positive", {"text": "text", "positive": " ", "negative": "no"}, (["text"], ["no"])),
                ("a link to nothing", {"text": "text", "positive": ["9", 0]}, (["text"], [])),
                ("only text", {"text": "text"}, (["text"], []))):
            with self.subTest(name):
                self.assertEqual(self.found(n1=node("Loader", **inputs), n2=sampler, n3=linked), expected)

    def test_both_linked_through_one_node(self):
        self.assertEqual(self.found(n1=node("ControlNetApply", positive=["3", 0], negative=["4", 0]),
                                    n2=node("KSampler", positive=["1", 0], negative=["1", 1]),
                                    n3=node("CLIPTextEncode", text="yes"), n4=node("CLIPTextEncode", text="no")),
                         (["yes"], ["no"]))

    def test_titles(self):
        sampler = node("KSampler", positive=["1", 0], negative=["3", 0])
        good, bad = node("CLIPTextEncode", text="good"), node("CLIPTextEncode", "Prompt negative", text="bad")
        self.assertEqual(self.found(n1=good, n2=sampler, n3=bad), (["good"], ["bad"]))
        self.assertEqual(self.found(n1=good, n3=bad), (["good"], []))  # nothing is linked: not positive either
        named = node("CLIPTextEncode", "Positive", text="named")
        self.assertEqual(self.found(n1=good, n2=sampler, n3=bad, n4=named), (["named"], ["bad"]))  # a title goes first

    def test_switches(self):
        """Only the side of a switch that was used counts, for the prompt and for the LoRAs."""
        def graph(choice, **switch):
            return {"1": node("UNETLoader", unet_name="big.safetensors"),
                    "2": node("LoraLoaderModelOnly", lora_name="off.safetensors", strength_model=1, model=["1", 0]),
                    "3": node("LoraLoaderModelOnly", lora_name="on.safetensors", strength_model=1, model=["1", 0]),
                    "4": node("PrimitiveBoolean", value=choice),
                    "5": node("ComfySwitchNode", switch=["4", 0], on_true=["2", 0], on_false=["3", 0]) | switch,
                    "6": node("PrimitiveStringMultiline", value="You are an expert"),
                    "7": node("PrimitiveStringMultiline", value="a red fox"),
                    "8": node("TextGenerate", prompt=["6", 0]),
                    "9": node("ComfySwitchNode", switch=["4", 0], on_true=["8", 0], on_false=["7", 0]),
                    "10": node("CLIPTextEncode", text=["9", 0]),
                    "11": node("KSampler", model=["5", 0], positive=["10", 0], seed=5),
                    "12": node("SaveImage", images=["11", 0])}

        def loras(prompt):
            return [value for label, value in comfy._settings_from_prompt(prompt)[0] if label == "LoRA"]
        off, on = graph(False), graph(True)
        before = json.dumps(off)
        self.assertEqual((loras(off), loras(on)), (["on.safetensors"], ["off.safetensors"]))
        self.assertEqual(comfy._settings_from_prompt(off)[1], ["a red fox"])
        self.assertEqual(comfy._settings_from_prompt(on)[1], ["You are an expert"])
        self.assertEqual(comfy_boxes.find(off)[0].places, [("7", "value")])  # Generate finds the box that was used
        self.assertEqual(json.dumps(off), before)  # the file's own data is not changed
        # typed in the switch itself, one switch behind another, and a choice that isn't known: then both count, as before
        typed = graph(True, inputs={"switch": False, "on_true": ["2", 0], "on_false": ["3", 0]})
        self.assertEqual(loras(typed), ["on.safetensors"])
        twice = graph(False, inputs={"switch": False, "on_true": ["2", 0], "on_false": ["13", 0]})
        twice["13"] = node("LazySwitchKJ", switch=True, on_true=["3", 0], on_false=["2", 0])
        self.assertEqual(loras(twice), ["on.safetensors"])
        unknown = graph(False, inputs={"switch": ["99", 0], "on_true": ["2", 0], "on_false": ["3", 0]})
        self.assertEqual(loras(unknown), ["off.safetensors", "on.safetensors"])
        circle = {"1": node("ComfySwitchNode", switch=True, on_true=["2", 0]), "2": node("ComfySwitchNode", switch=True, on_true=["1", 0]),
                  "3": node("KSampler", model=["1", 0])}
        comfy._settings_from_prompt(circle)  # damaged: it ends
        # the clip's speed is the same on both sides
        off["5"]["inputs"]["on_true"] = ["14", 0]
        off["14"] = node("VideoFinish", original_fps=24.0, model=["2", 0])
        self.assertIn(("FPS", "24"), comfy._settings_from_prompt(off)[0])

    def test_ultimate_lora_loader(self):
        """Its list is text: the LoRAs that are on, with their strength."""
        listed = [{"lora": "Krea2\\one.safetensors", "enabled": True, "strengthModel": 0.29999999999999966, "strengthClip": 1},
                  {"lora": "off.safetensors", "enabled": False, "strengthModel": 1},
                  {"lora": "My%20%2B%20two.safetensors", "enabled": True, "strengthModel": 1}, "strange", {"enabled": True}]
        for text, expected in ((json.dumps(listed), [("one.safetensors", "0.3"), ("My + two.safetensors", "1")]), ("[damaged", []), ("{}", []), ("", [])):
            with self.subTest(text):
                self.assertEqual(comfy._active_loras({"1": node("UltimateLoraLoader", loras_data=text)}), expected)

    def test_what_a_save_node_wrote(self):
        """The prompts it was given go first, and it fills in the model, seed and size from nodes Kexvyn doesn't know."""
        graph = {"1": node("Strange loader", file="big.safetensors"), "2": node("CLIPTextEncode", text="ugly"),
                 "3": node("Strange text", words="a red fox"), "4": node("CFGGuider", cfg=1.4, positive=["3", 0], negative=["2", 0]),
                 "5": node("LoraLoader", lora_name="style.safetensors", strength_model=1)}

        def read(text, prompt=graph):
            with tempfile.TemporaryDirectory() as folder:
                image = QImage(20, 20, QImage.Format.Format_RGB32)
                image.fill(0)
                image.setText("prompt", json.dumps(prompt))
                image.setText("parameters", text)
                image.save(str(Path(folder) / "a.png"))
                return comfy.read_all(Path(folder) / "a.png")
        end = "Steps: 11, Sampler: Euler, CFG scale: 1.0, Seed: 42, Size: 896x1152, Model hash: 96043ecf3e, Model: big, Version: ComfyUI"
        positive, negative, rows, graphs = read("a red fox\nNegative prompt: \n" + end)
        self.assertEqual((positive, negative, list(graphs)), ("a red fox", "ugly", ["prompt"]))  # it wrote no negative one
        self.assertEqual(rows, [("LoRA", "style.safetensors"), ("LoRA strength", "1"), ("Model", "big"), ("Model hash", "96043ecf3e"),
                                ("Seed", "42"), ("CFG", "1.4"), ("Size", "896 × 1152")])
        self.assertEqual(read("a red fox\nNegative prompt: blurry\n" + end)[1], "blurry")
        # a text that another program signed can be an old one: only for what ComfyUI's data has no prompt for
        typed = graph | {"3": node("CLIPTextEncode", text="a blue bird")}
        positive, _negative, rows, _graphs = read("a red fox\nNegative prompt: \n" + end.replace("ComfyUI", "neo"), typed)
        self.assertEqual((positive, "Seed" in dict(rows)), ("a blue bird", False))
        # what ComfyUI's data does show stays: here the model and seed
        known = graph | {"1": node("UNet loader with Name (Image Saver)", unet_name="sub/real.safetensors"), "6": node("KSampler", seed=7)}
        rows = dict(read("\nNegative prompt: \n" + end, known)[2])
        self.assertEqual((rows["Model"], rows["Seed"], "Model hash" in rows), ("real.safetensors", "7", False))


if __name__ == "__main__":
    unittest.main()
