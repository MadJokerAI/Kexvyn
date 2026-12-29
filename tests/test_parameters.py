"""Reading the prompts and settings that Automatic1111, Forge and Civitai write as text (kexvyn/parameters.py)."""
import json
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from PySide6.QtGui import QColor, QImage

from kexvyn import comfy, exiftool, feed_page, parameters, search_texts, share, video
from kexvyn.gallery import Gallery

FORGE = """a red fox, (snow:1.2), {winter|summer} <lora:winter_v2:0.8>
a second line: with, commas
Negative prompt: blurry,
bad hands
Steps: 20, Sampler: Euler a, Schedule type: Karras, CFG scale: 7.5, Seed: 1234567890123, Size: 512x768, \
Model hash: abc123, Model: dreamshaper_8, Denoising strength: 0.4, Hires upscale: 1.5, \
Lora hashes: "winter_v2: aa11, other: bb22", Note: "with, a comma", Version: neo
Template: a line that an extension adds"""
CIVITAI = """en räv i snön 狐
Negative prompt: ugly
Steps: 25, Sampler: Euler a, CFG scale: 7, Seed: 42, Size: 832x1216, Clip skip: 2, \
Created Date: 2026-05-01T12:34:56.789Z, Civitai resources: [{"type":"checkpoint","modelVersionId":128713,\
"modelName":"DreamShaper","modelVersionName":"8"},{"type":"lora","weight":0.6,"modelVersionId":555}], \
Civitai metadata: {"a": [1, 2]}"""
FORGE_FOUND = ("a red fox, (snow:1.2), {winter|summer} <lora:winter_v2:0.8>\na second line: with, commas",
               "blurry,\nbad hands",
               [("LoRA", "winter_v2"), ("LoRA strength", "0.8"), ("LoRA hash", "aa11"), ("LoRA", "other"), ("LoRA hash", "bb22"),
                ("Model", "dreamshaper_8"), ("Model hash", "abc123"), ("Seed", "1234567890123"),
                ("Sampler", "Euler a"), ("Scheduler", "Karras"), ("Steps", "20"), ("CFG", "7.5"), ("Size", "512 × 768"),
                ("Denoising strength", "0.4"), ("Hires upscale", "1.5"),
                ("Note", "with, a comma"), ("Version", "neo")])
CIVITAI_FOUND = ("en räv i snön 狐", "ugly",
                 [("Model", "DreamShaper 8"), ("LoRA", "Civitai ID 555"), ("LoRA strength", "0.6"), ("Seed", "42"),
                  ("Sampler", "Euler a"), ("Steps", "25"), ("CFG", "7"), ("Size", "832 × 1216"), ("Clip skip", "2"),
                  ("Created Date", "2026-05-01T12:34:56.789Z")])
GRAPH = json.dumps({"1": {"class_type": "CLIPTextEncode", "inputs": {"text": "from ComfyUI"}},
                    "2": {"class_type": "KSampler", "inputs": {"seed": 1, "positive": ["1", 0]}}})


def exif(comment, order="<"):
    """EXIF data with only a UserComment, as the programs write it."""
    head = (b"II*\0" if order == "<" else b"MM\0*") + struct.pack(order + "I", 8)
    first = struct.pack(order + "HHHIII", 1, 0x8769, 4, 1, 26, 0)
    second = struct.pack(order + "HHHIII", 1, 0x9286, 7, len(comment), 44, 0)
    return head + first + second + comment


def text_block(key, value):
    """A PNG's text block: the plain kind when the letters allow it, or else the one for every language."""
    try:
        kind, body = b"tEXt", key.encode() + b"\0" + value.encode("latin-1")
    except UnicodeEncodeError:
        kind, body = b"iTXt", key.encode() + b"\0\0\0\0\0" + value.encode()
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


class ParametersTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def picture(self, name, **text):
        image = QImage(40, 30, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        path = self.dir / name
        self.assertTrue(image.save(str(path)))
        if text:  # as Python programs write it. Qt would put everything on one line
            data = path.read_bytes()
            at = data.index(b"IDAT") - 4
            path.write_bytes(data[:at] + b"".join(text_block(*pair) for pair in text.items()) + data[at:])
        return path

    def with_exif(self, name, data):
        path = self.picture(name)
        old = path.read_bytes()
        if name.endswith("jpg"):
            body = b"Exif\0\0" + data
            new = old[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body + old[2:]
        else:
            new = old + b"EXIF" + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)
            new = new[:4] + struct.pack("<I", len(new) - 8) + new[8:]
        path.write_bytes(new)
        return path

    def check(self, path, expected):
        self.assertEqual(comfy.read_all(path), (*expected, {}))

    def test_png(self):
        self.check(self.picture("forge.png", parameters=FORGE), FORGE_FOUND)
        self.check(self.picture("civitai.png", parameters=CIVITAI.replace("\n", "\r\n")), CIVITAI_FOUND)

    def test_kinds_of_png_text(self):
        blocks = {"packed": (b"zTXt", b"parameters\0\0" + zlib.compress(FORGE.encode("latin-1")), FORGE_FOUND),
                  "packed, every language": (b"iTXt", b"parameters\0\1\0en\0name\0" + zlib.compress(CIVITAI.encode()), CIVITAI_FOUND),
                  "UTF-8 where it shouldn't be": (b"tEXt", b"parameters\0" + CIVITAI.encode(), CIVITAI_FOUND),
                  "damaged": (b"zTXt", b"parameters\0\0nonsense", ("", "", []))}
        for name, (kind, body, expected) in blocks.items():
            with self.subTest(name):
                path = self.picture("a.png")
                data = path.read_bytes()
                at = data.index(b"IDAT") - 4
                block = struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
                path.write_bytes(data[:at] + block + data[at:])
                self.check(path, expected)

    def test_jpeg_and_webp(self):
        for ending in ("jpg", "webp"):
            for order in "<>":
                for code in ("utf-16-le", "utf-16-be"):
                    with self.subTest(ending=ending, order=order, code=code):
                        data = exif(b"UNICODE\0" + CIVITAI.encode(code), order)
                        self.check(self.with_exif("a." + ending, data), CIVITAI_FOUND)
            self.check(self.with_exif("b." + ending, exif(b"ASCII\0\0\0" + FORGE.encode())), FORGE_FOUND)

    @unittest.skipUnless(exiftool.EXIFTOOL, "needs ExifTool")
    def test_written_by_exiftool_and_shared_without_it(self):
        for name in ("a.jpg", "b.webp", "c.png"):
            with self.subTest(name):
                path, words = self.picture(name), self.dir / "words.txt"
                words.write_text(CIVITAI, encoding="utf-8", newline="")
                subprocess.run([exiftool.EXIFTOOL, "-q", "-overwrite_original", f"-EXIF:UserComment<={words}", str(path)],
                               check=True)
                self.check(path, CIVITAI_FOUND)
                self.check(share.clean_copy(path, self.dir / f"share_{name}"), ("", "", []))

    @unittest.skipUnless(video.FFMPEG, "needs FFmpeg")
    def test_clip(self):
        path = self.dir / "clip.mp4"
        subprocess.run([video.FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=160x120:r=10:d=1",
                        "-metadata", f"comment={FORGE}", str(path)], check=True)
        self.check(path, FORGE_FOUND)

    def test_other_texts(self):
        only = "Steps: 4, Sampler: Euler, Seed: 5"
        self.assertEqual(parameters.find([only]), ("", "", [("Seed", "5"), ("Sampler", "Euler"), ("Steps", "4")]))
        self.assertEqual(parameters.find(["a fox\n" + only])[:2], ("a fox", ""))
        # a prompt that has such a line itself: the last one counts
        self.assertEqual(parameters.find([f"Steps: 3\na fox\n{only}"])[0], "Steps: 3\na fox")
        # no steps: a model of Civitai's that has none
        found = parameters.find(['a fox\nCreated Date: 2026, Civitai resources: [{"type":"Checkpoint","modelVersionId":7}]'])
        self.assertEqual(found, ("a fox", "", [("Model", "Civitai ID 7"), ("Created Date", "2026")]))
        for text in ("", "a fox", "Holiday 2026", "Steps: many, of them", "My recipe\nSteps: mix, bake", "{}"):
            self.assertIsNone(parameters.find([text]), text)
        # damaged or strange: whatever can be read, and no error
        for text in ('Civitai resources: [{"type":', 'Civitai resources: [1, null, {}, {"type": 5, "modelVersionId": 6}]',
                     'Note: "never closed, Seed: 5', "Size: big", ", , : ,"):
            self.assertIsNotNone(parameters.find([f"a fox\nSteps: 4, {text}"]), text)

    def test_hashes(self):
        """The other way to write them, and what isn't one is left alone."""
        line = 'Steps: 4, Model: big, Hashes: {"model": "879db523c3", "LORA:Snow": "7c6bad76eb54", "vae": "1", "lora:x": 5}'
        self.assertEqual(parameters.find([f"a fox <lora:snow:1>\n{line}"])[2],
                         [("LoRA", "snow"), ("LoRA strength", "1"), ("LoRA hash", "7c6bad76eb54"), ("Model", "big"),
                          ("Model hash", "879db523c3"), ("Steps", "4")])
        for strange in ("Hashes: [1]", 'Hashes: "x"', "Lora hashes: {}", 'Lora hashes: "no colon, : 5"', "Lora hashes: 5"):
            self.assertEqual(parameters.find([f"a fox\nSteps: 4, {strange}"])[2], [("Steps", "4")], strange)

    def test_damaged_exif(self):
        data = exif(b"UNICODE\0" + CIVITAI.encode("utf-16-le"))
        for damaged in (data[:30], data[:9], b"II", b"", b"MM" + data[2:], data[:18] + b"\xff\xff\xff\xff" + data[22:]):
            for name in ("a.jpg", "a.webp"):
                self.assertEqual(parameters.user_comment(self.with_exif(name, damaged)), "")
        self.assertEqual(parameters.user_comment(self.dir / "gone.jpg"), "")

    def test_comfyui_goes_first(self):
        path = self.picture("both.png", parameters=FORGE, prompt=GRAPH)
        positive, _negative, _rows, graphs = comfy.read_all(path)
        self.assertEqual((positive, list(graphs)), ("from ComfyUI", ["prompt"]))
        # its data is there, but no prompt can be found in it: the text has it, and the workflow is still kept
        empty = json.dumps({"1": {"class_type": "KSampler", "inputs": {"seed": 1}}})
        found = comfy.read_all(self.picture("empty.png", parameters=FORGE, prompt=empty))
        self.assertEqual((found[:3], list(found[3])), (FORGE_FOUND, ["prompt"]))

    def test_gallery_items_from_before(self):
        """Added by a Kexvyn that couldn't read them: shown anyway, and nothing in the gallery is written."""
        gallery = Gallery(self.dir / "gallery")
        gallery.root.mkdir(exist_ok=True)
        new = gallery.add(self.picture("new.png", parameters=FORGE))
        plain = gallery.add(self.picture("plain.png"))
        for item in gallery.load()["items"]:
            if item["id"] == new:
                self.assertEqual(gallery.details(item)["positive"], FORGE_FOUND[0])
        info = gallery.root / new / "info.json"
        old = json.loads(info.read_text(encoding="utf-8")) | {"positive": "", "negative": "", "settings": [], "title": "Mine"}
        info.write_text(json.dumps(old), encoding="utf-8")
        before = info.read_bytes()
        items = {item["id"]: item for item in gallery.load()["items"]}
        found = gallery.details(items[new])
        self.assertEqual((found["positive"], found["negative"], found["title"]), (*FORGE_FOUND[:2], "Mine"))
        self.assertEqual(comfy.names_used(found["settings"]), (["dreamshaper_8"], ["winter_v2", "other"]))
        self.assertNotIn("from_file", found)  # its info file needs no repair
        self.assertFalse(gallery.details(items[plain])["positive"])
        self.assertEqual(info.read_bytes(), before)

    def test_search(self):
        path = self.picture("a.png", parameters=FORGE)
        self.assertTrue(feed_page.has_words(feed_page.searchable(path), "red FOX dreamshaper"))
        # what an older Kexvyn wrote down lacks these prompts, so the files are read again
        texts = search_texts.SearchTexts()
        texts.file, texts.remember = self.dir / "texts.json", True
        texts.file.write_text(json.dumps({"a": [1.0, "old"]}), encoding="utf-8")
        texts.load()
        self.assertEqual(texts.known, {})
        texts.put("a", 2.0, "new")
        texts.save()
        again = search_texts.SearchTexts()
        again.file, again.remember = texts.file, True
        again.load()
        self.assertEqual((again.get("a", 2.0), list(again.known)), ("new", ["a"]))


if __name__ == "__main__":
    unittest.main()
