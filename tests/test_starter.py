"""starter.py: which version of Kexvyn starts, and going back when an update can't. With made-up versions, each in a
program of its own, as the real start is."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent

# starts as the installed program does, but says what it would start again instead of doing it
START = """
import json, os, pathlib, re, shutil, subprocess, sys  # what starter.py uses, while this is still the real system
sys.frozen, sys.platform = True, "win32"
sys.path[:0] = [sys.argv.pop(1), {root!r}]
import starter
starter.start_again = lambda version="": print("again without", version or "nothing")
print("ended", starter.run())
"""
WORKS = "import starter\ndef main():\n    print('{0} runs')\n    print('tell', repr(starter.ready()))\n    return 0\n"
BREAKS = "import nothing_like_this\n"
STOPS = "import os\ndef main():\n    print('{0} stops', flush=True)\n    os._exit(3)\n"
LATER = "import starter\ndef main():\n    starter.ready()\n    raise ValueError('much later')\n"
UPDATED = "import starter\ndef main():\n    starter.ready()\n    starter.again = True\n    print('closed')\n    return 0\n"
IS_OPEN = "def main():\n    print('{0} was open already')\n    return 0\n"


class StarterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.place = self.dir / "local å" / "Kexvyn Qt" / "updates"
        self.package(self.dir / "installed", "0.17.0", WORKS)

    def package(self, folder, version, code):
        (folder / "kexvyn").mkdir(parents=True, exist_ok=True)
        # Python's prepared copy of the version before: it isn't noticed as old within the same second
        shutil.rmtree(folder / "kexvyn" / "__pycache__", ignore_errors=True)
        (folder / "kexvyn" / "__init__.py").write_text(f'__version__ = "{version}"\n')
        (folder / "kexvyn" / "app.py").write_text(code.format(version))

    def update(self, version, code=WORKS, base=1, whole=True):
        self.package(self.place / version, version, code)
        if whole:
            (self.place / version / "update.json").write_text(json.dumps({"version": version, "base": base}))

    def start(self, *arguments, skip=""):
        done = subprocess.run([sys.executable, "-c", START.format(root=str(ROOT)), str(self.dir / "installed"), *arguments],
                              env=os.environ | {"LOCALAPPDATA": str(self.dir / "local å"), "KEXVYN_SKIP_UPDATES": skip,
                                                "PYTHONIOENCODING": "utf-8"},
                              capture_output=True, encoding="utf-8", timeout=60, cwd=self.dir)
        self.error = done.stderr
        return done.stdout.splitlines()

    def state(self):
        return json.loads((self.place / "state.json").read_text(encoding="utf-8"))

    def kept(self):
        return sorted(path.name for path in self.place.iterdir() if path.is_dir())

    def test_the_newest_that_fits_starts(self):
        works = lambda version, tell="": [f"{version} runs", f"tell {tell!r}", "ended 0"]  # noqa: E731
        self.assertEqual(self.start(), works("0.17.0"))  # no updates
        self.assertFalse(self.place.exists())
        self.update("0.17.9")
        self.update("0.17.10")  # newer than 0.17.9
        self.update("0.18.0", base=2)  # needs another FFmpeg or Python
        self.update("0.18.1", whole=False)  # was being unpacked
        self.assertEqual(self.start(), works("0.17.10"))
        self.assertEqual(self.state()["tries"], {})
        # an installer brought a newer one: the updates are not needed any more. A half one isn't touched here
        self.package(self.dir / "installed", "0.18.0", WORKS)
        self.assertEqual(self.start(), works("0.18.0"))
        self.assertEqual(self.kept(), ["0.18.1"])

    def test_only_the_newest_and_the_one_before_are_kept(self):
        for version in ("0.17.1", "0.17.2", "0.17.3"):
            self.update(version)
        (self.place / "my notes").mkdir()
        self.start()
        self.assertEqual(self.kept(), ["0.17.2", "0.17.3", "my notes"])

    def test_an_error_at_the_start_goes_back_at_once(self):
        self.update("0.17.1")
        self.update("0.17.2", BREAKS)
        self.assertEqual(self.start(), ["again without 0.17.2", "ended 1"])
        self.assertEqual(self.start(skip="0.17.2"), ["0.17.1 runs", "tell '0.17.2'", "ended 0"])
        self.assertEqual(self.kept(), ["0.17.1"])
        self.assertEqual(self.start(), ["0.17.1 runs", "tell ''", "ended 0"])  # told once
        # the same version again isn't tried, but a newer one is
        self.update("0.17.2")
        self.assertEqual(self.start()[0], "0.17.1 runs")
        self.update("0.17.3")
        self.assertEqual(self.start()[0], "0.17.3 runs")

    def test_no_endless_starting_when_nothing_can_be_written(self):
        self.update("0.17.1", BREAKS)
        (self.place / "state.json.new").mkdir()  # writing fails now
        self.assertEqual(self.start(), ["again without 0.17.1", "ended 1"])
        self.assertEqual(self.start(skip="0.17.1")[0], "0.17.0 runs")

    def test_a_program_that_just_stops_twice(self):
        self.update("0.17.1", STOPS)
        self.assertEqual(self.start(), ["0.17.1 stops"])
        self.assertEqual(self.start(), ["0.17.1 stops"])
        self.assertEqual(self.start(), ["0.17.0 runs", "tell '0.17.1'", "ended 0"])
        self.assertEqual(self.kept(), [])

    def test_what_is_no_failure(self):
        # Kexvyn was open already, so this one ends without a window
        self.update("0.17.1", IS_OPEN)
        for _ in range(4):
            self.assertEqual(self.start(), ["0.17.1 was open already", "ended 0"])
        # an error long after the start is an ordinary error
        self.update("0.17.2", LATER)
        for _ in range(3):
            self.assertEqual(self.start(), [])
            self.assertIn("much later", self.error)
        self.assertEqual(self.state()["failed"], [])

    def test_starts_again_after_an_update(self):
        self.package(self.dir / "installed", "0.17.0", UPDATED)
        self.assertEqual(self.start(), ["closed", "again without nothing", "ended 0"])

    def test_what_it_is_started_again_with(self):
        import starter

        for arguments, version, wanted in (([], "", []), (["a clip.mp4"], "", []), (["a clip.mp4"], "0.17.1", ["a clip.mp4"]),
                                           (["--settings", "x.json", "a.mp4"], "", ["--settings", "x.json"])):
            with patch.object(starter.subprocess, "Popen") as started, patch.object(sys, "argv", ["Kexvyn", *arguments]):
                starter.start_again(version)
            self.assertEqual(started.call_args[0][0], [sys.executable, *wanted])
            self.assertEqual(started.call_args[1]["env"][starter.SKIP], version)

    def test_the_self_test_shows_the_error(self):
        self.update("0.17.1", BREAKS)
        self.assertEqual(self.start("--self-test", "report.txt"), [])
        self.assertIn("nothing_like_this", self.error)

    def test_damaged_files(self):
        self.update("0.17.1")
        for text in ("{", "[]", '{"tries": 3, "failed": 1, "tell": 5}', '{"tries": {"0.17.1": "x"}, "failed": [2]}'):
            (self.place / "state.json").write_text(text)
            self.assertEqual(self.start(), ["0.17.1 runs", "tell ''", "ended 0"], text)
        (self.place / "0.17.1" / "update.json").write_text("{")
        self.assertEqual(self.start()[0], "0.17.0 runs")

    def test_only_the_installed_windows_program_has_updates(self):
        import starter

        self.assertIsNone(starter.folder())  # run from source
        self.assertEqual(starter.ready(), "")


if __name__ == "__main__":
    unittest.main()
