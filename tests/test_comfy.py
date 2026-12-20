"""Finding the prompts in the data that ComfyUI stores in a file: which text counts as positive and which as negative."""
import unittest

from kexvyn import comfy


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


if __name__ == "__main__":
    unittest.main()
