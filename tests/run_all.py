"""All the tests, several at a time:  py tests/run_all.py

The same tests as  py -m unittest discover tests,  but split into groups that run side by side, each in its
own Python process, so the whole run takes a few minutes instead of about ten.

How it works: the tests are listed, then dealt out over small groups like cards, so the slow ones are
spread out. Each group runs in its own process with its own temporary folder, so they never share files.
A few groups run at a time; when one is done, the next starts. The groups are small because the windows of
finished tests stay in memory and make the next tests slower: a new group starts fresh. (On GitHub's Macs,
big groups took over 45 minutes.) At the end the results are added up, and any failure is printed in full.
A group that crashes, in Qt say, can't tell that itself: then its exit code, the test it was at and the place in the
code are printed.

    py tests/run_all.py            all the tests
    py tests/run_all.py feed       only the tests whose name contains "feed"
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
AT_A_TIME = min(6, os.cpu_count() or 2)  # more than this makes them slower: they share the disk and FFmpeg
GROUP_SIZE = 40  # about how many tests a group gets
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no console window for a group or its FFmpeg
AT_TEST = "at test.txt"  # in a group's temporary folder: the test it is at
TIME_LIMIT = 1200  # seconds a group may take before it is stopped and its stuck place printed. GitHub's Macs are slow


def test_ids(word=""):
    def flatten(suite):
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                yield from flatten(test)
            else:
                yield test.id()
    return [name for name in flatten(unittest.defaultTestLoader.discover(str(HERE)))
            if word.lower() in name.lower()]


class Result(unittest.TextTestResult):
    """unittest's usual result, which also writes down the test it is at, for when the process crashes in it."""
    def startTest(self, test):
        Path(tempfile.gettempdir(), AT_TEST).write_text(test.id(), encoding="utf-8")
        super().startTest(test)


def run_group(ids):
    """In a group's own process: run these tests, and print the result in unittest's usual way."""
    import faulthandler
    faulthandler.enable()  # a crash prints where every thread was
    faulthandler.disable = faulthandler.enable  # Kexvyn's error log turns it off when it stops: on again for the next tests
    faulthandler.dump_traceback_later(TIME_LIMIT, exit=True)
    sys.path[:0] = [str(HERE), str(ROOT)]  # the test files, and the app they test
    suite = unittest.defaultTestLoader.loadTestsFromNames(ids)
    result = unittest.TextTestRunner(verbosity=1, resultclass=Result).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


def start_group(number, ids, folder):
    """Runs one group in its own process and waits for it. Gives back its output if it failed, else ""."""
    (folder / "temp").mkdir(parents=True)
    (folder / "ids.txt").write_text("\n".join(ids), encoding="utf-8")
    env = dict(os.environ, TEMP=str(folder / "temp"), TMP=str(folder / "temp"), PYTHONIOENCODING="utf-8")
    start = time.time()
    with open(folder / "output.txt", "w", encoding="utf-8") as log:
        code = subprocess.run([sys.executable, str(Path(__file__)), "--group", str(folder / "ids.txt")],
                              creationflags=NO_WINDOW,
                              cwd=str(ROOT), env=env, stdout=log, stderr=subprocess.STDOUT).returncode
    print(f"  group {number}: {'OK' if code == 0 else 'FAILED' if code == 1 else 'CRASHED'} ({len(ids)} tests, {time.time() - start:.0f} s)",
          flush=True)
    if code == 0:
        return ""
    output = (folder / "output.txt").read_text(encoding="utf-8", errors="replace")
    return output if code == 1 and output else output + about_crash(code, folder / "temp")


def about_crash(code, temp):
    """What is known when a group ended without a result. Kexvyn's error log, while a test uses it, has the place in
    the code written to a .crash file instead of to the group's output. A crash leaves that file behind."""
    at = temp / AT_TEST
    lines = [f"\nThe group ended too early, with exit code {code} ({code & 0xFFFFFFFF:#010x}).",  # below 0: a signal, on Mac and Linux
             f"It was at: {at.read_text(encoding='utf-8') if at.exists() else 'no test yet'}"]
    for file in temp.rglob("*.crash"):
        lines.append(f"{file.name}:\n{file.read_text(encoding='utf-8', errors='replace')}")
    return "\n".join(lines)


def main():
    word = sys.argv[1] if len(sys.argv) > 1 else ""
    ids = test_ids(word)
    if not ids:
        print(f"No tests found with “{word}” in their name.")
        return 1
    count = max(-(-len(ids) // GROUP_SIZE), min(AT_A_TIME, len(ids)))  # rounded up, and all places used
    groups = [ids[i::count] for i in range(count)]
    print(f"{len(ids)} tests in {count} groups, {min(count, AT_A_TIME)} at a time…", flush=True)
    start = time.time()
    work = Path(tempfile.mkdtemp(prefix="kexvyn-tests-"))
    with ThreadPoolExecutor(AT_A_TIME) as pool:  # each thread only waits for its group's process
        jobs = [pool.submit(start_group, number, group, work / f"group{number}")
                for number, group in enumerate(groups, 1)]
    failed = [job.result() for job in jobs if job.result()]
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
