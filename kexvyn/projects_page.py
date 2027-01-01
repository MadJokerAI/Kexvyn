"""The Projects page: the categories, and the saved projects of Merge / Edit as cards, to open, rename, duplicate and
delete.

How projects are kept is in projects.py. The projects folder, the open project and the copying in the background
belong to project_bar.py ("bar" here), which the Video page's buttons use too.
"""
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import QListView, QListWidgetItem, QMenu, QMessageBox

from . import category_list, dividers, gallery, highlight, menus, projects, theme
from .card_row import CardRow
from .category_list import CategoryList
from .find import FindBar, TextFinder
from .gallery import TRASH_NAME, trash_file, untrash_file
from .gallery_page import draw_frame, frame_edge, show_in_folder
from .marks import draw_dot
from .widgets import FloatingMessage, load_ui

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the list: the project's folder, as text
SIZES = (90, 135, 200)  # the pictures' heights: Small, Medium and Large
SAVE_PAUSE = 600  # milliseconds after the last key before the notes are saved
DOT = 16  # pixels across: the dot in a picture's corner
NUMBER = 19  # how tall the ring of a number there is
TIP_NOTES = 300  # letters of the notes shown when the mouse is over a card


def draw_number(painter, right, y, high, number, colour, line):
    """A white number on a field with round ends, black or in this colour. right: where the field ends. high: how tall it is.
    Its dark edge, line wide, keeps it visible on every picture, as a dot's does."""
    font = QFont(painter.font())
    font.setPixelSize(round(high * 0.66))
    font.setBold(True)
    digits = QPainterPath()  # the shape of the digits: drawn as text, they'd have room for a letter's tail below them
    digits.addText(0, 0, font, str(number))
    wide = max(high, digits.boundingRect().width() + high * 0.6)
    field = QRectF(right - wide, y, wide, high).adjusted(line / 2, line / 2, -line / 2, -line / 2)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("#13151a"), line))
    painter.setBrush(QColor(colour or "#000000"))
    painter.drawRoundedRect(field, high / 2, high / 2)
    digits.translate(field.center() - digits.boundingRect().center())  # exactly in the middle
    painter.fillPath(digits, QColor("#ffffff"))


