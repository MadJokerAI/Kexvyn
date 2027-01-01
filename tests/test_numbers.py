"""kexvyn/numbers.py: numpy is loaded so it takes little memory."""
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# in a Python of its own, as numpy is loaded only once: the setting afterwards, and how many MB Python has set aside
LOOK = """
import ctypes, os
from ctypes import wintypes

class Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(f"part{i}", ctypes.c_size_t) for i in range(9)]

def reserved():
    if os.name != "nt":
        return 0
    found = Memory()
    found.size = ctypes.sizeof(found)
    look = ctypes.WinDLL("psapi").GetProcessMemoryInfo
    look.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    assert look(wintypes.HANDLE(-1), ctypes.byref(found), found.size)
    return found.part8 >> 20

before = reserved()
from kexvyn.numbers import np
assert np.ones(3).sum() == 3
print(os.environ.get("OPENBLAS_NUM_THREADS"), reserved() - before)
"""


class NumbersTest(unittest.TestCase):
    def look(self, **setting):
        env = {key: value for key, value in os.environ.items() if key != "OPENBLAS_NUM_THREADS"} | setting
        done = subprocess.run([sys.executable, "-c", LOOK], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        after, megabytes = done.stdout.split()
        return after, int(megabytes)

    def test_little_memory_and_nothing_left_behind(self):
        after, megabytes = self.look()
        self.assertEqual(after, "None")  # the programs Kexvyn starts don't get the setting
        self.assertLess(megabytes, 60)  # about 10. With a thread for each of 16 processor threads it is about 490

    def test_the_users_own_choice_stays(self):
        self.assertEqual(self.look(OPENBLAS_NUM_THREADS="2")[0], "2")

    def test_numpy_is_only_loaded_there(self):
        """The first to load it decides, so one import elsewhere could bring the 500 MB back."""
        loads = re.compile(r"^\s*(import|from) numpy\b", re.MULTILINE)
        found = [file.name for file in (ROOT / "kexvyn").glob("*.py") if loads.search(file.read_text(encoding="utf-8"))]
        self.assertEqual(found, ["numbers.py"])


if __name__ == "__main__":
    unittest.main()
