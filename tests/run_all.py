"""All the tests, several at a time:  py tests/run_all.py

The same tests as  py -m unittest discover tests,  but split into groups that run side by side, each in its
own Python process, so the whole run takes a few minutes instead of about ten.

How it works: the tests are listed, then dealt out over GROUPS groups like cards, so the slow ones are
spread out. Each group runs in its own process with its own temporary folder, so they never share files.
At the end the results are added up, and any failure is printed in full.

    py tests/run_all.py            all the tests
    py tests/run_all.py feed       only the tests whose name contains "feed"
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GROUPS = min(6, os.cpu_count() or 2)  # more than this makes them slower: they share the disk and FFmpeg
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no console window for a group or its FFmpeg
TIME_LIMIT = 2700  # seconds a group may take before it is stopped and its stuck place printed. GitHub's Macs are slow


def test_ids(word=""):
    def flatten(suite):
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                yield from flatten(test)
            else:
                yield test.id()
    return [name for name in flatten(unittest.defaultTestLoader.discover(str(HERE)))
            if word.lower() in name.lower()]


def run_group(ids):
    """In a group's own process: run these tests, and print the result in unittest's usual way."""
    import faulthandler
    faulthandler.dump_traceback_later(TIME_LIMIT, exit=True)
    sys.path[:0] = [str(HERE), str(ROOT)]  # the test files, and the app they test
    suite = unittest.defaultTestLoader.loadTestsFromNames(ids)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


def main():
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    ids = test_ids(word)
    if not ids:
        print(f"No tests found with “{word}” in their name.")
        return 1
    groups = [ids[i::GROUPS] for i in range(GROUPS) if ids[i::GROUPS]]
    print(f"{len(ids)} tests in {len(groups)} groups, side by side…", flush=True)
    start = time.time()
    work = Path(tempfile.mkdtemp(prefix="kexvyn-tests-"))
    running = []
    for number, group in enumerate(groups, 1):
        folder = work / f"group{number}"
        (folder / "temp").mkdir(parents=True)
        (folder / "ids.txt").write_text("\n".join(group), encoding="utf-8")
        env = dict(os.environ, TEMP=str(folder / "temp"), TMP=str(folder / "temp"), PYTHONIOENCODING="utf-8")
        log = open(folder / "output.txt", "w", encoding="utf-8")
        process = subprocess.Popen([sys.executable, str(Path(__file__)), "--group", str(folder / "ids.txt")],
                                   creationflags=NO_WINDOW,
                                   cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
        running.append((number, process, log, folder))
    failed = []
    for number, process, log, folder in running:
        process.wait()
        log.close()
        output = (folder / "output.txt").read_text(encoding="utf-8", errors="replace")
        print(f"  group {number}: {'OK' if process.returncode == 0 else 'FAILED'}", flush=True)
        if process.returncode != 0:
            failed.append(output)
    minutes, seconds = divmod(round(time.time() - start), 60)
    for output in failed:
        print("\n" + "=" * 70 + "\n" + output)
    print(f"\nRan {len(ids)} tests in {minutes} min {seconds} s: " +
          ("OK" if not failed else f"FAILED in {len(failed)} of {len(groups)} groups (see above)"))
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--group"]:
        run_group(Path(sys.argv[2]).read_text(encoding="utf-8").split())
    else:
        sys.exit(main())
