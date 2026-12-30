"""The window shown the first time Kexvyn starts: where the Gallery, notes, projects, storyboards, prompts and audio are kept.

One folder for everything, or a folder for each. Its answer is a folder for each of PARTS; app.py gives them to the
pages. A part without one is asked for when its page is opened. The layout is ui/first_start.ui.
"""
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from . import audio_library, notes, projects, prompts, storyboards
from .gallery_page import same_folder
from .widgets import load_ui

FOLDER = "Kexvyn"  # the one folder suggested, in Documents
# each part by its name in the layout, and the name of its own folder
PARTS = {"gallery": "Gallery", "notes": notes.NOTES_FOLDER, "projects": projects.PROJECTS_FOLDER,
         "storyboards": storyboards.STORYBOARDS_FOLDER, "prompts": prompts.PROMPTS_FOLDER, "audio": audio_library.AUDIO_FOLDER}


def in_one(folder):
    """A folder for each part, all in this one. When it is a gallery already (or is inside one), that gallery is used."""
    folder = Path(folder)
    gallery = next((place for place in (folder, *folder.parents) if (place / "gallery.json").is_file()), None)
    folder = gallery or folder
    return {part: folder if part == "gallery" and gallery else folder / name for part, name in PARTS.items()}


def for_each(chosen):
    """The folders for the parts the user chose one for. Where two would share a folder, the Gallery keeps it and the
    others get their own folder in it, so they never mix."""
    places = {}
    for part, folder in chosen.items():
        places[part] = (Path(folder) if part == "gallery" else prompts.place_for(folder) if part == "prompts" else
                        audio_library.place_for(folder) if part == "audio" else
                        storyboards.place_for(folder) if part == "storyboards" else notes.place_for(folder, PARTS[part]))

    def shared(part):
        return any(other != part and same_folder(places[other], places[part]) for other in places)
    return {part: place / PARTS[part] if part != "gallery" and shared(part) else place for part, place in places.items()}


class FirstStart:
    def __init__(self, parent):
        self.dialog = dialog = load_ui("first_start.ui", parent)
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        self.one = str(Path(documents) / FOLDER)
        self.chosen = {}  # for Choose each folder: part -> the folder picked
        self.folders = {}  # the answer
        dialog.oneButton.toggled.connect(self.show)
        dialog.oneChoose.clicked.connect(self.choose_one)
        for part in PARTS:
            getattr(dialog, f"{part}Choose").clicked.connect(lambda _=False, part=part: self.choose(part))
        dialog.laterButton.clicked.connect(dialog.reject)
        dialog.saveButton.clicked.connect(self.save)
        self.show()

    def ask(self):
        """Show the window and wait. Returns the folder of each part that has one; none at all after Later."""
        accepted = self.dialog.exec() == QDialog.DialogCode.Accepted
        self.dialog.deleteLater()  # now, or it would be left until Python ends, after Qt, and crash on the way out
        return self.folders if accepted else {}

    def places(self):
        return in_one(self.one) if self.dialog.oneButton.isChecked() else for_each(self.chosen)

    def show(self, *_):
        dialog, one = self.dialog, self.dialog.oneButton.isChecked()
        dialog.onePart.setVisible(one)
        dialog.eachPart.setVisible(not one)
        self.show_path(dialog.onePath, self.one)
        places = for_each(self.chosen)
        for part in PARTS:
            self.show_path(getattr(dialog, f"{part}Path"), places.get(part), "Add one later on the Gallery page"
                           if part == "gallery" else "Asked when you open its page")
        dialog.saveButton.setEnabled(one or bool(places))
        dialog.adjustSize()

    @staticmethod
    def show_path(label, folder, empty=""):
        """A long folder is shortened in the middle; the whole of it shows on hover."""
        label.ensurePolished()
        label.setText(label.fontMetrics().elidedText(str(folder), Qt.TextElideMode.ElideMiddle, 330) if folder else empty)
        label.setToolTip(str(folder or ""))

    def pick(self, title, start):
        folder = QFileDialog.getExistingDirectory(self.dialog, title, str(start))
        return str(Path(folder)) if folder else ""

    def choose_one(self):
        self.one = self.pick("Choose the folder for everything", Path(self.one).parent) or self.one
        self.show()

    def choose(self, part):
        folder = self.pick(f"Choose the {PARTS[part]} folder", self.chosen.get(part, ""))
        if folder:
            self.chosen[part] = folder
            self.show()

    def save(self):
        """Make the folders. When one can't be made, say so and stay, so another can be chosen."""
        places = self.places()
        try:
            for place in places.values():
                place.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self.dialog, "Kexvyn", f"The folder could not be made:\n{place}\n\n{exc}")
            return
        self.folders = places
        self.dialog.accept()
