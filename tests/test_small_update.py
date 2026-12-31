"""packaging/small_update.py: when a small update is possible, and what is in it. Nothing is built here."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from test_versions import load

import starter
from kexvyn import __version__, selftest, updates

small = load("small_update")
OLD, NEW = {"FFmpeg": "a", "Python": "3.12.10"}, {"FFmpeg": "b", "Python": "3.12.10"}


class SmallUpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        for thing in (patch.object(small, "DIST", self.dir), patch("builtins.print")):
            thing.start()
            self.addCleanup(thing.stop)

    def keep(self, version, parts):
        program = self.dir / "Kexvyn"
        program.mkdir(exist_ok=True)
        (program / "Kexvyn.exe").write_text(version)
        with patch.object(small, "__version__", version):
            small.keep(parts, program)

    def test_the_first_version_with_this_number(self):
        starters = {"v0.16.0": "", "v0.17.0": f"\nBASE = {starter.BASE}\n", "v0.18.0": f"BASE = {starter.BASE}\n",
                    "v0.9.0": "", "v0.19.0": f"BASE = {starter.BASE}9\n"}

        def git(*asked):
            return "v0.18.0\nv0.19.0\nother\nv0.17.0\nv0.9.0\nv0.16.0\n" if asked == ("tag",) else starters[asked[1].split(":")[0]]
        with patch.object(small, "git", git):
            self.assertEqual(small.first_full(), "0.17.0")
        with patch.object(small, "git", lambda *_: ""):
            self.assertEqual(small.first_full(), "")

    def test_when_it_is_possible(self):
        with patch.object(small, "__version__", "0.17.0"):
            self.assertFalse(small.is_wanted(OLD, ""))  # not released yet
            self.assertFalse(small.is_wanted(OLD, "0.17.0"))  # the full version itself, built again
        with patch.object(small, "__version__", "0.17.1"):
            with self.assertRaisesRegex(SystemExit, "missing or damaged"):
                small.is_wanted(OLD, "0.17.0")
            self.keep("0.16.0", OLD)
            with self.assertRaisesRegex(SystemExit, "holds version 0.16.0"):
                small.is_wanted(OLD, "0.17.0")
            self.keep("0.17.0", OLD)  # built again: it takes the other's place
            self.assertEqual((small.kept() / "Kexvyn" / "Kexvyn.exe").read_text(), "0.17.0")
            self.assertTrue(small.is_wanted(OLD, "0.17.0"))
            with self.assertRaisesRegex(SystemExit, "FULL VERSION IS NEEDED. Changed since 0.17.0: FFmpeg."):
                small.is_wanted(NEW, "0.17.0")

    def test_a_changed_file_is_noticed(self):
        a, b = self.dir / "a.dll", self.dir / "b.dll"
        a.write_bytes(b"1"), b.write_bytes(b"2")
        before = small.fingerprint([a, b])
        self.assertEqual(small.fingerprint([b, a]), before)
        b.write_bytes(b"3")
        self.assertNotEqual(small.fingerprint([a, b]), before)

    def test_kexvyn_can_use_what_is_made(self):
        path = small.make()
        self.assertEqual(path.name, updates.SMALL)
        with zipfile.ZipFile(path) as packed:
            names = packed.namelist()
        self.assertIn("kexvyn/ui/main_window.ui", names)
        self.assertFalse([name for name in names if "__pycache__" in name])
        found = updates.unpack(path, __version__, self.dir / "updates")
        self.assertEqual(starter.updates(self.dir / "updates"), [(__version__, found)])
        self.assertEqual(json.loads((found / "update.json").read_text()), {"version": __version__, "base": starter.BASE})

    def test_the_self_test_knows_what_is_used(self):
        found = selftest.modules()
        self.assertIn("QMediaPlayer", found["PySide6.QtMultimedia"])
        self.assertIn("numpy", found)


if __name__ == "__main__":
    unittest.main()
