"""Checks GitHub Releases for a newer Kexvyn, and downloads, checks and runs its installer.

A release is expected to carry two files, both made by packaging/build.py:
    Kexvyn-Setup.exe          the installer
    Kexvyn-Setup.exe.sha256   its SHA-256 checksum
and its notes are shown before anything is downloaded.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__

REPOSITORY = "MadJokerAI/Kexvyn"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
INSTALLER = "Kexvyn-Setup.exe"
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
    """The newest release: a dict with version, notes, page, installer and checksum (download addresses)."""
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
    files = {asset.get("name"): asset.get("browser_download_url") for asset in data.get("assets") or []
             if isinstance(asset, dict)}
    return {"version": str(data["tag_name"]).lstrip("vV"),
            "name": str(data.get("name") or data["tag_name"]),
            "notes": str(data.get("body") or "").strip(),
            "page": str(data.get("html_url") or RELEASES_PAGE),
            "installer": files.get(INSTALLER),
            "checksum": files.get(f"{INSTALLER}.sha256")}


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


def download(release, progress=None, cancelled=lambda: False):
    """Download the installer to a new temporary folder and check it. Returns its path.
    progress(done, total) is called now and then; total is 0 when unknown."""
    if not release.get("installer") or not release.get("checksum"):
        raise UpdateError("This release has no installer with a checksum. Download it from the releases page.")
    try:
        wanted = expected_checksum(fetch(release["checksum"]).decode("utf-8", "replace"))
        folder = Path(tempfile.mkdtemp(prefix="kexvyn-update-"))
        path = folder / INSTALLER
        request = urllib.request.Request(release["installer"], headers=HEADERS)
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
        raise UpdateError("The downloaded installer did not match its checksum, so it was deleted and not run.")
    return path


def can_install():
    """Only the installed Windows program can update itself. A copy run from source is updated with Git."""
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def run_installer(path):
    """Start the installer quietly. It waits for Kexvyn to close, replaces it, and starts the new version."""
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"],
                     close_fds=True)
