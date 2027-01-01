"""The Storyboard page: the categories, the storyboards as cards, and the details of the selected one: its name, its
scenes in order, and notes.

How storyboards are kept is in storyboards.py. As on the Audio page, typing is saved after a short pause.
"""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QSize, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QListWidgetItem, QMenu, QMessageBox

from . import category_list, dividers, gallery, highlight, menus, storyboards
from .add_window import StoryboardWindow
from .audio_page import length_text
from .card_row import CardRow
from .category_list import CategoryList
from .find import FindBar
from .gallery import NO_CATEGORY, TRASH_NAME, is_video, seconds_of, system_trash_usable, trash_file, untrash_file
from .gallery_page import show_in_folder
from .projects import copy_name
from .projects_page import SAVE_PAUSE, SIZES, TIP_NOTES, card_picture
from .storyboard_window import DOTS, BoardWindow, SceneDrag, scene_name
from .widgets import FloatingMessage, load_ui, over

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the cards: the storyboard's folder, as text
SCENE_PICTURE = QSize(80, 45)  # in the list of scenes on the right


def scenes_text(board):
    number = len(board.scenes)
    return f"{number} scene{'' if number == 1 else 's'}"


def kind_text(board):
    return "own copies" if board.copies else "linked files"


def card_tip(board):
    tip = f"{board.name()}\n" + ("It has copies of its images, so your own can be moved or deleted" if board.copies else
                                 "It uses your own images where they are")
    text = board.text.strip()
    return tip + (f"\n\n{text[:TIP_NOTES]}{'…' if len(text) > TIP_NOTES else ''}" if text else "")


