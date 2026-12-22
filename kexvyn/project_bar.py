"""Open project and Save project on the Video page (Merge / Edit), and the window for a new project.

How projects are kept on disk is in projects.py. What is in one comes from, and goes back to, the Video page
through MainWindow.project_data() and use_project().
"""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QVBoxLayout)

from . import notes, projects
from .gallery_page import Task
from .merge import NOT_IN_NAMES
from .projects import size_text

MENU_PROJECTS = 20  # shown by Open project, the most recently saved first
SAVE = "Save project…"


class NewProjectWindow(QDialog):
    """Asks for the project's name, and whether it keeps copies of its files."""

    def __init__(self, parent, name, size, free, copies):
        super().__init__(parent)
        self.setWindowTitle("Save project")
        self.setMinimumWidth(460)
        self.bytes, self.free = size, free
        self.name = QLineEdit(name, self)
        self.name.setPlaceholderText("Name of the project")
        self.name.setMinimumHeight(34)
        self.name.setMaxLength(100)
        self.name.selectAll()
        self.link_button = QPushButton("Remember where they are", self)
        self.copy_button = QPushButton("Copy them into the project", self)
        group = QButtonGroup(self)
        choices = QHBoxLayout()
        choices.setSpacing(6)
        for button in (self.link_button, self.copy_button):
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setMinimumHeight(32)
            group.addButton(button)
            choices.addWidget(button)
        choices.addStretch(1)
        (self.copy_button if copies else self.link_button).setChecked(True)
        self.about = QLabel(self)
        self.about.setWordWrap(True)
        self.about.setProperty("muted", True)
        self.about.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.about.setMinimumHeight(self.about.fontMetrics().height() * 3)  # the window stays as high for both
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.clicked.connect(self.reject)
        self.cancel_button.setAutoDefault(False)
        self.save_button = QPushButton("Save", self)
        self.save_button.setProperty("primary", True)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.accept)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        for button in (self.cancel_button, self.save_button):
            button.setMinimumSize(100, 34)
            bottom.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        layout.addWidget(QLabel("Name", self))
        layout.addWidget(self.name)
        layout.addWidget(QLabel("The clips, the music and the logo", self))
        layout.addLayout(choices)
        layout.addWidget(self.about)
        layout.addStretch(1)
        layout.addLayout(bottom)
        self.name.textChanged.connect(self.show_choice)
        group.buttonClicked.connect(self.show_choice)
        self.show_choice()

    def show_choice(self, *_):
        copies, room = self.copy_button.isChecked(), self.bytes < self.free
        if not copies:
            about = "Saves at once and takes almost no space. If you move the files, Kexvyn asks where they are."
        elif room:
            about = (f"Takes {size_text(self.bytes)} of the {size_text(self.free)} that is free. "
                     "The project works even when your own files are moved or deleted.")
        else:
            about = f"There isn't enough room: this takes {size_text(self.bytes)}, and {size_text(self.free)} is free."
        self.about.setText(about)
        self.save_button.setEnabled(bool(self.name.text().strip()) and (room or not copies))

    def ask(self):
        """(name, copies), or None when it was cancelled."""
        answer = self.exec()
        self.deleteLater()
        return (self.name.text().strip(), self.copy_button.isChecked()) if answer else None


