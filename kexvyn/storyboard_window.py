"""The storyboard window: one storyboard, opened from the Storyboard page (storyboards_page.py).

Top left the selected scene's image, large, with all its images below it: a click chooses the one to use. Play shows the scenes
one after another, each for its planned length. On the right what
happens in the scene, its prompt, length and notes, and the Clip button for the finished clip. At the bottom the scenes in order: drag a card to change it (SceneDrag).
A right-click on a scene or an image opens its menu. The layout is
storyboard_window.ui.

The page and this window share the same Storyboard, so what one of them saves never undoes what the other did. Typing is
saved after a short pause, as on the page.
"""
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QLocale, QObject, QPointF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCursor, QDesktopServices, QGuiApplication, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QListView, QListWidgetItem, QMenu, QMessageBox

from . import images, menus, theme
from .audio_page import length_text
from .drag_label import FileDrag
from .gallery import IMAGE_EXTS, is_image, is_video, system_trash_usable, trash_file, untrash_file
from .gallery_page import show_in_folder
from .projects import find_moved
from .projects_page import SAVE_PAUSE, card_picture
from .marks import dot_icon
from .storyboards import DONE, GENERATED, STATUSES, Scene
from .video import VIDEO_EXTS
from .viewer import Kept
from .widgets import copy_text, flash_saved, load_ui

CLIPS = f"Clips ({' '.join('*' + ending for ending in VIDEO_EXTS)})"
FILTER = f"Images ({' '.join('*' + ending for ending in IMAGE_EXTS)})"
CHOICE = QSize(112, 63)  # the scene's images below the large one
CARD = QSize(160, 90)  # the images on the scenes' cards
CHOSEN = {"colour": "#4ade80", "size": 3}  # the green frame around the image that is used
NO_FRAME = {"colour": "#000000", "size": 0}
# the dot on a scene that is more than planned: blue and green, dark enough for a white number on them
DOTS = {GENERATED: "#2563eb", DONE: "#15803d"}
REST = 300  # milliseconds: a drag that stays over the window this long brings it to the front, one that only passes doesn't
PROMPTS = {"image_prompt": "image", "prompt": "clip"}  # a scene's two prompts, and what each one makes
ASKED = {"colour": "#3b82f6", "size": 3}  # a blue one while an image's menu is open


def seconds_text(seconds):
    """5 s, or 5.5 s with the computer's own decimal sign, as the Length box writes it."""
    return QLocale().toString(float(seconds), "g", 6) + " s"


def keep_place(label, texts):
    """Give a label room for the widest of these texts, so what is beside it stays still when its own text changes."""
    label.setMinimumWidth(max(label.fontMetrics().horizontalAdvance(text) for text in texts) + 2)


def status_icon(status):
    """The dot of a status. For Planned an empty one, so the names in the box stay in line."""
    if status in DOTS:
        return dot_icon(DOTS[status])
    empty = QPixmap(16, 16)
    empty.fill(Qt.GlobalColor.transparent)
    return QIcon(empty)


def with_play_sign(icon):
    """The same picture with a play sign in the middle: it is a clip."""
    picture = icon.pixmap(CHOICE)
    wide, high = picture.deviceIndependentSize().width(), picture.deviceIndependentSize().height()
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 170))
    painter.drawEllipse(QPointF(wide / 2, high / 2), 13, 13)
    painter.setBrush(QColor("#ffffff"))
    painter.drawPolygon([QPointF(wide / 2 + x, high / 2 + y) for x, y in ((-4, -7), (8, 0), (-4, 7))])
    painter.end()
    signed = QIcon(picture)
    signed.addPixmap(picture, QIcon.Mode.Disabled)  # or Qt would draw it grey: the clip can't be chosen as an image can
    return signed


def scene_name(number, scene):
    """What a menu calls it: "2. The fox walks"."""
    about = " ".join(scene.description.split())[:40] or "No description"
    return f"{number}. {about}".replace("&", "&&")  # a single & would underline a letter


class SceneDrag(QObject):
    """Drags the cards of a list into another order: a list in one row, or (down) from top to bottom. Qt's own dragging
    can't show where a card will land in a list with the picture above the text, so this does it: a blue line shows the
    place, near an edge the list scrolls, and Esc stops it. moved: called with the card's row and the row it gets."""
    EDGE = 40  # pixels from the two ends of the list where it scrolls

    def __init__(self, view, moved, down=False):
        super().__init__(view)
        self.view, self.moved, self.down = view, moved, down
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
        middles = [self.view.visualItemRect(self.view.item(row)).center() for row in range(self.view.count())]
        return sum(self.along(middle) < self.along(self.at) for middle in middles)

    def along(self, point):
        """How far along the list this is."""
        return point.y() if self.down else point.x()

    def show_line(self):
        gap = self.gap()
        self.line.setVisible(gap not in (self.row, self.row + 1))  # there it would stay where it is
        card = self.view.visualItemRect(self.view.item(min(gap, self.view.count() - 1)))
        place = self.along(card.topLeft() if gap < self.view.count() else card.bottomRight())
        place = min(max(place - 1, 0), self.length() - 3)
        self.line.setGeometry(*((card.left(), place, card.width(), 3) if self.down else (place, card.top(), 3, card.height())))
        self.line.raise_()

    def length(self):
        return self.view.viewport().height() if self.down else self.view.viewport().width()

    def scroll(self):
        bar, at = self.view.verticalScrollBar() if self.down else self.view.horizontalScrollBar(), self.along(self.at)
        step = -12 if at < self.EDGE else 12 if at > self.length() - self.EDGE else 0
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


