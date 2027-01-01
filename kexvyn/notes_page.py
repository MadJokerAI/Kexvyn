"""The Notes & Ideas page: separate notes, each with its own clips and pictures.

How notes are kept is in notes.py. This file is the page: the list of notes on the left, the note
being written on the right. Typing is saved after a short pause, so the disk isn't written on every key.
"""
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QListWidgetItem, QMenu, QMessageBox, QToolTip

from . import highlight, menus, notes
from .add_window import NoteWindow
from .card_row import in_order
from .gallery import TRASH_NAME, is_video, system_trash_usable, to_system_trash
from .gallery_page import FILTER, SORTS, show_in_folder
from .viewer import Kept
from .widgets import copy_text, flash_saved, load_ui, over

NOTE_ROLE = Qt.ItemDataRole.UserRole  # in the list of notes: the note's folder, as text
FILE_ROLE = Qt.ItemDataRole.UserRole  # in a note's clips and pictures: the file's name
SAVE_PAUSE = 600  # milliseconds after the last key before the note is saved
NAME_WIDTH = 100  # the least room for a file's name below its thumbnail; a longer one is shortened
FILES_HEIGHT = 188  # the buttons and thumbnails below the divider, until it is dragged


def when(seconds):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds)) if seconds else ""


class NotesPage(QObject):
    changed = Signal()  # something worth remembering: the notes folder

    def __init__(self, gallery_page, parent_ui):
        super().__init__(parent_ui)
        self.gallery = gallery_page  # its first gallery folder gives the default place for notes
        self.ui = ui = load_ui("notes_page.ui", parent_ui)
        self.chosen = ""  # the folder the user chose for notes; "" means the default
        self.notes = []  # every note in the notes folder, most recently changed first
        self.note = None  # the note being shown
        self.open_in_viewer = None  # the Feed's open_kept(), set by app.py
        self.close_viewer = lambda: True  # the Feed's close_kept_viewer(): before files are removed
        self.save_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.save_timer.timeout.connect(self.write_note)

        files = ui.noteFilesList
        files.setViewMode(QListView.ViewMode.IconMode)
        files.setFlow(QListView.Flow.LeftToRight)
        files.setWrapping(False)  # one row that scrolls sideways
        files.setMovement(QListView.Movement.Static)
        files.setWordWrap(False)
        files.setTextElideMode(Qt.TextElideMode.ElideMiddle)

        # the divider between the text and the thumbnails: the thumbnails grow with their part
        self.files_height = FILES_HEIGHT
        self.split_handle = ui.notesSplitter.handle(1)  # app.py draws a small grip on it, as above the timeline
        self.split_handle.setToolTip("Drag up for bigger thumbnails, down for more text")
        ui.notesSplitter.splitterMoved.connect(self.divider_dragged)
        ui.notesSplitter.installEventFilter(self)
        files.installEventFilter(self)

        for key, text in SORTS[:4]:  # by date and by name. Not remembered: Newest at every start, as in the Gallery
            ui.notesSortCombo.addItem(text, key)
        ui.notesSortCombo.activated.connect(lambda _row: self.fill_list())
        ui.newNoteButton.clicked.connect(self.new_note)
        ui.deleteNoteButton.clicked.connect(self.delete_note)
        ui.notesSearchEdit.textChanged.connect(self.fill_list)
        ui.notesList.currentItemChanged.connect(lambda *_: self.show_note())
        ui.noteTitleEdit.textEdited.connect(self.typed)
        ui.noteTextEdit.textChanged.connect(self.typed)
        ui.addNoteFileButton.clicked.connect(self.pick_files)
        ui.openNoteFileButton.clicked.connect(self.open_file)
        ui.showNoteFileButton.clicked.connect(lambda: self.file_path() and show_in_folder(self.file_path()))
        ui.removeNoteFileButton.clicked.connect(self.remove_file)
        files.itemDoubleClicked.connect(lambda _item: self.open_file())
        files.currentItemChanged.connect(lambda *_: self.show_buttons())
        for view, menu in ((ui.notesList, self.note_menu), (files, self.file_menu)):
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(menu)
        # files dropped anywhere on the page go into the note (app.py handles the drop), not as text into a box
        for box in (ui.noteTitleEdit, ui.noteTextEdit, ui.notesSearchEdit):
            box.setAcceptDrops(False)
        QShortcut(QKeySequence.StandardKey.New, ui, self.new_note,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.show_note()

    # ----- where notes are kept
    def root(self):
        """The notes folder the user chose, or None before one is chosen."""
        return Path(self.chosen) if self.chosen else None

    def gallery_place(self):
        """Notes in the first gallery folder: offered the first time. None without a gallery folder."""
        return Path(self.gallery.folders[0]) / notes.NOTES_FOLDER if self.gallery.folders else None

    def set_root(self, folder):
        self.save_note()
        self.chosen = str(folder)
        self.changed.emit()
        self.reload()

    def choose_folder(self, _clicked=False, window=None):
        """Pick any folder. Returns True when one was picked. window: the one asking, when it isn't this page."""
        start = str(self.root() or self.gallery_place() or "")
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where notes are saved", start)
        if not folder:
            return False
        self.set_root(notes.place_for(folder))  # a gallery folder gets its own Notes folder
        return True

    def ask_where(self):
        """The first time, before any folder is chosen: ask where notes are saved.
        Returns True when there is a notes folder afterwards; "Later" leaves it for next time."""
        if self.chosen:
            return True
        place = self.gallery_place()
        if place is not None and notes.load_all(place):
            self.set_root(place)  # notes made before this question existed: keep using their folder
            return True
        answer = self.where_dialog(place)
        if answer == "gallery":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder(window=QApplication.activeWindow())

    def where_dialog(self, place):
        """The question itself: "gallery", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Notes & Ideas", "Where should your notes be saved?",
                          parent=QApplication.activeWindow() or over(self.ui))  # + Note can be clicked in the viewer
        box.setInformativeText(
            (f"In the Gallery, they get their own Notes folder:\n{place}\n\n" if place else "") +
            "You can change it later in Settings, under Folders.")
        gallery = box.addButton("In the Gallery", QMessageBox.ButtonRole.AcceptRole) if place else None
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(gallery or choose)
        box.exec()
        clicked = box.clickedButton()
        return "gallery" if gallery is not None and clicked is gallery else "choose" if clicked is choose else "later"

    def save(self):
        return {"notes_folder": self.chosen, "notes_files_height": self.files_height}

    def restore(self, data):
        if isinstance(data.get("notes_folder"), str):
            self.chosen = data["notes_folder"]
        if type(data.get("notes_files_height")) is int and data["notes_files_height"] > 0:
            self.files_height = data["notes_files_height"]
            self.place_divider()

    # ----- the divider between the text and the thumbnails
    def divider_dragged(self, *_):
        self.files_height = self.ui.notesSplitter.sizes()[1]
        self.changed.emit()

    def place_divider(self):
        """The thumbnails keep the height they were dragged to; the text gets the rest."""
        splitter = self.ui.notesSplitter
        splitter.setSizes([max(1, splitter.height() - splitter.handleWidth() - self.files_height), self.files_height])

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            if watched is self.ui.notesSplitter:
                QTimer.singleShot(0, self, self.place_divider)  # the window was resized: once Qt is done with it
            else:
                self.size_files()
        return False

    def size_files(self):
        """Thumbnails as high as their part allows, each with the width its picture needs."""
        view = self.ui.noteFilesList
        high = view.height() - 50  # room for the name and the scroll bar
        view.setIconSize(QSize(round(high * 1.6), high))
        for row in range(view.count()):
            item = view.item(row)
            wide = item.icon().actualSize(view.iconSize()).width()
            item.setSizeHint(QSize(max(wide, NAME_WIDTH) + 16, high + 30))

    def shown(self):
        """The page came into view: read the notes again. The very first time, ask where they go."""
        self.reload()
        if not self.chosen:
            self.ask_where()

    def reload(self, keep=None):
        """Read every note from the folder and show them. keep: the folder of the note to select."""
        self.save_note()  # first, or the note would be read back without the last typing
        root = self.root()
        keep = keep or (self.note.folder if self.note else None)
        self.notes = notes.load_all(root) if root else []
        recovered = sum(note.recovered for note in self.notes)
        for note in self.notes:
            if note.recovered:  # written again, like the Gallery's list, so it is told only once
                try:
                    note.save()
                except OSError:
                    pass  # still shown; tried again next time
        # under the list, only when there is something to say
        message = "" if root else "No folder chosen for notes yet. Choose one in Settings, under Folders."
        if recovered:
            message = (f"{recovered} {'note' if recovered == 1 else 'notes'} had a missing or damaged note file and "
                       f"{'was' if recovered == 1 else 'were'} recovered. Nothing was deleted.")
        self.ui.notesMessageLabel.setText(message)
        self.ui.notesMessageLabel.setVisible(bool(message))
        self.fill_list(keep=keep)

    # ----- the list of notes
    def fill_list(self, _words=None, keep=None):
        view = self.ui.notesList
        keep = str(keep or (self.note.folder if self.note else ""))
        words = self.ui.notesSearchEdit.text()
        view.blockSignals(True)  # the shown note changes once, below, not for every row
        view.clear()
        for note in in_order(self.notes, self.ui.notesSortCombo.currentData(), lambda note: note.title or "Untitled"):
            if words and not note.matches(words):
                continue
            item = QListWidgetItem(self.list_text(note))
            item.setData(NOTE_ROLE, str(note.folder))
            item.setToolTip(note.title or "Untitled")
            if note.files:
                item.setIcon(QIcon(str(note.thumb(note.files[0]))))
            view.addItem(item)
            if str(note.folder) == keep:
                view.setCurrentItem(item)
        if view.currentRow() < 0 and view.count():
            view.setCurrentRow(0)
        view.setIconSize(QSize(40, 28))
        view.blockSignals(False)
        self.ui.notesCountLabel.setText(f"{view.count()} note{'' if view.count() == 1 else 's'}")
        if view.currentItem():
            view.scrollToItem(view.currentItem())
        self.show_note()

    @staticmethod
    def list_text(note):
        first_line = note.text.strip().split("\n")[0][:60]
        return f"{note.title or 'Untitled'}\n{when(note.changed)}  {first_line}".rstrip()

    def find(self, folder):
        return next((note for note in self.notes if str(note.folder) == str(folder)), None)

    def new_note(self):
        if not self.ask_where():  # "Later" was answered: no note yet
            return
        root = self.root()
        self.save_note()
        self.ui.notesSearchEdit.clear()  # or the new note could be hidden by the search
        try:
            note = notes.new_note(root)
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "New note", f"The note could not be made in\n{root}\n\n{exc}")
            return
        self.reload(keep=note.folder)
        self.ui.noteTitleEdit.setFocus()

    def delete_note(self):
        note = self.note
        if note is None:
            return
        name = note.title or "Untitled"
        count = len(note.files)
        extra = f", with its {count} clip{'s' if count != 1 else ''} and pictures," if count else ""
        if system_trash_usable(note.folder):
            question = f"Move the note “{name}”{extra} to the {TRASH_NAME}?"
        else:
            question = (f"This drive has no {TRASH_NAME}, so the note “{name}”{extra} will be deleted "
                        "for good. Delete it?")
        if QMessageBox.question(self.ui, "Delete note", question) != QMessageBox.StandardButton.Yes:
            return
        if not self.close_viewer():
            return
        self.save_note()  # all of it goes to the Recycle Bin, so it is whole if it is put back
        self.note = None
        if not self.throw_away(note.folder):
            return
        self.reload()

    def throw_away(self, path):
        """To the system's trash where there is one, else deleted (the user was told). False if it failed."""
        import shutil
        try:
            if system_trash_usable(path):
                if to_system_trash(path) is None:
                    raise OSError(f"It could not be moved to the {TRASH_NAME}.")
            elif Path(path).is_dir():
                shutil.rmtree(path)
            else:
                Path(path).unlink()
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete", f"{path}\n\n{exc}")
            return False
        return True

    # ----- the right-click menus
    def note_menu(self, place):
        """The menu of the note under the mouse, which is shown first."""
        ui = self.ui
        item = ui.notesList.itemAt(place)
        if item is None:
            return
        ui.notesList.setCurrentItem(item)
        menu = QMenu(ui)
        menu.addAction("Rename", self.rename)
        if self.note.text.strip():
            menu.addAction("Copy text", lambda: copy_text(self.note.text))
        menu.addSeparator()
        menu.addAction("Add clip or picture…", ui.addNoteFileButton.click)
        menu.addSeparator()
        menu.addAction("Delete note", ui.deleteNoteButton.click).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def file_menu(self, place):
        """The menu of the note's clip or picture under the mouse."""
        ui = self.ui
        item = ui.noteFilesList.itemAt(place)
        if item is None:
            return
        ui.noteFilesList.setCurrentItem(item)
        menu = QMenu(ui)
        if self.file_path().is_file():  # else there is nothing to look at
            menu.addAction("View", ui.openNoteFileButton.click)
            menu.addAction("Show in folder", ui.showNoteFileButton.click)
            menus.add_copy_path(menu, self.file_path())
            menu.addSeparator()
        menu.addAction("Remove from note", ui.removeNoteFileButton.click).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    def rename(self):
        """Type another title for the shown note."""
        self.ui.noteTitleEdit.setFocus()
        self.ui.noteTitleEdit.selectAll()

    # ----- the note being shown
    def show_note(self):
        ui = self.ui
        item = ui.notesList.currentItem()
        note = self.find(item.data(NOTE_ROLE)) if item else None
        if note is not self.note:
            self.save_note()  # the one being left
        self.note = note
        for widget in (ui.noteTitleEdit, ui.noteTextEdit):
            widget.blockSignals(True)  # filling them in isn't typing
        ui.noteTitleEdit.setText(note.title if note else "")
        if not note or ui.noteTextEdit.toPlainText() != note.text:
            ui.noteTextEdit.setPlainText(note.text if note else "")
        for widget in (ui.noteTitleEdit, ui.noteTextEdit):
            widget.blockSignals(False)
            widget.setEnabled(note is not None)
        ui.noteDateLabel.setText(f"Made {when(note.made)}, changed {when(note.changed)}" if note else
                                 "Click New note to start.")
        ui.deleteNoteButton.setEnabled(note is not None)
        ui.addNoteFileButton.setEnabled(note is not None)
        self.fill_files()
        self.mark_search()

    def mark_search(self):
        """Colour what is searched for in the note's title and text."""
        ui = self.ui
        words = ui.notesSearchEdit.text().split()
        highlight.widget(ui.noteTitleEdit, highlight.has(words, ui.noteTitleEdit.text()))
        highlight.boxes(words, ui.noteTextEdit)

    def typed(self):
        if self.note is None:
            return
        self.note.title = self.ui.noteTitleEdit.text()
        self.note.text = self.ui.noteTextEdit.toPlainText()
        self.note.changed = time.time()
        self.mark_search()
        item = self.ui.notesList.currentItem()
        if item:
            item.setText(self.list_text(self.note))
            item.setToolTip(self.note.title or "Untitled")
        self.save_timer.start()

    def save_note(self):
        """Write the shown note now, if there is typing that isn't saved yet."""
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.write_note()

    def write_note(self):
        if self.note is None:
            return
        try:
            self.note.save()
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "Notes", f"The note could not be saved:\n{self.note.folder}\n\n{exc}")
        else:
            self.ui.noteDateLabel.setText(f"Made {when(self.note.made)}, changed {when(self.note.changed)}")

    def shut_down(self):
        """The program is closing: keep what was typed in the last moment."""
        self.save_note()

    # ----- the note's clips and pictures
    def fill_files(self):
        view = self.ui.noteFilesList
        view.clear()
        if self.note:
            for name in self.note.files:
                item = QListWidgetItem(name)
                item.setData(FILE_ROLE, name)
                thumb = QPixmap(str(self.note.thumb(name)))
                if not thumb.isNull():
                    item.setIcon(QIcon(thumb))  # the list draws it at its own icon size
                kind = "Clip" if is_video(name) else "Picture"
                gone = "" if self.note.path(name).is_file() else "  (not found)"
                item.setToolTip(f"{kind}: {name}{gone}")
                view.addItem(item)
        self.size_files()
        self.show_buttons()

    def show_buttons(self):
        chosen = self.file_path() is not None
        for button in (self.ui.openNoteFileButton, self.ui.showNoteFileButton, self.ui.removeNoteFileButton):
            button.setEnabled(chosen)

    def file_path(self):
        item = self.ui.noteFilesList.currentItem()
        return self.note.path(item.data(FILE_ROLE)) if self.note and item else None

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add clips or pictures to the note", "", FILTER)
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        """Copy clips and pictures into the shown note (dropped or picked). Other files are skipped.
        True when every file was added."""
        if self.note is None:
            self.new_note()  # dropped with no note open: they start a new one (asking where, the first time)
            if self.note is None:
                return False
        self.save_note()
        usable = [path for path in paths if notes.usable(path)]
        skipped = len(paths) - len(usable)
        failed = []
        self.ui.setCursor(Qt.CursorShape.WaitCursor)  # copying a long clip takes a moment
        try:
            for path in usable:
                try:
                    self.note.add_file(path)
                except OSError as exc:
                    failed.append(f"{Path(path).name}: {exc}")
        finally:
            self.ui.unsetCursor()
        self.reload(keep=self.note.folder)
        self.ui.noteFilesList.setCurrentRow(self.ui.noteFilesList.count() - 1)
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped: only clips and pictures can be added."]
                     if skipped else []) + failed
            QMessageBox.information(over(self.ui), "Add to note", "\n".join(lines))
        return not (skipped or failed)

    # ----- "+ Note" from the Gallery, the Feed and the viewer
    def add_from(self, paths, button):
        """Ask which note the files go in, over the window the button is in: a new one or a saved one.
        The button turns green when the files are in it."""
        if not self.ask_where():  # "Later" was answered
            return
        self.reload()
        saved = [(note.title or f"Untitled ({when(note.made)})", note.folder) for note in self.notes]
        answer = NoteWindow(paths, button.window(), saved).ask()
        if answer is None:
            return
        folder, title, text = answer
        if folder is None:
            before = self.note
            self.new_note()
            if self.note is None or self.note is before:
                return  # it could not be made, and that was said
            self.note.title, self.note.text = title, text
            self.write_note()
            folder = self.note.folder
        if self.add_to(paths, folder):
            flash_saved(button)

    def add_to(self, paths, folder):
        """Add the files to that note, and say so where the mouse is. True when every file was added."""
        self.ui.notesSearchEdit.clear()
        self.reload(keep=folder)
        if self.note is None or str(self.note.folder) != str(folder):
            return False
        if not self.add_files(paths):
            return False  # that was said
        QToolTip.showText(QCursor.pos(), f"Added to “{self.note.title or 'Untitled'}” on the Notes & Ideas page")
        return True

    def open_file(self):
        path = self.file_path()
        if path is not None and path.is_file() and not self.show_in_viewer(path):  # Settings says the Windows program
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_in_viewer(self, chosen):
        """Kexvyn's viewer with this note's files. False when Settings says the Windows program."""
        if self.open_in_viewer is None:
            return False
        note = self.note.folder
        paths = [str(path) for path in map(self.note.path, self.note.files) if path.is_file()]

        def follow(path):
            """Select the file shown, unless another note is open by now."""
            if self.note is None or self.note.folder != note:
                return
            view = self.ui.noteFilesList
            for row in range(view.count()):
                if view.item(row).data(FILE_ROLE) == Path(path).name:
                    view.setCurrentRow(row)

        def saved(path, edited):
            """An edited copy was saved in the note's folder: add it to the note."""
            self.save_note()
            shown = self.note is not None and self.note.folder == note
            changed = self.note if shown else notes.load(note)
            try:
                if changed is None:
                    raise OSError("Its note is no longer there.")
                changed.list_file(edited.name)
            except OSError as exc:
                QMessageBox.warning(self.ui, "Notes", f"The picture was saved, but not added to its note:\n{edited}\n\n{exc}")
            self.reload()
            follow(path)
        return self.open_in_viewer(paths, paths.index(str(chosen)), Kept(
            follow, lambda _path: note, saved, "a new file in this note", can_add=True))

    def remove_file(self):
        path = self.file_path()
        if path is None:
            return
        question = (f"Move the note's copy of “{path.name}” to the {TRASH_NAME}? The original file is not touched."
                    if system_trash_usable(path) else
                    f"This drive has no {TRASH_NAME}, so the note's copy of “{path.name}” will be deleted for good. "
                    "The original file is not touched. Delete it?")
        if QMessageBox.question(self.ui, "Remove from note", question) != QMessageBox.StandardButton.Yes:
            return
        if not self.close_viewer() or path.exists() and not self.throw_away(path):
            return
        self.note.thumb(path.name).unlink(missing_ok=True)
        self.note.files.remove(path.name)
        self.note.changed = time.time()
        self.note.save()
        self.reload(keep=self.note.folder)
