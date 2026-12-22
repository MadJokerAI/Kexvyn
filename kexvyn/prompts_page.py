"""The Prompts page: the categories, the saved prompts as cards, and the selected one beside them with its positive and
negative prompt, its settings (model, seed and so on) and its pictures and clips.

How prompts are kept is in prompts.py. As on the Notes page, typing is saved after a short pause.
"""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QItemSelectionModel, QObject, QPoint, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHeaderView, QInputDialog, QListView,
                               QListWidgetItem, QMenu, QMessageBox, QTableWidgetItem, QToolTip, QTreeWidgetItem)

from . import comfy, gallery, menus, notes, prompts, theme
from .add_window import CategoryWindow
from .gallery import NO_CATEGORY, TRASH_NAME, is_video, same, trash_file, untrash_file
from .gallery_page import FILTER, show_in_folder
from .notes_page import SAVE_PAUSE, when
from .projects_page import card_picture
from .prompt_window import PromptWindow
from .viewer import Kept
from .widgets import PromptDivider, copy_text, flash_saved, load_ui, over, settings_text

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the cards: the prompt's folder, as text
FILE_ROLE = Qt.ItemDataRole.UserRole  # in the prompt's pictures and clips: the file's name
PLACE_ROLE = Qt.ItemDataRole.UserRole  # in the categories: (category, subcategory), see self.view
CARD_DRAG = "application/x-qabstractitemmodeldatalist"  # what Qt calls a dragged list item
PICTURE = QSize(160, 160)  # square, as prompts have tall pictures as often as wide ones
FILE_PICTURE = QSize(140, 84)


