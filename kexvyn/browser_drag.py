"""A picture dragged straight out of a browser. A browser has no file to point at, so it hands over the picture's name and
all its bytes in two formats of Windows. They are written to a temporary folder, and are then a file like any other. Nothing
is downloaded: these are the bytes the browser already has. It is the picture as the website shows it, and if the website
took the prompt out, it isn't there.

Only Windows has these formats. On a Mac and Linux, and from some websites, there is only an address: then there is no file.
"""
import re
import tempfile
from pathlib import Path

from .gallery import is_image, is_video

NAMES = 'application/x-qt-windows-mime;value="FileGroupDescriptorW"'
CONTENT = 'application/x-qt-windows-mime;value="FileContents";index=0'  # index: the first file. Without it Qt gives nothing
NAME_AT, NAME_LONG = 76, 520  # where the first file's name is, and for how many bytes (two for each letter)
STARTS = {b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg", b"RIFF": ".webp"}  # how a picture begins, for a name without ending


def from_browser(data):
    """Whether what is dragged (a QMimeData) comes from a browser: no files, but what it gives instead, or an address."""
    urls = data.urls()
    return not any(url.isLocalFile() for url in urls) and (
        data.hasFormat(NAMES) or any(url.scheme() in ("http", "https") for url in urls))


def save(data, folder):
    """Write the picture or clip to a new folder inside folder. Gives its path, or None when there is none in the drag.
    This must happen during the drop: afterwards the browser no longer has it ready."""
    if not data.hasFormat(NAMES):
        return None
    content = bytes(data.data(CONTENT))
    if not content:
        return None
    name = bytes(data.data(NAMES))[NAME_AT:NAME_AT + NAME_LONG].decode("utf-16-le", "replace").split("\0")[0]
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(". ") or "picture"  # the website chose it: no folders in it
    if not (is_image(name) or is_video(name)):
        ending = next((ending for start, ending in STARTS.items() if content.startswith(start)), "")
        if not ending:
            return None  # something else, such as a web page
        name += ending
    name = Path(name).stem[:100] + Path(name).suffix  # Windows has a limit for the whole path
    path = Path(tempfile.mkdtemp(prefix="browser-", dir=folder)) / name
    path.write_bytes(content)
    return str(path)
