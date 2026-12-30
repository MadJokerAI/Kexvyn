"""The storyboard window: one storyboard, opened from the Storyboard page (storyboards_page.py).

Top left the selected scene's image, large, with all its images below it: a click chooses the one to use. Play shows the scenes
one after another, each for its planned length. On the right what
happens in the scene, its prompt, length and notes. At the bottom the scenes in order: drag a card to change it (SceneDrag).
The layout is storyboard_window.ui.

The page and this window share the same Storyboard, so what one of them saves never undoes what the other did. Typing is
saved after a short pause, as on the page.
"""
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QLocale, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QListView, QListWidgetItem, QMessageBox

from . import images, theme
from .audio_page import length_text
from .gallery import IMAGE_EXTS, TRASH_NAME, is_image, system_trash_usable, trash_file, untrash_file
from .projects import find_moved
from .projects_page import SAVE_PAUSE, card_picture
from .storyboards import Scene
from .widgets import copy_text, flash_saved, load_ui

FILTER = f"Images ({' '.join('*' + ending for ending in IMAGE_EXTS)})"
CHOICE = QSize(112, 63)  # the scene's images below the large one
CARD = QSize(160, 90)  # the images on the scenes' cards
CHOSEN = {"colour": "#4ade80", "size": 3}  # the green frame around the image that is used
NO_FRAME = {"colour": "#000000", "size": 0}


def seconds_text(seconds):
    """5 s, or 5.5 s with the computer's own decimal sign, as the Length box writes it."""
    return QLocale().toString(float(seconds), "g", 6) + " s"


class SceneDrag(QObject):
    """Drags the cards of a one-row list into another order. Qt's own dragging can't show where a card will land in a list
    with the picture above the text, so this does it: a blue line shows the place, near an edge the row scrolls, and Esc
    stops it. moved: called with the card's row and the row it gets."""
    EDGE = 40  # pixels from the left and right side where the row scrolls

    def __init__(self, view, moved):
        super().__init__(view)
        self.view, self.moved = view, moved
        self.row = None  # the card the mouse was pressed on
        self.pressed = self.at = None  # where that was, and where the mouse is
        self.dragging = False
        self.line = QFrame(view.viewport())
        self.line.setStyleSheet("background: #3b82f6;")
        self.line.hide()
        self.timer = QTimer(self, interval=20)  # scrolls while the mouse is held still near an edge
        self.timer.timeout.connect(self.scroll)
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)

    def gap(self):
        """Between which cards the mouse is: 0 is before the first."""
        return sum(self.view.visualItemRect(self.view.item(row)).center().x() < self.at.x() for row in range(self.view.count()))

    def show_line(self):
        gap = self.gap()
        self.line.setVisible(gap not in (self.row, self.row + 1))  # there it would stay where it is
        card = self.view.visualItemRect(self.view.item(min(gap, self.view.count() - 1)))
        x = card.left() if gap < self.view.count() else card.right()
        self.line.setGeometry(min(max(x - 1, 0), self.view.viewport().width() - 3), card.top(), 3, card.height())
        self.line.raise_()

    def scroll(self):
        bar, width = self.view.horizontalScrollBar(), self.view.viewport().width()
        step = -12 if self.at.x() < self.EDGE else 12 if self.at.x() > width - self.EDGE else 0
        if step:
            bar.setValue(bar.value() + step)
            self.show_line()

    def stop(self):
        self.row, self.dragging = None, False
        self.timer.stop()
        self.line.hide()
        self.view.viewport().unsetCursor()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.view:
            if self.dragging and kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.stop()
                return True
            return False
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.pressed = event.position().toPoint()
            row = self.view.indexAt(self.pressed).row()
            self.row = row if row >= 0 else None
        elif kind == QEvent.Type.MouseMove and self.row is not None:
            self.at = event.position().toPoint()
            if not self.dragging and (self.at - self.pressed).manhattanLength() >= QApplication.startDragDistance():
                self.dragging = True
                self.view.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                self.timer.start()
            if self.dragging:
                self.show_line()
            return True  # else the list selects each card the mouse passes
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            row, dragging = self.row, self.dragging
            if dragging:
                self.at = event.position().toPoint()
                gap = self.gap()
            self.stop()
            if dragging and gap not in (row, row + 1):
                end = gap - 1 if gap > row else gap  # the card itself leaves a gap
                QTimer.singleShot(0, self, lambda: self.moved(row, end))  # when the list is done with the click
        return False