class StoryboardsPage(CategoryList, QObject):
    NOUN, TITLE, CARDS = "storyboard", "Storyboard", "storyboardsList"

    changed = Signal()  # something worth remembering: the folder, the size of the cards

    def __init__(self, parent_ui):
        super().__init__(parent_ui)
        self.ui = ui = load_ui("storyboards_page.ui", parent_ui)
        self.chosen = ""  # the storyboards' folder; "" until the user has chosen one
        self.boards = []  # every storyboard in it, the most recently changed first
        self.noted = None  # the one whose name and notes are in the boxes
        self.typed = False  # something in the notes is not saved yet
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.windows = {}  # the open storyboard windows: folder as text -> its window (storyboard_window.py)
        self.open_in_viewer = None  # the Feed's open_kept(), set by app.py
        self.let_go = lambda _path: True  # takes files off the other pages' lists before they are removed. Set by app.py
        self.send_to_merge = None  # puts clips on the Merge / Edit list: app.py's clips_to_merge()
        self.close_viewer = lambda: True  # the Feed's close_kept_viewer(): before files are removed
        self.gallery_place = lambda path: None  # a file -> (gallery folder, item) when it is in the Gallery. Set by app.py
        self.show_in_gallery = lambda root, item: None  # set by app.py
        self.window_place = ""  # the size and place the last one had
        self.shown_prompt = "prompt"  # which of a scene's prompts the windows show: this one (the clip's) or "image_prompt"
        self.undo_seconds = lambda: 10  # how long Undo is shown: the one chosen in Settings, set by app.py
        self.notes_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.notes_timer.timeout.connect(self.save_notes)
        ui.storyboardNotesEdit.textChanged.connect(self.notes_typed)
        for box in (ui.storyboardNotesEdit, ui.storyboardNameEdit):
            box.setAcceptDrops(False)  # a dropped file would be put in as text
        cards = ui.storyboardsList
        cards.setViewMode(QListView.ViewMode.IconMode)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setMovement(QListView.Movement.Static)
        cards.setWordWrap(False)
        # Sort, the sizes and the spacing. + Storyboard is in the same row
        self.row = CardRow(ui, "storyboards", cards, ui.storyboardsCard, SIZES, 16 / 9, (ui.newStoryboardButton,))
        self.row.ordered.connect(self.fill)
        self.row.redraw.connect(self.draw_cards)
        self.row.changed.connect(self.changed)
        self.set_up_categories(ui.storyboardCategoriesTree, ui.newStoryboardCategoryButton,
                               ui.newStoryboardSubcategoryButton, ui.renameStoryboardCategoryButton,
                               ui.deleteStoryboardCategoryButton)
        self.find = FindBar(ui, "storyboard", self)  # the search row, as in the Gallery
        self.find.changed.connect(self.search)
        self.find.stepped.connect(lambda direction: dividers.step(cards, direction))
        ui.storyboardsSplitter.setStretchFactor(0, 0)  # a wider window leaves the categories' width alone
        ui.storyboardsSplitter.setStretchFactor(1, 1)
        ui.storyboardsSplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        self.widths = ""  # where the divider was left, as Qt writes it down
        cards.currentItemChanged.connect(lambda *_: self.show_details())
        cards.itemDoubleClicked.connect(lambda _card: self.open())
        cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        cards.customContextMenuRequested.connect(self.card_menu)
        ui.storyboardOpenButton.clicked.connect(self.open)
        ui.storyboardDuplicateButton.clicked.connect(self.duplicate)
        ui.storyboardScenesList.setIconSize(SCENE_PICTURE)
        ui.storyboardScenesList.itemDoubleClicked.connect(lambda item: self.open_scene(ui.storyboardScenesList.row(item)))
        self.drag = SceneDrag(ui.storyboardScenesList, self.move_scene, down=True)
        ui.newStoryboardButton.clicked.connect(self.new_storyboard)
        ui.storyboardNameEdit.editingFinished.connect(self.save_name)  # Enter, or a click somewhere else
        ui.storyboardFolderButton.clicked.connect(self.show_folder)
        ui.storyboardDeleteButton.clicked.connect(self.delete)
        ui.storyboardUndoButton.clicked.connect(self.undo_delete)
        for key, action in ((QKeySequence.StandardKey.New, self.new_storyboard),
                            (QKeySequence.StandardKey.Undo, self.undo_delete)):  # a text box keeps its own Undo
            QShortcut(key, ui, action, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        for key, action in ((Qt.Key.Key_Return, self.open), (Qt.Key.Key_F2, self.rename), (Qt.Key.Key_Delete, self.delete)):
            shortcut = QShortcut(QKeySequence(key), cards)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)  # not in the line above: PySide doesn't use it there
            shortcut.activated.connect(action)
        self.message = FloatingMessage(ui.storyboardsMessage, ui.storyboardsStatusLabel, ui.storyboardsCard)
        self.fill()

    # ----- where storyboards are kept
    def set_root(self, folder):
        self.save_notes()
        self.chosen = str(folder)
        self.view = self.view_before = None  # another folder has its own categories
        self.changed.emit()
        self.reload()

    def choose_folder(self, window=None):
        """Pick any folder. Returns True when one was picked."""
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where storyboards are saved", self.chosen)
        if not folder:
            return False
        self.set_root(storyboards.place_for(folder))
        return True

    def ask_where(self):
        """The first time: ask where storyboards are saved. True when there is a folder afterwards."""
        if self.chosen:
            return True
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        place = Path(documents) / storyboards.DOCUMENTS_FOLDER
        answer = self.where_dialog(place)
        if answer == "documents":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder()

    def where_dialog(self, place):
        """The question itself: "documents", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Storyboard", "Where should your storyboards be kept?",
                          parent=over(self.ui))
        box.setInformativeText(f"In Documents, they get a folder of their own:\n{place}\n\n"
                               "You can change it later in Settings, under Folders.")
        documents = box.addButton("In Documents", QMessageBox.ButtonRole.AcceptRole)
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # asked again the next time
        box.setDefaultButton(documents)
        box.exec()
        clicked = box.clickedButton()
        return "documents" if clicked is documents else "choose" if clicked is choose else "later"

    # ----- remembered between runs
    def save(self):
        splitter = self.ui.storyboardsSplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the width from last time is kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"storyboards_folder": self.chosen, "storyboards_split": self.widths,
                "storyboard_window": self.window_place, "storyboard_prompt": self.shown_prompt} | self.row.save()

    def restore(self, data):
        self.row.restore(data)
        split = data.get("storyboards_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.storyboardsSplitter.restoreState(QByteArray.fromBase64(split.encode()))
        if isinstance(data.get("storyboards_folder"), str):
            self.chosen = data["storyboards_folder"]
        if isinstance(data.get("storyboard_window"), str):
            self.window_place = data["storyboard_window"]
        if data.get("storyboard_prompt") in ("prompt", "image_prompt"):
            self.shown_prompt = data["storyboard_prompt"]

    # ----- the cards
    def say(self, text, undo=False):
        """A short message over the bottom of the cards. undo: with the Undo button, when there is something to put back,
        and for as long as chosen in Settings. Ctrl+Z works after that too."""
        undo = undo and bool(self.deleted)
        self.ui.storyboardUndoButton.setVisible(undo)
        self.message.show(text, self.undo_seconds() if undo else 5)

    def shown(self):
        """The page came into view: read the storyboards again. The very first time, ask where they go."""
        self.say("")
        self.reload()
        if not self.chosen:
            self.ask_where()

    def reload(self, keep=None):
        """Read the storyboards again. keep: the folder of the one to select, or else the one selected now."""
        self.save_notes()
        self.reread_items()
        self.fill(keep)

    def fill(self, keep=None):
        """Show the storyboards of the chosen category that fit the search."""
        cards = self.ui.storyboardsList
        keep = str(keep or (self.current().folder if self.current() else ""))
        self.fill_categories()
        shown = [board for board in self.boards if board.matches(self.words) and self.in_view(board)]
        shown = self.row.in_order(shown, lambda board: board.name(), lambda board: board.size())
        self.row.show_count(len(shown), "storyboard")
        self.row.started()
        cards.blockSignals(True)
        cards.clear()
        for name, group in self.divided(shown):
            dividers.add(cards, name)
            for board in group:
                item = QListWidgetItem()
                self.draw_card(item, board)
                item.setData(FOLDER_ROLE, str(board.folder))
                cards.addItem(item)
                if str(board.folder) == keep:
                    cards.setCurrentItem(item)
        if cards.currentItem() is None:
            dividers.select(cards, 0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        empty = self.ui.storyboardsEmptyLabel
        empty.setVisible(not shown)
        empty.setText("No storyboards yet. Click + Storyboard to plan your first video" if not self.boards else
                      "No storyboards found" if self.words else "No storyboards in this category")
        self.find.show_count(f"{len(shown)} found" if self.words else "", bool(shown))
        self.show_details()

    def draw_card(self, item, board):
        item.setIcon(card_picture(board.cover() or "", self.row.drawn, self.row.frame, self.ui.devicePixelRatioF()))
        self.name_card(item, board)

    def draw_cards(self):
        """The pictures again, in another size or with another line around them. The cards stay where they are."""
        self.row.started()
        by_folder = {str(board.folder): board for board in self.boards}
        for row in range(self.ui.storyboardsList.count()):
            item = self.ui.storyboardsList.item(row)
            if item.data(FOLDER_ROLE) in by_folder:
                self.draw_card(item, by_folder[item.data(FOLDER_ROLE)])

    def name_card(self, item, board):
        measure = self.ui.storyboardsList.fontMetrics()
        name = measure.elidedText(board.name(), Qt.TextElideMode.ElideRight, self.row.drawn.width() - 10)
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(board.changed))
        item.setText(f"{name}\n{when}\n{scenes_text(board)} · {length_text(board.seconds())}\n{kind_text(board)}")
        item.setToolTip(card_tip(board))

    def card_of(self, board):
        """Its card, or None when it isn't among those shown."""
        cards = self.ui.storyboardsList
        return next((cards.item(row) for row in range(cards.count())
                     if cards.item(row).data(FOLDER_ROLE) == str(board.folder)), None)

    def current(self):
        """The selected storyboard, or None."""
        item = self.ui.storyboardsList.currentItem()
        return item and next((board for board in self.boards if str(board.folder) == item.data(FOLDER_ROLE)), None)

    # ----- the details on the right
    def show_details(self):
        self.save_notes()  # of the one shown until now
        ui, board = self.ui, self.current()
        if board is None or board is not self.noted:
            ui.storyboardNameEdit.setText(board.title if board else "")
            ui.storyboardNameEdit.setCursorPosition(0)  # a long name shows its start
            self.show_scenes(board)
        self.noted = board
        ui.storyboardNameEdit.setPlaceholderText("Untitled" if board else "No storyboard selected")
        self.show_kind()
        box, text = ui.storyboardNotesEdit, board.text if board else ""
        if box.toPlainText() != text:  # or the cursor would jump while typing
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(text)
            box.blockSignals(False)
        for part in (ui.storyboardNameEdit, box, ui.storyboardOpenButton, ui.storyboardDuplicateButton,
                     ui.storyboardFolderButton, ui.storyboardDeleteButton):
            part.setEnabled(board is not None)
        highlight.boxes(self.words.split(), box)  # what is searched for

    def show_kind(self):
        """Under the name: its category, and whether it has copies."""
        board = self.noted
        where = " › ".join(filter(None, board.place)) or NO_CATEGORY if board else ""
        self.ui.storyboardKindLabel.setText(f"{where} · {kind_text(board)}" if board else "")

    def show_scenes(self, board):
        """Its scenes in order, each with its image and description."""
        ui, scenes = self.ui, board.scenes if board else []
        ui.storyboardScenesLabel.setText(f"Scenes ({len(scenes)})" if scenes else "Scenes")
        ui.storyboardScenesList.clear()
        for number, scene in enumerate(scenes, 1):
            picture = scene.face()
            text = " ".join(scene.description.split())
            item = QListWidgetItem(f"{number}. {text}")
            item.setIcon(card_picture(board.small(picture) if picture else "", SCENE_PICTURE, self.row.frame,
                                      ui.devicePixelRatioF(), DOTS.get(scene.status, ""), len(scene.pictures)))
            item.setToolTip(f"Scene {number}, {length_text(scene.seconds)}, {storyboards.STATUSES[scene.status]}\n{scene.description}".strip())
            ui.storyboardScenesList.addItem(item)

    def notes_typed(self):
        self.typed = True
        highlight.boxes(self.words.split(), self.ui.storyboardNotesEdit)
        self.notes_timer.start()  # again with every key, so it saves in the first pause

    def save_notes(self):
        """Save what was typed, the name too, if it isn't saved yet."""
        self.save_name()
        self.notes_timer.stop()
        if not self.typed:
            return
        self.typed = False
        board, text = self.noted, self.ui.storyboardNotesEdit.toPlainText()
        if board is None or text == board.text:
            return
        board.text, board.changed = text, time.time()
        if self.write(board) and self.card_of(board):
            self.name_card(self.card_of(board), board)

    def write(self, board, window=None):
        """Save it. False, and said why, when that fails. window: the one to say it over, or else Kexvyn's own."""
        try:
            board.save()
            return True
        except OSError as exc:
            QMessageBox.warning(window or over(self.ui), "Storyboard", f"It could not be saved:\n{board.folder}\n\n{exc}")
            return False

    def discard(self, board, own, title, what, window=None):
        """Something was taken out of a storyboard: save it, and move its own copies that aren't used now (own) to the
        Recycle Bin. The user's own files are never touched. Gives back None when nothing was done, because it could not be
        saved or the user said no, or else (copy -> where it is in the Recycle Bin, or None when it is still in the folder;
        whether Undo can bring it all back). window: the one to ask over, or else Kexvyn's own."""
        window, bin_there = window or over(self.ui), system_trash_usable(board.folder)
        if own and not bin_there and QMessageBox.question(
                window, title, f"This drive has no {TRASH_NAME}, so the storyboard's own copies of {what} will be deleted for "
                "good. Delete them?\n\nYour own files are not touched.") != QMessageBox.StandardButton.Yes:
            return None
        if own and not self.close_viewer():  # it has unsaved changes, and Cancel was picked
            return None
        for name in own:  # it may be on the Merge / Edit list, and open in the player there
            if not self.let_go(board.path(name)):
                QMessageBox.information(window, title, "Wait until saving has finished, and try again.")
                return None
        if not self.write(board, window):  # not saved, so nothing is deleted
            return None
        places, failed = {}, []
        for name in own:
            try:
                if bin_there:
                    places[name] = trash_file(board.path(name))
                else:
                    board.path(name).unlink()
            except OSError as exc:
                places[name] = None
                failed.append(f"{name}: {exc}")
        if failed:
            QMessageBox.warning(window, title, "It is taken out, but these copies are still in the storyboard's folder:\n\n"
                                + "\n".join(failed))
        return places, bin_there or not own

    def send_clips(self, board, window=None):
        """The finished clips of all scenes, in order, to the Merge / Edit list."""
        clips = board.clips()
        if not clips:
            QMessageBox.information(window or over(self.ui), "Storyboard",
                                    "The clips were moved or deleted. Use Find moved files in the storyboard's window.")
            return
        without = sum(scene.clip is None for scene in board.scenes)
        gone = len(board.scenes) - without - len(clips)
        notes = ([f"{without} scene{' has' if without == 1 else 's have'} no clip yet"] if without else []) + (
            [f"{gone} clip{' was' if gone == 1 else 's were'} moved or deleted"] if gone else [])
        self.send_to_merge(board.name(), clips, ". ".join(notes))

    def set_clip(self, board, scene, path, window=None):
        """Make this the scene's finished clip, or take its clip out (path None). A planned scene is generated then. The clip
        it had can be put back with Undo in the storyboard's window. False when nothing was changed."""
        new = None
        if path is not None:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # a large one takes a moment
            try:
                if not Path(path).is_file():
                    raise OSError("It is no longer there.")
                new = board.bring_in(path)
            except OSError as exc:
                QMessageBox.warning(window or over(self.ui), "Storyboard", f"The clip could not be added:\n\n{Path(path).name}: {exc}")
                return False
            finally:
                QApplication.restoreOverrideCursor()
        old, status, files = scene.clip, scene.status, list(board.files)
        scene.clip = new
        if new and status == storyboards.PLANNED:
            scene.status = storyboards.GENERATED
        done = self.discard(board, board.unlist([old]) if old else [], "Replace clip" if new else "Remove clip", "the clip", window)
        if done is None:  # as if nothing was done
            scene.clip, scene.status, board.files = old, status, files
            if new and new.file in files:
                board.files.remove(new.file)
                board.path(new.file).unlink(missing_ok=True)  # a copy made a moment ago
            return False
        places, can_undo = done
        if old and can_undo:
            board.steps.append(("clip", scene, old, places))
        self.received(board)
        return True

    def shut_down(self):
        """The program is closing: keep what was typed in the last moment."""
        self.save_notes()
        self.close_windows()

    # ----- the storyboard windows
    def open(self):
        """The selected storyboard in a window of its own, or the one that has it already."""
        self.save_notes()
        board = self.current()
        if board is None:
            return
        window = self.windows.get(str(board.folder))
        if window is None:
            window = self.windows[str(board.folder)] = BoardWindow(self, board, self.window_place)
        window.show()

    def open_scene(self, row):
        """The same, with this scene selected: double-clicked in the list on the right."""
        self.open()
        window = self.windows.get(str(self.current().folder))
        window.pause()  # a window that was playing would go on to the next scene
        window.ui.scenesList.setCurrentRow(row)

    def move_scene(self, start, end):
        """A scene was dragged to another place in the list on the right. Its window's Undo can take it back."""
        board = self.noted
        board.steps.append(("order", board.scenes[start], start))
        board.move_scene(start, end)
        window = self.windows.get(str(board.folder))
        if window is not None:
            window.fill_scenes(board.row_of(window.scene))  # the scene that was selected there stays selected
        if self.write(board):
            self.refresh(board)

    def window_closed(self, window):
        """Its last changes are saved."""
        self.window_place = window.place()
        self.windows.pop(str(window.board.folder), None)
        window.ui.deleteLater()
        window.deleteLater()
        self.changed.emit()

    def close_windows(self):
        for window in list(self.windows.values()):
            window.ui.close()

    def refresh(self, board):
        """Its window saved a change: show it on the card and on the right."""
        if self.card_of(board):
            self.draw_card(self.card_of(board), board)
        if board is self.noted:
            bar = self.ui.storyboardScenesList.verticalScrollBar()
            scrolled = bar.value()
            self.show_scenes(board)
            self.ui.storyboardScenesList.doItemsLayout()  # now, so it can be scrolled to where it was
            bar.setValue(scrolled)

    def received(self, board):
        """Another storyboard's window put something in this one, or took it back: show it, also in its own window."""
        window = self.windows.get(str(board.folder))
        if window is not None:
            window.fill_scenes(window.ui.scenesList.currentRow())
        self.refresh(board)

    # ----- Add to storyboard, in the Gallery's and the Feed's menus
    def fill_add_menu(self, menu, paths, say, find_files=None):
        """A menu for each storyboard, with New scene and its scenes, and New storyboard…. paths: the images, or clips: each
        is the finished clip of its own scene. say: shows a short message on the page the menu is on. find_files() gives
        the files once something is chosen, or [] to add nothing: the viewer may have to save an edited picture first."""
        find_files = find_files or (lambda: paths)

        def add(board, scene=None, each=False):
            if files := find_files():
                self.add_files(board, files, say, scene, each)
        if self.chosen and not self.boards:  # the page wasn't opened yet since Kexvyn started
            self.reread_items()
        several, clips = len(paths) > 1, is_video(paths[0])
        ways = ((f"{len(paths)} new scenes", True),) if several and clips else ((f"New scene with all {len(paths)}", False), (f"{len(paths)} new scenes", True)) if several else (("New scene", False),)
        for board in sorted(self.boards, key=lambda board: board.name().lower()):
            inside = menu.addMenu(board.name()[:60].replace("&", "&&"))
            inside.menuAction().setProperty("plain", True)  # a storyboard named View doesn't get that icon
            for text, each in ways:
                inside.addAction(text, lambda board=board, each=each: add(board, each=each))
            inside.addSeparator()
            for number, scene in enumerate(board.scenes if not (several and clips) else (), 1):
                inside.addAction(scene_name(number, scene), lambda board=board, scene=scene: add(board, scene)).setProperty("plain", True)
        menu.addSeparator()
        if several:
            inside = menu.addMenu("New storyboard")
            for text, each in ways:
                inside.addAction(text + "…", lambda each=each: self.add_to_new(find_files, say, each))
        else:
            menu.addAction("New storyboard…", lambda: self.add_to_new(find_files, say, False))

    def add_to_new(self, find_files, say, each):
        files = []

        def ready():
            files[:] = find_files()
            return bool(files)
        board = self.new_storyboard(ready)
        if board:
            self.add_files(board, files, say, each=each)

    def add_files(self, board, paths, say, scene=None, each=False):
        """Add these images to a scene, or to a new one at the end. each: a new scene for every image."""
        if is_video(paths[0]):
            self.add_clips(board, paths, say, scene)
            return
        before = [(own, list(own.pictures)) for own in board.scenes], list(board.files)
        added, failed = 0, []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # large ones take a moment
        try:
            for path in paths:
                target = storyboards.Scene() if scene is None else scene
                try:
                    if not Path(path).is_file():
                        raise OSError("It is no longer there.")
                    board.add_picture(target, path)
                except OSError as exc:
                    failed.append(f"{Path(path).name}: {exc}")
                    continue
                added += 1
                if scene is None:
                    board.scenes.append(target)
                    scene = None if each else target  # the next image goes into the same one
        finally:
            QApplication.restoreOverrideCursor()
        if added and not self.write(board):  # as if nothing was done
            for name in set(board.files) - set(before[1]):
                board.path(name).unlink(missing_ok=True)  # a copy made a moment ago
            board.scenes, board.files = [own for own, _pictures in before[0]], before[1]
            for own, pictures in before[0]:
                own.pictures = pictures
            return
        if added:
            self.received(board)
            say(f"Added {'the image' if added == 1 else f'{added} images'} to “{board.name()[:40]}”")
        if failed:
            QMessageBox.warning(over(self.ui), "Storyboard", "These images could not be added:\n\n" + "\n".join(failed[:10]))

    def add_clips(self, board, paths, say, scene=None):
        """Finished clips, each for a new scene as long as the clip. Or one for a scene that is there already."""
        added = 0
        if scene is not None and scene.clip and QMessageBox.question(
                over(self.ui), "Storyboard", f"This scene already has a clip:\n{board.file(scene.clip).name}\n\nReplace it?"
                ) != QMessageBox.StandardButton.Yes:
            return
        for path in paths:
            target = scene
            if scene is None:
                target = storyboards.Scene(seconds=min(3600.0, max(0.5, seconds_of(path) or storyboards.SECONDS)))
                board.scenes.append(target)
            if self.set_clip(board, target, path):
                added += 1
            elif scene is None:
                board.scenes.pop(board.row_of(target))
        if added:
            say(f"Added {'the clip' if added == 1 else f'{added} clips'} to “{board.name()[:40]}”")

    def picture_saved(self, board, scene, edited):
        """An edited copy from the viewer was saved in the storyboard's folder: add it to its scene."""
        try:
            if not any(own is board for own in self.boards) or board.row_of(scene) is None:
                raise OSError("Its scene is no longer there.")
            board.add_saved(scene, edited.name)
            board.save()
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "Storyboard", f"The picture was saved, but not added to its scene:\n{edited}\n\n{exc}")
            return
        self.received(board)

    # ----- the menu of a right-click
    def card_menu(self, place):
        """The menu of the storyboard under the mouse. Its rows do what the buttons and keys do."""
        ui, card = self.ui, dividers.card_at(self.ui.storyboardsList, place)
        if card is None:
            return
        ui.storyboardsList.setCurrentItem(card)
        menu = QMenu(ui)
        menu.addAction("Open", self.open)
        board = self.current()
        if any(scene.clip for scene in board.scenes):
            menu.addAction("Send clips to Merge / Edit", lambda: self.send_clips(board))
        menu.addSeparator()
        menu.addAction("Rename\tF2", self.rename)
        menu.addAction("Duplicate", self.duplicate)
        self.move_menu(menu)
        menu.addSeparator()
        menu.addAction("Show in folder", self.show_folder)
        menu.addSeparator()
        menu.addAction("Delete storyboard\tDel", self.delete).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    # ----- what the buttons do
    def new_storyboard(self, ready=None):
        """+ Storyboard: ask for its name, category and kind of images, and make it. Gives it back, or None. ready() is
        called after the questions, right before it is made: False makes none."""
        if not self.ask_where():
            return
        answer = self.ask_new()
        if answer is None or ready and not ready():
            return
        name, place, copies = answer
        try:
            board = storyboards.new_storyboard(self.chosen, name, copies, self.spelled(place))
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "Storyboard", f"It could not be made in\n{self.chosen}\n\n{exc}")
            return
        self.find.close()  # or the new one could be hidden by the search
        self.reread_items()
        if not self.in_view(board):
            self.view = self.view_before = board.place
        self.reload(board.folder)
        self.say(f"Made “{board.name()[:40]}”")
        return next((own for own in self.boards if own.folder == board.folder), None)

    def duplicate(self):
        """Another one like it, in the same category, to try something without changing this one."""
        self.save_notes()
        board = self.current()
        if board is None:
            return
        if str(board.folder) in self.windows:
            self.windows[str(board.folder)].save_now()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # many large images take a moment
        try:
            new = storyboards.duplicate(board, self.chosen, copy_name(board.name(), [b.name() for b in self.boards]))
        except OSError as exc:
            new, why = None, exc
        finally:
            QApplication.restoreOverrideCursor()
        if new is None:
            QMessageBox.warning(over(self.ui), "Storyboard", f"“{board.name()}” was not duplicated.\n\n{why}")
            return
        self.find.close()  # or the new one could be hidden by the search
        self.reload(new.folder)
        self.say(f"Made “{new.name()[:40]}”")

    def ask_new(self):
        """The window that asks: (name, place, copies), or None when it is cancelled. Tests answer it in its place."""
        return StoryboardWindow(QApplication.activeWindow() or over(self.ui), self.categories, self.view or ("", "", "")).ask()

    def spelled(self, place):
        """A category that is there already keeps its spelling, also when it was typed in another way."""
        return tuple(there or name for there, name in zip(self.there_now(place), place))

    def rename(self):
        """F2: type another name in the details."""
        if self.current():
            self.ui.storyboardNameEdit.setFocus()
            self.ui.storyboardNameEdit.selectAll()

    def save_name(self):
        """Give the shown storyboard the name in the box. Left empty, or not possible: the old one is back."""
        board, box = self.noted, self.ui.storyboardNameEdit
        name = box.text().strip()
        if board is None or name == board.title[:box.maxLength()].strip():  # an older, longer name is left alone
            return
        if name:
            before = board.title, board.changed
            board.title, board.changed = name, time.time()
            box.setText(name)  # first: a message takes the focus, which would try again
            if not self.write(board):
                board.title, board.changed = before
            if self.card_of(board):  # only its card: the list stays as it is
                self.name_card(self.card_of(board), board)
            if str(board.folder) in self.windows:
                self.windows[str(board.folder)].show_title()
        box.setText(board.title)

    def show_folder(self):
        if self.current():
            show_in_folder(self.current().folder / storyboards.STORYBOARD_FILE)

    def delete(self):
        board = self.current()
        if board is None:
            return
        self.save_notes()  # so it is whole when it is put back
        name, bin_there = board.name(), gallery.system_trash_usable(board.folder)
        question = (f"Move the storyboard “{name}” to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so the storyboard “{name}” will be deleted for good. Delete it?")
        question += ("\n\nIts own copies of the images go with it. " if board.files else "\n\n") + \
            "Your own images are not touched."
        if QMessageBox.question(self.ui, "Delete storyboard", question) != QMessageBox.StandardButton.Yes:
            return
        if str(board.folder) in self.windows:
            self.windows[str(board.folder)].ui.close()  # it saves first
        if not self.let_go(board.folder):  # its own clips may be on the Merge / Edit list
            self.say("Wait until saving has finished, and try again")
            return
        try:
            if bin_there:
                self.deleted.append((trash_file(board.folder), str(board.folder), name))
            else:
                shutil.rmtree(board.folder)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete storyboard", f"{name}: {exc}")
        else:
            self.noted = None
            self.say(f"Moved “{name[:40]}” to the {TRASH_NAME}" if bin_there else f"Deleted “{name[:40]}”", undo=bin_there)
        self.reload()

    def undo_delete(self):
        """Put the storyboard deleted last back; again for the one before it."""
        if not self.deleted or self.undo_category():
            return
        where, folder, name = self.deleted.pop()
        try:
            back = Path(untrash_file(where, folder))  # beside a newer one when that has its number by now
        except (OSError, ValueError) as exc:
            self.say("")
            QMessageBox.warning(self.ui, "Storyboard", f"“{name}” was not put back.\n\n{exc}")
            return
        here = back.parent == Path(self.chosen)
        self.say(f"Put “{name[:40]}” back" + ("" if here else f" in {back.parent}"), undo=True)  # for the one before it
        self.find.close()
        self.view = self.view_before = None  # All, so it is seen
        self.reload(back)

    # ----- categories: the tree itself is category_list.py
    def listed(self):
        return self.boards

    def category_root(self):
        return self.chosen

    def save_now(self):
        self.save_notes()

    def name_of(self, board):
        return board.name()

    def shown_item(self):
        return self.current()

    def search(self, text):
        self.save_notes()  # or words typed a moment ago would not be found
        super().search(text)

    def reread_items(self):
        """Read them from the disk. One that is open in a window stays the same Storyboard, with what was just typed in it.
        So does one that didn't change on the disk, with what Undo can take back in it."""
        for window in self.windows.values():
            window.save_now()
        found = storyboards.load_all(self.chosen) if self.chosen else []
        known = {board.folder: board for board in self.boards}
        self.boards = [self.windows[str(board.folder)].board if str(board.folder) in self.windows else
                       known[board.folder] if board.folder in known and known[board.folder].data() == board.data() else board
                       for board in found]
        self.categories = category_list.categories(self.chosen, self.boards) if self.chosen else {}

    def eventFilter(self, _watched, event):
        return self.card_over_tree(event)
