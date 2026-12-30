"""The Prompts page: the categories, the saved prompts as cards, and the selected one beside them with its positive and
negative prompt, its settings (model, seed and so on) and its pictures and clips.

How prompts are kept is in prompts.py. As on the Notes page, typing is saved after a short pause.
"""
import json
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QPoint, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QCursor, QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHeaderView, QListView,
                               QListWidgetItem, QMenu, QMessageBox, QStyledItemDelegate, QTableWidgetItem, QToolTip)

from . import civitai, comfy, comfy_server, dividers, gallery, highlight, menus, notes, prompts, theme
from .add_window import CategoryWindow
from .card_row import CardRow
from .category_list import CARD_DRAG, PLACE_ROLE, CategoryList, full, inside  # noqa: F401
from .find import FindBar, TextFinder
from .gallery import NO_CATEGORY, TRASH_NAME, is_image, is_video, trash_file, untrash_file
from .gallery_page import FILTER, show_in_folder
from .notes_page import SAVE_PAUSE, when
from .projects_page import card_picture
from .prompt_window import PromptWindow
from .viewer import Kept
from .widgets import FloatingMessage, PromptDivider, copy_text, flash_saved, load_ui, over, settings_text



class NameCells(QStyledItemDelegate):
    """The settings table's cells: a number from Civitai is drawn as its name when that is known. The number is what is
    kept, and what is there when the cell is edited."""
    def displayText(self, value, _locale):
        return civitai.names.named(str(value))


FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the cards: the prompt's folder, as text
FILE_ROLE = Qt.ItemDataRole.UserRole  # in the prompt's pictures and clips: the file's name
SIZES = (100, 160, 240)  # the cards' pictures: Small, Medium and Large. Square, as prompts have tall ones as often as wide
FILE_PICTURE = QSize(140, 84)