class BoardWindow(QObject):
    def __init__(self, page, board, place=""):
        """place: the size and place the window had last, as Qt writes it down."""
        super().__init__(page)
        self.page, self.board = page, board
        # no parent, as the viewer: a window with a parent always stays in front of it
        self.ui = ui = load_ui("storyboard_window.ui")
        main = page.ui.window()
        ui.setWindowIcon(main.windowIcon())
        ui.setProperty("darkStyleSheet", f"{main.property('darkStyleSheet') or ''}\n{ui.property('darkStyleSheet')}")
        theme.restyle(ui)  # Kexvyn's own look, and then this window's
        self.scene = None  # the selected one
        self.picture = QPixmap()  # its chosen image, as large as it is
        self.save_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.save_timer.timeout.connect(self.save)
        self.play_timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)  # one scene's time
        self.play_timer.timeout.connect(self.scene_played)
        self.left = None  # paused: how many milliseconds of the scene are left
        for view, size in ((ui.sceneImagesList, CHOICE), (ui.scenesList, CARD)):
            view.setViewMode(QListView.ViewMode.IconMode)
            view.setFlow(QListView.Flow.LeftToRight)
            view.setWrapping(False)  # one row that scrolls sideways
            view.setMovement(QListView.Movement.Static)
            view.setIconSize(size)
        for box in (ui.sceneDescriptionEdit, ui.scenePromptEdit, ui.sceneNotesEdit):
            box.setAcceptDrops(False)  # images dropped there go into the scene, not as text into the box
            box.setTabChangesFocus(True)
            box.textChanged.connect(self.typed)
        ui.sceneLengthSpin.valueChanged.connect(self.length_changed)
        ui.scenesList.currentRowChanged.connect(lambda _row: self.show_scene())
        ui.sceneImagesList.currentRowChanged.connect(self.choose)
        ui.addSceneButton.clicked.connect(self.add_scene)
        ui.addImagesButton.clicked.connect(self.pick_images)
        ui.findImagesButton.clicked.connect(self.find_images)
        ui.deleteSceneButton.clicked.connect(self.delete_scene)
        ui.undoSceneButton.clicked.connect(self.undo)
        ui.playScenesButton.clicked.connect(self.play_or_pause)
        ui.previousSceneButton.clicked.connect(lambda: self.step(-1))
        ui.nextSceneButton.clicked.connect(lambda: self.step(1))
        QShortcut(QKeySequence(Qt.Key.Key_Space), ui.scenesList, self.play_or_pause, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), ui.scenesList, self.delete_scene, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo,  # a text box keeps its own Undo
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.steps = page.steps.setdefault(str(board.folder), [])  # what Undo takes back, the last one first
        self.drag = SceneDrag(ui.scenesList, self.move_scene)
        ui.copyScenePromptButton.clicked.connect(self.copy_prompt)
        ui.copySceneImageButton.clicked.connect(self.copy_image)
        ui.setAcceptDrops(True)
        ui.installEventFilter(self)
        ui.sceneView.installEventFilter(self)  # drawn again in another size
        self.show_title()
        self.fill_scenes()
        ui.scenesList.setFocus()  # so its keys work at once
        if place:
            ui.restoreGeometry(QByteArray.fromBase64(place.encode()))

    def show(self):
        """Open it, or bring it to the front."""
        self.ui.setWindowState(self.ui.windowState() & ~Qt.WindowState.WindowMinimized)
        self.ui.show()
        self.ui.raise_()
        self.ui.activateWindow()

    def show_title(self):
        self.ui.setWindowTitle(f"{self.board.name()} - Storyboard")

    # ----- the scenes, along the bottom
    def fill_scenes(self, row=0):
        """Show every scene, with this one selected."""
        self.pause()
        view = self.ui.scenesList
        scrolled = view.horizontalScrollBar().value()
        view.blockSignals(True)
        view.clear()
        for number in range(len(self.board.scenes)):
            view.addItem(QListWidgetItem())
            self.draw_scene(number)
        view.setCurrentRow(min(row, view.count() - 1))
        view.blockSignals(False)
        view.doItemsLayout()  # now, so it can be scrolled to where it was
        view.horizontalScrollBar().setValue(scrolled)
        if view.currentItem():
            view.scrollToItem(view.currentItem())
        self.show_total()
        self.show_undo()
        self.show_scene()

    def draw_scene(self, row):
        """The card of one scene: its image, length, description and how many images it has."""
        scene, item = self.board.scenes[row], self.ui.scenesList.item(row)
        picture = scene.picture()
        item.setIcon(card_picture(self.board.small(picture) if picture else "", CARD, NO_FRAME, self.ui.devicePixelRatioF()))
        self.write_scene(row)

    def write_scene(self, row):
        """Only the words on its card."""
        scene, item = self.board.scenes[row], self.ui.scenesList.item(row)
        about = " ".join(scene.description.split())
        number = len(scene.pictures)
        short = self.ui.scenesList.fontMetrics().elidedText(about, Qt.TextElideMode.ElideRight, CARD.width() - 6)
        item.setText(f"Scene {row + 1} · {seconds_text(scene.seconds)}\n{short or ' '}\n"
                     f"{number} image{'' if number == 1 else 's'}")
        item.setToolTip(scene.description)
        self.show_total()

    def redraw(self):
        """Dark or light mode was chosen: the pictures' empty parts take its colours too."""
        for row in range(len(self.board.scenes)):
            self.draw_scene(row)
        self.draw_images()

    def show_total(self):
        number = len(self.board.scenes)
        self.ui.boardTotalLabel.setText(f"{number} scene{'' if number == 1 else 's'} · {length_text(self.board.seconds())}")

    def add_scene(self):
        self.board.scenes.append(Scene())
        self.changed()
        self.fill_scenes(len(self.board.scenes) - 1)
        self.ui.scenesList.scrollToItem(self.ui.scenesList.currentItem())
        self.ui.sceneDescriptionEdit.setFocus()

    def move_scene(self, start, end):
        """A card was dragged to another place."""
        self.board.move_scene(start, end)
        self.steps.append(("order", start, end))
        self.fill_scenes(end)
        self.save()

    def delete_scene(self):
        """Take the selected scene out. The storyboard's own copies of its images go to the Recycle Bin; the user's own files
        are never touched."""
        row, board = self.ui.scenesList.currentRow(), self.board
        if row < 0:
            return
        bin_there = system_trash_usable(board.folder)
        if board.copies and self.scene.pictures and not bin_there and QMessageBox.question(
                self.ui, "Delete scene", f"This drive has no {TRASH_NAME}, so the storyboard's own copies of this scene's images "
                "will be deleted for good. Delete the scene?\n\nYour own images are not touched.") != QMessageBox.StandardButton.Yes:
            return
        files = list(board.files)
        scene, own = board.remove_scene(row)
        self.save_timer.stop()
        if not self.page.write(board, self.ui):  # not saved, so nothing is deleted
            board.scenes.insert(row, scene)
            board.files = files
            return
        places, failed = {}, []  # copy -> where it is in the Recycle Bin, or None when it is still in the folder
        for name in own:
            try:
                if bin_there:
                    places[name] = trash_file(board.path(name))
                else:
                    board.path(name).unlink()
            except OSError as exc:
                places[name] = None
                failed.append(f"{name}: {exc}")
        if bin_there or not own:
            self.steps.append(("delete", row, scene, places))
        self.fill_scenes(row)
        self.page.refresh(board)
        if failed:
            QMessageBox.warning(self.ui, "Delete scene", "The scene is deleted, but these copies are still in the storyboard's "
                                "folder:\n\n" + "\n".join(failed))

    def undo(self):
        """Take back the last move or deletion; again for the one before it."""
        if not self.steps:
            return
        kind, row, *rest = self.steps.pop()
        if kind == "order":
            self.board.move_scene(rest[0], row)
        else:
            row, failed = self.put_back(row, *rest)
            if failed:
                QMessageBox.warning(self.ui, "Undo", "The scene is back, but not these images:\n\n" + "\n".join(failed))
        self.fill_scenes(row)
        self.save()

    def put_back(self, row, scene, places):
        """A deleted scene, with its copies out of the Recycle Bin. Gives back its place, and what could not be put back."""
        board, failed = self.board, []
        for name, where in places.items():
            back = name
            if where is not None:
                try:
                    back = Path(untrash_file(where, str(board.path(name)))).name  # another name when that one is taken now
                except (OSError, ValueError) as exc:
                    failed.append(f"{name}: {exc}")
                    continue
            board.files.append(back)
            for picture in scene.pictures:
                if picture.file == name:
                    picture.file = back
        row = min(row, len(board.scenes))
        board.scenes.insert(row, scene)
        return row, failed

    def show_undo(self):
        button = self.ui.undoSceneButton
        button.setEnabled(bool(self.steps))
        button.setToolTip("Nothing to undo" if not self.steps else
                          "Put the scene back where it was (Ctrl+Z)" if self.steps[-1][0] == "order" else
                          "Put the deleted scene back (Ctrl+Z)")

    # ----- the selected scene
    def show_scene(self):
        ui, row = self.ui, self.ui.scenesList.currentRow()
        self.scene = scene = self.board.scenes[row] if row >= 0 else None
        boxes = ((ui.sceneDescriptionEdit, "description"), (ui.scenePromptEdit, "prompt"), (ui.sceneNotesEdit, "notes"))
        for box, name in boxes:
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(getattr(scene, name) if scene else "")
            box.blockSignals(False)
        ui.sceneLengthSpin.blockSignals(True)
        ui.sceneLengthSpin.setValue(scene.seconds if scene else 0)
        ui.sceneLengthSpin.blockSignals(False)
        ui.sceneTitleLabel.setText(f"Scene {row + 1}" if scene else "No scene selected")
        for part in (*(box for box, _name in boxes), ui.sceneLengthSpin, ui.deleteSceneButton):
            part.setEnabled(scene is not None)
        self.fill_images()
        self.left = None  # another scene: its whole length
        if self.play_timer.isActive():  # its row was changed while playing: go on from here
            self.start()
        self.show_play()

    # ----- Play
    def play_or_pause(self):
        """Show the scenes in order from the selected one, or from the first when the last one is selected."""
        if self.play_timer.isActive():
            self.pause()
        elif self.scene is not None:
            if self.left is None and self.ui.scenesList.currentRow() == len(self.board.scenes) - 1:
                self.ui.scenesList.setCurrentRow(0)
            self.start()

    def start(self):
        """Show the selected scene for its length, or for what was left of it when it was paused."""
        self.play_timer.start(round(self.scene.seconds * 1000) if self.left is None else self.left)
        self.left = None
        self.show_play()

    def pause(self):
        """Also when something is changed: else the scene would change under what the user is typing."""
        if self.play_timer.isActive():
            self.left = self.play_timer.remainingTime()
            self.play_timer.stop()
            self.show_play()

    def scene_played(self):
        """Its time is up: the next one, or the end."""
        row = self.ui.scenesList.currentRow() + 1
        if row < len(self.board.scenes):
            self.ui.scenesList.setCurrentRow(row)
            self.start()
        else:
            self.show_play()

    def step(self, by):
        """Previous and Next."""
        row = self.ui.scenesList.currentRow() + by
        if 0 <= row < len(self.board.scenes):
            self.ui.scenesList.setCurrentRow(row)

    def show_play(self):
        ui, row, number = self.ui, self.ui.scenesList.currentRow(), len(self.board.scenes)
        ui.playScenesButton.setText("Pause" if self.play_timer.isActive() else "Play")
        ui.playScenesButton.setEnabled(number > 0)
        ui.previousSceneButton.setEnabled(row > 0)
        ui.nextSceneButton.setEnabled(0 <= row < number - 1)
        ui.scenePlaceLabel.setText(f"Scene {row + 1} of {number}" if row >= 0 else "")

    def length_changed(self, seconds):
        if self.scene is not None:
            self.pause()
            self.left = None  # Play gives it its new length
            self.scene.seconds = seconds
            self.write_scene(self.ui.scenesList.currentRow())
            self.changed()

    def typed(self):
        """The user typed something on the right."""
        if self.scene is None:
            return
        ui, scene = self.ui, self.scene
        scene.description = ui.sceneDescriptionEdit.toPlainText()
        scene.prompt = ui.scenePromptEdit.toPlainText()
        scene.notes = ui.sceneNotesEdit.toPlainText()
        self.write_scene(ui.scenesList.currentRow())
        self.show_buttons()
        self.changed()

    # ----- its images
    def fill_images(self):
        view, scene = self.ui.sceneImagesList, self.scene
        view.blockSignals(True)
        view.clear()
        for picture in scene.pictures if scene else ():
            item = QListWidgetItem()
            # its size is told here: the list may place it before its picture is drawn, and then they would lie in a pile
            item.setSizeHint(CHOICE + QSize(14, 13))
            path = self.board.file(picture)
            item.setToolTip(path.name if path.is_file() else f"{path}\nIt is no longer there")
            view.addItem(item)
        view.setCurrentRow(scene.chosen if scene and scene.pictures else -1)
        view.blockSignals(False)
        self.draw_images()

    def draw_images(self):
        """The small ones, with the green frame around the chosen one, and that one large."""
        view, scene = self.ui.sceneImagesList, self.scene
        for row, picture in enumerate(scene.pictures if scene else ()):
            view.item(row).setIcon(card_picture(self.board.small(picture), CHOICE, CHOSEN if row == scene.chosen else NO_FRAME,
                                                self.ui.devicePixelRatioF()))
        view.setVisible(bool(scene and scene.pictures))
        chosen = scene.picture() if scene else None
        self.picture = QPixmap()
        if chosen:
            whole = images.read(self.board.file(chosen))
            self.picture = QPixmap.fromImage(whole) if not whole.isNull() else QPixmap(str(self.board.small(chosen)))
        gone = [picture for picture in scene.pictures if not self.board.file(picture).is_file()] if scene else []
        text = ""
        if any(picture is chosen for picture in gone):
            text = f"{self.board.file(chosen).name} was moved or deleted. This is its small picture."
        elif gone:
            text = f"{len(gone)} of this scene's images {'was' if len(gone) == 1 else 'were'} moved or deleted."
        self.ui.imageGoneLabel.setText(text)
        self.ui.imageGoneLabel.setVisible(bool(gone))
        self.ui.findImagesButton.setVisible(bool(gone) and not self.board.copies)
        self.draw_view()
        self.show_buttons()

    def draw_view(self):
        """The large image, as large as there is room for but never larger than it is."""
        view, ratio = self.ui.sceneView, self.ui.devicePixelRatioF()
        if self.picture.isNull():
            view.setText("No scenes yet. Click + Scene to plan the first one, or drop images here" if self.scene is None else
                         "The image can't be shown" if self.scene.pictures else
                         "No images in this scene yet. Click + Images, or drop some here")
            return
        room = view.size() * ratio
        shown = self.picture
        if shown.width() > room.width() or shown.height() > room.height():
            shown = shown.scaled(room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        shown.setDevicePixelRatio(ratio)
        view.setPixmap(shown)

    def choose(self, row):
        """This image is the one to use."""
        if self.scene is None or not 0 <= row < len(self.scene.pictures) or row == self.scene.chosen:
            return
        self.scene.chosen = row
        self.draw_images()
        self.draw_scene(self.ui.scenesList.currentRow())
        self.changed()

    def pick_images(self):
        self.pause()  # so they go into the scene that is shown now
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add images to the scene", "", FILTER)
        if paths:
            self.add_images(paths)

    def add_images(self, paths):
        """Add images (picked or dropped) to the selected scene, or to a first one. Other files are skipped."""
        self.pause()
        usable = [path for path in paths if is_image(path) and Path(path).is_file()]
        skipped, failed = len(paths) - len(usable), []
        if usable:
            if self.scene is None:
                self.add_scene()
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # large ones take a moment
            try:
                for path in usable:
                    try:
                        self.board.add_picture(self.scene, path)
                    except OSError as exc:
                        failed.append(f"{Path(path).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
            self.fill_images()
            images_list = self.ui.sceneImagesList
            images_list.scrollToItem(images_list.item(images_list.count() - 1))  # the new ones
            self.draw_scene(self.ui.scenesList.currentRow())
            self.save()  # at once: the copies are in the folder already
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped: only images can be added here."]
                     if skipped else []) + failed
            QMessageBox.information(self.ui, "Storyboard", "\n".join(lines))

    def find_images(self):
        """Linked images were moved: look for all that this storyboard misses in the folder the user chooses."""
        self.pause()
        missing = self.board.missing()
        if not missing:  # they are back where they were
            self.fill_images()
            return
        old = Path(missing[0]).parent
        near = next((folder for folder in (old, *old.parents) if folder.is_dir()), "")
        folder = QFileDialog.getExistingDirectory(self.ui, "Where are the images now?", str(near))
        if not folder:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # a large folder takes up to some seconds
        try:
            found = find_moved(missing, folder)
        finally:
            QApplication.restoreOverrideCursor()
        if found:
            self.board.relink(found)
            self.save()
            self.fill_images()
        if len(found) < len(missing):
            names = [Path(path).name for path in missing if path not in found]
            more = f"\nand {len(names) - 10} more" if len(names) > 10 else ""
            QMessageBox.information(self.ui, "Find moved images", f"Found {len(found)} of {len(missing)} in\n{folder}\n\nNot found, "
                                    "or more than one with the same name:\n" + "\n".join(names[:10]) + more)

    # ----- the buttons on the right
    def show_buttons(self):
        scene = self.scene
        self.ui.copyScenePromptButton.setEnabled(bool(scene and scene.prompt.strip()))
        self.ui.copySceneImageButton.setEnabled(not self.picture.isNull())

    def copy_prompt(self):
        copy_text(self.scene.prompt)
        flash_saved(self.ui.copyScenePromptButton)

    def copy_image(self):
        """The chosen image itself, to paste in another program."""
        QGuiApplication.clipboard().setImage(self.picture.toImage())
        flash_saved(self.ui.copySceneImageButton)

    # ----- saving
    def changed(self):
        self.pause()
        self.board.changed = time.time()
        self.save_timer.start()  # again with every key, so it saves in the first pause

    def save(self):
        self.save_timer.stop()
        if self.page.write(self.board, self.ui):
            self.page.refresh(self.board)

    def save_now(self):
        """What was changed in the last moment."""
        if self.save_timer.isActive():
            self.save()

    # ----- the window
    def place(self):
        return self.ui.saveGeometry().toBase64().toStdString()

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.ui.sceneView:
            if kind == QEvent.Type.Resize:
                self.draw_view()
            return False
        if kind == QEvent.Type.Close:
            self.pause()
            self.save_now()
            self.page.window_closed(self)
        elif kind in (QEvent.Type.DragEnter, QEvent.Type.Drop):
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths:
                event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
                event.accept()
                if kind == QEvent.Type.Drop:  # not inside the drop itself: it would freeze the program they came from
                    QTimer.singleShot(0, self.ui, lambda: self.add_images(paths))
                return True
        return False