def card_picture(path, size, frame, ratio, dot="", number=0):
    """A project's (or a prompt's) picture in the middle of a dark field (light grey in light mode), so every card is the same size, with the
    Gallery's line around it. ratio: the screen's real pixels for each pixel. dot: a colour, for a dot in the
    top right corner. number: how many files it stands for. When there are several, it is written there, with the dot's colour behind it."""
    size = size * ratio
    edge = frame_edge(frame, ratio)
    field = QPixmap(size)
    field.fill(theme.color("#0d0f12"))
    picture = QPixmap(str(path))
    if not picture.isNull():
        picture = picture.scaled(size - QSize(2 * edge, 2 * edge), Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(field)
    if not picture.isNull():
        painter.drawPixmap((size.width() - picture.width()) // 2, (size.height() - picture.height()) // 2, picture)
    draw_frame(painter, size.width(), size.height(), frame, ratio)
    side = round(DOT * ratio)
    if number > 1:
        draw_number(painter, size.width() - side // 4, side // 4, round(NUMBER * ratio), number, dot, ratio)
    elif dot:
        draw_dot(painter, size.width() - side - side // 3, side // 3, side, dot, ratio)
    painter.end()
    field.setDevicePixelRatio(ratio)
    icon = QIcon(field)
    icon.addPixmap(field, QIcon.Mode.Selected)  # not tinted when it is selected
    return icon


def card_tip(project):
    tip = f"{project.name}\n" + ("It has copies of its files, so your own can be moved or deleted" if project.copies else
                                 "It uses your own files. If you move them, it asks where they are")
    notes = project.notes.strip()
    return tip + (f"\n\n{notes[:TIP_NOTES]}{'…' if len(notes) > TIP_NOTES else ''}" if notes else "")


class ProjectsPage(CategoryList, QObject):
    NOUN, TITLE, CARDS = "project", "Projects", "projectsList"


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
        self.find = FindBar(ui, "project", self)  # the search row, as in the Gallery
        self.finder = TextFinder([ui.projectNotesEdit], each_word=True)
        ui.projectNotesEdit.textChanged.connect(self.notes_typed)
        ui.projectNotesEdit.setAcceptDrops(False)  # a dropped file would be put in as text
        cards = ui.projectsList
        cards.setViewMode(QListView.ViewMode.IconMode)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setMovement(QListView.Movement.Static)
        self.row = CardRow(ui, "projects", cards, ui.projectsCard, SIZES, 16 / 9)  # Sort, the sizes and the spacing
        self.row.ordered.connect(self.fill)
        self.row.redraw.connect(self.draw_cards)
        self.row.changed.connect(lambda: bar.window.save_timer.start())
        cards.setWordWrap(False)
        self.set_up_categories(ui.projectCategoriesTree, ui.newProjectCategoryButton, ui.newProjectSubcategoryButton,
                               ui.renameProjectCategoryButton, ui.deleteProjectCategoryButton)
        self.shown_root = ""  # the folder the categories shown belong to
        self.find.changed.connect(self.find_changed)
        self.find.stepped.connect(self.step_search)
        ui.projectFindAllButton.toggled.connect(lambda _on: self.find_changed())
        # the divider beside the categories: a window made wider or narrower leaves their width alone
        ui.projectsSplitter.setStretchFactor(0, 0)
        ui.projectsSplitter.setStretchFactor(1, 1)
        ui.projectsSplitter.splitterMoved.connect(lambda *_: bar.window.save_timer.start())
        self.widths = ""  # where the divider was left, as Qt writes it down
        cards.itemDoubleClicked.connect(lambda _item: self.open())
        cards.currentItemChanged.connect(lambda *_: self.show_buttons())
        cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        cards.customContextMenuRequested.connect(self.card_menu)
        ui.projectOpenButton.clicked.connect(self.open)
        ui.projectGalleryButton.clicked.connect(self.save_to_gallery)
        ui.projectNameEdit.editingFinished.connect(self.save_name)  # Enter, or a click somewhere else
        ui.projectNameEdit.setAcceptDrops(False)
        ui.projectDuplicateButton.clicked.connect(self.duplicate)
        ui.projectCopiesButton.clicked.connect(self.make_copies)
        ui.projectFolderButton.clicked.connect(self.show_folder)
        ui.projectDeleteButton.clicked.connect(self.delete)
        ui.projectUndoButton.clicked.connect(self.undo_delete)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo_delete,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        for key, action in ((Qt.Key.Key_Return, self.open), (Qt.Key.Key_F2, self.rename), (Qt.Key.Key_Delete, self.delete)):
            shortcut = QShortcut(QKeySequence(key), cards)
            # only on the cards, or Enter in the name box opens the project. Not in the line above: PySide doesn't use it there
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(action)
        self.message = FloatingMessage(ui.projectsMessage, ui.projectsStatusLabel, ui.projectsCard)  # as on the Feed
        bar.changed.connect(self.reload)
        bar.said.connect(self.show_status)
        self.show_buttons()

    def shown(self):
        """The page came into view: read the projects again. The very first time, ask where they go."""
        self.show_status("")
        self.reload()
        if not self.bar.chosen:
            self.bar.ask_where()

    def show_status(self, text, undo=False):
        """A short message over the bottom of the cards. While files are copied it stays. undo: with the Undo button, when
        there is something to put back, and for as long as chosen in Settings. Ctrl+Z works after that too."""
        undo = undo and bool(self.deleted)
        self.ui.projectUndoButton.setVisible(undo)
        self.message.show(text, 0 if self.bar.busy else self.bar.window.gallery.undo_seconds if undo else 5)

    # ----- remembered between runs
    def save(self):
        splitter = self.ui.projectsSplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the width from last time is kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"projects_split": self.widths} | self.row.save()

    def restore(self, data):
        self.row.restore(data)
        split = data.get("projects_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.projectsSplitter.restoreState(QByteArray.fromBase64(split.encode()))

    # ----- the cards
    def reload(self, keep=None):
        """Read the projects again. keep: the folder of the one to select, or else the one selected now."""
        self.save_notes()
        keep = str(keep or "")
        if self.bar.chosen != self.shown_root:  # another folder has its own categories
            self.shown_root, self.view, self.view_before = self.bar.chosen, None, None
        self.reread_items()
        wanted = next((p for p in self.projects if str(p.folder) == keep), None)
        if wanted and not (self.in_view(wanted) and wanted.matches(self.words)):
            self.view = self.view_before = None  # or the one asked for would be hidden
            self.find.close()
        self.fill(keep)

    def fill(self, keep=None):
        """Show the projects of the chosen category that fit the search."""
        cards = self.ui.projectsList
        keep = str(keep or (self.current().folder if self.current() else ""))
        self.fill_categories()
        shown = [p for p in self.projects if p.matches(self.words) and self.in_view(p)]
        shown = self.row.in_order(shown, lambda p: p.name, lambda p: projects.size_of(p.content))
        self.row.show_count(len(shown), "project")
        self.row.started()
        cards.blockSignals(True)
        cards.clear()
        for name, group in self.divided(shown):
            dividers.add(cards, name)
            for project in group:
                item = QListWidgetItem()
                self.draw_card(item, project)
                item.setData(FOLDER_ROLE, str(project.folder))
                cards.addItem(item)
                if str(project.folder) == keep:
                    cards.setCurrentItem(item)
        if cards.currentItem() is None:
            dividers.select(cards, 0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        empty = self.ui.projectsEmptyLabel
        empty.setVisible(not shown)
        empty.setText("No projects yet. On the Video page, choose Merge / Edit, add some clips and click Save project…"
                      if not self.projects else "No projects found" if self.words else "No projects in this category")
        self.show_buttons()

    def draw_card(self, item, project):
        item.setIcon(card_picture(project.folder / projects.PICTURE, self.row.drawn, self.row.frame,
                                  self.ui.devicePixelRatioF()))
        self.name_card(item, project)

    def draw_cards(self):
        """The pictures again, in another size or with another line around them. The cards stay where they are."""
        self.row.started()
        by_folder = {str(project.folder): project for project in self.projects}
        for row in range(self.ui.projectsList.count()):
            item = self.ui.projectsList.item(row)
            if item.data(FOLDER_ROLE) in by_folder:
                self.draw_card(item, by_folder[item.data(FOLDER_ROLE)])

    def name_card(self, item, project):
        rows = len(project.content["rows"])
        measure = self.ui.projectsList.fontMetrics()
        name = measure.elidedText(project.name, Qt.TextElideMode.ElideRight, self.row.drawn.width() - 10)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(project.changed))
        kind = "own copies" if project.copies else "linked files"
        item.setText(f"{name}\n{when}\n{rows} clip{'' if rows == 1 else 's'} · {kind}")
        item.setToolTip(card_tip(project))

    # ----- categories and search: the tree itself is category_list.py
    def category_root(self):
        return self.bar.chosen

    def ask_where(self):
        return self.bar.ask_where()

    def save_now(self):
        self.save_notes()

    def say(self, text):
        self.bar.say(text)

    def offer_undo(self, text):
        self.show_status(text, undo=True)

    def name_of(self, project):
        return project.name

    def listed(self):
        return self.projects

    def shown_item(self):
        return self.current()

    def reread_items(self):
        root = self.bar.chosen
        self.projects = projects.load_all(root) if root else []
        self.categories = category_list.categories(root, self.projects) if root else {}

    def categories_locked(self):
        return self.bar.busy  # a project.json is being written in the background

    # ----- the search row
    def find_changed(self, *_):
        """All categories: only the matching projects are shown. This project: the list stays, its matches are marked."""
        everywhere = self.ui.projectFindAllButton.isChecked()
        self.search(self.find.term() if everywhere else "")
        self.mark_search()

    def mark_search(self):
        """Colour what is searched for in the notes, and say how many matches there are."""
        term, box = self.find.term(), self.ui.projectNotesEdit
        if box.hasFocus():  # typing in the notes: the cursor stays where it is
            highlight.boxes(term.split(), box)
            return
        self.finder.search(term)
        self.show_search_count()

    def show_search_count(self):
        text, found = self.finder.position()
        project = self.current()
        if not found and project and project.matches(self.find.term()):
            text, found = "Found outside the notes", True  # in its name, category or a clip's name
        self.find.show_count(text if self.find.term() else "", found)

    def step_search(self, direction):
        """The next or previous match. In All categories, on from one project to the next."""
        cards = self.ui.projectsList
        inside = 0 <= self.finder.index + direction < len(self.finder.matches)
        if self.find.term() and self.ui.projectFindAllButton.isChecked() and not inside and len(dividers.cards(cards)) > 1:
            dividers.step(cards, direction)  # its matches are marked
            if direction < 0:
                self.finder.go_to(-1)
        else:
            self.finder.step(direction)
        self.show_search_count()

    def eventFilter(self, _watched, event):
        return self.card_over_tree(event)

    def current(self):
        """The selected project, or None."""
        item = self.ui.projectsList.currentItem()
        return item and next((p for p in self.projects if str(p.folder) == item.data(FOLDER_ROLE)), None)

    def show_buttons(self):
        ui, project = self.ui, self.current()
        free = not self.bar.busy
        new = project is None or project is not self.noted
        self.show_notes(project)  # first: it saves what was typed for the one shown until now
        if new:
            self.show_files(project)
        ui.projectNotesEdit.setEnabled(project is not None)
        ui.projectNameEdit.setEnabled(project is not None)
        ui.projectNameEdit.setReadOnly(not free)
        ui.projectNotesEdit.setReadOnly(not free)  # project.json is being written in the background
        for button in (ui.projectOpenButton, ui.projectDuplicateButton, ui.projectDeleteButton):
            button.setEnabled(project is not None and free)
        ui.projectGalleryButton.setEnabled(project is not None and free and bool(self.bar.window.gallery.folders))
        ui.projectFolderButton.setEnabled(project is not None)
        ui.projectCopiesButton.setEnabled(project is not None and free and not project.copies)
        self.enable_category_buttons()
        ui.projectUndoButton.setEnabled(free)

    # ----- the details on the right: the files and the notes of the selected project
    def show_files(self, project):
        """Its name, and every clip, music and logo it uses, each once."""
        ui, files = self.ui, projects.files_of(project.content) if project else []
        ui.projectNameEdit.setText(project.name if project else "")
        ui.projectNameEdit.setCursorPosition(0)  # a long name shows its start
        ui.projectFilesLabel.setText(f"Files ({len(files)})" if files else "Files")
        ui.projectFilesList.clear()
        for path in files:
            there = Path(path).is_file()
            item = QListWidgetItem(Path(path).name + ("" if there else " (not found)"))
            item.setToolTip(path if there else f"{path}\nIt is no longer there. Open the project to say where it is now")
            if not there:
                item.setForeground(theme.color(theme.OFF))
            ui.projectFilesList.addItem(item)

    def show_notes(self, project):
        self.save_notes()  # of the one shown until now
        self.noted = project
        box, text = self.ui.projectNotesEdit, project.notes if project else ""
        if box.toPlainText() != text:  # or the cursor would jump while typing
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(text)
            box.blockSignals(False)
        self.mark_search()

    def notes_typed(self):
        self.typed = True
        highlight.boxes(self.find.term().split(), self.ui.projectNotesEdit)
        self.notes_timer.start()  # again with every key, so it saves in the first pause

    def save_notes(self):
        """Save what was typed, the name too, if it isn't saved yet."""
        self.save_name()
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
        self.save_notes()  # a name still being typed counts
        return None if self.bar.busy else self.current()

    # ----- the right-click menu
    def card_menu(self, place):
        """The menu of the project under the mouse. Its rows click the buttons that do the same, and a row is left out when
        its button is grey."""
        ui, card = self.ui, dividers.card_at(self.ui.projectsList, place)
        if card is None:
            return
        ui.projectsList.setCurrentItem(card)
        menu = QMenu(ui)

        def add(text, button):
            if button.isEnabled():
                menu.addAction(text, button.click)
        add("Open", ui.projectOpenButton)
        add("Save to Gallery", ui.projectGalleryButton)
        menu.addSeparator()
        if self.chosen():  # not while files are copied
            menu.addAction("Rename\tF2", self.rename)
            add("Duplicate", ui.projectDuplicateButton)
            self.move_menu(menu)
        menu.addSeparator()
        add("Copy files into it…", ui.projectCopiesButton)
        add("Show in folder", ui.projectFolderButton)
        menu.addSeparator()
        if ui.projectDeleteButton.isEnabled():
            menu.addAction("Delete project\tDel", ui.projectDeleteButton.click).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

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
        """F2: type another name in the details."""
        if self.chosen():
            self.ui.projectNameEdit.setFocus()
            self.ui.projectNameEdit.selectAll()

    def save_name(self):
        """Give the shown project the name in the box. Left empty, or not possible: the old one is back."""
        project, box = self.noted, self.ui.projectNameEdit
        name = box.text().strip()
        if project is None or name == project.name[:box.maxLength()].strip():  # an older, longer name is left alone
            return
        if name and not self.bar.busy:
            try:
                projects.rename(project, name)
                project.name = name
            except OSError as exc:
                box.setText(project.name)  # first: the message takes the focus, which would try again
                QMessageBox.warning(self.ui, "Rename project", f"The project could not be renamed.\n\n{exc}")
                return
            self.bar.reread(project.folder)
            for row in range(self.ui.projectsList.count()):  # only its card: the list stays as it is
                item = self.ui.projectsList.item(row)
                if item.data(FOLDER_ROLE) == str(project.folder):
                    self.name_card(item, project)
        box.setText(project.name)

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
            text = f"Moved “{project.name}” to the {TRASH_NAME}" if bin_there else f"Deleted “{project.name}”"
            self.bar.say(text)
            self.show_status(text, undo=bin_there)
        self.reload()

    def undo_delete(self):
        """Put the project deleted last back; again for the one before it."""
        if not self.deleted or self.bar.busy or self.undo_category():
            return
        where, folder, name = self.deleted.pop()
        self.show_status("")
        try:
            back = Path(untrash_file(where, folder))  # beside a newer project when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Projects", f"“{name}” was not put back.\n\n{exc}")
        else:
            here = back.parent == Path(self.bar.chosen)
            text = f"Put “{name}” back" if here else f"Put “{name}” back in {back.parent}"
            self.bar.say(text)
            self.show_status(text, undo=True)  # for the delete before it
            self.reload(back)
        self.show_buttons()
