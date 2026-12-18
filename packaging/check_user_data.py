"""Check that this version can't harm the Gallery and Notes folders people already have:
    py packaging/check_user_data.py

1. The last release (the newest git tag) makes a Gallery and Notes folder, as a user's would be.
2. This version opens them in the whole window (drawn off-screen) and shows the Gallery and Notes pages.
   No file may change, disappear or appear.
3. This version adds an item: everything that was there must stay as it was.
4. The last release opens the result again, so going back to it is safe too.

Everything happens in a temporary folder: the real settings, Gallery and Notes are never used.
Exits with an error, and says what went wrong, if any step fails. build.py runs it before building.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def last_release():
    """The newest version tag, like v0.6.0, or None when git or the tags aren't there."""
    try:
        found = subprocess.run(["git", "describe", "--tags", "--abbrev=0", "--match", "v*"], cwd=ROOT,
                               capture_output=True, text=True)
    except OSError:
        return None
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else None


def unpack(tag, into):
    """That release's own code, from git, in a folder of its own."""
    into.mkdir(parents=True, exist_ok=True)
    archive = into / "old.tar"
    subprocess.run(["git", "archive", "-o", str(archive), tag, "kexvyn"], cwd=ROOT, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(into, filter="data")
    archive.unlink()
    return into


def run(code, script):
    """Run a few lines of Python with this code (a release's, or this version's) and no window on screen."""
    env = dict(os.environ, PYTHONPATH=str(code), QT_QPA_PLATFORM="offscreen")
    if sys.platform == "win32":
        env.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
    done = subprocess.run([sys.executable, "-c", script], cwd=str(code), env=env, capture_output=True, text=True,
                          timeout=600)
    if done.returncode:
        sys.exit(f"The check could not run its step:\n{script}\n{done.stdout}\n{done.stderr[-3000:]}")
    return done.stdout.strip()


def snapshot(folder):
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in folder.rglob("*") if path.is_file()}


def compare(before, after, step):
    changed = [name for name in before if name in after and before[name] != after[name]]
    gone = [name for name in before if name not in after]
    new = [name for name in after if name not in before]
    if changed or gone or new:
        sys.exit(f"{step} changed the user's folders. Changed: {changed}  Gone: {gone}  New: {new}")


def main():
    tag = last_release()
    if not tag:
        print("Gallery and Notes check skipped: no earlier release (git tag) was found.")
        return
    work = Path(tempfile.mkdtemp(prefix="kexvyn-userdata-"))
    try:
        check(tag, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(tag, work):
    old = unpack(tag, work / "old")
    data = work / "user"
    gallery, notes = data / "Gallery", data / "Notes"
    gallery.mkdir(parents=True)
    pictures = work / "pictures"
    pictures.mkdir()
    run(ROOT, f"""
from PySide6.QtGui import QColor, QImage
for name, colour in (("cat.png", "#336699"), ("fox.png", "#aa5500"), ("idea.png", "#55aa55"), ("new.png", "#999999")):
    image = QImage(64, 48, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    image.save({str(pictures)!r} + "/" + name)
""")

    # 1. the last release makes a gallery with categories, and a note
    old_has_notes = (old / "kexvyn" / "notes.py").is_file()
    run(old, f"""
from kexvyn.gallery import Gallery
g = Gallery(r"{gallery}")
g.add(r"{pictures / 'cat.png'}", "Pets", "Cats")
g.add(r"{pictures / 'fox.png'}", "Wild")
""" + (f"""
from kexvyn import notes
note = notes.new_note(r"{notes}")
note.title, note.text = "Idea", "Keep me"
note.add_file(r"{pictures / 'idea.png'}")
note.save()
""" if old_has_notes else ""))
    if not old_has_notes:  # a note as this version writes it, so there is always one to open
        (notes / "0001").mkdir(parents=True)
        (notes / "0001" / "note.json").write_text(json.dumps(
            {"title": "Idea", "text": "Keep me", "made": 1.0, "changed": 2.0, "files": []}), encoding="utf-8")
    before_list = json.loads((gallery / "gallery.json").read_text(encoding="utf-8"))
    before = snapshot(data)

    # 2. this version opens them in the whole window, as after an update
    state = work / "state.json"
    state.write_text(json.dumps({"gallery": str(gallery), "gallery_folders": [str(gallery)],
                                 "notes_folder": str(notes)}), encoding="utf-8")
    shown = run(ROOT, f"""
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
app = QApplication([])
from kexvyn.app import MainWindow
window = MainWindow(Path(r"{state}"))
window.ui.galleryPageButton.click()
window.ui.notesPageButton.click()
QTimer.singleShot(4000, window.shut_down)
QTimer.singleShot(5000, app.quit)
app.exec()
print(len(window.gallery.data["items"]), [note.title for note in window.notes.notes])
""")
    if not shown.endswith("2 ['Idea']"):
        sys.exit(f"This version did not show the last release's Gallery and Notes as they are: {shown}")
    compare(before, snapshot(data), "Opening them with this version")

    # 3. this version adds an item: what was there stays as it was
    run(ROOT, f"""
from kexvyn.gallery import Gallery
Gallery(r"{gallery}").add(r"{pictures / 'new.png'}", "Wild")
""")
    after_list = json.loads((gallery / "gallery.json").read_text(encoding="utf-8"))
    if any(item not in after_list["items"] for item in before_list["items"]) or \
            any(category not in after_list["categories"] for category in before_list["categories"]):
        sys.exit("Adding an item with this version changed the items or categories that were there.")
    after = snapshot(data)
    # the list changes, and so does its backup copy (made by v0.6.0 and later), which follows the list
    may_change = {str(Path("Gallery") / "gallery.json"), str(Path("Gallery") / "gallery.json.bak")}
    for name, digest in before.items():
        if name not in may_change and after.get(name) != digest:
            sys.exit(f"Adding an item with this version changed or removed {name}.")

    # 4. the last release can still open them
    back = run(old, f"""
from kexvyn.gallery import Gallery
print(len(Gallery(r"{gallery}").load()["items"]))
""" + (f"""
from kexvyn import notes
print([note.title for note in notes.load_all(r"{notes}")])
""" if old_has_notes else ""))
    if not back.startswith("3"):
        sys.exit(f"{tag} could not read the Gallery back after this version used it: {back}")
    print(f"Gallery and Notes check passed: folders made by {tag} open with this version, unchanged.")


if __name__ == "__main__":
    main()