class ProjectBar(QObject):
    changed = Signal()  # the projects folder is another one: for the Projects page
    said = Signal(str)  # a line for the Projects page, said on the Video page too

    def __init__(self, window):
        super().__init__(window)
        self.window, self.ui = window, window.ui
        self.chosen = ""  # the projects folder the user chose; "" before that
        self.copies = False  # the choice made last, suggested the next time
        self.project = None  # the open project
        self.saved = None  # what was on the page when it was saved or opened, to notice changes
        self.missing = []  # its files that were gone when it was opened
        self.task = None  # the saving or copying, in the background
        self.busy = False  # while it runs
        self.progress = 0.0
        self.stopping = False  # Kexvyn is closing
        self.cleared = False  # Clear was clicked during the saving
        self.progress_timer = QTimer(self, interval=200)
        self.progress_timer.timeout.connect(self.show_progress)
        self.ui.saveProjectButton.clicked.connect(self.save_clicked)
        self.ui.openProjectButton.clicked.connect(self.open_clicked)

    def save(self):
        return {"projects_folder": self.chosen, "project_copies": self.copies}

    def restore(self, data):
        if isinstance(data.get("projects_folder"), str):
            self.chosen = data["projects_folder"]
        self.copies = data.get("project_copies") is True

    def shut_down(self):
        self.stopping = True  # a copy being made stops, and what was copied so far is taken away
        self.progress_timer.stop()
        if self.task is not None:
            self.task.wait()

    # ----- where projects are kept
    def ask_where(self):
        """The first time: ask where projects are saved. True when there is a folder afterwards."""
        if self.chosen:
            return True
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        place = Path(documents) / projects.DOCUMENTS_FOLDER
        answer = self.where_dialog(place)
        if answer == "documents":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder()

    def where_dialog(self, place):
        """The question itself: "documents", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Projects", "Where should your projects be saved?", parent=self.ui)
        box.setInformativeText(
            f"In Documents, they get a folder of their own:\n{place}\n\n"
            "You can change it later on the Projects page or in Settings, under Folders.")
        documents = box.addButton("In Documents", QMessageBox.ButtonRole.AcceptRole)
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # asked again the next time
        box.setDefaultButton(documents)
        box.exec()
        clicked = box.clickedButton()
        return "documents" if clicked is documents else "choose" if clicked is choose else "later"

    def choose_folder(self, window=None):
        """Pick any folder. Returns True when one was picked. window: the one asking, when it isn't Kexvyn's own."""
        if self.busy:
            return False
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where projects are saved", self.chosen)
        if not folder:
            return False
        self.set_root(notes.place_for(folder, projects.PROJECTS_FOLDER))  # in a gallery: a folder of their own
        return True

    def set_root(self, folder):
        self.chosen = str(folder)
        self.window.save_timer.start()
        self.changed.emit()

    def free_space(self):
        """The free bytes on the projects folder's drive, or None, and then it is said why."""
        place = Path(self.chosen)
        while not place.is_dir() and place != place.parent:
            place = place.parent  # not made yet: the room on its drive is the same
        try:
            return shutil.disk_usage(place).free
        except OSError as exc:
            QMessageBox.warning(self.ui, "Projects", f"Projects can't be saved in\n{self.chosen}\n\n{exc}")
            return None

    # ----- the open project
    def short_name(self):
        """The open project for the line with the number of clips: its name and whether it has copies of its files or
        uses the user's own, or "". A long name ends in …"""
        if not self.project:
            return ""
        name = self.ui.mergeSummaryLabel.fontMetrics().elidedText(self.project.name, Qt.TextElideMode.ElideRight, 110)
        return f"{name} ({'own copies' if self.project.copies else 'linked files'})"

    def show_name(self):
        tip = ""
        if self.project:
            kind = ("It has copies of its files, so your own can be moved or deleted." if self.project.copies else
                    "It uses your own files. If you move them, it asks where they are.")
            tip = f"The open project: {self.project.name}\n{kind}\n{self.project.folder}"
        self.ui.mergeSummaryLabel.setToolTip(tip)
        self.window.refresh()

    def forget(self):
        """Clear: the next clips are something new, so Save must not suggest the project that was open."""
        self.project, self.saved, self.missing, self.cleared = None, None, [], True
        self.show_name()

    def is_open(self, folder):
        return self.project is not None and self.project.folder == folder

    def reread(self, folder):
        """The Projects page changed this project: when it is the open one, know its new name or copies."""
        if self.is_open(folder):
            self.project = projects.load(folder)
            self.show_name()

    def let_go(self, folder):
        """Before a project is deleted: nothing here may use its copies, or Windows can't move them. False when
        something is being saved, which may be reading them."""
        if self.window.worker is not None or self.window.sample is not None:
            self.say("Wait until saving has finished")
            return False
        if self.is_open(folder):  # also when its clips are the user's own files
            self.window.clear_video_page()
            self.forget()
        self.window.let_go(folder)  # and off the list of anything else that uses its copies
        if self.window.music_file and folder in Path(self.window.music_file).parents:
            self.window.set_music("")
        for slot, logo in enumerate(self.window.logo_slots):
            if logo and folder in Path(logo).parents:
                self.window.logo_slots[slot] = ""
        self.window.show_logo()
        return True

    def say(self, text):
        self.ui.statusLabel.setText(text)
        self.said.emit(text)

    def unsaved(self):
        """Whether there are clips on the list that would be lost, as they are, by opening another project."""
        now = self.window.project_data()
        return bool(now["rows"]) and now != self.saved

    def ask_unsaved(self, why, then):
        """Before the changes to the open project would be lost: ask to save them. why: what is about to happen.
        True: go on now. False: cancelled, or the project is being saved first, and then() is called after that."""
        if self.project is None or self.busy or not self.unsaved():
            return True
        answer = self.unsaved_dialog(why)
        if answer == "save":
            self.save_again(then)
        return answer == "discard"

    def unsaved_dialog(self, why):
        """The question itself: "save", "discard" or "cancel". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Project", f"Save the changes to “{self.project.name}”?", parent=self.ui)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(f"{why} Changes you don't save are lost.")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Don't save", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(save)
        box.exec()
        clicked = box.clickedButton()
        return "save" if clicked is save else "discard" if clicked is discard else "cancel"

    def may_close(self):
        """Whether Kexvyn can close now. When the changes are saved first, it closes by itself after that. Closing
        it again during the saving stops that; the project then stays as it was saved before."""
        if self.project is None or self.busy or self.stopping:
            return True
        page = self.window.page_name()
        away = self.window.mode == "image"  # its list is shown in place of the project's
        if away:
            self.ui.videoPageButton.click()
            if self.window.mode == "image":  # pictures are being saved, and the pages can't change then
                return True
        close = self.ask_unsaved("Kexvyn is about to close.", self.ui.close)
        if away and (close or self.busy):  # back, so it is remembered as the page used last
            self.window.go_to_page(page)
        return close

    def show_menu(self, menu, button):
        self.window.show_menu(menu, button.mapToGlobal(QPoint(0, button.height())))

    # ----- saving
    def save_clicked(self):
        if not self.ui.fileList.count():
            QMessageBox.information(self.ui, "Save project", "Add some clips first.")
        elif self.project is None:
            self.save_new()
        else:
            menu = QMenu(self.ui.saveProjectButton)
            menu.addAction(f"Save “{self.project.name}”".replace("&", "&&"), lambda: self.save_again())
            menu.addAction("Save as a new project…", self.save_new)
            self.show_menu(menu, self.ui.saveProjectButton)

    def save_new(self):
        if not self.ask_where():
            return
        content, free = self.window.project_data(), self.free_space()
        if free is None:
            return
        name = self.ui.mergeNameEdit.text().strip() or Path(content["rows"][0]["file"]).stem
        answer = NewProjectWindow(self.ui, name, projects.size_of(content), free, self.copies).ask()
        if answer:
            name, self.copies = answer
            self.window.save_timer.start()
            self.start(name, content, self.copies)

    def save_again(self, then=None):
        """Save the open project. then: called when it is saved, and not when that fails or is cancelled."""
        if self.missing:
            names = "\n".join(Path(path).name for path in self.missing[:10])
            answer = QMessageBox.question(
                self.ui, "Save project", f"These files were missing when the project was opened:\n\n{names}\n\n"
                f"Saving “{self.project.name}” now leaves them out of it for good. Save anyway?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.start(self.project.name, self.window.project_data(), self.project.copies, self.project, then)

    def start(self, name, content, copies, old=None, then=None):
        self.cleared = False

        def done(folder):
            if not self.cleared:
                self.project, self.saved, self.missing = projects.load(folder), content, []
                self.show_name()
            self.say("Project saved")
            self.window.projects_page.reload(folder)  # with this one selected
            if then:
                then()
        self.run("The project was not saved.",
                 lambda progress, stopped: projects.save(self.chosen, name, content, copies, old, progress, stopped), done)

    # ----- one thing at a time in the background, as copying long clips takes a while
    def run(self, failed, work, after):
        """Do work(progress, stopped) in the background and then after(its result). failed: said when it fails."""
        self.progress, self.failed, self.after = 0.0, failed, after

        def progress(fraction):
            self.progress = fraction  # only kept here, in the background; the timer shows it
        self.task = Task(lambda: work(progress, lambda: self.stopping), self)
        self.task.done.connect(self.finished)
        self.set_busy(True)
        self.progress_timer.start()
        self.task.start()

    def set_busy(self, busy):
        self.busy = busy
        for button in (self.ui.saveProjectButton, self.ui.openProjectButton):
            button.setEnabled(not busy)
        self.window.projects_page.show_buttons()

    def show_progress(self):
        text = f"Saving… {self.progress:.0%}" if self.progress else "Saving…"
        self.ui.saveProjectButton.setText(text)
        self.said.emit(text)

    def finished(self, task):
        if self.stopping:
            return
        self.progress_timer.stop()
        self.ui.saveProjectButton.setText(SAVE)
        self.said.emit("")
        self.set_busy(False)
        if task.error:
            QMessageBox.warning(self.ui, "Projects", f"{self.failed}\n\n{task.error}")
        else:
            self.after(task.result)

    # ----- opening
    def open_clicked(self):
        menu = QMenu(self.ui.openProjectButton)
        menu.setToolTipsVisible(True)
        found = projects.load_all(self.chosen) if self.chosen else []
        for project in found[:MENU_PROJECTS]:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(project.changed))
            action = menu.addAction(f"{project.name}   ·   {when}".replace("&", "&&"),
                                    lambda folder=project.folder: self.open(folder))
            action.setToolTip("It has copies of its files" if project.copies else "Its files stay where they are")
        if not found:
            menu.addAction("No projects saved yet").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Choose where projects are saved…", self.choose_folder)
        self.show_menu(menu, self.ui.openProjectButton)

    def save_to_gallery(self, folder):
        """Open the project and merge it, with the Gallery suggested as the place to save in."""
        project = projects.load(folder)
        if project and self.with_its_files(project, "Save to Gallery") is None:
            return  # never a video with clips left out
        if not self.open(folder, lambda: self.save_to_gallery(folder)):
            return
        if not self.ui.mergeNameEdit.text().strip():  # the video gets the project's name
            self.ui.mergeNameEdit.setText("".join(char for char in self.project.name if char not in NOT_IN_NAMES))
            self.saved = self.window.project_data()  # not a change of the user's
        self.window.merge_project()

    def open(self, folder, then=None):
        """From the menu here or from the Projects page: it opens in Merge / Edit on the Video page. True when it did.
        then: what to do, instead of only opening it, when the changes to the project open now are saved first."""
        if self.window.worker is not None or self.window.sample is not None:
            self.say("Wait until saving has finished")  # the list must not change then
            return False
        project = projects.load(folder)
        if project is None:
            QMessageBox.warning(self.ui, "Open project", "That project is no longer there.")
            return False
        self.ui.videoPageButton.click()
        self.ui.mergeIntoOneButton.click()
        if not self.ask_unsaved(f"“{project.name}” opens in its place.", then or (lambda: self.open(folder))):
            return False
        if self.project is None and self.unsaved() and QMessageBox.question(
                self.ui, "Open project", f"Open “{project.name}”?\n\nThe clips on the list now, with their cuts and "
                "settings, are not saved in a project. They are replaced.") != QMessageBox.StandardButton.Yes:
            return False
        project = self.with_its_files(project, "Open project", can_leave_out=True)
        if project is None:
            return False
        content, missing = projects.for_opening(project)
        own = next((own for own, copy in project.copied.items() if content["logo"] == str(project.folder / copy)), "")
        if own in self.window.logo_slots and Path(own).is_file():
            content = content | {"logo": own}  # already in a slot: its copy doesn't need another one
        self.window.use_project(content)
        self.project, self.saved, self.missing = project, self.window.project_data(), missing
        self.show_name()
        self.ui.statusLabel.setText("Project opened" + (f", without {len(missing)} missing" if missing else ""))
        return True

    # ----- files that were moved
    def with_its_files(self, project, title, can_leave_out=False):
        """Before a project is used: when files of it are gone, ask for the folder they are in now, until all are found.
        Returns the project with the new places, or None when the user cancelled. can_leave_out: it may be used
        without them too."""
        note = ""
        while missing := projects.for_opening(project)[1]:
            answer = self.moved_dialog(title, missing, note, can_leave_out)
            if answer != "choose":
                return project if answer == "without" else None
            start = Path(missing[0]).parent
            while not start.is_dir() and start != start.parent:
                start = start.parent
            folder = QFileDialog.getExistingDirectory(self.ui, "Choose the folder the files are in now", str(start))
            if not folder:
                note = ""
                continue
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                used = [path for path in projects.files_of(project.content) if path not in missing]
                found = projects.find_moved(missing, folder, used)
                if found:
                    projects.relink(project, found)
                    project = projects.load(project.folder)
                note = f"Found {len(found)} of {len(missing)} in\n{folder}\n\n"
            except OSError as exc:
                note = f"The new places could not be saved in the project.\n{exc}\n\n"
            finally:
                QApplication.restoreOverrideCursor()
            self.reread(project.folder)
            self.window.projects_page.reload(project.folder)
        return project

    def moved_dialog(self, title, missing, note, can_leave_out):
        """The question itself: "choose", "without" or "cancel". Tests answer it in its place."""
        more = f"\nand {len(missing) - 10} more" if len(missing) > 10 else ""
        one = len(missing) == 1
        box = QMessageBox(QMessageBox.Icon.Question, title, ("This file is" if one else "These files are") +
                          " no longer where the project left " + ("it:" if one else "them:"), parent=self.ui)
        text = note + "\n".join(missing[:10]) + more + (
            "\n\nIf you moved or renamed the folder, choose where it is now. Kexvyn looks there and in its subfolders "
            "for every file that is missing, and remembers the new places.")
        if can_leave_out:
            text += "\n\nIf you open it without " + ("it, the file stays" if one else "them, they stay") + " in the saved project."
        box.setInformativeText(text)
        choose = box.addButton("Choose the folder…", QMessageBox.ButtonRole.AcceptRole)
        without = box.addButton("Open without " + ("it" if one else "them"), QMessageBox.ButtonRole.ActionRole) if can_leave_out else None
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(choose)
        box.exec()
        clicked = box.clickedButton()
        return "choose" if clicked is choose else "without" if without and clicked is without else "cancel"
