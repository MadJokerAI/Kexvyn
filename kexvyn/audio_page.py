"""The Audio page: the categories, the saved sounds as cards, and notes about the selected one.

How sounds are kept is in audio_library.py. As on the Notes page, typing is saved after a short pause.
"""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QSize, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QListWidgetItem, QMessageBox

from . import audio_library, category_list, gallery, highlight
from .category_list import CategoryList
from .gallery import TRASH_NAME, trash_file, untrash_file
from .gallery_page import show_in_folder
from .notes_page import SAVE_PAUSE, when
from .timeline import MUSIC_TYPES
from .widgets import load_ui, over

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the cards: the sound's folder, as text
PICTURE = QSize(180, 80)
FILTER = f"Audio ({' '.join('*' + ending for ending in MUSIC_TYPES)})"


def length_text(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def card_picture(sound):
    """A dark field with a note and the kind of file."""
    field = QPixmap(PICTURE)
    field.fill(QColor("#0e0f12"))
    painter = QPainter(field)
    painter.setPen(QColor("#2dd4bf"))
    font = QFont(painter.font())
    font.setPixelSize(30)
    painter.setFont(font)
    painter.drawText(field.rect().adjusted(0, 0, 0, -16), Qt.AlignmentFlag.AlignCenter, "♫")
    font.setPixelSize(12)
    painter.setFont(font)
    painter.setPen(QColor("#8b93a3"))
    painter.drawText(field.rect().adjusted(0, 40, 0, 0), Qt.AlignmentFlag.AlignCenter, sound.sound().suffix.lstrip(".").upper())
    painter.end()
    icon = QIcon(field)
    icon.addPixmap(field, QIcon.Mode.Selected)  # not tinted when it is selected
    return icon


class AudioPage(CategoryList, QObject):
    NOUN, TITLE, CARDS = "sound", "Audio", "audioList"

    changed = Signal()  # something worth remembering: the audio folder

    def __init__(self, parent_ui):
        super().__init__(parent_ui)
        self.ui = ui = load_ui("audio_page.ui", parent_ui)
        self.chosen = ""  # the audio folder; "" until the user has chosen one
        self.sounds = []  # every sound in it, the most recently changed first
        self.noted = None  # the sound whose notes are in the box
        self.typed = False  # something in the box is not saved yet
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.notes_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.notes_timer.timeout.connect(self.save_notes)
        ui.audioNotesEdit.textChanged.connect(self.notes_typed)
        for box in (ui.audioNotesEdit, ui.audioSearchEdit):
            box.setAcceptDrops(False)  # a dropped file is added to the page (app.py), not put in as text
        cards = ui.audioList
        cards.setViewMode(QListView.ViewMode.IconMode)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setMovement(QListView.Movement.Static)
        cards.setIconSize(PICTURE)
        cards.setSpacing(8)
        cards.setWordWrap(False)
        cards.setDragDropMode(QListView.DragDropMode.DragOnly)  # onto a category; eventFilter() takes it from there
        self.set_up_categories(ui.audioCategoriesTree, ui.newAudioCategoryButton, ui.newAudioSubcategoryButton,
                               ui.renameAudioCategoryButton, ui.deleteAudioCategoryButton)
        ui.audioSearchEdit.textChanged.connect(self.search)
        ui.audioSplitter.setStretchFactor(0, 0)
        ui.audioSplitter.setStretchFactor(1, 1)
        ui.audioSplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        self.widths = ""  # where the divider was left, as Qt writes it down
        cards.currentItemChanged.connect(lambda *_: self.show_buttons())
        ui.audioAddButton.clicked.connect(self.pick_files)
        ui.audioRenameButton.clicked.connect(self.rename)
        ui.audioFolderButton.clicked.connect(self.show_folder)
        ui.audioFindButton.clicked.connect(self.find_file)
        ui.audioDeleteButton.clicked.connect(self.delete)
        ui.audioUndoButton.clicked.connect(self.undo_delete)
        ui.audioChangeFolderButton.clicked.connect(lambda: self.choose_folder())
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo_delete,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)  # a text box keeps its own
        for key, action in ((Qt.Key.Key_F2, self.rename), (Qt.Key.Key_Delete, self.delete)):
            QShortcut(QKeySequence(key), cards, action, context=Qt.ShortcutContext.WidgetShortcut)
        self.fill()

    # ----- where sounds are kept
    def set_root(self, folder):
        self.save_notes()
        self.chosen = str(folder)
        self.view = self.view_before = None  # another folder has its own categories
        self.changed.emit()
        self.reload()

    def choose_folder(self, window=None):
        """Pick any folder. Returns True when one was picked."""
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where audio is saved", self.chosen)
        if not folder:
            return False
        self.set_root(audio_library.place_for(folder))
        return True

    def ask_where(self):
        """The first time: ask where audio is saved. True when there is a folder afterwards."""
        if self.chosen:
            return True
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        place = Path(documents) / audio_library.DOCUMENTS_FOLDER
        answer = self.where_dialog(place)
        if answer == "documents":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder()

    def where_dialog(self, place):
        """The question itself: "documents", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Audio", "Where should your audio be kept?",
                          parent=over(self.ui))
        box.setInformativeText(f"In Documents, it gets a folder of its own:\n{place}\n\n"
                               "You can change it later on the Audio page.")
        documents = box.addButton("In Documents", QMessageBox.ButtonRole.AcceptRole)
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # asked again the next time
        box.setDefaultButton(documents)
        box.exec()
        clicked = box.clickedButton()
        return "documents" if clicked is documents else "choose" if clicked is choose else "later"

    def save(self):
        splitter = self.ui.audioSplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the width from last time is kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"audio_folder": self.chosen, "audio_split": self.widths}

    def restore(self, data):
        split = data.get("audio_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.audioSplitter.restoreState(QByteArray.fromBase64(split.encode()))
        if isinstance(data.get("audio_folder"), str):
            self.chosen = data["audio_folder"]

    # ----- the cards
    def say(self, text):
        self.ui.audioStatusLabel.setText(text)

    def shown(self):
        """The page came into view: read the sounds again. The very first time, ask where they go."""
        self.say("")
        self.reload()
        if not self.chosen:
            self.ask_where()

    def reload(self, keep=None):
        """Read the sounds again. keep: the folder of the one to select, or else the one selected now."""
        self.save_notes()
        self.reread_items()
        self.fill(keep)
        where = self.ui.audioFolderLabel  # a long folder is shortened in the middle, or it would widen the window
        where.setText(where.fontMetrics().elidedText(f"Saved in {self.chosen}", Qt.TextElideMode.ElideMiddle, 420)
                      if self.chosen else "You choose the folder with your first sound.")
        where.setToolTip(self.chosen)

    def fill(self, keep=None):
        """Show the sounds of the chosen category that fit the search."""
        ui, cards = self.ui, self.ui.audioList
        keep = str(keep or (self.current().folder if self.current() else ""))
        self.fill_categories()
        shown = [s for s in self.sounds if s.matches(self.words) and self.in_view(s)]
        cards.blockSignals(True)
        cards.clear()
        for sound in shown:
            item = QListWidgetItem(card_picture(sound), "")
            item.setData(FOLDER_ROLE, str(sound.folder))
            self.name_card(item, sound)
            cards.addItem(item)
            if str(sound.folder) == keep:
                cards.setCurrentItem(item)
        if cards.currentItem() is None and cards.count():
            cards.setCurrentRow(0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        ui.audioNotesEdit.setVisible(bool(shown))
        ui.audioEmptyLabel.setVisible(not shown)
        ui.audioEmptyLabel.setText("No audio yet. Click + Add audio, or drop sound files here" if not self.sounds else
                                   "No audio found" if self.words else "No audio in this category")
        self.show_buttons()

    def name_card(self, item, sound):
        there = sound.sound().is_file()
        kind = ("linked file" if sound.linked else "own copy") if there else "missing"
        name = self.ui.audioList.fontMetrics().elidedText(sound.name(), Qt.TextElideMode.ElideRight, PICTURE.width() - 10)
        item.setText(f"{name}\n{length_text(sound.seconds)} · {kind}")
        about = ("It is your own file. If you move it, click Find file…" if sound.linked else
                 "Kexvyn has its own copy, so your file can be moved or deleted")
        item.setToolTip(f"{sound.name()}\n{about}\n{sound.sound()}\nChanged {when(sound.changed)}")

    def current(self):
        """The selected sound, or None."""
        item = self.ui.audioList.currentItem()
        return item and next((s for s in self.sounds if str(s.folder) == item.data(FOLDER_ROLE)), None)

    def show_buttons(self):
        ui, sound = self.ui, self.current()
        there = bool(sound) and sound.sound().is_file()
        ui.audioRenameButton.setEnabled(sound is not None)
        ui.audioDeleteButton.setEnabled(sound is not None)
        ui.audioFolderButton.setEnabled(there)
        ui.audioFindButton.setVisible(bool(sound and sound.linked) and not there)
        ui.audioUndoButton.setVisible(bool(self.deleted))
        self.show_notes(sound)

    # ----- notes about the selected one
    def show_notes(self, sound):
        self.save_notes()  # of the one shown until now
        self.noted = sound
        box, text = self.ui.audioNotesEdit, sound.text if sound else ""
        if box.toPlainText() != text:  # or the cursor would jump while typing
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(text)
            box.blockSignals(False)
        highlight.boxes(self.words.split(), box)  # what is searched for

    def notes_typed(self):
        self.typed = True
        highlight.boxes(self.words.split(), self.ui.audioNotesEdit)
        self.notes_timer.start()  # again with every key, so it saves in the first pause

    def save_notes(self):
        self.notes_timer.stop()
        if not self.typed:
            return
        self.typed = False
        sound, text = self.noted, self.ui.audioNotesEdit.toPlainText()
        if sound is None or text == sound.text:
            return
        sound.text, sound.changed = text, time.time()
        self.write(sound)

    def write(self, sound):
        try:
            sound.save()
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "Audio", f"It could not be saved:\n{sound.folder}\n\n{exc}")

    def shut_down(self):
        """The program is closing: keep what was typed in the last moment."""
        self.save_notes()

    # ----- adding
    def pick_files(self):
        if not self.ask_where():
            return
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add audio", "", FILTER)
        if paths:
            self.add_files(paths)

    def ask_how(self, paths):
        """"copy", "link" or None for Cancel: one question for all the files added at once. Tests answer it."""
        what = f"“{Path(paths[0]).name}”" if len(paths) == 1 else f"these {len(paths)} files"
        box = QMessageBox(QMessageBox.Icon.Question, "Add audio", f"Copy {what} into Kexvyn?", parent=over(self.ui))
        box.setInformativeText("A copy stays when your own file is moved or deleted.\n\n"
                               "Using the file where it is takes no more room, but Kexvyn can't play it if you move it.")
        copy = box.addButton("Copy into Kexvyn", QMessageBox.ButtonRole.AcceptRole)
        link = box.addButton("Use where it is", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(copy)
        box.exec()
        clicked = box.clickedButton()
        return "copy" if clicked is copy else "link" if clicked is link else None

    def add_files(self, paths):
        """Add sound files (picked or dropped). Other files are skipped."""
        usable = [path for path in paths if str(path).lower().endswith(MUSIC_TYPES) and Path(path).is_file()]
        skipped, failed, added = len(paths) - len(usable), [], []
        if usable:
            if not self.ask_where():
                return
            how = self.ask_how(usable)
            if how is None:
                return
            place = self.view or ("", "")  # added while looking at a category: it goes there
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # copying a long file takes a moment
            try:
                for path in usable:
                    try:
                        added.append(audio_library.add(self.chosen, path, how == "link", *place))
                    except (OSError, ValueError) as exc:
                        failed.append(f"{Path(path).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
        if added:
            self.ui.audioSearchEdit.clear()  # or the new one could be hidden by the search
            self.reload(added[-1].folder)
            self.say(f"Added {len(added)} files" if len(added) > 1 else f"Added “{added[0].name()[:40]}”")
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped: only sound files can be added here."]
                     if skipped else []) + failed
            QMessageBox.information(over(self.ui), "Audio", "\n".join(lines))

    # ----- the selected one
    def rename(self):
        sound = self.current()
        if sound is None:
            return
        name = self.ask_name("Rename", sound.name())
        if name and name != sound.name():
            self.save_notes()
            sound.title, sound.changed = name, time.time()
            self.write(sound)
            self.reload(sound.folder)

    def show_folder(self):
        sound = self.current()
        if sound and sound.sound().is_file():
            show_in_folder(sound.sound())

    def find_file(self):
        """A linked file was moved: point to where it is now."""
        sound = self.current()
        if sound is None or not sound.linked:
            return
        path, _ = QFileDialog.getOpenFileName(self.ui, f"Where is {sound.sound().name} now?",
                                              str(sound.sound().parent), FILTER)
        if path:
            sound.linked = str(Path(path).resolve())
            self.write(sound)
            self.reload(sound.folder)

    def delete(self):
        sound = self.current()
        if sound is None:
            return
        name = sound.name()
        bin_there = gallery.system_trash_usable(sound.folder)
        question = (f"Move “{name}” to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so “{name}” will be deleted for good. Delete it?")
        question += ("\n\nIt is only taken off this page. Your own file stays where it is." if sound.linked else
                     "\n\nThis is Kexvyn's copy. Your original file is not touched.")
        if QMessageBox.question(self.ui, "Delete audio", question) != QMessageBox.StandardButton.Yes:
            return
        self.save_notes()  # so it is whole when it is put back
        try:
            if bin_there:
                self.deleted.append((trash_file(sound.folder), str(sound.folder), name))
            else:
                shutil.rmtree(sound.folder)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete audio", f"{name}: {exc}")
        else:
            self.noted = None
            self.say(f"Moved “{name[:40]}” to the {TRASH_NAME}" if bin_there else f"Deleted “{name[:40]}”")
        self.reload()

    def undo_delete(self):
        """Put the sound deleted last back; again for the one before it."""
        if not self.deleted:
            return
        where, folder, name = self.deleted.pop()
        try:
            back = Path(untrash_file(where, folder))  # beside a newer one when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Audio", f"“{name}” was not put back.\n\n{exc}")
            self.show_buttons()
            return
        self.say(f"Put “{name[:40]}” back")
        self.ui.audioSearchEdit.clear()
        self.view = self.view_before = None  # All, so it is seen
        self.reload(back)

    # ----- categories: the tree itself is category_list.py
    def listed(self):
        return self.sounds

    def category_root(self):
        return self.chosen

    def save_now(self):
        self.save_notes()

    def name_of(self, sound):
        return sound.name()

    def shown_item(self):
        return self.current()

    def search(self, text):
        self.save_notes()  # or words typed a moment ago would not be found
        super().search(text)

    def reread_items(self):
        self.sounds = audio_library.load_all(self.chosen) if self.chosen else []
        self.categories = category_list.categories(self.chosen, self.sounds) if self.chosen else {}

    def eventFilter(self, _watched, event):
        return self.card_over_tree(event)
