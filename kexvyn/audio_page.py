"""The Audio page: the categories, the saved sounds as cards, and the details of the selected one: its name, what can be
done with it, and notes.

How sounds are kept is in audio_library.py. As on the Notes page, typing is saved after a short pause.
"""
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QApplication, QFileDialog, QListView, QListWidgetItem, QMenu, QMessageBox, QStyle

from . import audio_library, category_list, dividers, gallery, highlight, menus, theme
from .card_row import in_order
from .category_list import CategoryList
from .gallery import TRASH_NAME, trash_file, untrash_file
from .gallery_page import SORTS, Task, show_in_folder
from .notes_page import SAVE_PAUSE, when
from .timeline import MUSIC_TYPES
from .widgets import FloatingMessage, load_ui, over

FOLDER_ROLE = Qt.ItemDataRole.UserRole  # in the cards: the sound's folder, as text
PICTURE = QSize(180, 80)
BUTTON = 18  # the radius of the pause button on the card of the sound that plays
FILTER = f"Audio ({' '.join('*' + ending for ending in MUSIC_TYPES)})"


def size_of(sound):
    """How many bytes the sound file has; 0 when it is missing."""
    try:
        return sound.sound().stat().st_size
    except OSError:
        return 0


def length_text(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def card_picture(sound, shape=None, button=""):
    """A dark field with the sound's shape, or until that is read a note and the kind of file. button: "pause" or
    "play" draws that button in the middle."""
    field = QPixmap(PICTURE)
    field.fill(QColor("#0e0f12"))
    painter = QPainter(field)
    colour = QColor("#2dd4bf")
    if shape:
        left, width, middle = 8, PICTURE.width() - 16, PICTURE.height() / 2
        for number, value in enumerate(shape):
            high = max(1.0, value * (PICTURE.height() - 16))
            painter.fillRect(QRectF(left + number * width / len(shape), middle - high / 2,
                                    max(1.0, width / len(shape) - 0.6), high), colour)
    else:
        painter.setPen(colour)
        font = QFont(painter.font())
        font.setPixelSize(30)
        painter.setFont(font)
        painter.drawText(field.rect().adjusted(0, 0, 0, -16), Qt.AlignmentFlag.AlignCenter, "♫")
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor("#8b93a3"))
        painter.drawText(field.rect().adjusted(0, 40, 0, 0), Qt.AlignmentFlag.AlignCenter,
                         sound.sound().suffix.lstrip(".").upper())
    if button:
        draw_button(painter, button)
    painter.end()
    icon = QIcon(field)
    icon.addPixmap(field, QIcon.Mode.Selected)  # not tinted when it is selected
    return icon


def draw_button(painter, button):
    """A round blue button with a pause or play sign."""
    x, y = PICTURE.width() / 2, PICTURE.height() / 2
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2563eb"))
    painter.drawEllipse(QPointF(x, y), BUTTON, BUTTON)
    painter.setBrush(QColor("#ffffff"))
    if button == "pause":
        for left in (x - 7, x + 2):
            painter.drawRect(QRectF(left, y - 8, 5, 16))
    else:
        painter.drawPolygon([QPointF(x - 5, y - 9), QPointF(x + 9, y), QPointF(x - 5, y + 9)])


