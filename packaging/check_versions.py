"""Are the programs inside Kexvyn the newest ones?

    py packaging/check_versions.py

build.py runs it too. It only tells: nothing is downloaded or changed, and a build goes on when something is outdated
or there is no internet.
"""
import importlib.metadata
import json
import platform
import re
import subprocess
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "packaging")]
SECONDS = 10  # how long to wait for each website


def numbers(version):
    """"13.68" as (13, 68), so that 13.68 is newer than 13.7 and 9.1 the same as 9.1.0."""
    found = [int(part) for part in re.findall(r"\d+", version)]
    while found and found[-1] == 0:
        found.pop()
    return tuple(found)


def read(address):
    request = urllib.request.Request(address, headers={"User-Agent": "version-check"})
    with urllib.request.urlopen(request, timeout=SECONDS) as answer:
        return answer.read().decode("utf-8", "replace")


def first_line(*command):
    return subprocess.run(command, capture_output=True, text=True, timeout=30, check=True).stdout.splitlines()[0]


# ----- each program: the version we have
def our_exiftool():
    from kexvyn.exiftool import find

    return first_line(str(find()), "-ver").strip()


def our_ffmpeg():
    from build import tool

    return re.search(r"version n?([\d.]+)", first_line(tool("ffmpeg"), "-version")).group(1)


def our_rife():
    from get_rife import RELEASE  # its program doesn't tell its version, so this is the release it was taken from

    return RELEASE.rstrip("/").rsplit("/", 1)[1]


# ----- and, given ours, the newest one with a remark or ""
def new_exiftool(ours):
    newest, safety = exiftool_news(read("https://exiftool.org/history.html"), ours)
    return newest, "with a security update" if safety else ""


def exiftool_news(page, ours):
    """From ExifTool's list of changes: the newest production release (the ones between are for trying things out), and
    whether a version after ours, up to that one, has a security update."""
    parts = re.split(r"<a name='v([\d.]+)'>", page)  # the text before the first, then version, text, version, text ...
    versions = list(zip(parts[1::2], parts[2::2]))
    newest = next(version for version, text in versions if "(production release)" in text.split("<ul>")[0])
    safety = any("security update" in text.lower() for version, text in versions
                 if numbers(ours) < numbers(version) <= numbers(newest))
    return newest, safety


def new_ffmpeg(_ours):
    return read("https://www.gyan.dev/ffmpeg/builds/release-version").strip(), ""


def new_rife(_ours):
    return json.loads(read("https://api.github.com/repos/TNTwise/rife-ncnn-vulkan/releases/latest"))["tag_name"], ""


def new_pyside(_ours):
    return json.loads(read("https://pypi.org/pypi/PySide6/json"))["info"]["version"], ""


def new_python(ours):
    """The newest of the same series, such as 3.12: another series is a bigger step, to be tried first."""
    series = ".".join(ours.split(".")[:2])
    newest = json.loads(read(f"https://endoflife.date/api/v1/products/python/releases/{series}"))["result"]["latest"]["name"]
    return newest, f"an old series such as {series} may have no installer for it, then only a newer series helps"


PROGRAMS = {"ExifTool": (our_exiftool, new_exiftool), "FFmpeg": (our_ffmpeg, new_ffmpeg), "RIFE": (our_rife, new_rife),
            "PySide6": (lambda: importlib.metadata.version("PySide6"), new_pyside),
            "Python": (platform.python_version, new_python)}


def attempt(look, *given):
    """What this gives, or the error: no internet, or a website that looks different now, is no reason to stop."""
    try:
        return look(*given)
    except Exception as error:
        return error


def line(name, ours, newest):
    """What to print about this program. newest: (version, remark). Either can be the error it gave instead."""
    for error in (ours, newest):
        if isinstance(error, Exception):
            return f"{name}: could not be checked ({type(error).__name__}: {error})"
    newest, remark = newest
    if numbers(ours) >= numbers(newest):
        return f"{name} {ours}: up to date"
    return f"{name} {ours}: OUTDATED, the newest is {newest}" + (f" ({remark})" if remark else "")


def check():
    # ours one at a time: loading parts of Python from several threads at once can go wrong
    ours = {name: attempt(look) for name, (look, _new) in PROGRAMS.items()}
    with ThreadPoolExecutor() as pool:  # the websites all at the same time
        newest = {name: pool.submit(attempt, new, ours[name]) for name, (_look, new) in PROGRAMS.items()
                  if not isinstance(ours[name], Exception)}
    for name in PROGRAMS:
        print("  " + line(name, ours[name], newest[name].result() if name in newest else None))


if __name__ == "__main__":
    check()
