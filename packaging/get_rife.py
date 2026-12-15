"""Puts RIFE (rife-ncnn-vulkan) for this system in tools/rife: the program, its licence and the models Kexvyn uses.

    py packaging/get_rife.py

It downloads the release Kexvyn is made with (about 830 MB, with every model) and keeps only what Kexvyn needs.
GitHub's computers run it before they test or build Kexvyn on Mac and Linux.
"""
import os
import shutil
import stat
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

RELEASE = "https://github.com/TNTwise/rife-ncnn-vulkan/releases/download/20250112/"
ZIPS = {"win32": "windows.zip", "darwin": "macos.zip"}  # every other system: ubuntu.zip
MODELS = ("rife-v4.6", "rife-v4.26")  # as RIFE_MODELS in kexvyn/video.py
TARGET = Path(__file__).resolve().parent.parent / "tools" / "rife"


def main():
    program = "rife-ncnn-vulkan.exe" if sys.platform == "win32" else "rife-ncnn-vulkan"
    if (TARGET / program).is_file() and all((TARGET / model).is_dir() for model in MODELS):
        print(f"RIFE is already in {TARGET}")
        return
    name = ZIPS.get(sys.platform, "ubuntu.zip")
    with tempfile.TemporaryDirectory() as temp:
        archive = Path(temp) / name
        print(f"Downloading {RELEASE}{name} …", flush=True)
        urllib.request.urlretrieve(RELEASE + name, archive)
        TARGET.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zipped:
            for member in zipped.infolist():
                parts = Path(member.filename).parts
                # the zip has one top folder; inside it: the program, its files, and a folder for each model
                keep = (len(parts) == 2 and not member.is_dir() and not parts[1].startswith("rife-v")
                        or len(parts) >= 3 and parts[1] in MODELS)
                if not keep:
                    continue
                destination = TARGET.joinpath(*parts[1:])
                destination.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(member) as source, open(destination, "wb") as out:
                    shutil.copyfileobj(source, out)
    executable = TARGET / program
    if not executable.is_file():
        sys.exit(f"{program} was not found in {name}")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    for model in MODELS:
        if not (TARGET / model).is_dir():
            sys.exit(f"{model} was not found in {name}")
    print("RIFE is in", TARGET, "with", ", ".join(sorted(os.listdir(TARGET))))


if __name__ == "__main__":
    main()