class AudioPage(CategoryList, QObject):
    NOUN, TITLE, CARDS = "sound", "Audio", "audioList"

    changed = Signal()  # something worth remembering: the audio folder
    useWanted = Signal(str)  # Use as music, with the sound file

    def __init__(self, parent_ui):
        super().__init__(parent_ui)
        self.ui = ui = load_ui("audio_page.ui", parent_ui)
        self.chosen = ""  # the audio folder; "" until the user has chosen one
        self.sounds = []  # every sound in it, the most recently changed first
        self.noted = None  # the sound whose notes are in the box
        self.typed = False  # something in the box is not saved yet
        self.deleted = []  # for Undo, until Kexvyn is closed: (where it is in the Recycle Bin, its folder, its name)
        self.notes_timer = QTimer(self, singleShot=True, interval=SAVE_PAUSE)
        self.notes_timer.timeout.connect(self.save_notes)
        self.shapes = {}  # a sound's folder as text -> its shape, for the cards
        self.wanted = []  # sounds whose shape is still to be read, one at a time
        self.task = None  # the one being read
        self.playing_of = ""  # the folder of the sound the player holds, as text; "" when it holds none
        self.start_at = 0  # where to start in it, in milliseconds, once it is loaded
        self.marked = ""  # the folder of the sound whose card has the button
        ui.audioNotesEdit.textChanged.connect(self.notes_typed)
        for box in (ui.audioNotesEdit, ui.audioSearchEdit, ui.audioNameEdit):
            box.setAcceptDrops(False)  # a dropped file is added to the page (app.py), not put in as text
        self.undo_seconds = lambda: 10  # how long Undo is shown: the one chosen in Settings, set by app.py
        self.message = FloatingMessage(ui.audioMessage, ui.audioStatusLabel, ui.audioListPart)  # as on the Feed
        for key, text in SORTS:  # not remembered: Newest at every start, as in the Gallery
            ui.audioSortCombo.addItem(text, key)
        ui.audioSortCombo.activated.connect(self.sort_chosen)
        cards = ui.audioList
        cards.setViewMode(QListView.ViewMode.IconMode)
        cards.setResizeMode(QListView.ResizeMode.Adjust)
        cards.setMovement(QListView.Movement.Static)
        cards.setIconSize(PICTURE)
        cards.setSpacing(8)
        cards.setWordWrap(False)
        cards.setDragDropMode(QListView.DragDropMode.DragOnly)  # onto a category; eventFilter() takes it from there
        self.set_up_categories(ui.audioCategoriesTree, ui.newAudioCategoryButton, ui.newAudioSubcategoryButton,
                               ui.renameAudioCategoryButton, ui.deleteAudioCategoryButton)
        ui.audioSearchEdit.textChanged.connect(self.search)
        ui.audioSplitter.setStretchFactor(0, 0)
        ui.audioSplitter.setStretchFactor(1, 1)
        ui.audioSplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        self.widths = ""  # where the divider was left, as Qt writes it down
        cards.currentItemChanged.connect(lambda *_: self.show_buttons())
        self.card_area = cards.viewport()  # kept: events still come while the window is being closed
        self.card_area.installEventFilter(self)  # for the button on a card
        self.output = QAudioOutput(self)  # its volume is only set while playing: elsewhere it froze Linux
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.output)
        self.player.positionChanged.connect(lambda _ms: self.show_time())
        self.player.playbackStateChanged.connect(lambda _state: self.show_playing())
        self.player.mediaStatusChanged.connect(self.status_changed)
        ui.audioPlayButton.clicked.connect(self.play_pause)
        ui.audioSeekSlider.valueChanged.connect(self.seek)
        ui.audioSeekSlider.installEventFilter(self)  # a click goes to that moment
        ui.audioVolumeSlider.valueChanged.connect(self.set_volume)
        cards.itemDoubleClicked.connect(lambda _card: self.play_from_start())
        cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        cards.customContextMenuRequested.connect(self.card_menu)
        QShortcut(QKeySequence(Qt.Key.Key_Space), cards, self.play_pause, context=Qt.ShortcutContext.WidgetShortcut)
        theme.set_icon(ui.audioPlayButton, "play")
        ui.audioAddButton.clicked.connect(self.pick_files)
        ui.audioUseButton.clicked.connect(self.use)
        ui.audioNameEdit.editingFinished.connect(self.save_name)  # Enter, or a click somewhere else
        ui.audioFolderButton.clicked.connect(self.show_folder)
        ui.audioFindButton.clicked.connect(self.find_file)
        ui.audioDeleteButton.clicked.connect(self.delete)
        ui.audioUndoButton.clicked.connect(self.undo_delete)
        QShortcut(QKeySequence.StandardKey.Undo, ui, self.undo_delete,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)  # a text box keeps its own
        for key, action in ((Qt.Key.Key_F2, self.rename), (Qt.Key.Key_Delete, self.delete)):
            QShortcut(QKeySequence(key), cards, action, context=Qt.ShortcutContext.WidgetShortcut)
        self.fill()

    # ----- where sounds are kept
    def set_root(self, folder):
        self.save_notes()
        self.chosen = str(folder)
        self.view = self.view_before = None  # another folder has its own categories
        self.changed.emit()
        self.reload()

    def choose_folder(self, window=None):
        """Pick any folder. Returns True when one was picked."""
        folder = QFileDialog.getExistingDirectory(window or self.ui, "Choose where audio is saved", self.chosen)
        if not folder:
            return False
        self.set_root(audio_library.place_for(folder))
        return True

    def ask_where(self):
        """The first time: ask where audio is saved. True when there is a folder afterwards."""
        if self.chosen:
            return True
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        place = Path(documents) / audio_library.DOCUMENTS_FOLDER
        answer = self.where_dialog(place)
        if answer == "documents":
            self.set_root(place)
            return True
        return answer == "choose" and self.choose_folder()

    def where_dialog(self, place):
        """The question itself: "documents", "choose" or "later". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Audio", "Where should your audio be kept?",
                          parent=over(self.ui))
        box.setInformativeText(f"In Documents, it gets a folder of its own:\n{place}\n\n"
                               "You can change it later in Settings, under Folders.")
        documents = box.addButton("In Documents", QMessageBox.ButtonRole.AcceptRole)
        choose = box.addButton("Choose a folder…", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Later", QMessageBox.ButtonRole.RejectRole)  # asked again the next time
        box.setDefaultButton(documents)
        box.exec()
        clicked = box.clickedButton()
        return "documents" if clicked is documents else "choose" if clicked is choose else "later"

    def save(self):
        splitter = self.ui.audioSplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the width from last time is kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"audio_folder": self.chosen, "audio_split": self.widths,
                "audio_volume": self.ui.audioVolumeSlider.value()}

    def restore(self, data):
        split = data.get("audio_split")
        if isinstance(split, str):
            self.widths = split
            self.ui.audioSplitter.restoreState(QByteArray.fromBase64(split.encode()))
        if isinstance(data.get("audio_folder"), str):
            self.chosen = data["audio_folder"]
        if type(data.get("audio_volume")) is int:
            self.ui.audioVolumeSlider.setValue(data["audio_volume"])  # the slider keeps it within 0 to 100

    # ----- the cards
    def say(self, text, undo=False):
        """A short message over the bottom of the cards. undo: with the Undo button, when there is something to put back,
        and for as long as chosen in Settings. Ctrl+Z works after that too."""
        undo = undo and bool(self.deleted)
        self.ui.audioUndoButton.setVisible(undo)
        self.message.show(text, self.undo_seconds() if undo else 5)

    def shown(self):
        """The page came into view: read the sounds again. The very first time, ask where they go."""
        self.say("")
        self.reload()
        if not self.chosen:
            self.ask_where()

    def reload(self, keep=None):
        """Read the sounds again. keep: the folder of the one to select, or else the one selected now."""
        self.save_notes()
        self.reread_items()
        self.fill(keep)

    def sort_chosen(self):
        self.fill()
        if self.ui.audioList.currentItem():
            self.ui.audioList.scrollToItem(self.ui.audioList.currentItem())

    def fill(self, keep=None):
        """Show the sounds of the chosen category that fit the search."""
        ui, cards = self.ui, self.ui.audioList
        keep = str(keep or (self.current().folder if self.current() else ""))
        self.fill_categories()
        shown = [s for s in self.sounds if s.matches(self.words) and self.in_view(s)]
        shown = in_order(shown, ui.audioSortCombo.currentData(), lambda s: s.name(), size_of)
        ui.audioCountLabel.setText(f"{len(shown)} sound{'' if len(shown) == 1 else 's'}")
        cards.blockSignals(True)
        cards.clear()
        for name, group in self.divided(shown):
            dividers.add(cards, name)
            for sound in group:
                shape = self.shape_of(sound)
                item = QListWidgetItem(card_picture(sound, shape, self.button_on(str(sound.folder))), "")
                item.setData(FOLDER_ROLE, str(sound.folder))
                self.name_card(item, sound)
                cards.addItem(item)
                if str(sound.folder) == keep:
                    cards.setCurrentItem(item)
        if cards.currentItem() is None:
            dividers.select(cards, 0)
        cards.blockSignals(False)
        cards.setVisible(bool(shown))
        ui.audioPlayer.setVisible(bool(shown))
        ui.audioEmptyLabel.setVisible(not shown)
        ui.audioEmptyLabel.setText("No audio yet. Click + Add audio, or drop sound files here" if not self.sounds else
                                   "No audio found" if self.words else "No audio in this category")
        self.show_buttons()
        self.read_next()

    def name_card(self, item, sound):
        there = sound.sound().is_file()
        kind = ("linked file" if sound.linked else "own copy") if there else "missing"
        name = self.ui.audioList.fontMetrics().elidedText(sound.name(), Qt.TextElideMode.ElideRight, PICTURE.width() - 10)
        item.setText(f"{name}\n{length_text(sound.seconds)} · {kind}")
        about = ("It is your own file. If you move it, click Find file…" if sound.linked else
                 "Kexvyn has its own copy, so your file can be moved or deleted")
        item.setToolTip(f"{sound.name()}\n{about}\n{sound.sound()}\nChanged {when(sound.changed)}")

    def current(self):
        """The selected sound, or None."""
        item = self.ui.audioList.currentItem()
        return item and next((s for s in self.sounds if str(s.folder) == item.data(FOLDER_ROLE)), None)

    def show_buttons(self):
        ui, sound = self.ui, self.current()
        there = bool(sound) and sound.sound().is_file()
        ui.audioNameEdit.setEnabled(sound is not None)
        ui.audioNotesEdit.setEnabled(sound is not None)
        ui.audioDeleteButton.setEnabled(sound is not None)
        ui.audioFolderButton.setEnabled(there)
        ui.audioUseButton.setEnabled(there)
        ui.audioFindButton.setVisible(bool(sound and sound.linked) and not there)
        if self.playing_of and (not sound or str(sound.folder) != self.playing_of):
            self.stop()  # one sound at a time: the one now selected
        elif not self.playing_of:
            self.set_length(sound)
        ui.audioPlayButton.setEnabled(there)
        ui.audioSeekSlider.setEnabled(there)
        self.show_details(sound)

    # ----- the sounds' shapes, read in the background
    def shape_of(self, sound):
        """The shape when it is known. Otherwise None, and it is put in the line to be read."""
        key = str(sound.folder)
        if key not in self.shapes:
            shape = audio_library.kept_shape(sound)
            if shape is None:
                waiting = self.wanted + ([self.task.sound] if self.task else [])
                if sound.sound().is_file() and all(str(other.folder) != key for other in waiting):
                    self.wanted.append(sound)
                return None
            self.shapes[key] = shape
        return self.shapes[key]

    def read_next(self):
        if self.task is not None or not self.wanted:
            return
        sound = self.wanted.pop(0)
        self.task = Task(lambda: audio_library.read_shape(sound), self)
        self.task.sound = sound
        self.task.done.connect(self.shape_read)
        self.task.start()

    def shape_read(self, task):
        task.wait()
        self.task = None
        key = str(task.sound.folder)
        self.shapes[key] = task.result or []  # [] when it can't be read: the note stays, and no second try
        cards = self.ui.audioList
        self.draw_cards({key})
        self.read_next()

    def draw_cards(self, keys):
        """Draw these cards' pictures again. keys: their folders, as text."""
        cards = self.ui.audioList
        for row in range(cards.count()):
            key = cards.item(row).data(FOLDER_ROLE)
            sound = next((s for s in self.sounds if str(s.folder) == key), None) if key in keys else None
            if sound:
                cards.item(row).setIcon(card_picture(sound, self.shapes.get(key), self.button_on(key)))

    def button_on(self, key):
        """The button for this sound's card: pause while it plays, play while it is paused, else none."""
        if key != self.playing_of:
            return ""
        return "pause" if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState else "play"

    def on_button(self, place):
        """True when this place in the list of cards is on the button."""
        cards = self.ui.audioList
        item = cards.itemAt(place)
        if not item or not self.playing_of or item.data(FOLDER_ROLE) != self.playing_of:
            return False
        card = cards.visualItemRect(item)
        middle = QPointF(card.center().x(), card.top() + 8 + PICTURE.height() / 2)  # 8: the card's padding
        return (QPointF(place) - middle).manhattanLength() <= BUTTON * 1.4

    # ----- the right-click menu
    def card_menu(self, place):
        """The menu of the sound under the mouse. Its rows click the buttons that do the same, and a row is left out when
        its button is grey or hidden."""
        ui, card = self.ui, dividers.card_at(self.ui.audioList, place)
        if card is None:
            return
        ui.audioList.setCurrentItem(card)
        menu = QMenu(ui)

        def add(text, button):
            if button.isEnabled() and not button.isHidden():
                menu.addAction(text, button.click)
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        add("Pause" if playing else "Play", ui.audioPlayButton)
        add("Use as music", ui.audioUseButton)
        menu.addSeparator()
        menu.addAction("Rename\tF2", self.rename)
        self.move_menu(menu)
        menu.addSeparator()
        add("Show in folder", ui.audioFolderButton)
        add("Find file…", ui.audioFindButton)
        menu.addSeparator()
        menu.addAction("Delete\tDel", ui.audioDeleteButton.click)
        self.show_menu(menu)
        menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    # ----- the player. It only listens: the file is never changed
    def play_pause(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
            return
        sound = self.current()
        if not sound or not sound.sound().is_file():
            return
        self.output.setVolume(self.ui.audioVolumeSlider.value() / 100)
        line = self.ui.audioSeekSlider
        if not self.playing_of:
            if line.value() >= line.maximum() - 200:  # left at the end: from the start again
                line.setValue(0)
            self.start_at = self.ui.audioSeekSlider.value()
            self.playing_of = str(sound.folder)
            self.player.setSource(QUrl.fromLocalFile(str(sound.sound())))
        self.player.play()

    def play_from_start(self):
        self.stop()
        self.ui.audioSeekSlider.setValue(0)
        self.play_pause()

    def stop(self):
        """Silence, and let go of the file, so it can be deleted or moved."""
        self.playing_of, self.start_at = "", 0
        if not self.player.source().isEmpty():
            self.player.stop()
            self.player.setSource(QUrl())
        self.set_length(self.current())
        self.show_playing()

    def status_changed(self, status):
        loaded = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia)
        if self.start_at and status in loaded:
            at, self.start_at = self.start_at, 0
            self.player.setPosition(at)  # it can't be set before the file is loaded
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            QTimer.singleShot(0, self.ui, self.ended)  # not from inside the player's own signal

    def ended(self):
        self.stop()
        self.ui.audioSeekSlider.setValue(0)

    def set_volume(self, value):
        self.ui.audioVolumeValue.setText(f"{value}%")
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.output.setVolume(value / 100)

    def set_length(self, sound):
        """The line at the start, as long as this sound."""
        line = self.ui.audioSeekSlider
        length = round(sound.seconds * 1000) if sound else 0
        kept = line.value() if line.property("of") == (str(sound.folder) if sound else "") else 0
        line.setProperty("of", str(sound.folder) if sound else "")
        line.blockSignals(True)
        line.setRange(0, length)
        line.setPageStep(10_000)
        line.setSingleStep(1000)
        line.setValue(kept)
        line.blockSignals(False)
        self.show_clock()

    def seek(self, at):
        """The user moved the line."""
        if self.playing_of:
            if self.start_at:
                self.start_at = at
            else:
                self.player.setPosition(at)
        self.show_clock()

    def show_time(self):
        """The player moved on: so does the line, unless it is being dragged."""
        line = self.ui.audioSeekSlider
        if self.playing_of and not self.start_at and not line.isSliderDown():
            line.blockSignals(True)
            line.setValue(self.player.position())
            line.blockSignals(False)
            self.show_clock()

    def show_clock(self):
        line = self.ui.audioSeekSlider
        self.ui.audioTimeLabel.setText(f"{length_text(line.value() / 1000)} / {length_text(line.maximum() / 1000)}")

    def show_playing(self):
        playing = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        theme.set_icon(self.ui.audioPlayButton, "pause" if playing else "play")
        self.draw_cards({self.marked, self.playing_of})
        self.marked = self.playing_of

    # ----- the details on the right: the name of the selected one, and notes about it
    def show_details(self, sound):
        self.save_notes()  # of the one shown until now
        if sound is None or sound is not self.noted:
            self.ui.audioNameEdit.setText(sound.name() if sound else "")
            self.ui.audioNameEdit.setCursorPosition(0)  # a long name shows its start
        self.noted = sound
        box, text = self.ui.audioNotesEdit, sound.text if sound else ""
        if box.toPlainText() != text:  # or the cursor would jump while typing
            box.blockSignals(True)  # filling it in isn't typing
            box.setPlainText(text)
            box.blockSignals(False)
        highlight.boxes(self.words.split(), box)  # what is searched for

    def notes_typed(self):
        self.typed = True
        highlight.boxes(self.words.split(), self.ui.audioNotesEdit)
        self.notes_timer.start()  # again with every key, so it saves in the first pause

    def save_notes(self):
        """Save what was typed, the name too, if it isn't saved yet."""
        self.save_name()
        self.notes_timer.stop()
        if not self.typed:
            return
        self.typed = False
        sound, text = self.noted, self.ui.audioNotesEdit.toPlainText()
        if sound is None or text == sound.text:
            return
        sound.text, sound.changed = text, time.time()
        self.write(sound)

    def write(self, sound):
        """Save it. False, and said why, when that fails."""
        try:
            sound.save()
            return True
        except OSError as exc:
            QMessageBox.warning(over(self.ui), "Audio", f"It could not be saved:\n{sound.folder}\n\n{exc}")
            return False

    def shut_down(self):
        """The program is closing: keep what was typed in the last moment."""
        self.save_notes()
        self.stop()
        self.wanted.clear()
        if self.task is not None:
            self.task.wait()

    # ----- adding
    def pick_files(self):
        if not self.ask_where():
            return
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add audio", "", FILTER)
        if paths:
            self.add_files(paths)

    def ask_how(self, paths):
        """"copy", "link" or None for Cancel: one question for all the files added at once. Tests answer it."""
        what = f"“{Path(paths[0]).name}”" if len(paths) == 1 else f"these {len(paths)} files"
        box = QMessageBox(QMessageBox.Icon.Question, "Add audio", f"Copy {what} into Kexvyn?", parent=over(self.ui))
        box.setInformativeText("A copy stays when your own file is moved or deleted.\n\n"
                               "Using the file where it is takes no more room, but Kexvyn can't play it if you move it.")
        copy = box.addButton("Copy into Kexvyn", QMessageBox.ButtonRole.AcceptRole)
        link = box.addButton("Use where it is", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(copy)
        box.exec()
        clicked = box.clickedButton()
        return "copy" if clicked is copy else "link" if clicked is link else None

    def add_files(self, paths):
        """Add sound files (picked or dropped). Other files are skipped."""
        usable = [path for path in paths if str(path).lower().endswith(MUSIC_TYPES) and Path(path).is_file()]
        skipped, failed, added = len(paths) - len(usable), [], []
        if usable:
            if not self.ask_where():
                return
            how = self.ask_how(usable)
            if how is None:
                return
            place = self.view or ("", "", "")  # added while looking at a category: it goes there
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # copying a long file takes a moment
            try:
                for path in usable:
                    try:
                        added.append(audio_library.add(self.chosen, path, how == "link", place))
                    except (OSError, ValueError) as exc:
                        failed.append(f"{Path(path).name}: {exc}")
            finally:
                QApplication.restoreOverrideCursor()
        if added:
            self.ui.audioSearchEdit.clear()  # or the new one could be hidden by the search
            self.reload(added[-1].folder)
            self.say(f"Added {len(added)} files" if len(added) > 1 else f"Added “{added[0].name()[:40]}”")
        if skipped or failed:
            lines = ([f"{skipped} file{'s' if skipped != 1 else ''} skipped: only sound files can be added here."]
                     if skipped else []) + failed
            QMessageBox.information(over(self.ui), "Audio", "\n".join(lines))

    # ----- the selected one
    def rename(self):
        """F2: type another name in the details."""
        if self.current():
            self.ui.audioNameEdit.setFocus()
            self.ui.audioNameEdit.selectAll()

    def save_name(self):
        """Give the shown sound the name in the box. Left empty, or not possible: the old one is back."""
        sound, box = self.noted, self.ui.audioNameEdit
        name = box.text().strip()
        if sound is None or name == sound.name()[:box.maxLength()].strip():  # an older, longer name is left alone
            return
        if name:
            before = sound.title, sound.changed
            sound.title, sound.changed = name, time.time()
            box.setText(name)  # first: a message takes the focus, which would try again
            if not self.write(sound):
                sound.title, sound.changed = before
            cards = self.ui.audioList
            for row in range(cards.count()):  # only its card: the list stays as it is
                if cards.item(row).data(FOLDER_ROLE) == str(sound.folder):
                    self.name_card(cards.item(row), sound)
        box.setText(sound.name())

    def use(self):
        sound = self.current()
        if sound and sound.sound().is_file():
            self.stop()
            self.useWanted.emit(str(sound.sound()))

    def show_folder(self):
        sound = self.current()
        if sound and sound.sound().is_file():
            show_in_folder(sound.sound())

    def find_file(self):
        """A linked file was moved: point to where it is now."""
        sound = self.current()
        if sound is None or not sound.linked:
            return
        path, _ = QFileDialog.getOpenFileName(self.ui, f"Where is {sound.sound().name} now?",
                                              str(sound.sound().parent), FILTER)
        if path:
            sound.linked = str(Path(path).resolve())
            self.shapes.pop(str(sound.folder), None)
            self.write(sound)
            self.reload(sound.folder)

    def delete(self):
        sound = self.current()
        if sound is None:
            return
        name = sound.name()
        bin_there = gallery.system_trash_usable(sound.folder)
        question = (f"Move “{name}” to the {TRASH_NAME}?" if bin_there else
                    f"This drive has no {TRASH_NAME}, so “{name}” will be deleted for good. Delete it?")
        question += ("\n\nIt is only taken off this page. Your own file stays where it is." if sound.linked else
                     "\n\nThis is Kexvyn's copy. Your original file is not touched.\n"
                     "A video project that uses this copy will then miss it.")
        if QMessageBox.question(self.ui, "Delete audio", question) != QMessageBox.StandardButton.Yes:
            return
        self.save_notes()  # so it is whole when it is put back
        self.stop()  # or the file is held, and can't be moved
        try:
            if bin_there:
                self.deleted.append((trash_file(sound.folder), str(sound.folder), name))
            else:
                shutil.rmtree(sound.folder)
        except OSError as exc:
            QMessageBox.warning(self.ui, "Delete audio", f"{name}: {exc}")
        else:
            self.noted = None
            self.shapes.pop(str(sound.folder), None)  # a new one may get this number
            self.say(f"Moved “{name[:40]}” to the {TRASH_NAME}" if bin_there else f"Deleted “{name[:40]}”",
                     undo=bin_there)
        self.reload()

    def undo_delete(self):
        """Put the sound deleted last back; again for the one before it."""
        if not self.deleted:
            return
        where, folder, name = self.deleted.pop()
        try:
            back = Path(untrash_file(where, folder))  # beside a newer one when that has its number by now
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self.ui, "Audio", f"“{name}” was not put back.\n\n{exc}")
            self.show_buttons()
            return
        self.say(f"Put “{name[:40]}” back", undo=True)  # for the delete before it
        self.ui.audioSearchEdit.clear()
        self.view = self.view_before = None  # All, so it is seen
        self.reload(back)

    # ----- categories: the tree itself is category_list.py
    def listed(self):
        return self.sounds

    def category_root(self):
        return self.chosen

    def save_now(self):
        self.save_notes()

    def name_of(self, sound):
        return sound.name()

    def shown_item(self):
        return self.current()

    def search(self, text):
        self.save_notes()  # or words typed a moment ago would not be found
        super().search(text)

    def reread_items(self):
        self.sounds = audio_library.load_all(self.chosen) if self.chosen else []
        self.categories = category_list.categories(self.chosen, self.sounds) if self.chosen else {}

    def eventFilter(self, watched, event):
        line = self.ui.audioSeekSlider
        if watched is self.card_area:
            # a quick second click comes as a double-click: it is a click on the button too, not Play from the start
            if (event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
                    and event.button() == Qt.MouseButton.LeftButton and self.on_button(event.position().toPoint())):
                self.play_pause()
                return True
            return False
        if watched is line:
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                # the handle jumps to the click, and is then dragged from there as usual
                line.setValue(QStyle.sliderValueFromPosition(line.minimum(), line.maximum(),
                                                             round(event.position().x()), line.width()))
            return False
        return self.card_over_tree(event)
