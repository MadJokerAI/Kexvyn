"""Checks GitHub Releases for a newer Kexvyn, and downloads and checks it: a small update when there is one that fits the
installed program, or else the whole installer, which it runs.

A release is expected to carry these files, each with its SHA-256 checksum beside it (the same name and .sha256):
    Kexvyn-Setup.exe          the installer
    Kexvyn-Update-base1.zip   the small update: the kexvyn folder and update.json. See starter.py, which starts it. base1: it
                              needs an installed program with that number
and its notes are shown before anything is downloaded.
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import starter

from . import __version__

REPOSITORY = "MadJokerAI/Kexvyn"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
INSTALLER = "Kexvyn-Setup.exe"
SMALL = f"Kexvyn-Update-base{starter.BASE}.zip"  # one for another base has another name, so it isn't found
HEADERS = {"User-Agent": "Kexvyn-update-check", "Accept": "application/vnd.github+json"}
TIMEOUT = 15


class UpdateError(Exception):
    """Something the user should read."""


def version_tuple(text):
    """ "v0.3.10" -> (0, 3, 10). Anything after the numbers (like -beta) is left out."""
    match = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(text))
    return tuple(int(part) for part in match.group(1).split(".")) if match else ()


def newer(version, than=__version__):
    a, b = version_tuple(version), version_tuple(than)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def fetch(url, timeout=TIMEOUT):
    """The bytes at url. Replaced in the tests."""
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310  a fixed https address
        return response.read()


def latest():
    """The newest release: a dict with version, notes, page, and for the installer and the small update their download
    addresses, those of their checksums, and their sizes in bytes (0 when unknown)."""
    try:
        data = json.loads(fetch(LATEST))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError("No releases have been published yet.") from exc
        raise UpdateError(f"GitHub answered with an error ({exc.code}). Try again later.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError("Could not reach GitHub. Check the internet connection.") from exc
    except ValueError as exc:
        raise UpdateError("GitHub's answer could not be read.") from exc
    if not isinstance(data, dict) or not data.get("tag_name"):
        raise UpdateError("GitHub's answer could not be read.")
    assets = [asset for asset in data.get("assets") or [] if isinstance(asset, dict)]
    files = {asset.get("name"): asset.get("browser_download_url") for asset in assets}
    sizes = {asset.get("name"): asset["size"] for asset in assets if type(asset.get("size")) is int}
    return {"version": str(data["tag_name"]).lstrip("vV"),
            "name": str(data.get("name") or data["tag_name"]),
            "notes": str(data.get("body") or "").strip(),
            "page": str(data.get("html_url") or RELEASES_PAGE),
            "installer": files.get(INSTALLER),
            "checksum": files.get(f"{INSTALLER}.sha256"),
            "installer_size": sizes.get(INSTALLER, 0),
            "small": files.get(SMALL),
            "small_checksum": files.get(f"{SMALL}.sha256"),
            "small_size": sizes.get(SMALL, 0)}


def expected_checksum(text, name=INSTALLER):
    """The checksum in a .sha256 file: "abc123...  Kexvyn-Setup.exe", or the bare checksum."""
    for line in str(text).splitlines():
        parts = line.strip().split()
        if parts and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]) and (len(parts) == 1 or parts[-1].lstrip("*") == name):
            return parts[0].lower()
    raise UpdateError("The release's checksum file could not be read, so the download was not used.")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def is_small(release):
    """Whether the small update can be used: there is one for this program, and it didn't fail here before."""
    place = starter.folder()
    return bool(place and release.get("small") and release.get("small_checksum") and starter.is_version(release["version"])
                and release["version"] not in starter.read_state(place)["failed"])


def download(release, progress=None, cancelled=lambda: False):
    """Download the installer to a new temporary folder and check it. Returns its path.
    progress(done, total) is called now and then; total is 0 when unknown."""
    if not release.get("installer") or not release.get("checksum"):
        raise UpdateError("This release has no installer with a checksum. Download it from the releases page.")
    return download_file(INSTALLER, release["installer"], release["checksum"], progress, cancelled)


def download_small(release, progress=None, cancelled=lambda: False):
    """Download the small update, check it and unpack it where starter.py finds it. Returns its folder."""
    version, place = release["version"], starter.folder()
    ready = dict(starter.updates(place)).get(version)
    if ready:  # downloaded before, but Kexvyn wasn't started again
        return ready
    path = download_file(SMALL, release["small"], release["small_checksum"], progress, cancelled)
    try:
        return unpack(path, version, place)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise UpdateError(f"The update could not be unpacked, so nothing was changed: {exc}") from exc
    finally:
        shutil.rmtree(path.parent, ignore_errors=True)


def unpack(path, version, place):
    """Unpack it beside its place first, so half an update is never used."""
    place.mkdir(parents=True, exist_ok=True)
    for left in place.glob("*.new"):  # one that was stopped halfway
        if left.is_dir() and starter.is_version(left.stem):
            shutil.rmtree(left, ignore_errors=True)
    new, target = place / f"{version}.new", place / version
    with zipfile.ZipFile(path) as packed:
        for name in packed.namelist():
            if name != "update.json" and not name.startswith("kexvyn/") or ".." in name.split("/") or "\\" in name or ":" in name:
                raise ValueError(f"it has a file that doesn't belong there ({name})")
        packed.extractall(new)
    about = json.loads((new / "update.json").read_text(encoding="utf-8"))
    if about != {"version": version, "base": starter.BASE} or not (new / "kexvyn" / "app.py").is_file():
        shutil.rmtree(new, ignore_errors=True)
        raise ValueError("it is not the update it should be")
    if target.exists():  # not a whole one, or it would have been used
        shutil.rmtree(target)
    for _ in range(25):  # an antivirus program may be reading the new files
        try:
            return new.rename(target)
        except PermissionError:
            time.sleep(0.2)
    return new.rename(target)


def download_file(name, address, checksum, progress, cancelled):
    """Download one of a release's files to a new temporary folder and compare it with its checksum. Returns its path."""
    try:
        wanted = expected_checksum(fetch(checksum).decode("utf-8", "replace"), name)
        folder = Path(tempfile.mkdtemp(prefix="kexvyn-update-"))
        path = folder / name
        request = urllib.request.Request(address, headers=HEADERS)
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response, open(path, "wb") as file:  # noqa: S310
            total, done = int(response.headers.get("Content-Length") or 0), 0
            while block := response.read(1 << 16):
                if cancelled():
                    raise UpdateError("The download was stopped.")
                file.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
    except (urllib.error.URLError, OSError) as exc:
        raise UpdateError("The download failed. Check the internet connection and try again.") from exc
    if sha256(path) != wanted:
        path.unlink(missing_ok=True)
        raise UpdateError("The downloaded file did not match its checksum, so it was deleted and not used.")
    return path


def can_install():
    """Only the installed Windows program can update itself. A copy run from source is updated with Git."""
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def run_installer(path):
    """Start the installer quietly. It waits for Kexvyn to close, replaces it, and starts the new version."""
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"],
                     close_fds=True)