class PromptsPage(QObject):
    changed = Signal()  # something worth remembering: the prompts folder

    def __init__(self, parent_ui):
        super().__init__(parent_ui)
        self.ui = ui = load_ui("prompts_page.ui", parent_ui)
        self.chosen = ""  # the prompts folder; "" until the user has chosen one
        self.prompts = []  # every prompt in it, the most recently changed first
        self.prompt = None  # the one shown
        self.categories = {}  # {category: [its subcategories]}, A to Z
        # What is shown: None for All, or (category, subcategory). ("", "") is Uncategorized; (category, "") is all in it
        self.view = None
        self.words = ""  # what is searched for
        self.view_before = None  # the one to go back to when the search ends
        self.last_place = "", ""  # the category and subcategory + Prompt saved in last, suggested the next time
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.window = None  # the one that Show its prompts opens, made the first time
        self.open_in_viewer = None  # the Feed's open_kept(), set by app.py
        self.close_viewer = lambda: True  # the Feed's close_kept_viewer(): before files are removed
        self.save_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.save_timer.timeout.connect(self.write)
        self.settings_open = False  # the settings are folded away until the user opens them
        self.table_of = None  # the folder of the prompt whose settings are in the table

        cards, files = ui.promptsList, ui.promptFilesList
        for view, size in ((cards, PICTURE), (files, FILE_PICTURE)):
            view.setViewMode(QListView.ViewMode.IconMode)
            view.setMovement(QListView.Movement.Static)
            view.setIconSize(size)
            view.setWordWrap(False)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setSpacing(6)
        cards.setDragDropMode(QListView.DragDropMode.DragOnly)  # onto a category; eventFilter() takes it from there
        categories = ui.promptCategoriesTree
        categories.viewport().setAcceptDrops(True)
        categories.viewport().installEventFilter(self)
        ui.promptsFolderLabel.installEventFilter(self)  # its text follows its width
        files.setWrapping(False)  # one row that scrolls sideways
        files.setTextElideMode(Qt.TextElideMode.ElideMiddle)

        # the divider beside the categories: a window made wider or narrower leaves their width alone
        ui.promptsSplitter.setStretchFactor(0, 0)
        ui.promptsSplitter.setStretchFactor(1, 1)
        ui.promptsSplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        self.widths = ""  # where the divider was left, as Qt writes it down

        self.boxes = (ui.promptTitleEdit, ui.promptPositiveEdit, ui.promptNegativeEdit)
        ui.promptTitleEdit.textEdited.connect(self.typed)
        for box in (ui.promptPositiveEdit, ui.promptNegativeEdit):
            box.textChanged.connect(self.typed)
        for box in (*self.boxes, ui.promptsSearchEdit):
            box.setAcceptDrops(False)  # files dropped on the page go into the prompt (app.py), not as text into a box
        for button, box in ((ui.promptPositiveCopy, ui.promptPositiveEdit), (ui.promptNegativeCopy, ui.promptNegativeEdit)):
            theme.set_icon(button, "copy", "#8b93a3")
            button.clicked.connect(lambda _=False, box=box, button=button: copy_text(box.toPlainText(), button))
        cards.currentItemChanged.connect(lambda *_: self.show_prompt())
        categories.currentItemChanged.connect(lambda *_: self.pick_category())
        ui.newPromptCategoryButton.clicked.connect(lambda: self.new_category())
        ui.newPromptSubcategoryButton.clicked.connect(lambda: self.view and self.view[0] and self.new_category(self.view[0]))
        ui.renamePromptCategoryButton.clicked.connect(self.rename_category)
        ui.deletePromptCategoryButton.clicked.connect(self.delete_category)
        ui.promptCategoryCombo.activated.connect(self.category_picked)
        ui.promptSubcategoryCombo.activated.connect(self.subcategory_picked)
        ui.promptsSearchEdit.textChanged.connect(self.search)
        ui.newPromptButton.clicked.connect(self.new)
        ui.promptDeleteButton.clicked.connect(self.delete)
        ui.promptUndoButton.clicked.connect(self.undo_delete)
        ui.promptsFolderButton.clicked.connect(lambda: self.choose_folder())
        ui.addPromptFileButton.clicked.connect(self.pick_files)
        ui.openPromptFileButton.clicked.connect(self.open_file)
        ui.showPromptFileButton.clicked.connect(lambda: self.file_path() and show_in_folder(self.file_path()))
        ui.removePromptFileButton.clicked.connect(self.remove_file)
        files.itemDoubleClicked.connect(lambda _item: self.open_file())
        cards.itemDoubleClicked.connect(lambda _card: self.open_first())
        files.currentItemChanged.connect(lambda *_: self.show_buttons())
        files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        files.customContextMenuRequested.connect(self.file_menu)
        self.divider = PromptDivider(ui.promptEditLayout, ui.promptPositiveEdit, ui.promptNegativeEdit)
        self.divider.moved.connect(self.changed)
        table = ui.promptSettingsTable
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setMinimumSectionSize(24)
        table.verticalHeader().setDefaultSectionSize(24)  # low rows, to see more at once
        table.setAcceptDrops(False)
        table.viewport().setAcceptDrops(False)
        table.itemChanged.connect(lambda _item: self.settings_typed())
        table.currentCellChanged.connect(lambda *_: self.show_buttons())
        theme.set_icon(ui.promptSettingsCopy, "copy", "#8b93a3")
        ui.promptSettingsCopy.clicked.connect(
            lambda: copy_text(settings_text(self.prompt.settings), ui.promptSettingsCopy))
        ui.promptSettingsButton.clicked.connect(lambda: self.open_settings(not self.settings_open))
        ui.addPromptSettingButton.clicked.connect(self.add_setting)
        ui.removePromptSettingButton.clicked.connect(self.remove_setting)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), table, self.remove_setting, context=Qt.ShortcutContext.WidgetShortcut)
        self.open_settings(False)
        page = Qt.ShortcutContext.WidgetWithChildrenShortcut
        QShortcut(QKeySequence.StandardKey.New, ui, self.new, context=page)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo_delete, context=page)  # a text box keeps its own
        QShortcut(QKeySequence(Qt.Key.Key_Delete), cards, self.delete, context=Qt.ShortcutContext.WidgetShortcut)
        self.reload()

    # ----- where prompts are kept
    def set_root(self, folder):
        self.save_now()
        self.chosen = str(folder)
        self.view = self.view_before = None  # another folder has its own categories
        self.changed.emit()
        self.reload()

    def choose_folder(self, window=None):
        """Pick any folder. Returns True when one was picked. window: the one asking, when it isn't this page."""
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where prompts are saved", self.chosen)
        if not folder:
            return False
        self.set_root(prompts.place_for(folder))
        return True

    def ask_where(self):
        """The first time: ask where prompts are saved. True when there is a folder afterwards."""
        if self.chosen:
            return True
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        place = Path(documents) / prompts.DOCUMENTS_FOLDER
        answer = self.where_dialog(place)
        if answer == "documents":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder(window=self.window_used())

    def window_used(self):
        """The window the user is in, for questions: + Prompt can be clicked in the viewer, which lies over this page."""
        return QApplication.activeWindow() or over(self.ui)

    def where_dialog(self, place):
        """The question itself: "documents", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Prompts", "Where should your prompts be saved?",
                          parent=self.window_used())
        box.setInformativeText(
            f"In Documents, they get a folder of their own:\n{place}\n\n"
            "You can change it later on the Prompts page or in Settings, under Folders.")
        documents = box.addButton("In Documents", QMessageBox.ButtonRole.AcceptRole)
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # asked again the next time
        box.setDefaultButton(documents)
        box.exec()
        clicked = box.clickedButton()
        return "documents" if clicked is documents else "choose" if clicked is choose else "later"

    def save(self):
        splitter = self.ui.promptsSplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the width from last time is kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"prompts_folder": self.chosen, "prompts_split": self.widths, "prompt_category": self.last_place[0],
                "prompt_subcategory": self.last_place[1], "prompts_prompt_split": self.divider.share,
                "prompts_settings_open": self.settings_open}

    def restore(self, data):
        self.divider.set_share(data.get("prompts_prompt_split"))
        self.open_settings(data.get("prompts_settings_open") is True)
        split = data.get("prompts_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.promptsSplitter.restoreState(QByteArray.fromBase64(split.encode()))
        if isinstance(data.get("prompts_folder"), str):
            self.chosen = data["prompts_folder"]
        last = data.get("prompt_category"), data.get("prompt_subcategory", "")
        if all(isinstance(name, str) for name in last):
            self.last_place = last

    # ----- the cards
    def say(self, text):
        self.ui.promptsStatusLabel.setText(text)

    def shown(self):
        """The page came into view: read the prompts again. The very first time, ask where they go."""
        self.say("")
        self.reload()
        if not self.chosen:
            self.ask_where()

    def reload(self, keep=None):
        """Read the prompts again. keep: the folder of the one to select, or else the one selected now."""
        self.save_now()  # first, or the prompt would be read back without the last typing
        keep = str(keep or (self.prompt.folder if self.prompt else ""))
        self.prompts = prompts.load_all(self.chosen) if self.chosen else []
        recovered = [prompt for prompt in self.prompts if prompt.recovered]
        for prompt in recovered:
            try:
                prompt.save()  # written again, so it is told only once
            except OSError:
                pass  # still shown; tried again next time
        if recovered:
            self.say(f"Recovered {len(recovered)} with a missing or damaged prompt file. Nothing was deleted.")
        self.categories = prompts.categories(self.chosen, self.prompts) if self.chosen else {}
        self.ui.promptsFolderLabel.setToolTip(self.chosen)
        self.show_folder()
        self.fill(keep, always=True)  # typing may have taken the open prompt out of the search, but it stays open

    def show_folder(self):
        """Where the prompts are saved. A long folder is shortened in the middle to the room there is."""
        where = self.ui.promptsFolderLabel
        measure = where.fontMetrics()
        room = where.width() - measure.horizontalAdvance("Saved in ")
        where.setText("Saved in " + measure.elidedText(self.chosen, Qt.TextElideMode.ElideMiddle, room)
                      if self.chosen else "You choose the folder with your first prompt.")

    def fill(self, keep=None, always=False):
        """Show the prompts of the chosen category that fit the search. keep: the folder of the one to select, or else
        the one selected now. always: show that one even when it doesn't belong here."""
        ui, cards = self.ui, self.ui.promptsList
        keep = str(keep or (self.prompt.folder if self.prompt else ""))
        self.fill_categories()
        shown = [prompt for prompt in self.prompts if prompt.matches(self.words) and self.in_view(prompt)
                 or always and str(prompt.folder) == keep]
        cards.blockSignals(True)  # the shown prompt changes once, below, not for every card
        cards.clear()
        for prompt in shown:
            item = QListWidgetItem(card_picture(prompt.thumb(prompt.files[0]) if prompt.files else "", PICTURE), "")
            item.setData(FOLDER_ROLE, str(prompt.folder))
            self.name_card(item, prompt)
            cards.addItem(item)
            if str(prompt.folder) == keep:
                cards.setCurrentItem(item)
        if cards.currentItem() is None and cards.count():
            cards.setCurrentRow(0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        ui.promptsEmptyLabel.setVisible(not shown)
        ui.promptsEmptyLabel.setText("No prompts yet. Click New prompt, or drop a picture here" if not self.prompts else
                                     "No prompts found" if self.words else "No prompts in this category")
        self.show_prompt()

    def name_card(self, item, prompt):
        text = self.ui.promptsList.fontMetrics().elidedText(prompt.name(), Qt.TextElideMode.ElideRight, PICTURE.width() - 6)
        item.setText(text)
        item.setToolTip(f"{prompt.name()}\nMade {when(prompt.made)}, changed {when(prompt.changed)}")

    def find(self, folder):
        return next((prompt for prompt in self.prompts if str(prompt.folder) == str(folder)), None)

    def new(self):
        """A new, empty prompt, shown to write in. Returns it, or None when there is no folder for it."""
        if not self.ask_where():
            return None
        self.ui.promptsSearchEdit.clear()  # or the new prompt could be hidden by the search
        try:
            prompt = prompts.new_prompt(self.chosen)
            if self.view and self.view[0]:  # made while looking at a category: it goes there
                prompt.category, prompt.subcategory = self.view
                prompt.save()
        except OSError as exc:
            QMessageBox.warning(self.ui, "New prompt", f"The prompt could not be made in\n{self.chosen}\n\n{exc}")
            return None
        self.reload(prompt.folder)
        self.ui.promptTitleEdit.setFocus()
        return self.prompt

    def ask_category(self, paths):
        """Where + Prompt saves: (category, subcategory), each "" for none, or None when Cancel was picked."""
        return CategoryWindow(paths, self.window_used(), self.categories, self.there_now(self.last_place)).ask()

    def new_from_files(self, paths, button=None):
        """+ Prompt on the Feed, in the viewer and in the Gallery: a new prompt with the texts stored in the file and a
        copy of it. Files with the same texts share one prompt; a file without any gets one with empty texts.
        Their category is asked for first. The button clicked turns green when every file is saved."""
        paths = [path for path in paths if notes.usable(path)]
        if not paths or not self.ask_where():
            return
        self.reload()  # the categories there are now
        place = self.ask_category(paths)
        if place is None:
            return
        category, sub = place
        if category and category not in self.categories and not self.change_categories(prompts.add_category, category):
            return
        if sub and sub not in self.categories[category] and not self.change_categories(prompts.add_category, sub, category):
            return
        self.last_place = place
        self.changed.emit()
        made, failed, texts = {}, [], False  # made: (positive, negative), or the file when it has none -> its prompt
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # reading and copying a long clip takes a moment
        try:
            for path in paths:
                try:
                    positive, negative, rows = comfy.read(path)
                    positive, negative = positive.strip(), negative.strip()
                    found = (positive, negative) if positive or negative else path
                    if found not in made:
                        prompt = prompts.new_prompt(self.chosen)
                        prompt.text, prompt.negative = positive, negative
                        prompt.category, prompt.subcategory = place
                        prompt.settings = prompts.rows_from(rows)
                        prompt.save()
                        made[found] = prompt
                    texts = texts or found != path
                    made[found].add_file(path)
                except OSError as exc:
                    failed.append(f"{Path(path).name}: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        if made:
            self.ui.promptsSearchEdit.clear()
            self.view = self.view_before = None  # All, so the new one is seen when the page is opened
            newest = list(made.values())[-1]
            self.reload(newest.folder)
            QToolTip.showText(QCursor.pos(), (
                f"Saved {len(made)} prompts on the Prompts page" if len(made) > 1 else
                f"Saved “{newest.name()}” on the Prompts page" if texts else
                "Saved on the Prompts page. The file has no prompt stored in it, so you can write one there"))
        if failed:
            QMessageBox.warning(self.window_used(), "Prompts", "These files could not be added:\n" + "\n".join(failed))
        elif made:
            flash_saved(button)

    def delete(self):
        prompt = self.prompt
        if prompt is None:
            return
        name, count = prompt.name(), len(prompt.files)
        extra = f", with its {count} {'file' if count == 1 else 'files'}," if count else ""
        bin_there = gallery.system_trash_usable(prompt.folder)
        question = (f"Move the prompt “{name}”{extra} to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so the prompt “{name}”{extra} will be deleted for good. Delete it?")
        if count:
            question += "\n\nYour original files are not touched."
        if QMessageBox.question(self.ui, "Delete prompt", question) != QMessageBox.StandardButton.Yes:
            return
        if not self.close_viewer():
            return
        self.save_now()  # so it is whole when it is put back
        try:
            if bin_there:
                self.deleted.append((trash_file(prompt.folder), str(prompt.folder), name))
            else:
                shutil.rmtree(prompt.folder)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete prompt", f"{name}: {exc}")
        else:
            self.prompt = None
            self.say(f"Moved “{name[:40]}” to the {TRASH_NAME}" if bin_there else f"Deleted “{name[:40]}”")
        self.reload()

    def undo_delete(self):
        """Put the prompt deleted last back; again for the one before it."""
        if not self.deleted:
            return
        where, folder, name = self.deleted.pop()
        try:
            back = Path(untrash_file(where, folder))  # beside a newer prompt when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Prompts", f"“{name}” was not put back.\n\n{exc}")
            self.show_buttons()
            return
        self.say(f"Put “{name[:40]}” back" + ("" if back.parent == Path(self.chosen) else " in its old folder"))
        self.ui.promptsSearchEdit.clear()
        prompt = prompts.load(back)
        if prompt and not self.in_view(prompt):
            self.view = None  # All, so it is seen
        self.reload(back)

    # ----- categories and search
    def in_view(self, prompt):
        if self.view is None:
            return True
        category, sub = self.view
        return same(prompt.category, category) and (not sub or same(prompt.subcategory, sub))

    def there_now(self, place):
        """This (category, subcategory) as it is spelled now. One that is gone by now becomes ""."""
        category = prompts.known(self.categories, place[0])
        return category, prompts.known(self.categories.get(category, []), place[1])

    def fill_categories(self):
        """The tree on the left, with how many prompts each has, and the category box under the title."""
        ui, tree = self.ui, self.ui.promptCategoriesTree
        found = [prompt for prompt in self.prompts if prompt.matches(self.words)]
        if self.view and self.view[0]:  # it may be renamed or gone
            self.view = self.there_now(self.view)
            if not self.view[0]:
                self.view = None
        tops = [tree.topLevelItem(row) for row in range(tree.topLevelItemCount())]
        folded = [self.place_of(top)[0] for top in tops if top.childCount() and not top.isExpanded()]
        tree.blockSignals(True)
        tree.clear()

        def line(parent, name, place, count):
            item = QTreeWidgetItem(parent, [f"{name} ({count})"])
            item.setData(0, PLACE_ROLE, place)
            item.setToolTip(0, item.text(0))  # a long name is cut, and its number with it
            if place == self.view:
                tree.setCurrentItem(item)
            return item
        line(tree, "All", None, len(found))
        for category in ("", *self.categories):
            inside = [prompt for prompt in found if same(prompt.category, category)]
            top = line(tree, category or NO_CATEGORY, (category, ""), len(inside))
            for sub in self.categories.get(category, []):
                line(top, sub, (category, sub), sum(same(prompt.subcategory, sub) for prompt in inside))
            top.setExpanded(category not in folded or bool(self.view and self.view[1] and self.view[0] == category))
        tree.blockSignals(False)
        ui.promptCategoryCombo.clear()
        ui.promptCategoryCombo.addItems([NO_CATEGORY, *self.categories, "New category…"])
        for button in (ui.newPromptSubcategoryButton, ui.renamePromptCategoryButton, ui.deletePromptCategoryButton):
            button.setEnabled(bool(self.view and self.view[0]))

    @staticmethod
    def place_of(item):
        """The (category, subcategory) of a line in the tree, None for All."""
        place = item.data(0, PLACE_ROLE)
        return place and tuple(place)

    def pick_category(self):
        item = self.ui.promptCategoriesTree.currentItem()
        if item is not None:
            self.view = self.view_before = self.place_of(item)
            # not while the tree is still handling the click: fill() makes its lines again
            QTimer.singleShot(0, self.fill)

    def search(self, text):
        """Only the prompts with these words. A search looks in every category; afterwards the one before is back."""
        words = text.strip()
        if words and not self.words:
            self.view_before, self.view = self.view, None
        elif self.words and not words:
            self.view = self.view_before
            if self.prompt and not self.in_view(self.prompt):
                self.view = None  # the prompt that was found stays open
        self.words = words
        self.fill()

    def ask_name(self, title, text=""):
        name, accepted = QInputDialog.getText(self.ui, title, "Name", text=text)
        return name.strip() if accepted else ""

    def change_categories(self, change, *args):
        """Run one of the changes in prompts.py and read everything again. False, and said why, when it fails."""
        self.save_now()
        try:
            Path(self.chosen).mkdir(parents=True, exist_ok=True)  # chosen, but no prompt made in it yet
            change(self.chosen, self.prompts, *args)
            return True
        except (OSError, ValueError) as exc:
            QMessageBox.warning(over(self.ui), "Prompts", str(exc))
            return False
        finally:
            self.prompts = prompts.load_all(self.chosen)  # also after a failure: show what is on the disk
            self.categories = prompts.categories(self.chosen, self.prompts)

    def new_category(self, parent=""):
        """A new category, or with a parent a new subcategory in it. Returns its name, or "" when none was made."""
        name = self.ask_name(f"New subcategory in {parent}" if parent else "New category") if self.ask_where() else ""
        if not name or not self.change_categories(prompts.add_category, name, parent):
            name = ""
        self.fill()
        return name

    def rename_category(self):
        category, sub = self.view or ("", "")
        old = sub or category
        name = self.ask_name("Rename subcategory" if sub else "Rename category", old) if old else ""
        if name and name != old:
            if self.change_categories(prompts.rename_category, category, sub, name):
                self.view = self.view_before = (category, name) if sub else (name, "")
            self.fill()

    def delete_category(self):
        category, sub = self.view or ("", "")
        if not category:
            return
        kind, rest = ("subcategory", f"in “{category}”") if sub else ("category", "without a category")
        if not sub and self.categories[category]:
            rest += f". Its subcategories are deleted too ({len(self.categories[category])})"
        if QMessageBox.question(self.ui, f"Delete {kind}", f"Delete the {kind} “{sub or category}”?\n\n"
                                f"Its prompts are kept, {rest}.") == QMessageBox.StandardButton.Yes:
            if self.change_categories(prompts.rename_category, category, sub, ""):
                self.view = self.view_before = (category, "") if sub else None
            self.fill()

    def category_picked(self, index):
        """A category was picked for the shown prompt, in the box under its title."""
        self.picked(index, self.ui.promptCategoryCombo, list(self.categories))

    def subcategory_picked(self, index):
        """The same for the box beside it, with the subcategories of the prompt's category."""
        category = self.there_now((self.prompt.category, ""))[0] if self.prompt else ""
        self.picked(index, self.ui.promptSubcategoryCombo, self.categories.get(category, []), category)

    def picked(self, index, combo, names, parent=""):
        """names: the lines of the box between the first one (none) and the last one (New…)."""
        last = index == combo.count() - 1
        name = self.new_category(parent) if last else names[index - 1] if index else ""
        prompt = self.prompt
        if prompt is None or last and not name or same(name, prompt.subcategory if parent else prompt.category):
            self.show_prompt()  # nothing new: the box shows what it was again
            return
        self.move_prompt((parent, name) if parent else (name, ""), follow=True)

    def move_prompt(self, place, follow=False):
        """Put the shown prompt in this (category, subcategory). follow: show that one when it leaves the one shown, so
        the prompt stays open."""
        prompt, row = self.prompt, self.ui.promptsList.currentRow()
        self.save_now()
        before = prompt.category, prompt.subcategory
        prompt.category, prompt.subcategory = place
        try:
            prompt.save()
        except OSError as exc:
            prompt.category, prompt.subcategory = before
            QMessageBox.warning(self.ui, "Prompts", f"The prompt could not be saved:\n{prompt.folder}\n\n{exc}")
        else:
            where = " › ".join(name[:30] for name in place if name) or NO_CATEGORY
            self.say(f"Moved “{prompt.name()[:30]}” to {where}")
            if follow and not self.in_view(prompt):
                self.view = place
        self.fill()
        if self.prompt is not prompt:  # it left this category: the next one is selected, to go on with
            self.ui.promptsList.setCurrentRow(min(row, self.ui.promptsList.count() - 1))

    def eventFilter(self, watched, event):
        """A card dragged over the categories: the one under the mouse is marked, and takes it when it is let go."""
        kind = event.type()
        if watched is self.ui.promptsFolderLabel:
            if kind == QEvent.Type.Resize:
                self.show_folder()
            return False
        if kind == QEvent.Type.DragLeave:
            self.mark_category(None)
        elif (kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)
              and event.mimeData().hasFormat(CARD_DRAG) and self.prompt is not None):
            item = self.ui.promptCategoriesTree.itemAt(event.position().toPoint())
            place = self.place_of(item) if item else None  # All isn't a category
            useful = place is not None and not (same(place[0], self.prompt.category)
                                                and same(place[1], self.prompt.subcategory))
            self.mark_category(item if useful and kind != QEvent.Type.Drop else None)
            event.setDropAction(Qt.DropAction.CopyAction)  # or the list of cards would remove the card itself
            event.setAccepted(useful or kind == QEvent.Type.DragEnter)  # refused on entering, the rest wouldn't come
            if useful and kind == QEvent.Type.Drop:
                QTimer.singleShot(0, lambda: self.move_prompt(place))  # when the dragging is over
            return True
        return False

    def mark_category(self, item):
        """Colour this category as the selected one, or with None the one really shown. The cards don't change: they
        follow the tree's current line, not its colour."""
        tree = self.ui.promptCategoriesTree
        tree.selectionModel().select(tree.indexFromItem(item or tree.currentItem()),
                                     QItemSelectionModel.SelectionFlag.ClearAndSelect)

    # ----- the prompt shown
    def show_prompt(self):
        ui, item = self.ui, self.ui.promptsList.currentItem()
        prompt = self.find(item.data(FOLDER_ROLE)) if item else None
        if prompt is not self.prompt:
            self.save_now()  # the one being left
        self.prompt = prompt
        title, positive, negative = self.boxes
        for box in self.boxes:
            box.blockSignals(True)  # filling it in isn't typing
            box.setEnabled(prompt is not None)
        title.setText(prompt.title if prompt else "")
        for box, text in ((positive, prompt.text if prompt else ""), (negative, prompt.negative if prompt else "")):
            if box.toPlainText() != text:  # or the cursor would jump
                box.setPlainText(text)
        for box in self.boxes:
            box.blockSignals(False)
        ui.promptCategoryCombo.setEnabled(prompt is not None)
        category, sub = self.there_now((prompt.category, prompt.subcategory)) if prompt else ("", "")
        ui.promptCategoryCombo.setCurrentIndex([*self.categories].index(category) + 1 if category else 0)
        subs = self.categories.get(category, [])
        ui.promptSubcategoryCombo.clear()
        ui.promptSubcategoryCombo.addItems([prompts.NO_SUBCATEGORY, *subs, "New subcategory…"])
        ui.promptSubcategoryCombo.setCurrentIndex(subs.index(sub) + 1 if sub else 0)
        ui.promptSubcategoryCombo.setEnabled(bool(category))
        self.fill_settings()
        self.fill_files()

    def typed(self):
        if self.prompt is None:
            return
        ui, prompt = self.ui, self.prompt
        prompt.title, prompt.text = ui.promptTitleEdit.text(), ui.promptPositiveEdit.toPlainText()
        prompt.negative, prompt.changed = ui.promptNegativeEdit.toPlainText(), time.time()
        if ui.promptsList.currentItem():
            self.name_card(ui.promptsList.currentItem(), prompt)
        self.show_buttons()
        self.save_timer.start()

    # ----- its settings
    def open_settings(self, on):
        """Show or fold away the table of settings, with its buttons."""
        ui = self.ui
        self.settings_open = on
        for widget in (ui.promptSettingsTable, ui.addPromptSettingButton, ui.removePromptSettingButton,
                       ui.promptSettingsCopy):
            widget.setVisible(on)
        theme.set_icon(ui.promptSettingsButton, "chevron-down" if on else "chevron-up")

    def table_rows(self):
        """The settings in the table as [name, value] rows. Rows with nothing in them are left out."""
        table = self.ui.promptSettingsTable
        rows = [[table.item(row, column).text().strip() for column in (0, 1)] for row in range(table.rowCount())
                if table.item(row, 0) and table.item(row, 1)]
        return [row for row in rows if any(row)]

    def fill_settings(self):
        table, prompt = self.ui.promptSettingsTable, self.prompt
        folder, rows = (prompt.folder, prompt.settings) if prompt else (None, [])
        if folder != self.table_of or rows != self.table_rows():  # or a cell being typed in would be closed
            self.table_of = folder
            table.blockSignals(True)
            table.setRowCount(0)
            for row in rows:
                self.add_row(*row)
            table.blockSignals(False)
        self.count_settings()

    def add_row(self, name="", value=""):
        table = self.ui.promptSettingsTable
        row = table.rowCount()
        table.insertRow(row)
        for column, text in enumerate((name, value)):
            table.setItem(row, column, QTableWidgetItem(text))
            table.item(row, column).setToolTip(text)

    def count_settings(self):
        count = len(self.prompt.settings) if self.prompt else 0
        self.ui.promptSettingsButton.setText(f"Settings ({count})" if count else "Settings")

    def add_setting(self):
        table = self.ui.promptSettingsTable
        table.blockSignals(True)
        self.add_row()
        table.blockSignals(False)
        table.setCurrentCell(table.rowCount() - 1, 0)
        table.editItem(table.currentItem())  # the name is typed straight away

    def remove_setting(self):
        row = self.ui.promptSettingsTable.currentRow()
        if self.prompt is not None and row >= 0:
            self.ui.promptSettingsTable.removeRow(row)
            self.settings_typed()

    def settings_typed(self):
        if self.prompt is None:
            return
        rows = self.table_rows()
        if rows != self.prompt.settings:
            self.prompt.settings, self.prompt.changed = rows, time.time()
            self.save_timer.start()
        self.count_settings()
        self.show_buttons()

    def finish_cell(self):
        """Take what is being typed in a cell of the table, as if Enter had been pressed."""
        table, editor = self.ui.promptSettingsTable, QApplication.focusWidget()
        if table.state() == QAbstractItemView.State.EditingState and editor is not None and table.isAncestorOf(editor):
            table.commitData(editor)

    def save_now(self):
        """Write the shown prompt, if there is typing that isn't saved yet."""
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.write()

    def write(self):
        if self.prompt is None:
            return
        try:
            self.prompt.save()
        except OSError as exc:
            QMessageBox.warning(self.ui, "Prompts", f"The prompt could not be saved:\n{self.prompt.folder}\n\n{exc}")

    # ----- its pictures and clips
    def fill_files(self):
        view, prompt = self.ui.promptFilesList, self.prompt
        view.clear()
        for name in prompt.files if prompt else ():
            item = QListWidgetItem(name)
            item.setData(FILE_ROLE, name)
            thumb = QPixmap(str(prompt.thumb(name)))
            if not thumb.isNull():
                item.setIcon(QIcon(thumb))
            item.setSizeHint(QSize(FILE_PICTURE.width() + 12, FILE_PICTURE.height() + 30))
            item.setToolTip(f"{'Clip' if is_video(name) else 'Picture'}: {name}"
                            f"{'' if prompt.path(name).is_file() else '  (not found)'}")
            view.addItem(item)
        self.show_buttons()

    def show_buttons(self):
        ui, chosen = self.ui, self.file_path() is not None
        for button in (ui.openPromptFileButton, ui.showPromptFileButton, ui.removePromptFileButton):
            button.setEnabled(chosen)
        ui.promptDeleteButton.setEnabled(self.prompt is not None)
        ui.addPromptFileButton.setEnabled(self.prompt is not None)
        ui.promptPositiveCopy.setEnabled(bool(ui.promptPositiveEdit.toPlainText()))
        ui.promptNegativeCopy.setEnabled(bool(ui.promptNegativeEdit.toPlainText()))
        ui.promptSettingsButton.setEnabled(self.prompt is not None)
        ui.addPromptSettingButton.setEnabled(self.prompt is not None)
        ui.removePromptSettingButton.setEnabled(ui.promptSettingsTable.currentRow() >= 0)
        ui.promptSettingsCopy.setEnabled(bool(self.prompt and self.prompt.settings))
        ui.promptUndoButton.setVisible(bool(self.deleted))

    def file_path(self):
        item = self.ui.promptFilesList.currentItem()
        return self.prompt.path(item.data(FILE_ROLE)) if self.prompt and item else None

    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add pictures or clips to the prompt", "", FILTER)
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        """Copy pictures and clips into the shown prompt (dropped or picked). Other files are skipped."""
        usable = [path for path in paths if notes.usable(path)]
        if usable and self.prompt is None and self.new() is None:  # dropped with no prompt open: they start one
            return
        self.save_now()
        failed = []
        # the first files of a prompt with nothing written yet: their own prompts are offered
        empty = bool(usable) and not self.prompt.files and not any(
            box.toPlainText().strip() for box in self.boxes[1:])
        self.ui.setCursor(Qt.CursorShape.WaitCursor)  # copying a long clip takes a moment
        try:
            for path in usable:
                try:
                    self.prompt.add_file(path)
                except OSError as exc:
                    failed.append(f"{Path(path).name}: {exc}")
        finally:
            self.ui.unsetCursor()
        if usable:
            self.reload()
            self.ui.promptFilesList.setCurrentRow(self.ui.promptFilesList.count() - 1)
        skipped = len(paths) - len(usable)
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped: only pictures and clips can be added."]
                     if skipped else []) + failed
            QMessageBox.information(self.ui, "Prompts", "\n".join(lines))
        if empty:
            self.offer_prompts()

    def offer_prompts(self):
        """Ask, once, whether to use the prompts (and settings) stored in the first of the prompt's files that has
        prompts."""
        for row, name in enumerate(self.prompt.files):
            self.ui.setCursor(Qt.CursorShape.WaitCursor)  # a long clip takes a moment
            try:
                positive, negative, rows = comfy.read(self.prompt.path(name))
            except Exception:  # noqa: BLE001  not readable: it has nothing to offer
                continue
            finally:
                self.ui.unsetCursor()
            if positive.strip() or negative.strip():
                buttons = QMessageBox.StandardButton
                if QMessageBox.question(self.ui, "Prompts", f"Use the prompts{' and settings' if rows else ''} stored in this file?\n\n{name}",
                                        buttons.Yes | buttons.No, buttons.Yes) == buttons.Yes:
                    self.ui.promptFilesList.setCurrentRow(row)
                    self.use_its_prompts()
                return

    # ----- right-click on a picture or clip
    def file_menu(self, place):
        """The menu of the picture or clip under the mouse."""
        item = self.ui.promptFilesList.itemAt(place)
        if item is None:
            return
        self.ui.promptFilesList.setCurrentItem(item)
        menu = QMenu(self.ui)
        menu.setToolTipsVisible(True)
        use = menu.addAction("Use its prompts")
        use.setToolTip("Put the prompts stored in this file in Positive and Negative, and its settings in Settings")
        use.triggered.connect(self.use_its_prompts)
        show = menu.addAction("Show its prompts")
        show.setToolTip("Open them in a window of their own, to copy what you want from them")
        show.triggered.connect(self.show_its_prompts)
        menu.addSeparator()
        menu.addAction("View").triggered.connect(self.open_file)
        menu.addAction("Show in folder").triggered.connect(lambda: show_in_folder(self.file_path()))
        menu.addAction("Remove…").triggered.connect(self.remove_file)
        self.show_menu(menu)

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    def stored(self):
        """(positive, negative, settings rows) stored in the selected file, each empty when it has none."""
        path = self.file_path()
        positive, negative, rows = "", "", []
        if path is not None and path.is_file():
            self.ui.setCursor(Qt.CursorShape.WaitCursor)  # a long clip takes a moment
            try:
                positive, negative, rows = comfy.read(path)
            finally:
                self.ui.unsetCursor()
        return positive.strip(), negative.strip(), prompts.rows_from(rows)

    def none_found(self):
        path = self.file_path()
        QMessageBox.information(self.ui, "Prompts", f"No prompts were found in {path.name if path else 'this file'}.")

    def use_its_prompts(self):
        """Fill in Positive, Negative and Settings from the selected file. Text or settings that are there already are
        asked about; what the file doesn't have is left as it is."""
        positive, negative, rows = self.stored()
        if not (positive or negative or rows):
            self.none_found()
            return
        self.finish_cell()
        changes = [(box, text) for box, text in zip(self.boxes[1:], (positive, negative))
                   if text and text != box.toPlainText().strip()]
        mine = self.prompt.settings
        new_rows = bool(rows) and rows != mine
        if not changes and not new_rows:
            self.say("These are here already")
            return
        add = False
        if any(box.toPlainText().strip() for box, _text in changes) or new_rows and mine:
            answer = self.overwrite_dialog()
            if answer == "cancel":
                return
            add = answer == "add"
        for box, text in changes:
            before = box.toPlainText().rstrip()
            cursor = QTextCursor(box.document())  # as typing does it, so Ctrl+Z in the box takes it back
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(f"{before}\n\n{text}" if add and before else text)
        if new_rows:
            if add:  # settings that are there stay; only names that are missing are added
                have = {name.casefold() for name, _value in mine}
                rows = mine + [row for row in rows if row[0].casefold() not in have]
            self.prompt.settings, self.prompt.changed = rows, time.time()
            self.save_timer.start()
            self.fill_settings()
            self.show_buttons()
        self.save_now()
        self.say(f"Took {'the prompts' if changes else 'the settings'} from {self.file_path().name[:40]}")

    def overwrite_dialog(self):
        """There is text already: "overwrite", "add" or "cancel". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Prompts",
                          "This prompt already has text or settings. What should happen to them?",
                          parent=self.ui)
        box.setInformativeText("Add below keeps it and puts the new text under it. Settings you have are kept, and "
                               "only missing ones are added.")
        add = box.addButton("Add below", QMessageBox.ButtonRole.AcceptRole)
        overwrite = box.addButton("Overwrite", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(add)  # the one that loses nothing
        box.exec()
        clicked = box.clickedButton()
        return "add" if clicked is add else "overwrite" if clicked is overwrite else "cancel"

    def show_its_prompts(self):
        found = self.stored()[:2]
        if not any(found):
            self.none_found()
            return
        if self.window is None:
            self.window = PromptWindow(self.ui.window())  # of Kexvyn's window, so it stays when another page is shown
            self.window.move(self.ui.mapToGlobal(QPoint(60, 90)))  # over the cards, beside the boxes to write in
        self.window.show_prompts(self.file_path(), *found)

    def shut_down(self):
        """Kexvyn is closing: keep what was typed in the last moment, and close the window with prompts, which would
        otherwise keep the program running."""
        self.finish_cell()
        self.save_now()
        if self.window is not None:
            self.window.close()

    def open_file(self):
        path = self.file_path()
        if path is not None and path.is_file() and not self.show_in_viewer(path):  # Settings says the Windows program
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_first(self):
        """A double-click on a prompt's card: its first picture or clip, and the viewer goes on to the others."""
        for row, name in enumerate(self.prompt.files if self.prompt else ()):
            if self.prompt.path(name).is_file():
                self.ui.promptFilesList.setCurrentRow(row)
                self.open_file()
                return

    def show_in_viewer(self, chosen):
        """Kexvyn's viewer with this prompt's files. False when Settings says the Windows program."""
        if self.open_in_viewer is None:
            return False
        folder = self.prompt.folder
        paths = [str(path) for path in map(self.prompt.path, self.prompt.files) if path.is_file()]

        def follow(path):
            """Select the file shown, unless another prompt is open by now."""
            if self.prompt is None or self.prompt.folder != folder:
                return
            view = self.ui.promptFilesList
            for row in range(view.count()):
                if view.item(row).data(FILE_ROLE) == Path(path).name:
                    view.setCurrentRow(row)

        def saved(path, edited):
            """An edited copy was saved in the prompt's folder: add it to the prompt."""
            self.save_now()
            changed = self.prompt if self.prompt and self.prompt.folder == folder else prompts.load(folder)
            try:
                if changed is None:
                    raise OSError("Its prompt is no longer there.")
                changed.list_file(edited.name)
            except OSError as exc:
                QMessageBox.warning(self.ui, "Prompts", f"The picture was saved, but not added to its prompt:\n{edited}\n\n{exc}")
            self.reload()
            follow(path)
        return self.open_in_viewer(paths, paths.index(str(chosen)), Kept(
            follow, lambda _path: folder, saved, "a new file in this prompt", can_add=True))

    def remove_file(self):
        path = self.file_path()
        if path is None:
            return
        bin_there = gallery.system_trash_usable(path)
        question = (f"Move the prompt's copy of “{path.name}” to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so the prompt's copy of “{path.name}” will be deleted for good. Delete it?")
        question += ("\n\nThe prompt itself stays, with its text and its other files. Only this copy is removed, "
                     "and your original file is not touched.")
        if QMessageBox.question(self.ui, "Remove from prompt", question) != QMessageBox.StandardButton.Yes:
            return
        if not self.close_viewer():
            return
        self.save_now()
        try:
            if path.exists() and bin_there:
                trash_file(path)
            elif path.exists():
                path.unlink()
            self.prompt.thumb(path.name).unlink(missing_ok=True)
            self.prompt.files.remove(path.name)
            self.prompt.changed = time.time()
            self.prompt.save()
        except OSError as exc:
            QMessageBox.warning(self.ui, "Remove from prompt", f"{path.name}: {exc}")
        self.reload()
