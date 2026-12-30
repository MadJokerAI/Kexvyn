"""The storyboard window: one storyboard, opened from the Storyboard page (storyboards_page.py).

Top left the selected scene's image, large, with all its images below it: a click chooses the one to use. On the right what
happens in the scene, its prompt, length and notes. At the bottom the scenes in order. The layout is storyboard_window.ui.

The page and this window share the same Storyboard, so what one of them saves never undoes what the other did. Typing is
saved after a short pause, as on the page.
"""
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QLocale, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QListWidgetItem, QMessageBox

from . import images, theme
from .audio_page import length_text
from .gallery import IMAGE_EXTS, is_image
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
        ui.copyScenePromptButton.clicked.connect(self.copy_prompt)
        ui.copySceneImageButton.clicked.connect(self.copy_image)
        ui.setAcceptDrops(True)
        ui.installEventFilter(self)
        ui.sceneView.installEventFilter(self)  # drawn again in another size
        self.show_title()
        self.fill_scenes()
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
        view = self.ui.scenesList
        view.blockSignals(True)
        view.clear()
        for number in range(len(self.board.scenes)):
            view.addItem(QListWidgetItem())
            self.draw_scene(number)
        view.setCurrentRow(min(row, view.count() - 1))
        view.blockSignals(False)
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
        for part in (*(box for box, _name in boxes), ui.sceneLengthSpin):
            part.setEnabled(scene is not None)
        self.fill_images()

    def length_changed(self, seconds):
        if self.scene is not None:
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
        gone = chosen is not None and not self.board.file(chosen).is_file()
        self.ui.imageGoneLabel.setVisible(gone)
        self.ui.imageGoneLabel.setText(f"{self.board.file(chosen).name} was moved or deleted. This is its small picture."
                                       if gone else "")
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
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add images to the scene", "", FILTER)
        if paths:
            self.add_images(paths)

    def add_images(self, paths):
        """Add images (picked or dropped) to the selected scene, or to a first one. Other files are skipped."""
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