class PromptsPage(CategoryList, QObject):
    NOUN, TITLE, CARDS = "prompt", "Prompts", "promptsList"

    changed = Signal()  # something worth remembering: the prompts folder
    sendWanted = Signal(object)  # a saved prompt to send to ComfyUI

    def __init__(self, parent_ui):
        super().__init__(parent_ui)
        self.ui = ui = load_ui("prompts_page.ui", parent_ui)
        self.chosen = ""  # the prompts folder; "" until the user has chosen one
        self.prompts = []  # every prompt in it, the most recently changed first
        self.prompt = None  # the one shown
        self.last_place = "", "", ""  # the category, subcategory and sub-subcategory + Prompt saved in last, suggested the next time
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.window = None  # the one that Show its prompts opens, made the first time
        self.open_in_viewer = None  # the Feed's open_kept(), set by app.py
        self.close_viewer = lambda: True  # the Feed's close_kept_viewer(): before files are removed
        self.undo_seconds = lambda: 10  # how long Undo is shown: the one chosen in Settings, set by app.py
        self.message = FloatingMessage(ui.promptsMessage, ui.promptsStatusLabel, ui.promptsCard)  # as on the Feed
        self.save_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.save_timer.timeout.connect(self.write)
        self.settings_open = False  # the settings are folded away until the user opens them
        self.table_of = None  # the folder of the prompt whose settings are in the table

        cards, files = ui.promptsList, ui.promptFilesList
        for view in (cards, files):
            view.setViewMode(QListView.ViewMode.IconMode)
            view.setMovement(QListView.Movement.Static)
            view.setWordWrap(False)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        files.setIconSize(FILE_PICTURE)
        self.row = CardRow(ui, "prompts", cards, ui.promptsCard, SIZES, 1)  # Sort, the sizes and the spacing
        self.row.ordered.connect(lambda: self.fill(always=True))
        self.row.redraw.connect(self.draw_cards)
        self.row.changed.connect(self.changed)
        cards.setDragDropMode(QListView.DragDropMode.DragOnly)  # onto a category; eventFilter() takes it from there
        files.setWrapping(False)  # one row that scrolls sideways
        files.setTextElideMode(Qt.TextElideMode.ElideMiddle)

        # the divider beside the categories: a window made wider or narrower leaves their width alone
        ui.promptsSplitter.setStretchFactor(0, 0)
        ui.promptsSplitter.setStretchFactor(1, 1)
        ui.promptsSplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        self.widths = ""  # where the divider was left, as Qt writes it down

        self.comfy = comfy_server.ServerPicker(ui.comfyCombo, ui.comfyStatusButton)
        self.comfy.changed.connect(self.changed)
        self.show_comfy(False)  # until it is turned on in Settings
        self.boxes = (ui.promptTitleEdit, ui.promptPositiveEdit, ui.promptNegativeEdit)
        self.search_bar = FindBar(ui, "prompts", self)  # the search row, as in the Gallery
        self.finder = TextFinder([ui.promptPositiveEdit, ui.promptNegativeEdit], each_word=True)
        ui.promptTitleEdit.textEdited.connect(self.typed)
        for box in (ui.promptPositiveEdit, ui.promptNegativeEdit):
            box.textChanged.connect(self.typed)
        for box in (*self.boxes, ui.promptsFindEdit):
            box.setAcceptDrops(False)  # files dropped on the page go into the prompt (app.py), not as text into a box
        for button, box in ((ui.promptPositiveCopy, ui.promptPositiveEdit), (ui.promptNegativeCopy, ui.promptNegativeEdit)):
            theme.set_icon(button, "copy", "#8b93a3")
            button.clicked.connect(lambda _=False, box=box, button=button: copy_text(box.toPlainText(), button))
        cards.currentItemChanged.connect(lambda *_: self.show_prompt())
        self.set_up_categories(ui.promptCategoriesTree, ui.newPromptCategoryButton, ui.newPromptSubcategoryButton,
                               ui.renamePromptCategoryButton, ui.deletePromptCategoryButton)
        for check in (ui.promptImagesCheck, ui.promptVideosCheck, ui.promptAllFilesCheck):
            check.clicked.connect(lambda _on, check=check: self.kind_clicked(check))
        ui.promptMoveButton.clicked.connect(self.move_prompt)
        self.search_bar.changed.connect(self.find_changed)
        self.search_bar.stepped.connect(self.step_search)
        ui.promptsFindAllButton.toggled.connect(lambda _on: self.find_changed())
        ui.newPromptButton.clicked.connect(self.new)
        ui.promptDeleteButton.clicked.connect(self.delete)
        ui.promptUndoButton.clicked.connect(self.undo_delete)
        ui.addPromptFileButton.clicked.connect(self.pick_files)
        ui.openPromptFileButton.clicked.connect(self.open_file)
        ui.showPromptFileButton.clicked.connect(lambda: self.file_path() and show_in_folder(self.file_path()))
        ui.removePromptFileButton.clicked.connect(self.remove_file)
        files.itemDoubleClicked.connect(lambda _item: self.open_file())
        cards.itemDoubleClicked.connect(lambda _card: self.open_first())
        cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        cards.customContextMenuRequested.connect(self.card_menu)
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
        table.setItemDelegate(NameCells(table))
        table.setAcceptDrops(False)
        table.viewport().setAcceptDrops(False)
        table.itemChanged.connect(lambda _item: self.settings_typed())
        table.currentCellChanged.connect(lambda *_: self.show_buttons())
        theme.set_icon(ui.promptSettingsCopy, "copy", "#8b93a3")
        ui.promptSettingsCopy.clicked.connect(
            lambda: copy_text(settings_text(self.prompt.settings), ui.promptSettingsCopy))
        ui.promptSettingsButton.clicked.connect(lambda: self.open_settings(not self.settings_open))
        ui.promptWorkflowButton.clicked.connect(self.workflow_menu)
        ui.promptSendButton.clicked.connect(lambda: self.prompt and self.sendWanted.emit(self.prompt))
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
            "You can change it later in Settings, under Folders.")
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
                "prompt_subcategory": self.last_place[1], "prompt_subsubcategory": self.last_place[2],
                "prompts_prompt_split": self.divider.share,
                "prompts_settings_open": self.settings_open,
                "prompts_images": self.ui.promptImagesCheck.isChecked(), "prompts_videos": self.ui.promptVideosCheck.isChecked(),
                "comfy_on": self.comfy_on, "comfy_servers": self.comfy.servers, "comfy_server": self.comfy.chosen} | self.row.save()

    def restore(self, data):
        self.divider.set_share(data.get("prompts_prompt_split"))
        self.comfy.show(comfy_server.tidy(data.get("comfy_servers")), data.get("comfy_server"))
        self.show_comfy(data.get("comfy_on") is True)
        self.open_settings(data.get("prompts_settings_open") is True)
        self.set_kinds(data.get("prompts_images") is True, data.get("prompts_videos") is True)
        self.row.restore(data)
        split = data.get("prompts_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.promptsSplitter.restoreState(QByteArray.fromBase64(split.encode()))
        if isinstance(data.get("prompts_folder"), str):
            self.chosen = data["prompts_folder"]
        last = data.get("prompt_category"), data.get("prompt_subcategory", ""), data.get("prompt_subsubcategory", "")
        if all(isinstance(name, str) for name in last):
            self.last_place = last

    def show_comfy(self, on):
        """Connect to ComfyUI, from Settings. Off: the dropdown, the monitor and Send to ComfyUI are hidden,
        and hidden they ask nothing."""
        self.comfy_on = on
        self.ui.comfyCombo.setVisible(on)
        self.ui.comfyStatusButton.setVisible(on)
        self.ui.promptSendButton.setVisible(on)
        self.ui.comfyQueueButton.setVisible(on)
        if not on:
            self.comfy.stop()

    def set_servers(self, servers):
        """The list of ComfyUI addresses was changed in Settings."""
        self.comfy.show(servers, self.comfy.chosen)
        self.comfy.changed.emit()

    # ----- the cards
    def say(self, text, undo=False):
        """A short message over the bottom of the cards. undo: with the Undo button, when there is something to put back,
        and for as long as chosen in Settings. Ctrl+Z works after that too."""
        undo = undo and bool(self.deleted)
        self.ui.promptUndoButton.setVisible(undo)
        self.message.show(text, self.undo_seconds() if undo else 5)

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
        self.fill(keep, always=True)  # typing may have taken the open prompt out of the search, but it stays open

    # ----- Images, Videos and All files, over the categories
    def set_kinds(self, images, videos):
        """Tick the boxes. Without Images and Videos, All files is ticked."""
        ui = self.ui
        ui.promptImagesCheck.setChecked(images)
        ui.promptVideosCheck.setChecked(videos)
        ui.promptAllFilesCheck.setChecked(not images and not videos)

    def kind_clicked(self, check):
        """All files unticks the other two, and they untick All files."""
        ui = self.ui
        every = check is ui.promptAllFilesCheck
        self.set_kinds(not every and ui.promptImagesCheck.isChecked(), not every and ui.promptVideosCheck.isChecked())
        self.changed.emit()
        self.fill()

    def of_kind(self, prompt):
        """Whether it has a file of a kind that is ticked. All files: every prompt, also one without files."""
        ui = self.ui
        return (ui.promptAllFilesCheck.isChecked() or ui.promptImagesCheck.isChecked() and any(map(is_image, prompt.files))
                or ui.promptVideosCheck.isChecked() and any(map(is_video, prompt.files)))

    def fill(self, keep=None, always=False):
        """Show the prompts of the chosen category that fit the search. keep: the folder of the one to select, or else
        the one selected now. always: show that one even when it doesn't belong here."""
        ui, cards = self.ui, self.ui.promptsList
        keep = str(keep or (self.prompt.folder if self.prompt else ""))
        self.fill_categories()
        shown = [prompt for prompt in self.prompts if prompt.matches(self.words) and self.in_view(prompt) and self.of_kind(prompt)
                 or always and str(prompt.folder) == keep]
        shown = self.row.in_order(shown, prompts.Prompt.name, self.size_of)
        self.row.show_count(len(shown), "prompt")
        self.row.started()
        cards.blockSignals(True)  # the shown prompt changes once, below, not for every card
        cards.clear()
        for name, group in self.divided(shown):
            dividers.add(cards, name)
            for prompt in group:
                item = QListWidgetItem()
                item.setData(FOLDER_ROLE, str(prompt.folder))
                self.draw_card(item, prompt)
                cards.addItem(item)
                if str(prompt.folder) == keep:
                    cards.setCurrentItem(item)
        if cards.currentItem() is None:
            dividers.select(cards, 0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        ui.promptsEmptyLabel.setVisible(not shown)
        ui.promptsEmptyLabel.setText("No prompts yet. Click New prompt, or drop a picture here" if not self.prompts else
                                     "No prompts found" if self.words else "No prompts in this category" if
                                     ui.promptAllFilesCheck.isChecked() else "No prompts with these files in this category")
        self.show_prompt()

    @staticmethod
    def size_of(prompt):
        """How many bytes its files take together."""
        return sum(path.stat().st_size for path in map(prompt.path, prompt.files) if path.is_file())

    def draw_card(self, item, prompt):
        item.setIcon(card_picture(prompt.thumb(prompt.files[0]) if prompt.files else "", self.row.drawn, self.row.frame,
                                  self.ui.devicePixelRatioF()))
        self.name_card(item, prompt)

    def draw_cards(self):
        """The pictures again, in another size or with another line around them. The cards stay where they are."""
        self.row.started()
        by_folder = {str(prompt.folder): prompt for prompt in self.prompts}
        for row in range(self.ui.promptsList.count()):
            item = self.ui.promptsList.item(row)
            if item.data(FOLDER_ROLE) in by_folder:
                self.draw_card(item, by_folder[item.data(FOLDER_ROLE)])

    def name_card(self, item, prompt):
        text = self.ui.promptsList.fontMetrics().elidedText(prompt.name(), Qt.TextElideMode.ElideRight, self.row.drawn.width() - 6)
        item.setText(text)
        item.setToolTip(f"{prompt.name()}\nMade {when(prompt.made)}, changed {when(prompt.changed)}")

    def find(self, folder):
        return next((prompt for prompt in self.prompts if str(prompt.folder) == str(folder)), None)

    def new(self):
        """A new, empty prompt, shown to write in. Returns it, or None when there is no folder for it."""
        if not self.ask_where():
            return None
        self.search_bar.close()  # or the new prompt could be hidden by the search
        self.set_kinds(False, False)  # or by Images and Videos
        try:
            prompt = prompts.new_prompt(self.chosen)
            if self.view and self.view[0]:  # made while looking at a category: it goes there
                prompt.place = self.view
                prompt.save()
        except OSError as exc:
            QMessageBox.warning(self.ui, "New prompt", f"The prompt could not be made in\n{self.chosen}\n\n{exc}")
            return None
        self.reload(prompt.folder)
        self.ui.promptTitleEdit.setFocus()
        return self.prompt

    def ask_category(self, paths):
        """Where + Prompt saves: (category, subcategory, sub-subcategory), each "" for none, or None when Cancel was picked."""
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
        if not self.make_categories(place):
            return
        self.last_place = place
        self.changed.emit()
        made, failed, texts = {}, [], False  # made: (positive, negative), or the file when it has none -> its prompt
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # reading and copying a long clip takes a moment
        try:
            for path in paths:
                try:
                    positive, negative, rows, graphs = comfy.read_all(path)
                    positive, negative = positive.strip(), negative.strip()
                    found = (positive, negative) if positive or negative else path
                    if found not in made:
                        prompt = prompts.new_prompt(self.chosen)
                        prompt.text, prompt.negative = positive, negative
                        prompt.place = place
                        prompt.settings = prompts.rows_from(rows)
                        prompt.save()
                        made[found] = prompt
                    texts = texts or found != path
                    made[found].add_file(path)
                    if graphs and not made[found].workflow_files():  # of files that share a prompt, the first one's
                        made[found].save_workflow(graphs)
                except OSError as exc:
                    failed.append(f"{Path(path).name}: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        if made:
            self.search_bar.close()
            self.set_kinds(False, False)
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
            self.say(f"Moved “{name[:40]}” to the {TRASH_NAME}" if bin_there else f"Deleted “{name[:40]}”", undo=bin_there)
        self.reload()

    def undo_delete(self):
        """Put the prompt deleted last back; again for the one before it."""
        if not self.deleted:
            return
        where, folder, name = self.deleted.pop()
        self.say("")
        try:
            back = Path(untrash_file(where, folder))  # beside a newer prompt when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Prompts", f"“{name}” was not put back.\n\n{exc}")
            self.show_buttons()
            return
        self.say(f"Put “{name[:40]}” back" + ("" if back.parent == Path(self.chosen) else " in its old folder"), undo=True)
        self.search_bar.close()
        self.set_kinds(False, False)
        prompt = prompts.load(back)
        if prompt and not self.in_view(prompt):
            self.view = None  # All, so it is seen
        self.reload(back)

    # ----- categories and search
    # ----- categories: the tree itself is category_list.py
    def listed(self):
        return self.prompts

    def counted(self, prompt):
        return self.of_kind(prompt)

    def category_root(self):
        return self.chosen

    def name_of(self, prompt):
        return prompt.name()

    def shown_item(self):
        return self.prompt

    def reread_items(self):
        self.prompts = prompts.load_all(self.chosen)
        self.categories = prompts.categories(self.chosen, self.prompts)

    def move_prompt(self):
        """The button beside the title: another category for the shown prompt, in the same window as + Prompt has."""
        prompt = self.prompt
        if prompt is None:
            return
        before = self.there_now(prompt.place)
        place = self.ask_move(prompt, before)
        if place is None or place == before or not self.make_categories(place):
            return
        self.fill()  # with the new categories, if any
        self.move_item(place, follow=True)

    def ask_move(self, prompt, place):
        """The (category, subcategory, sub-subcategory) picked for this prompt, or None when Cancel was picked."""
        files = [path for path in map(prompt.path, prompt.files) if path.is_file()]
        return CategoryWindow(files, over(self.ui), self.categories, place, "Move prompt").ask()

    def make_categories(self, place):
        """Make those of these names that aren't there yet. False when that failed."""
        names = [name for name in place if name]
        return all(name in inside(self.categories, *names[:level])
                   or self.change_categories(prompts.add_category, name, *names[:level]) for level, name in enumerate(names))

    def eventFilter(self, _watched, event):
        return self.card_over_tree(event)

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
        ui.promptMoveButton.setEnabled(prompt is not None)
        place = " › ".join(filter(None, self.there_now(prompt.place))) if prompt else ""
        ui.promptMoveButton.setToolTip(f"Category: {place or NO_CATEGORY}. Click to move this prompt" if prompt else
                                       "Category: move this prompt")
        self.fill_settings()
        self.fill_files()
        self.mark_search()

    # ----- the search row
    def find_changed(self, *_):
        """All categories: only the matching prompts are shown. This prompt: the list stays, its matches are marked."""
        everywhere = self.ui.promptsFindAllButton.isChecked()
        self.search(self.search_bar.term() if everywhere else "")
        self.mark_search()

    def show_search_count(self):
        term = self.search_bar.term()
        text, found = self.finder.position()
        if not found and self.prompt and self.prompt.matches(term):
            text, found = "Found outside the prompts", True  # in its title, category, settings or a file name
        self.search_bar.show_count(text if term else "", found)

    def step_search(self, direction):
        """The next or previous match. In All categories, on from one prompt to the next."""
        cards = self.ui.promptsList
        inside = 0 <= self.finder.index + direction < len(self.finder.matches)
        if self.search_bar.term() and self.ui.promptsFindAllButton.isChecked() and not inside and len(dividers.cards(cards)) > 1:
            dividers.step(cards, direction)  # its matches are marked
            if direction < 0:
                self.finder.go_to(-1)
        else:
            self.finder.step(direction)
        self.show_search_count()

    def mark_search(self):
        """Colour what is searched for in the title, the prompts and the settings."""
        ui, words = self.ui, self.search_bar.term().split()
        title, positive, negative = self.boxes
        highlight.widget(title, highlight.has(words, title.text()))
        if positive.hasFocus() or negative.hasFocus():  # typing there: the cursor stays where it is
            highlight.boxes(words, positive, negative)
        else:
            self.finder.search(self.search_bar.term())
            self.show_search_count()
        highlight.cells(words, ui.promptSettingsTable)
        # the settings may be folded away: their button says a match is in there
        highlight.widget(ui.promptSettingsButton,
                         any(highlight.has(words, civitai.names.named(text)) for row in self.table_rows() for text in row))

    def typed(self):
        if self.prompt is None:
            return
        ui, prompt = self.ui, self.prompt
        prompt.title, prompt.text = ui.promptTitleEdit.text(), ui.promptPositiveEdit.toPlainText()
        prompt.negative, prompt.changed = ui.promptNegativeEdit.toPlainText(), time.time()
        self.mark_search()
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
        self.name_tips()

    def name_tips(self):
        """The tips on the cells, which also ask for the names of Civitai's numbers. The numbers are drawn as names."""
        table, names = self.ui.promptSettingsTable, civitai.names
        blocked = table.blockSignals(True)  # a new tip isn't typing
        for row in range(table.rowCount()):
            for column in (0, 1):
                if item := table.item(row, column):
                    text = names.named(item.text(), ask=True)
                    item.setToolTip("\n".join(filter(None, (text, names.hint(text)))))
        table.blockSignals(blocked)

    def names_found(self):
        """Names came in from Civitai, or are no longer shown."""
        self.name_tips()
        self.ui.promptSettingsTable.viewport().update()
        self.mark_search()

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
        ui.promptWorkflowButton.setEnabled(bool(self.prompt and self.prompt.workflow_files()))
        ui.promptSendButton.setEnabled(bool(self.prompt and self.prompt.can_send()))
        ui.addPromptSettingButton.setEnabled(self.prompt is not None)
        ui.removePromptSettingButton.setEnabled(ui.promptSettingsTable.currentRow() >= 0)
        ui.promptSettingsCopy.setEnabled(bool(self.prompt and self.prompt.settings))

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
    def card_menu(self, place):
        """The menu of the prompt under the mouse. Its rows click the buttons that do the same; what the prompt doesn't
        have is left out."""
        ui, card = self.ui, dividers.card_at(self.ui.promptsList, place)
        if card is None:
            return
        ui.promptsList.setCurrentItem(card)
        prompt, menu = self.prompt, QMenu(ui)
        for text, there, button in (("Copy positive prompt", prompt.text.strip(), ui.promptPositiveCopy),
                                    ("Copy negative prompt", prompt.negative.strip(), ui.promptNegativeCopy),
                                    ("Copy settings", prompt.settings, ui.promptSettingsCopy),
                                    ("Send to ComfyUI", self.comfy_on, ui.promptSendButton)):
            if there and button.isEnabled():
                menu.addAction(text, button.click)
        menu.addSeparator()
        menu.addAction("Add files…", ui.addPromptFileButton.click)
        self.move_menu(menu)
        menu.addSeparator()
        menu.addAction("Delete prompt\tDel", ui.promptDeleteButton.click).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def file_menu(self, place):
        """The menu of the picture or clip under the mouse."""
        item = self.ui.promptFilesList.itemAt(place)
        if item is None:
            return
        self.ui.promptFilesList.setCurrentItem(item)
        menu = QMenu(self.ui)
        menu.setToolTipsVisible(True)
        use = menu.addAction("Use its prompts")
        use.setToolTip("Put the prompts stored in this file in Positive and Negative, its settings in Settings, and keep "
                       "its ComfyUI workflow")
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
        """(positive, negative, settings rows, workflow) stored in the selected file, each empty when it has none."""
        path = self.file_path()
        positive, negative, rows, graphs = "", "", [], {}
        if path is not None and path.is_file():
            self.ui.setCursor(Qt.CursorShape.WaitCursor)  # a long clip takes a moment
            try:
                positive, negative, rows, graphs = comfy.read_all(path)
            finally:
                self.ui.unsetCursor()
        return positive.strip(), negative.strip(), prompts.rows_from(rows), prompts.plain(graphs)

    def none_found(self):
        path = self.file_path()
        QMessageBox.information(self.ui, "Prompts", f"No prompts were found in {path.name if path else 'this file'}.")

    def use_its_prompts(self):
        """Fill in Positive, Negative and Settings from the selected file, and keep its workflow. What is there already
        is asked about; what the file doesn't have is left as it is."""
        positive, negative, rows, graphs = self.stored()
        if not (positive or negative or rows or graphs):
            self.none_found()
            return
        self.finish_cell()
        changes = [(box, text) for box, text in zip(self.boxes[1:], (positive, negative))
                   if text and text != box.toPlainText().strip()]
        mine = self.prompt.settings
        new_rows = bool(rows) and rows != mine
        new_graphs = bool(graphs) and graphs != self.prompt.workflow()
        if not changes and not new_rows and not new_graphs:
            self.say("These are here already")
            return
        add = False
        if any(box.toPlainText().strip() for box, _text in changes) or new_rows and mine:
            answer = self.overwrite_dialog()
            if answer == "cancel":
                return
            add = answer == "add"
        if new_graphs and self.prompt.workflow_files():
            buttons = QMessageBox.StandardButton
            new_graphs = QMessageBox.question(
                self.ui, "Prompts", "This prompt already has a ComfyUI workflow. Replace it with the one in this file?\n\n"
                f"{self.file_path().name}", buttons.Yes | buttons.No, buttons.No) == buttons.Yes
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
        if new_graphs:
            try:
                self.prompt.save_workflow(graphs)
            except OSError as exc:
                QMessageBox.warning(self.ui, "Prompts", f"The workflow could not be saved:\n{self.prompt.folder}\n\n{exc}")
                new_graphs = False
        self.show_buttons()
        self.save_now()
        if changes or new_rows or new_graphs:
            self.say(f"Took {'the prompts' if changes else 'the settings' if new_rows else 'the workflow'} "
                     f"from {self.file_path().name[:40]}")

    # ----- its ComfyUI workflow
    def workflow_menu(self):
        menu = QMenu(self.ui)
        menu.setToolTipsVisible(True)
        save = menu.addAction("Save as file…")
        save.setToolTip("A .json file: drag it into ComfyUI to open the workflow. Its texts are those it was made with")
        save.triggered.connect(self.export_workflow)
        menu.addAction("Show in folder").triggered.connect(
            lambda: show_in_folder(self.prompt.workflow_files()[0]))
        menu.addAction("Remove…").triggered.connect(self.remove_workflow)
        self.show_menu(menu)

    def export_workflow(self):
        """Save the workflow as ComfyUI does it: as drawn, or else as it ran, which ComfyUI opens too."""
        graphs = self.prompt.workflow()
        if not graphs:
            QMessageBox.warning(self.ui, "Workflow", "The workflow kept with this prompt is damaged and can't be read.")
            return
        name = "".join(" " if letter in '<>:"/\\|?*' or ord(letter) < 32 else letter for letter in self.prompt.name())
        start = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation),
                     f"{name[:60].strip(' .') or 'workflow'}.json")
        chosen, _kind = QFileDialog.getSaveFileName(self.ui, "Save the workflow", str(start), "ComfyUI workflow (*.json)")
        if not chosen:
            return
        try:
            Path(chosen).write_text(json.dumps(graphs.get("workflow") or graphs["prompt"], ensure_ascii=False),
                                    encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self.ui, "Workflow", f"The workflow could not be saved:\n{chosen}\n\n{exc}")
        else:
            self.say(f"Saved {Path(chosen).name[:50]}")

    def remove_workflow(self):
        files = self.prompt.workflow_files()
        bin_there = gallery.system_trash_usable(self.prompt.folder)
        question = ("Move this prompt's ComfyUI workflow to the " + TRASH_NAME + "?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so this prompt's ComfyUI workflow will be deleted for good. Delete it?")
        question += "\n\nThe prompt stays, with its text, settings and files."
        if QMessageBox.question(self.ui, "Remove the workflow", question) != QMessageBox.StandardButton.Yes:
            return
        try:
            for path in files:
                trash_file(path) if bin_there else path.unlink()
        except OSError as exc:
            QMessageBox.warning(self.ui, "Remove the workflow", f"{path.name}: {exc}")
        self.show_buttons()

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
        self.comfy.timer.stop()
        self.comfy.stop()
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
