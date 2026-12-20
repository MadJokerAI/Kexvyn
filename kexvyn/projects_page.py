"""The Projects page: the saved projects of Merge / Edit as cards, to open, rename, duplicate and delete.

How projects are kept is in projects.py. The projects folder, the open project and the copying in the background
belong to project_bar.py ("bar" here), which the Video page's buttons use too.
"""
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QInputDialog, QListView, QListWidgetItem, QMessageBox

from . import gallery, projects
from .gallery import TRASH_NAME, trash_file, untrash_file
from .gallery_page import show_in_folder
from .widgets import load_ui

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the list: the project's folder, as text
PICTURE = QSize(240, 135)
SAVE_PAUSE = 600  # milliseconds after the last key before the notes are saved
TIP_NOTES = 300  # letters of the notes shown when the mouse is over a card


def card_picture(path, size=PICTURE):
    """A project's (or a prompt's) picture in the middle of a dark field, so every card is the same size."""
    field = QPixmap(size)
    field.fill(QColor("#0e0f12"))
    picture = QPixmap(str(path))
    if not picture.isNull():
        picture = picture.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(field)
        painter.drawPixmap((size.width() - picture.width()) // 2, (size.height() - picture.height()) // 2, picture)
        painter.end()
    icon = QIcon(field)
    icon.addPixmap(field, QIcon.Mode.Selected)  # not tinted when it is selected
    return icon


def card_tip(project):
    tip = f"{project.name}\n" + ("It has copies of its files, so your own can be moved or deleted" if project.copies else
                                 "It uses your own files. If you move them, it asks where they are")
    notes = project.notes.strip()
    return tip + (f"\n\n{notes[:TIP_NOTES]}{'…' if len(notes) > TIP_NOTES else ''}" if notes else "")


class ProjectsPage(QObject):
    def __init__(self, bar, parent_ui):
        super().__init__(parent_ui)
        self.bar = bar
        self.ui = ui = load_ui("projects_page.ui", parent_ui)
        self.projects = []
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.noted = None  # the project whose notes are in the box
        self.typed = False  # something in the box is not saved yet
        self.notes_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.notes_timer.timeout.connect(self.save_notes)
        ui.projectNotesEdit.textChanged.connect(self.notes_typed)
        ui.projectNotesEdit.setAcceptDrops(False)  # a dropped file would be put in as text
        cards = ui.projectsList
        cards.setViewMode(QListView.ViewMode.IconMode)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setMovement(QListView.Movement.Static)
        cards.setIconSize(PICTURE)
        cards.setSpacing(8)
        cards.setWordWrap(False)
        cards.itemDoubleClicked.connect(lambda _item: self.open())
        cards.currentItemChanged.connect(lambda *_: self.show_buttons())
        ui.projectOpenButton.clicked.connect(self.open)
        ui.projectGalleryButton.clicked.connect(self.save_to_gallery)
        ui.projectRenameButton.clicked.connect(self.rename)
        ui.projectDuplicateButton.clicked.connect(self.duplicate)
        ui.projectCopiesButton.clicked.connect(self.make_copies)
        ui.projectFolderButton.clicked.connect(self.show_folder)
        ui.projectDeleteButton.clicked.connect(self.delete)
        ui.projectUndoButton.clicked.connect(self.undo_delete)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo_delete,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        ui.projectsFolderButton.clicked.connect(lambda: self.bar.choose_folder())
        for key, action in ((Qt.Key.Key_Return, self.open), (Qt.Key.Key_F2, self.rename), (Qt.Key.Key_Delete, self.delete)):
            QShortcut(QKeySequence(key), cards, action, context=Qt.ShortcutContext.WidgetShortcut)
        bar.changed.connect(self.reload)
        bar.said.connect(ui.projectsStatusLabel.setText)
        self.show_buttons()

    def shown(self):
        """The page came into view: read the projects again. The very first time, ask where they go."""
        self.ui.projectsStatusLabel.setText("")
        self.reload()
        if not self.bar.chosen:
            self.bar.ask_where()

    # ----- the cards
    def reload(self, keep=None):
        """Read the projects again. keep: the folder of the one to select, or else the one selected now."""
        self.save_notes()
        cards = self.ui.projectsList
        keep = str(keep or (self.current().folder if self.current() else ""))
        self.projects = projects.load_all(self.bar.chosen) if self.bar.chosen else []
        cards.blockSignals(True)
        cards.clear()
        for project in self.projects:
            rows = len(project.content["rows"])
            name = cards.fontMetrics().elidedText(project.name, Qt.TextElideMode.ElideRight, PICTURE.width() - 10)
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(project.changed))
            kind = "own copies" if project.copies else "linked files"
            item = QListWidgetItem(card_picture(project.folder / projects.PICTURE),
                                   f"{name}\n{when}\n{rows} clip{'' if rows == 1 else 's'} · {kind}")
            item.setToolTip(card_tip(project))
            item.setData(FOLDER_ROLE, str(project.folder))
            cards.addItem(item)
            if str(project.folder) == keep:
                cards.setCurrentItem(item)
        if cards.currentItem() is None and cards.count():
            cards.setCurrentRow(0)
        cards.blockSignals(False)
        cards.setVisible(bool(self.projects))
        self.ui.projectNotesEdit.setVisible(bool(self.projects))
        self.ui.projectsEmptyLabel.setVisible(not self.projects)
        where = self.ui.projectsFolderLabel  # a long folder is shortened in the middle, or it would widen the window
        where.setText("Saved in " + where.fontMetrics().elidedText(self.bar.chosen, Qt.TextElideMode.ElideMiddle, 600)
                      if self.bar.chosen else "You choose the folder when you save your first project.")
        where.setToolTip(self.bar.chosen)
        self.show_buttons()

    def current(self):
        """The selected project, or None."""
        item = self.ui.projectsList.currentItem()
        return item and next((p for p in self.projects if str(p.folder) == item.data(FOLDER_ROLE)), None)

    def show_buttons(self):
        ui, project = self.ui, self.current()
        free = not self.bar.busy
        self.show_notes(project)
        ui.projectNotesEdit.setReadOnly(not free)  # project.json is being written in the background
        for button in (ui.projectOpenButton, ui.projectRenameButton, ui.projectDuplicateButton, ui.projectDeleteButton):
            button.setEnabled(project is not None and free)
        ui.projectGalleryButton.setEnabled(project is not None and free and bool(self.bar.window.gallery.folders))
        ui.projectFolderButton.setEnabled(project is not None)
        ui.projectCopiesButton.setEnabled(project is not None and free and not project.copies)
        ui.projectsFolderButton.setEnabled(free)
        ui.projectUndoButton.setVisible(bool(self.deleted))
        ui.projectUndoButton.setEnabled(free)

    # ----- the notes of the selected project
    def show_notes(self, project):
        self.save_notes()  # of the one shown until now
        self.noted = project
        box, text = self.ui.projectNotesEdit, project.notes if project else ""
        if box.toPlainText() != text:  # or the cursor would jump while typing
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(text)
            box.blockSignals(False)

    def notes_typed(self):
        self.typed = True
        self.notes_timer.start()  # again with every key, so it saves in the first pause

    def save_notes(self):
        """Save what was typed, if it isn't saved yet."""
        self.notes_timer.stop()
        if not self.typed:
            return
        self.typed = False
        project, text = self.noted, self.ui.projectNotesEdit.toPlainText()
        if project is None or text == project.notes:
            return
        try:
            projects.write_notes(project, text)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Projects", f"The notes of “{project.name}” could not be saved.\n\n{exc}")
            return
        project.notes = text
        for row in range(self.ui.projectsList.count()):
            item = self.ui.projectsList.item(row)
            if item.data(FOLDER_ROLE) == str(project.folder):
                item.setToolTip(card_tip(project))

    def chosen(self):
        """The selected project when something can be done with it now, or None. The keys come here too."""
        return None if self.bar.busy else self.current()

    # ----- what the buttons do
    def open(self):
        if self.chosen():
            self.bar.open(self.chosen().folder)

    def save_to_gallery(self):
        if self.chosen():
            self.bar.save_to_gallery(self.chosen().folder)

    def show_folder(self):
        if self.current():
            show_in_folder(self.current().folder / projects.PROJECT_FILE)

    def rename(self):
        project = self.chosen()
        if project is None:
            return
        name, ok = QInputDialog.getText(self.ui, "Rename project", "Name of the project:", text=project.name)
        name = name.strip()[:100]
        if not ok or not name or name == project.name:
            return
        try:
            projects.rename(project, name)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Rename project", f"The project could not be renamed.\n\n{exc}")
            return
        self.bar.reread(project.folder)
        self.reload()

    def room_for(self, size, what):
        """Ask before copying this many bytes. False on No, or when there isn't enough room for them."""
        free = self.bar.free_space()
        if free is None:
            return False
        need, left = projects.size_text(size), projects.size_text(free)
        if size >= free:
            QMessageBox.warning(self.ui, "Projects", f"There isn't enough room: this takes {need}, and {left} is free.")
            return False
        return QMessageBox.question(self.ui, "Projects", f"{what}\n\nThis takes {need} of the {left} that is free."
                                    ) == QMessageBox.StandardButton.Yes

    def duplicate(self):
        project = self.chosen()
        if project is None:
            return
        size = projects.size_of_copies(project)
        if size and not self.room_for(size, f"Duplicate “{project.name}”, with its copies of the clips, music and logo?"):
            return
        name = projects.copy_name(project.name, [p.name for p in self.projects])
        self.bar.run("The project was not duplicated.",
                     lambda progress, stopped: projects.duplicate(project, self.bar.chosen, name, progress, stopped),
                     lambda folder: (self.reload(folder), self.bar.say(f"Made “{name}”")))

    def make_copies(self):
        project = self.chosen()
        if project is None or project.copies:
            return
        project = self.bar.with_its_files(project, "Projects")
        if project is None:
            return
        if not self.room_for(projects.size_of(project.content), f"Copy the clips, music and logo of “{project.name}” into the "
                             "project? Your own files stay where they are."):
            return

        def done(folder):
            self.bar.reread(folder)
            self.reload(folder)
            self.bar.say(f"“{project.name}” has its own copies now")
        self.bar.run("The files were not copied.", lambda progress, stopped: projects.save(
            self.bar.chosen, project.name, project.content, True, project, progress, stopped), done)

    def delete(self):
        project = self.chosen()
        if project is None:
            return
        bin_there = gallery.system_trash_usable(project.folder)
        question = (f"Move the project “{project.name}” to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so the project “{project.name}” will be deleted for good. Delete it?")
        question += ("\n\nIts own copies go with it. " if project.copies else "\n\n") + "Your own clips are not touched."
        if self.bar.is_open(project.folder):
            question += ("\n\nIt is open on the Video page: its clips are taken off the list there, with any changes "
                         "you haven't saved.")
        others = [p.name for p in self.projects if p.folder != project.folder
                  and any(project.folder in Path(path).parents for path in projects.files_of(p.content))]
        if others:
            question += "\n\nThese projects use its copies and will miss them: " + ", ".join(others[:5])
        if QMessageBox.question(self.ui, "Delete project", question) != QMessageBox.StandardButton.Yes:
            return
        if not self.bar.let_go(project.folder):
            return
        self.save_notes()  # so they come back with Undo
        try:
            if bin_there:
                self.deleted.append((trash_file(project.folder), str(project.folder), project.name))
            else:
                projects.delete_for_good(project)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete project", f"{project.name}: {exc}")
        else:
            self.bar.say(f"Moved “{project.name}” to the {TRASH_NAME}" if bin_there else f"Deleted “{project.name}”")
        self.reload()

    def undo_delete(self):
        """Put the project deleted last back; again for the one before it."""
        if not self.deleted or self.bar.busy:
            return
        where, folder, name = self.deleted.pop()
        try:
            back = Path(untrash_file(where, folder))  # beside a newer project when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Projects", f"“{name}” was not put back.\n\n{exc}")
        else:
            here = back.parent == Path(self.bar.chosen)
            self.bar.say(f"Put “{name}” back" if here else f"Put “{name}” back in {back.parent}")
            self.reload(back)
        self.show_buttons()