def drag_source(event):
    """The part of Kexvyn a drag came from, or None when it is another program's. Windows lets Kexvyn take the focus only
    after its own."""
    return event.source()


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
        self.clock = QTimer(self, interval=100)  # shows the seconds while it plays
        self.clock.timeout.connect(self.show_time)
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
        self.prompt_buttons = {"image_prompt": ui.imagePromptButton, "prompt": ui.clipPromptButton}
        for name, button in self.prompt_buttons.items():
            button.clicked.connect(lambda _on, name=name: self.show_prompt(name))
        ui.sceneLengthSpin.valueChanged.connect(self.length_changed)
        for status, name in STATUSES.items():
            ui.sceneStatusCombo.addItem(status_icon(status), name, status)
        ui.sceneStatusCombo.activated.connect(lambda _row: self.set_status(ui.sceneStatusCombo.currentData()))
        self.length_box = ui.sceneLengthSpin.lineEdit()
        self.length_box.installEventFilter(self)  # a click selects the whole number
        ui.scenesList.currentRowChanged.connect(lambda _row: self.show_scene())
        ui.sceneImagesList.currentRowChanged.connect(self.choose)
        ui.addSceneButton.clicked.connect(self.add_scene)
        ui.sceneClipButton.clicked.connect(self.clip_clicked)
        ui.addImagesButton.clicked.connect(self.pick_images)
        ui.findImagesButton.clicked.connect(self.find_images)
        ui.deleteSceneButton.clicked.connect(lambda: self.delete_scene())
        ui.undoSceneButton.clicked.connect(self.undo)
        ui.sendClipsButton.clicked.connect(self.send_clips)
        ui.playScenesButton.clicked.connect(self.play_or_pause)
        ui.previousSceneButton.clicked.connect(lambda: self.step(-1))
        ui.nextSceneButton.clicked.connect(lambda: self.step(1))
        for key, view, action in ((Qt.Key.Key_Space, ui.scenesList, self.play_or_pause),
                                  (Qt.Key.Key_Delete, ui.scenesList, self.delete_scene),
                                  (Qt.Key.Key_Delete, ui.sceneImagesList,
                                   lambda: self.remove_image(ui.sceneImagesList.currentRow()))):
            shortcut = QShortcut(QKeySequence(key), view)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)  # not in the line above: PySide doesn't use it there
            shortcut.activated.connect(action)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo)  # in the whole window. A text box keeps its own Undo
        for view, menu in ((ui.scenesList, self.scene_menu), (ui.sceneImagesList, self.image_menu)):
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(menu)
        self.images_area = ui.sceneImagesList.viewport()
        self.images_area.installEventFilter(self)  # a right-click there doesn't choose the image
        self.message_timer = QTimer(self, singleShot=True, interval=5000)
        self.message_timer.timeout.connect(lambda: ui.boardMessageLabel.setText(""))
        self.drag = SceneDrag(ui.scenesList, self.move_scene)
        self.file_drags = (FileDrag(ui.sceneView, lambda _point: self.face_file()),  # to other programs
                           FileDrag(self.images_area, self.image_at, self.image_clicked))
        ui.copyScenePromptButton.clicked.connect(lambda: self.copy_prompt())
        ui.copySceneImageButton.clicked.connect(self.copy_image)
        self.front_timer = QTimer(self, singleShot=True, interval=REST)
        self.front_timer.timeout.connect(ui.raise_)  # only in sight: the focus comes with the drop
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
        """The card of one scene: its image, length, description, and what it has."""
        scene, item = self.board.scenes[row], self.ui.scenesList.item(row)
        picture = scene.face()
        item.setIcon(card_picture(self.board.small(picture) if picture else "", CARD, NO_FRAME, self.ui.devicePixelRatioF(),
                                  DOTS.get(scene.status, ""), len(scene.pictures)))
        self.write_scene(row)

    def write_scene(self, row):
        """Only the words on its card."""
        scene, item = self.board.scenes[row], self.ui.scenesList.item(row)
        about = " ".join(scene.description.split())
        number = len(scene.pictures)
        fits = lambda text: self.ui.scenesList.fontMetrics().elidedText(  # noqa: E731
            text, Qt.TextElideMode.ElideRight, CARD.width() - 6)
        parts = [f"{number} image{'' if number == 1 else 's'}"] if number or not scene.clip else []
        has = (", ".join([*parts, "clip"] if scene.clip else parts).capitalize() +
               f"{f' · {STATUSES[scene.status]}' if scene.status in DOTS else ''}")
        item.setText(f"Scene {row + 1} · {seconds_text(scene.seconds)}\n{fits(about) or ' '}\n{fits(has)}")
        item.setToolTip(scene.description)
        self.show_total()

    def redraw(self):
        """Dark or light mode was chosen: the pictures' empty parts take its colours too."""
        for row in range(len(self.board.scenes)):
            self.draw_scene(row)
        self.draw_images()

    def show_total(self):
        number, done = len(self.board.scenes), sum(scene.status == DONE for scene in self.board.scenes)
        self.ui.boardTotalLabel.setText(f"{number} scene{'' if number == 1 else 's'} · {length_text(self.board.seconds())}"
                                        f"{f' · {done} done' if done else ''}")
        self.ui.sendClipsButton.setEnabled(any(scene.clip for scene in self.board.scenes))

    def send_clips(self):
        self.pause()
        self.page.send_clips(self.board, self.ui)

    def add_scene(self):
        self.insert_scene(len(self.board.scenes))

    def insert_scene(self, row):
        """A new, empty scene at this place in the order."""
        self.board.scenes.insert(row, Scene())
        self.changed()
        self.fill_scenes(row)
        self.ui.sceneDescriptionEdit.setFocus()

    def duplicate_scene(self):
        """Another scene like the selected one, after it."""
        row = self.ui.scenesList.currentRow()
        _new, failed = self.copying(lambda: self.board.copy_scene(self.board, self.scene, row + 1))
        self.fill_scenes(row + 1)
        self.save()
        self.tell_missing(failed)

    def move_scene(self, start, end):
        """A card was dragged to another place, or moved with its menu."""
        self.board.steps.append(("order", self.board.scenes[start], start))
        self.board.move_scene(start, end)
        self.fill_scenes(end)
        self.save()

    def delete_scene(self, sent=None):
        """Take the selected scene out. sent: it was moved to another storyboard: (that one, the scene there, its data)."""
        row, board = self.ui.scenesList.currentRow(), self.board
        if row < 0:
            return
        files = list(board.files)
        scene, own = board.remove_scene(row)
        done = self.discard(own, "Delete scene", "this scene's images")
        if done is None:
            board.scenes.insert(row, scene)
            board.files = files
            return
        places, can_undo = done
        if can_undo:
            board.steps.append(("delete", row, scene, places, sent))
        self.fill_scenes(row)
        self.page.refresh(board)

    def discard(self, own, title, what):
        """Something was taken out of the storyboard: see the page's discard()."""
        self.save_timer.stop()
        return self.page.discard(self.board, own, title, what, self.ui)

    def undo(self):
        """Take back the last move or deletion; again for the one before it."""
        if not self.board.steps:
            return
        kind, *step = self.board.steps.pop()
        row = {"order": self.undo_order, "delete": self.undo_delete, "image": self.undo_image, "clip": self.undo_clip,
               "image moved": self.undo_image_moved}[kind](*step)
        self.fill_scenes(self.ui.scenesList.currentRow() if row is None else row)
        self.save()

    def undo_order(self, scene, before):
        row = self.board.row_of(scene)
        if row is not None:
            self.board.move_scene(row, before)
            return before

    def undo_delete(self, row, scene, places, sent):
        self.restore(places, scene.media())
        row = min(row, len(self.board.scenes))
        self.board.scenes.insert(row, scene)
        if sent:
            self.take_back(*sent)
        return row

    def undo_image(self, scene, index, picture, used, places):
        self.restore(places, [picture])
        scene.put(index, picture, used)
        return self.board.row_of(scene)

    def undo_image_moved(self, scene, index, picture, used, target, made):
        """made: the other scene was made for it, so it goes too when nothing else is in it."""
        there = next((place for place, own in enumerate(target.pictures) if own is picture), None)
        if there is not None:
            target.take(there)
            scene.put(index, picture, used)
            row = self.board.row_of(target)
            if made and row is not None and target.data() == Scene().data():
                self.board.scenes.pop(row)
        return self.board.row_of(scene)

    def undo_clip(self, scene, clip, places):
        """The clip that was removed or replaced is back. The one that came in its place goes."""
        board, now = self.board, scene.clip
        self.restore(places, [clip])
        scene.clip = clip
        own = board.unlist([now]) if now else []
        if own and self.page.close_viewer() and self.page.write(board, self.ui):
            self.throw_away(board, own)
        return board.row_of(scene)

    def throw_away(self, board, own):
        """Extra copies that nothing uses any more. One that can't be moved stays in its folder."""
        for name in own:
            self.page.let_go(board.path(name))
        for name in own:
            try:
                trash_file(board.path(name)) if system_trash_usable(board.folder) else board.path(name).unlink()
            except OSError:
                pass

    def restore(self, places, pictures):
        """Bring the storyboard's copies back out of the Recycle Bin, for these pictures."""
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
            for picture in pictures:
                if picture.file == name:
                    picture.file = back
        if failed:
            QMessageBox.warning(self.ui, "Undo", "It is back, but not these files:\n\n" + "\n".join(failed))

    def take_back(self, board, scene, data):
        """Undo of a move to another storyboard: the scene goes from there, unless it was changed there since."""
        row = board.row_of(scene) if any(own is board for own in self.page.boards) else None
        if row is None or scene.data() != data:
            QMessageBox.information(self.ui, "Undo", f"The scene is back here. “{board.name()}” keeps its own one too, because it "
                                    "was changed since.")
            return
        _scene, own = board.remove_scene(row)
        if self.page.write(board, self.ui):
            self.throw_away(board, own)
        self.page.received(board)

    def show_undo(self):
        button, steps = self.ui.undoSceneButton, self.board.steps
        button.setEnabled(bool(steps))
        button.setToolTip({"order": "Put the scene back where it was (Ctrl+Z)", "delete": "Put the scene back (Ctrl+Z)",
                           "image": "Put the image back (Ctrl+Z)", "image moved": "Put the image back in its scene (Ctrl+Z)",
                           "clip": "Put the clip back (Ctrl+Z)"
                           }[steps[-1][0]] if steps else "Nothing to undo")

    # ----- the menus of a right-click
    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    def scene_menu(self, place):
        """The menu of the scene under the mouse. What it can't do now is left out."""
        view = self.ui.scenesList
        row, last = view.indexAt(place).row(), view.count() - 1
        if row < 0:
            return
        self.pause()
        view.setCurrentRow(row)
        menu = QMenu(self.ui)
        for name, kind in PROMPTS.items():
            if getattr(self.scene, name).strip():
                menu.addAction(f"Copy {kind} prompt", lambda name=name: self.copy_prompt(name))
        if self.scene.pictures and not self.picture.isNull():
            menu.addAction("Copy image", self.copy_image)
        self.clip_rows(menu.addMenu("Clip"))
        choices = menu.addMenu("Status")
        for status, name in STATUSES.items():
            choice = choices.addAction(name, lambda status=status: self.set_status(status))
            choice.setCheckable(True)
            choice.setChecked(status == self.scene.status)
        menu.addSeparator()
        menu.addAction("Add scene before", lambda: self.insert_scene(row))
        menu.addAction("Add scene after", lambda: self.insert_scene(row + 1))
        menu.addAction("Duplicate scene", self.duplicate_scene)
        menu.addSeparator()
        if row > 0:
            menu.addAction("Move to the start", lambda: self.move_scene(row, 0))
        if row < last:
            menu.addAction("Move to the end", lambda: self.move_scene(row, last))
        menu.addSeparator()
        self.boards_menu(menu.addMenu("Copy to storyboard"), self.send_scene)
        self.boards_menu(menu.addMenu("Move to storyboard"), lambda board: self.send_scene(board, move=True))
        menu.addSeparator()
        menu.addAction("Delete scene\tDel", lambda: self.delete_scene()).setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def image_menu(self, place):
        """The menu of the image under the mouse. It has a blue frame meanwhile; the one the scene uses stays the same."""
        view, scene = self.ui.sceneImagesList, self.scene
        row = view.indexAt(place).row()
        if row < 0:
            return
        if row == len(scene.pictures):  # the clip, after the images
            self.clip_clicked()
            return
        self.pause()
        picture = scene.pictures[row]
        path, menu = self.board.file(picture), QMenu(self.ui)
        there = path.is_file()
        if row != scene.chosen:
            menu.addAction("Use this image", lambda: view.setCurrentRow(row))
        if there:
            menu.addAction("View", lambda: self.view_image(path))
            menu.addAction("Copy image", lambda: self.copy_file(path))
        menu.addSeparator()
        self.scenes_menu(menu.addMenu("Copy to scene"), lambda target: self.copy_to_scene(picture, target))
        self.scenes_menu(menu.addMenu("Move to scene"), lambda target: self.move_to_scene(row, target))
        self.boards_menu(menu.addMenu("Copy to storyboard"), lambda board: self.send_scene(board, only=picture))
        menu.addSeparator()
        item = self.page.gallery_place(path) if there else None
        if item:
            menu.addAction("Show in Gallery", lambda: self.page.show_in_gallery(*item))
        if there:
            menu.addAction("Show in folder", lambda: show_in_folder(path))
            menus.add_copy_path(menu, path)
        menu.addSeparator()
        menu.addAction("Remove from scene\tDel", lambda: self.remove_image(row)).setProperty("icon_name", "bin")
        self.draw_choice(row, ASKED)
        self.show_menu(menu)
        menu.deleteLater()
        if self.scene is not None and row < len(self.scene.pictures):
            self.draw_choice(row)

    def boards_menu(self, menu, choose):
        """The other storyboards by name, and New storyboard…"""
        for board in sorted(self.page.boards, key=lambda board: board.name().lower()):
            if board is not self.board:
                menu.addAction(board.name()[:60].replace("&", "&&"), lambda board=board: choose(board)).setProperty("plain", True)
        menu.addSeparator()
        menu.addAction("New storyboard…", lambda: self.send_to_new(choose))

    def send_to_new(self, choose):
        board = self.page.new_storyboard()
        if board:
            choose(board)

    def scenes_menu(self, menu, choose):
        """The storyboard's other scenes, and New scene: choose(None)."""
        for number, scene in enumerate(self.board.scenes, 1):
            if scene is not self.scene:
                menu.addAction(scene_name(number, scene), lambda scene=scene: choose(scene)).setProperty("plain", True)
        menu.addSeparator()
        menu.addAction("New scene", lambda: choose(None))

    # ----- what the menus do
    def say(self, text):
        """A short message in the top row."""
        self.ui.boardMessageLabel.setText(text)
        self.message_timer.start()

    def copying(self, work):
        """Do it with the waiting mouse pointer: large images take a moment."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return work()
        finally:
            QApplication.restoreOverrideCursor()

    def tell_missing(self, failed, more=""):
        if failed:
            QMessageBox.warning(self.ui, "Storyboard", "These images could not be copied:\n\n" + "\n".join(failed[:10]) + more)

    def send_scene(self, board, move=False, only=None):
        """Copy the selected scene to the end of another storyboard, or move it there. only: just this image, in a new scene."""
        self.save_now()
        new, failed = self.copying(lambda: board.copy_scene(self.board, self.scene, len(board.scenes), only))
        if (only and failed) or not self.page.write(board, self.ui):  # as if nothing was done
            _scene, own = board.remove_scene(board.row_of(new))
            for name in own:
                board.path(name).unlink(missing_ok=True)  # a copy made a moment ago
            self.tell_missing(failed if only else [])
            return
        self.page.received(board)
        name = f"“{board.name()[:40]}”"
        if move and not failed:
            before = len(self.board.scenes)
            self.delete_scene(sent=(board, new, new.data()))
            self.say(f"Moved to {name}" if len(self.board.scenes) < before else f"Copied to {name}")
            return
        self.say(f"Copied to {name}")
        self.tell_missing(failed, f"\n\nThe scene was copied to {name} without them, and is still here." if move else "")

    def copy_to_scene(self, picture, target):
        """target: another scene of this storyboard, or None for a new one at the end."""
        scene, board = target or Scene(), self.board
        try:
            self.copying(lambda: board.copy_picture(scene, board, picture))
        except OSError:
            self.tell_missing([board.file(picture).name])
            return
        if target is None:
            board.scenes.append(scene)
        self.fill_scenes(self.ui.scenesList.currentRow())
        self.save()
        self.say(f"Copied to scene {board.row_of(scene) + 1}")

    def move_to_scene(self, index, target):
        scene, board = target or Scene(), self.board
        if target is None:
            board.scenes.append(scene)
        old = self.scene
        picture, used = old.take(index)
        scene.pictures.append(picture)
        board.steps.append(("image moved", old, index, picture, used, scene, target is None))
        self.fill_scenes(self.ui.scenesList.currentRow())
        self.save()
        self.say(f"Moved to scene {board.row_of(scene) + 1}")

    def remove_image(self, index):
        """Take an image out of the selected scene."""
        scene, board = self.scene, self.board
        if scene is None or not 0 <= index < len(scene.pictures):
            return
        self.pause()
        files = list(board.files)
        picture, used = scene.take(index)
        done = self.discard(board.unlist([picture]), "Remove from scene", "this image")
        if done is None:
            scene.put(index, picture, used)
            board.files = files
            return
        places, can_undo = done
        if can_undo:
            board.steps.append(("image", scene, index, picture, used, places))
        self.fill_scenes(self.ui.scenesList.currentRow())
        self.page.refresh(board)

    def view_image(self, chosen):
        """Kexvyn's viewer with this scene's images, or the Windows program when Settings says so."""
        board, scene, page = self.board, self.scene, self.page
        paths = [str(path) for path in map(board.file, scene.pictures) if path.is_file()]
        if page.open_in_viewer is None or not page.open_in_viewer(paths, paths.index(str(chosen)), Kept(
                lambda _path: None, lambda _path: board.folder, lambda _path, edited: page.picture_saved(board, scene, edited),
                "a new image in this scene")):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(chosen)))

    # ----- its finished clip
    def clip_clicked(self):
        """Without a clip: choose one. With one: what can be done with it."""
        self.pause()
        if self.scene.clip is None:
            self.pick_clip()
            return
        menu = QMenu(self.ui)
        self.clip_rows(menu)
        self.show_menu(menu)
        menu.deleteLater()

    def clip_rows(self, menu):
        clip = self.scene.clip
        there = clip and self.board.file(clip).is_file()
        if there:
            menu.addAction("View", self.view_clip)
            menu.addAction("Show in folder", lambda: show_in_folder(self.board.file(clip)))
            menus.add_copy_path(menu, self.board.file(clip))
        menu.addAction("Choose another clip…" if clip else "Choose a clip…", self.pick_clip)
        if clip:
            menu.addSeparator()
            menu.addAction("Remove from scene", self.remove_clip).setProperty("icon_name", "bin")

    def pick_clip(self):
        self.pause()
        path, _ = QFileDialog.getOpenFileName(self.ui, "The scene's finished clip", "", CLIPS)
        if path:
            self.set_clip(path)

    def set_clip(self, path):
        """This is the selected scene's clip, or that of a first scene."""
        self.pause()
        if self.scene is None:
            self.add_scene()
        scene, before = self.scene, self.scene.clip
        if self.page.set_clip(self.board, scene, path, self.ui):
            self.say("Replaced the clip. Undo puts the old one back" if before else "Clip added. View or change it under Clip options")

    def remove_clip(self):
        self.pause()
        if self.page.set_clip(self.board, self.scene, None, self.ui):
            self.say("Removed the clip")

    def view_clip(self):
        """In Kexvyn's viewer, or the Windows program when Settings says so."""
        path, page = self.board.file(self.scene.clip), self.page
        if page.open_in_viewer is None or not page.open_in_viewer([str(path)], 0, Kept(
                lambda _path: None, lambda _path: self.board.folder, lambda _path, _edited: None, "")):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def copy_file(self, path):
        """The image itself, to paste in another program."""
        QGuiApplication.clipboard().setImage(images.read(path))
        self.say("Copied the image")

    # ----- the selected scene
    def show_scene(self):
        ui, row = self.ui, self.ui.scenesList.currentRow()
        self.scene = scene = self.board.scenes[row] if row >= 0 else None
        boxes = ((ui.sceneDescriptionEdit, "description"), (ui.sceneNotesEdit, "notes"))
        self.fill_prompt()
        for box, name in boxes:
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(getattr(scene, name) if scene else "")
            box.blockSignals(False)
        ui.sceneLengthSpin.blockSignals(True)
        ui.sceneLengthSpin.setValue(scene.seconds if scene else 0)
        ui.sceneLengthSpin.blockSignals(False)
        ui.sceneStatusCombo.setCurrentIndex(ui.sceneStatusCombo.findData(scene.status) if scene else -1)
        ui.sceneTitleLabel.setText(f"Scene {row + 1}" if scene else "No scene selected")
        for part in (*(box for box, _name in boxes), ui.scenePromptEdit, ui.sceneLengthSpin, ui.sceneStatusCombo, ui.sceneClipButton, ui.deleteSceneButton,
                     *self.prompt_buttons.values()):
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
        if self.play_timer.isActive():
            self.clock.start()
        else:
            self.clock.stop()
        self.show_time()

    def show_time(self):
        """The seconds of the scene and of the whole story: while it plays, and where it was paused."""
        left = self.play_timer.remainingTime() if self.play_timer.isActive() else self.left
        if left is None or self.scene is None:
            self.ui.playTimePart.hide()
            return
        scenes, row = self.board.scenes, self.ui.scenesList.currentRow()
        here = max(0, self.scene.seconds * 1000 - left)
        before = sum(scene.seconds for scene in scenes[:row]) * 1000
        ui, story = self.ui, self.board.seconds()
        ui.sceneSecondsLabel.setText(str(int(here // 1000)))  # whole seconds, as a clock counts
        ui.sceneWholeLabel.setText("/ " + seconds_text(self.scene.seconds))
        ui.storySecondsLabel.setText(str(int((before + here) // 1000)))
        ui.storyWholeLabel.setText("/ " + seconds_text(story))
        if ui.playTimePart.isHidden():  # it starts: every number gets the room it needs at most
            keep_place(ui.scenePlaceLabel, [f"Scene {len(scenes)} of {len(scenes)}"])
            keep_place(ui.sceneSecondsLabel, [str(int(scene.seconds)) for scene in scenes])
            keep_place(ui.sceneWholeLabel, ["/ " + seconds_text(scene.seconds) for scene in scenes])
            keep_place(ui.storySecondsLabel, [str(int(story))])
            keep_place(ui.storyWholeLabel, ["/ " + seconds_text(story)])
            ui.playTimePart.show()
            for part in (ui.playTimePart, ui.sceneViewCard):
                part.layout().activate()  # count its new sizes now
            # with a wide font, as on Linux, the smallest window has no room for them
            ui.setMinimumWidth(max(ui.minimumWidth(), ui.layout().minimumSize().width()))

    def length_changed(self, seconds):
        if self.scene is not None:
            self.pause()
            self.left = None  # Play gives it its new length
            self.show_time()
            self.scene.seconds = seconds
            self.write_scene(self.ui.scenesList.currentRow())
            self.changed()

    def set_status(self, status):
        """How far the selected scene is: chosen in the box, or in the scene's menu."""
        if self.scene is None or self.scene.status == status:
            return
        self.scene.status = status
        self.ui.sceneStatusCombo.setCurrentIndex(self.ui.sceneStatusCombo.findData(status))
        self.draw_scene(self.ui.scenesList.currentRow())
        self.changed()

    def typed(self):
        """The user typed something on the right."""
        if self.scene is None:
            return
        ui, scene = self.ui, self.scene
        scene.description = ui.sceneDescriptionEdit.toPlainText()
        setattr(scene, self.page.shown_prompt, ui.scenePromptEdit.toPlainText())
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
            item.setToolTip(f"{path.name}\nClick to use it, double-click to view it, or drag it to another program" if path.is_file() else f"{path}\nIt is no longer there")
            view.addItem(item)
        if scene and scene.clip:  # last, to drag it to another program
            path = self.board.file(scene.clip)
            item = QListWidgetItem(with_play_sign(card_picture(self.board.small(scene.clip), CHOICE, NO_FRAME, self.ui.devicePixelRatioF())), "")
            item.setSizeHint(CHOICE + QSize(14, 13))
            item.setFlags(Qt.ItemFlag.NoItemFlags)  # the arrow keys and Delete are for the images
            item.setToolTip(f"{path.name}\nThis scene's finished clip. Double-click to view it, or drag it to another program"
                            if path.is_file() else f"{path}\nIt is no longer there")
            view.addItem(item)
        view.setCurrentRow(scene.chosen if scene and scene.pictures else -1)
        view.blockSignals(False)
        self.draw_images()

    def draw_images(self):
        """The small ones, with the green frame around the chosen one, and that one large."""
        view, scene = self.ui.sceneImagesList, self.scene
        for row in range(len(scene.pictures) if scene else 0):
            self.draw_choice(row)
        view.setVisible(bool(scene and scene.media()))
        chosen = scene.picture() if scene else None
        self.picture = QPixmap()
        if chosen:
            whole = images.read(self.board.file(chosen))
            self.picture = QPixmap.fromImage(whole) if not whole.isNull() else QPixmap(str(self.board.small(chosen)))
        elif scene and scene.clip:
            self.picture = QPixmap(str(self.board.small(scene.clip)))  # a frame of it, so Play shows something too
        gone = [picture for picture in scene.media() if not self.board.file(picture).is_file()] if scene else []
        text = ""
        if any(picture is chosen for picture in gone):
            text = f"{self.board.file(chosen).name} was moved or deleted. This is its small picture."
        elif len(gone) == 1 and gone[0] is scene.clip:
            text = f"The clip {self.board.file(scene.clip).name} was moved or deleted."
        elif gone and scene.clip in gone:
            text = f"This scene's clip and {len(gone) - 1} of its images were moved or deleted."
        elif gone:
            text = f"{len(gone)} of this scene's images {'was' if len(gone) == 1 else 'were'} moved or deleted."
        self.ui.imageGoneLabel.setText(text)
        self.ui.imageGoneLabel.setVisible(bool(gone))
        self.ui.findImagesButton.setVisible(any(picture.file not in self.board.files for picture in gone))
        self.draw_view()
        self.show_buttons()

    def draw_choice(self, row, frame=None):
        """One of the small ones."""
        scene = self.scene
        self.ui.sceneImagesList.item(row).setIcon(card_picture(
            self.board.small(scene.pictures[row]), CHOICE, frame or (CHOSEN if row == scene.chosen else NO_FRAME),
            self.ui.devicePixelRatioF()))

    def draw_view(self):
        """The large image, as large as there is room for but never larger than it is."""
        view, ratio = self.ui.sceneView, self.ui.devicePixelRatioF()
        if self.picture.isNull():
            view.setToolTip("")
            view.setText("No scenes yet. Click + Scene to plan the first one, or drop images here" if self.scene is None else
                         "The image can't be shown" if self.scene.pictures else
                         "This scene has a clip and no images. Click + Images, or drop some here" if self.scene.clip else
                         "No images in this scene yet. Click + Images, or drop some here")
            return
        view.setToolTip("Drag it to another program, such as ComfyUI. The file is copied there, never moved" if self.face_file() else "")
        room = view.size() * ratio
        shown = self.picture
        if shown.width() > room.width() or shown.height() > room.height():
            shown = shown.scaled(room, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        shown.setDevicePixelRatio(ratio)
        view.setPixmap(shown)

    # ----- dragging them to another program
    def there(self, picture):
        """Where this image or clip is, or None when it was moved or deleted."""
        path = self.board.file(picture) if picture else None
        return path if path and path.is_file() else None

    def face_file(self):
        """The file shown large: the chosen image, or the clip of a scene without images."""
        return self.there(self.scene.face()) if self.scene else None

    def image_at(self, point):
        """The file of the small image there, or of the clip after them."""
        row = self.ui.sceneImagesList.indexAt(point).row()
        return self.there(self.scene.media()[row]) if self.scene and row >= 0 else None

    def image_clicked(self, point):
        """Only a click chooses an image to use. Dragging one leaves the choice as it is."""
        view, row = self.ui.sceneImagesList, self.ui.sceneImagesList.indexAt(point).row()
        if row < len(self.scene.pictures):  # not the clip
            view.setFocus()
            view.setCurrentRow(row)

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
        """Add images (picked or dropped) to the selected scene, or to a first one. A clip that is dropped is the scene's
        finished clip. Other files are skipped."""
        self.pause()
        clips = [path for path in paths if is_video(path) and Path(path).is_file()]
        if len(clips) == 1:
            self.set_clip(clips[0])
            paths = [path for path in paths if path not in clips]
            if not paths:
                return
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
            images_list.scrollToItem(images_list.item(len(self.scene.pictures) - 1))  # the new ones
            self.draw_scene(self.ui.scenesList.currentRow())
            self.save()  # at once: the copies are in the folder already
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped. " + ("A scene has one clip: add them one at a time."
                                                                          if len(clips) > 1 else "Only images and clips can be added here.")]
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
        folder = QFileDialog.getExistingDirectory(self.ui, "Where are the files now?", str(near))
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
            QMessageBox.information(self.ui, "Find moved files", f"Found {len(found)} of {len(missing)} in\n{folder}\n\nNot found, "
                                    "or more than one with the same name:\n" + "\n".join(names[:10]) + more)

    # ----- the buttons on the right
    def show_buttons(self):
        scene = self.scene
        name, button = self.page.shown_prompt, self.ui.copyScenePromptButton
        button.setText(f"Copy {PROMPTS[name]} prompt")
        button.setToolTip(f"Copy this prompt, to paste in the program that makes the {PROMPTS[name]}")
        button.setEnabled(bool(scene and getattr(scene, name).strip()))
        self.ui.copySceneImageButton.setEnabled(bool(scene and scene.pictures) and not self.picture.isNull())
        clip, button = scene.clip if scene else None, self.ui.sceneClipButton
        button.setText("Clip options ▾" if clip else "+ Clip")
        button.setToolTip(f"{self.board.file(clip).name}\nClick to view, replace or remove this scene's finished clip" if clip else
                          "Add the finished clip of this scene. You can also drop it on the window")

    def show_prompt(self, name):
        """Show the scene's prompt for its image, or the one for its clip, in the box. It stays so for the other scenes,
        and the next time a storyboard is opened."""
        if name == self.page.shown_prompt:
            return
        self.page.shown_prompt = name
        for window in self.page.windows.values():  # other storyboards that are open show the same one
            window.fill_prompt()
        self.page.changed.emit()

    def fill_prompt(self):
        """The chosen prompt of the scene, in the box."""
        box, name = self.ui.scenePromptEdit, self.page.shown_prompt
        self.prompt_buttons[name].setChecked(True)
        box.setPlaceholderText(f"The prompt to make the {PROMPTS[name]} with")
        box.blockSignals(True)  # filling it in isn't typing
        box.setPlainText(getattr(self.scene, name) if self.scene else "")
        box.blockSignals(False)
        self.show_buttons()

    def copy_prompt(self, name=None):
        """Copy the prompt that is shown, or this one."""
        copy_text(getattr(self.scene, name or self.page.shown_prompt))
        if name in (None, self.page.shown_prompt):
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

    def dropped(self, paths, ours):
        if ours:
            self.show()
        self.add_images(paths)

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.ui.sceneView:
            if kind == QEvent.Type.Resize:
                self.draw_view()
            return False
        if watched is self.length_box:
            if kind == QEvent.Type.MouseButtonRelease and not self.length_box.hasSelectedText():  # not after dragging over a part
                QTimer.singleShot(0, self.ui.sceneLengthSpin.selectAll)  # when the box is done with the click
            return False
        if watched is self.images_area:
            if kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                row = self.ui.sceneImagesList.indexAt(event.position().toPoint()).row()
                if self.scene and row == len(self.scene.pictures) and self.there(self.scene.clip):
                    self.pause()
                    QTimer.singleShot(0, self, self.view_clip)  # when the list is done with the click
                    return True
                if self.scene and 0 <= row < len(self.scene.pictures) and self.there(self.scene.pictures[row]):
                    self.pause()
                    path = self.board.file(self.scene.pictures[row])
                    QTimer.singleShot(0, self, lambda: self.view_image(path))
                    return True
            return kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.RightButton
        if kind == QEvent.Type.Close:
            self.pause()
            self.save_now()
            self.page.window_closed(self)
        elif kind in (QEvent.Type.DragEnter, QEvent.Type.Drop):
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths and not any(drag.dragging for drag in self.file_drags):  # its own file let go here isn't a new one
                event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
                event.accept()
                ours = drag_source(event) is not None
                if kind == QEvent.Type.Drop:  # not inside the drop itself: it would freeze the program they came from
                    self.front_timer.stop()
                    QTimer.singleShot(0, self.ui, lambda: self.dropped(paths, ours))
                elif ours:
                    self.front_timer.start()
                return True
        elif kind == QEvent.Type.DragLeave:
            self.front_timer.stop()
        return False
