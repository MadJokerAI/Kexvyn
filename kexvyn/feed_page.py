"""The Feed page: watches folders, such as ComfyUI's output folder, and shows their newest pictures
and clips as thumbnails, ready to be added to the Gallery.

How it keeps up without slowing the window down:
- Qt's QFileSystemWatcher tells us when a watched folder changes. We then wait a moment (more files
  usually follow) and read the folders again. Reading a folder's list of files is fast; making
  thumbnails is not.
- Thumbnails come from a background thread (ThumbMaker), newest files first, and each one is shown as
  soon as it is ready. On Windows, the ones File Explorer has already made are taken from Windows'
  own thumbnail cache (win_thumbs.py), which is very quick. Otherwise the Feed makes its own (quicker
  than asking Windows to make and store a new one). They are kept
  in memory, so a file is only read once while the app runs.
- How wide each file is compared with its height is read first (shapes.py), which is much quicker than a
  thumbnail. So the list is laid out once, and doesn't move while the thumbnails come in.
"""
import os
import statistics
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from time import localtime, strftime

from PySide6.QtCore import QBuffer, QEvent, QFileSystemWatcher, QIODevice, QItemSelectionModel, QMimeData, QObject, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QDrag, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPen, QPixmap,
                           QShortcut)
from PySide6.QtWidgets import (QApplication, QFileDialog, QInputDialog, QListView, QListWidgetItem, QMenu, QMessageBox, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem)

from . import civitai, comfy, icons, menus, overlay, shapes, theme, video, win_thumbs
from .add_window import ItemWindow
from .compare import CompareWindow, Picture
from .find import FindBar, TextFinder
from .search_texts import SearchTexts
from .drag_label import put_label
from .gallery import THUMB_WIDTH, TRASH_NAME, Gallery, grab_frame, is_image, is_video, kept_in, trash_file, untrash_file
from .gallery_page import Task, draw_frame, frame_edge, same_folder, show_in_folder
from .viewer import (AGAIN_ANOTHER, AGAIN_ASK, AGAIN_SAME, FOLLOW_EACH, FOLLOW_STAY, HEARD_ALL, HEARD_FRONT, SAVE_NEW, SAVE_ORIGINAL, SIDE_CENTER, SIDE_KEXVYN, SIDE_LEFT, SIDE_RIGHT, SIZE_LAST,
                     SIZE_MAXIMIZED, SIZE_PICTURE, SIZE_WINDOW, Viewer)
from .new_files import NewFiles
from .notify_window import NotifyWindow
from .prompt_panel import SettingsSheet
from .sounds import SOUNDS, EndSound
from .widgets import (fit_row, FloatingMessage, PromptDivider, RowWheel, Spinner, copy_setting, copy_text, flash_saved, load_ui, over, settings_text, show_settings,
                      shown_settings, wrap_buttons)

PATH_ROLE = Qt.ItemDataRole.UserRole
ADDED_ROLE = Qt.ItemDataRole.UserRole + 1  # True when the file is already in a gallery
CHANGED_ROLE = Qt.ItemDataRole.UserRole + 2  # when the file was changed
GREEN = "#4ade80"  # the tick of a file already in a gallery
SELECTED = "#2563eb"  # the frame around a selected file, when names are off
NARROWEST, WIDEST = 0.4, 3.0  # how wide a file's place can be, compared with its height
SAME_SHAPE = 0.015  # shapes closer than this are the same: a thumbnail's size is rounded to whole pixels
SHAPE_BATCH = 0.5  # seconds: in the background they are read this long, then the list is laid out with them
SHAPE_TIME = 0.1  # seconds: new files' shapes are read at once for this long, the rest in the background
NAME_ROOM = 100  # pixels: with names, a file's place is at least this wide, so a narrow picture's name can be read
READERS = min(8, os.cpu_count() or 2)  # files a search reads at the same time: a clip is mostly waiting for FFprobe
REFILL_PAUSE = 2000  # ms: while files are read, the list is filled with new matches at most this often
TYPING_MANY, TYPING_PAUSE = 2000, 300  # with this many files, a search waits until the typing pauses this many ms
TICK_ROOM = "\u2003\u2002"  # wide spaces in front of the name, where the tick is drawn
THUMB_SIDE = 320  # pixels: thumbnails are made this big, then drawn at the size the slider asks for
ICON_ROOM = 200_000_000  # bytes: the memory drawn files may take; the ones not seen for longest are dropped first
MOST_SHOWN = 3000  # newest files shown; a folder with years of output would otherwise make a huge list
MOST_WATCHED = 300  # subfolders watched for changes, at most
AGAIN = (1, 2, 4, 8, 15, 30)  # seconds to wait before each new try of a thumbnail that couldn't be made
FRESH = 10  # seconds: a file changed this short ago may still be being written
SCAN_PAUSE = 700  # ms to wait after a change before reading the folders: files often arrive in a burst
ALL = ""  # the folder list's first row: every watched folder
VIEWER, WINDOWS = "viewer", "windows"  # what a double-click opens a file in (chosen in Settings)
SIZES = {"feedSmallButton": 100, "feedMediumButton": 140, "feedLargeButton": 220}  # thumbnail sizes, in pixels


def drawn_shape(shape):
    return max(NARROWEST, min(WIDEST, shape))


def file_key(path):
    """The same file, however its path is written (C:/a and c:\\A on Windows)."""
    return os.path.normcase(os.path.abspath(str(path)))


def scan(folders, depth=3, alone=()):
    """Every picture and clip in these folders and their subfolders (up to depth levels down), as
    (path, the watched folder it is in, time changed, size), and the subfolders found, for watching.
    alone: those of the folders whose subfolders are left out."""
    files, subfolders = [], []

    def walk(folder, root, level):
        try:
            entries = list(os.scandir(folder))
        except OSError:  # gone, or not allowed in
            return
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if level < depth and not entry.name.startswith("."):
                        subfolders.append(entry.path)
                        walk(entry.path, root, level + 1)
                elif is_image(entry.name) or is_video(entry.name):
                    stat = entry.stat()
                    files.append((entry.path, root, stat.st_mtime, stat.st_size))
            except OSError:  # removed while we were looking
                continue
    for folder in folders:
        walk(folder, folder, depth if folder in alone else 0)
    return files, subfolders


# The orders the list can be in: (what is kept in the settings, what the dropdown says, what a file is sorted by).
def has_subfolders(folder):
    """Whether scan() would find a folder in this one."""
    try:
        with os.scandir(folder) as entries:
            return any(entry.is_dir(follow_symlinks=False) and not entry.name.startswith(".") for entry in entries)
    except OSError:
        return False


# A file is (path, watched folder, time changed, size), so nothing has to be read to sort them.
SORTS = (("newest", "Newest", lambda found: -found[2]),
         ("oldest", "Oldest", lambda found: found[2]),
         ("name", "Name A–Z", lambda found: os.path.basename(found[0]).casefold()),
         ("name_back", "Name Z–A", lambda found: os.path.basename(found[0]).casefold()),
         ("largest", "Largest file", lambda found: -found[3]),
         ("smallest", "Smallest file", lambda found: found[3]))
BACKWARDS = {"name_back"}


def searchable(path):
    """Everything a search looks in for one file: its name, and the prompts and settings stored in it."""
    try:
        positive, negative, settings = comfy.read(path)
    except Exception:  # noqa: BLE001  a file being written, or not one ComfyUI made
        positive, negative, settings = "", "", []
    return "\n".join([Path(path).name, positive, negative, *(f"{name}\n{value}" for name, value in settings)]).casefold()


def has_words(text, term):
    """True when every word of what was typed is in the text, or in the names of the Civitai numbers in it."""
    text = civitai.names.with_names(text)
    return all(word in text for word in term.casefold().split())


def make_thumb(path, temp, side=THUMB_SIDE):
    """A small picture of the file, at most side pixels on its longer side. Null if it can't be read yet
    (a clip that is still being written, say)."""
    if side == THUMB_SIDE:
        image = win_thumbs.thumbnail(path, side, cached_only=True)  # one Windows already made: fastest
        if not image.isNull():
            return image
    if is_video(path):
        if not video.FFMPEG:
            return QImage()
        frame = Path(temp) / f"frame{threading.get_ident()}.jpg"
        frame.unlink(missing_ok=True)
        if not any(grab_frame(path, frame, at, max(side, THUMB_WIDTH)) for at in (0.5, 0)):
            return QImage()
        image = QImage(str(frame))
    else:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > side:
            # read at the small size straight away: much faster than reading it whole and shrinking it
            reader.setScaledSize(size.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
    if image.isNull():
        return image
    if max(image.width(), image.height()) > side:
        image = image.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image


class SmallPicture:
    """A thumbnail, packed as a JPEG in memory: about 20 KB instead of 225, and there is one for every file the Feed has
    shown. Unpacking it, when its file is drawn, takes less than a thousandth of a second."""
    def __init__(self, image):
        """Made in the background, as packing takes a little longer."""
        self.width, self.height, self.data = image.width(), image.height(), b""
        if image.isNull():
            return
        # only the pixels: Qt also keeps the text in a PNG, and ComfyUI's workflow is larger than the thumbnail itself
        bare = QImage(image.constBits(), self.width, self.height, image.bytesPerLine(), image.format())
        bare.setColorTable(image.colorTable())
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        bare.save(buffer, *(("PNG",) if image.hasAlphaChannel() else ("JPG", 90)))  # a JPEG can't be see-through
        self.data = bytes(buffer.data())

    def image(self):
        """The picture again. Null if it couldn't be read."""
        return QImage.fromData(self.data)


class Again:
    """A file to look at once more (see look_again)."""
    def __init__(self, path, changed):
        self.path, self.changed = path, changed
        self.state = None  # its time and size when it was looked at last
        self.tries, self.due = 0, time.monotonic() + AGAIN[0]


class ThumbMaker(QThread):
    """Makes thumbnails in the background, a few at a time, in the order asked for."""
    AT_ONCE = max(1, min(4, (os.cpu_count() or 2) // 2))  # more is hardly quicker, and other programs need the processor too
    made = Signal(str, object, float, int)  # path, its thumbnail (null: couldn't be read), time changed, side asked for

    def __init__(self, parent=None, pack=False):
        """pack: the thumbnails are to be kept, so each is given as a SmallPicture instead of a QImage."""
        super().__init__(parent)
        self.pack = pack
        self.wanted = []  # (path, time changed, how many pixels on its longer side), the first one next
        self.lock = threading.Condition()
        self.stopping = False
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-feed-", ignore_cleanup_errors=True)

    def want(self, files):
        """Replace the list of thumbnails to make: what is no longer shown is not made."""
        with self.lock:
            self.wanted = list(files)
            self.lock.notify_all()

    def add(self, file):
        """One more, after the others."""
        with self.lock:
            if file not in self.wanted:
                self.wanted.append(file)
                self.lock.notify_all()

    def first(self, paths):
        """Make these before the others: they are in view."""
        with self.lock:
            self.wanted.sort(key=lambda file: file[0] not in paths)  # the rest keeps its order

    def stop(self):
        with self.lock:
            self.stopping = True
            self.lock.notify_all()
        self.wait()
        self.temp.cleanup()

    def run(self):
        helpers = [threading.Thread(target=self.work, daemon=True) for _ in range(self.AT_ONCE - 1)]
        for helper in helpers:
            helper.start()
        self.work()
        for helper in helpers:
            helper.join()

    def work(self):
        """One of the threads: each takes the next file from the list until Kexvyn closes."""
        win_thumbs.start_thread()
        try:
            self.make_wanted()
        finally:
            win_thumbs.end_thread()

    def make_wanted(self):
        while True:
            with self.lock:
                while not self.wanted and not self.stopping:
                    self.lock.wait()
                if self.stopping:
                    return
                path, changed, side = self.wanted.pop(0)
            try:
                image = make_thumb(path, self.temp.name, side)
                made = SmallPicture(image) if self.pack else image
            except Exception:  # noqa: BLE001  one bad file must not stop the rest
                made = SmallPicture(QImage()) if self.pack else QImage()
            self.made.emit(path, made, changed, side)


def short_name(name, metrics, room):
    """A file's name, shortened when it is wider than room, so that the number at its end is seen: first without its
    ending (.png), then cut in the middle, or with little room at the start."""
    if metrics.horizontalAdvance(name) <= room:
        return name
    stem = Path(name).stem
    if metrics.horizontalAdvance(stem) <= room:  # on Mac and Linux, elidedText() also cuts a text that just fits
        return stem
    where = Qt.TextElideMode.ElideMiddle if room >= 100 else Qt.TextElideMode.ElideLeft
    return metrics.elidedText(stem, where, room)


class TickDelegate(QStyledItemDelegate):
    """Draws a file in the grid as usual, with a green tick in front of its name when it is in a gallery.
    Without names, only the picture is drawn, filling its place, with the tick in its top left corner."""
    names = True

    def __init__(self, page):
        super().__init__(page.ui.feedList)
        self.page = page

    def initStyleOption(self, opt, index):
        """The picture comes from the page when the file is drawn, so only files that have been in view take memory."""
        super().initStyleOption(opt, index)
        opt.features |= QStyleOptionViewItem.ViewItemFeature.HasDecoration
        opt.icon = self.page.icon_for(index.data(PATH_ROLE), index.data(CHANGED_ROLE))
        opt.decorationSize = self.page.picture_size(index.data(PATH_ROLE), index.data(CHANGED_ROLE))
        if self.names and opt.rect.width() > 20:  # being drawn, not measured
            tick = opt.fontMetrics.horizontalAdvance(TICK_ROOM) if index.data(ADDED_ROLE) else 0
            style = opt.widget.style() if opt.widget else QApplication.style()
            box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
            opt.text = short_name(opt.text, opt.fontMetrics, box.width() - 8 - tick)

    def paint(self, painter, option, index):
        if not self.names:
            self.paint_without_name(painter, option, index)
            self.paint_facts(painter, option.rect, index)
            return
        opt = QStyleOptionViewItem(option)
        if not index.data(ADDED_ROLE):
            super().paint(painter, option, index)
            self.initStyleOption(opt, index)
            self.paint_facts(painter, self.picture_place(opt), index)
            return
        self.initStyleOption(opt, index)
        opt.text = TICK_ROOM + opt.text  # leave room for the tick
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        # where the name was drawn: centred in its box, or cut short with … when it is too long
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        shown = opt.fontMetrics.elidedText(opt.text, opt.textElideMode, box.width() - 6)
        left = box.left() + max(0, (box.width() - opt.fontMetrics.horizontalAdvance(shown)) // 2)
        size = opt.fontMetrics.height() - 2
        # a selected file is on blue, in light mode too: there the bright green is the one that can be seen
        green = GREEN if opt.state & QStyle.StateFlag.State_Selected else theme.color(GREEN).name()
        painter.drawPixmap(left + 1, box.center().y() - size // 2 + 1, icons.pixmap("check", green, size))
        self.paint_facts(painter, self.picture_place(opt), index)

    @staticmethod
    def picture_place(opt):
        """Where in its place the picture is drawn, when there is a name under it."""
        style = opt.widget.style() if opt.widget else QApplication.style()
        room = style.subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, opt, opt.widget)
        return QStyle.alignedRect(opt.direction, Qt.AlignmentFlag.AlignCenter, opt.icon.actualSize(opt.decorationSize), room)

    def paint_facts(self, painter, place, index):
        """The resolution, and a clip's length, along the bottom of the picture."""
        facts = self.page.overlay
        edge = frame_edge(self.page.gallery.frame, 1)  # above the line around the picture, not on it
        place = place.adjusted(edge, edge, -edge, -edge)
        if facts is not None and facts.look["on"]:
            overlay.draw(painter, place, facts.text(index.data(PATH_ROLE), index.data(CHANGED_ROLE)), facts.look)

    def paint_without_name(self, painter, option, index):
        place = option.rect
        self.page.icon_for(index.data(PATH_ROLE), index.data(CHANGED_ROLE)).paint(painter, place)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:  # a blue frame and a blue tint over the picture
            painter.setPen(QPen(QColor(SELECTED), 4))
            painter.setBrush(QColor(37, 99, 235, 60))
            painter.drawRect(place.adjusted(2, 2, -2, -2))
        if index.data(ADDED_ROLE):  # on a dark square, readable on light and dark pictures
            box = QRect(place.left() + 5, place.top() + 5, 22, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))
            painter.drawRoundedRect(box, 6, 6)
            painter.drawPixmap(box.left() + 4, box.top() + 4, icons.pixmap("check", GREEN, 14))
        painter.restore()


class FeedPage(QObject):
    changed = Signal()  # something worth remembering
    noteWanted = Signal(list, object)  # files to add to a note, and the button clicked
    generateWanted = Signal(str, object)  # a file to make again with ComfyUI, and the viewer it was asked for in or None
    promptWanted = Signal(list, object)  # files to make new prompts of, on the Prompts page, and the button clicked
    quickClipWanted = Signal(list, object)  # files to save with a preset (Quick-Clip), and the button
    shareWanted = Signal(object, object, object)  # the button for the Share menu, what gives the files, what is told how it goes
    letGoWanted = Signal(str)  # a file that is about to be deleted: the other pages close it first
    kexvynWanted = Signal()  # Open Kexvyn, in a viewer opened from outside
    key = staticmethod(file_key)  # for the viewer

    def __init__(self, gallery_page, parent_ui):
        super().__init__(parent_ui)
        self.gallery = gallery_page  # the Gallery page: where files are added, and its list of gallery folders
        self.overlay = None  # the text on the thumbnails (overlay.py), set by app.py
        self.fill_share_menu = lambda *_: None  # put the rows of the Share and Quick-Clip menus in a menu: set by app.py
        self.fill_storyboard_menu = lambda *_: None  # put the storyboards in a menu: storyboards_page.py's, set by app.py
        self.fill_quick_clip_menu = lambda *_: None
        self.ui = ui = load_ui("feed_page.ui", parent_ui)
        self.folders = []  # the watched folders, as text
        self.folder_names = {}  # a watched folder -> the user's own name for it, only in Kexvyn
        self.alone = []  # the watched folders whose subfolders are left out
        self.new_files = NewFiles(self, scan)  # the notifications, for the folders that have them
        self.new_files.openWanted.connect(self.choose_folder)
        self.files = []  # (path, watched folder, time changed, size), newest first: everything found
        self.thumbs = {}  # file_key(path) -> (time changed, its SmallPicture)
        self.shapes = shapes.Shapes()  # how wide each file is compared with its height
        self.shapes_quick, self.shapes_slow = [], []  # (path, time changed) still to read, with shapes.quick or slow
        self.shapeless = set()  # (file_key(path), time changed) of files whose shape couldn't be read
        self.shape_task = None  # reading shapes in the background
        self.usual_shape = 1.0  # for a file whose shape isn't known yet
        self.failed = {}  # file_key(path) -> (time changed, size) of files whose thumbnail couldn't be made yet
        self.again = {}  # file_key(path) -> Again: files to look at once more, as they may have been still being written
        self.known = {}  # file_key(source) -> (gallery folder, id): files already in a gallery
        self.rows = {}  # file_key(path) -> its row in the list
        self.drawn = {}  # drawn once, used for every file: placeholder squares and badge marks
        self.icons = OrderedDict()  # files as drawn in the list (see icon_for) -> (icon, bytes), the latest used last
        self.icons_size = 0  # the bytes they take together
        self.unreadable = set()  # (file_key(path), time changed) of files that couldn't be read again, sharp
        self.scanned = False
        self.dirty = True  # something changed while the page wasn't shown
        self.tasks = []
        self.closing = False
        self.viewer_size = SIZE_WINDOW  # how large the viewer opens: one of the SIZE_ choices
        self.viewer_sound = True  # the viewer plays clips with sound right now
        self.viewer_sound_start = True  # and when Kexvyn starts (chosen in Settings)
        self.viewer_volume = 100  # percent, as it was last set in the viewer
        self.end_sound = EndSound(self)  # the viewer has no file further on (chosen in Settings)
        self.viewer_volume_start = None  # the volume when Kexvyn starts, or None: the last used
        self.viewer_prompt = False  # the viewer's Prompt panel is open
        self.viewer_settings = False  # and its Settings part
        self.viewer_split = None  # and where the line between its prompts was dragged to
        self.viewer_top_bar = True  # its row of buttons at the top is shown
        self.comfy_on = False  # Connect to ComfyUI, from Settings: whether the viewers have Generate again
        self.workflows = None  # knows which files can be made again (generate.py's WorkflowFinder), set by app.py
        self.runs = None  # the file shown, when it can be made again with ComfyUI
        self.sendable = False  # whether the last file read has the workflow that ComfyUI ran
        self.prompt = (None, "", "", [])  # the last file whose prompt was read: (path, positive, negative, settings)
        self.viewer_side = SIDE_CENTER  # where it opens: one of the SIDE_ choices
        self.viewer_place = ""  # the size and place it had last, as text
        self.viewer_heard = HEARD_FRONT  # with several viewers open: one of the HEARD_ choices
        self.viewer_follow = FOLLOW_EACH  # what the page selects while you browse in the viewer
        self.viewer_again = AGAIN_SAME  # opening a file while a viewer is open: one of the AGAIN_ choices
        self.open_with = VIEWER  # what a double-click opens: Kexvyn's viewer, or the Windows program
        self.save_ask = True  # the viewer's Save asks: over the original, or as a new file
        self.save_mode = SAVE_NEW  # where Save puts it when it doesn't ask
        self.viewers = []  # the open viewers, the one in front last
        self.compares = []  # the open Compare windows
        self.delete_ask = False  # Delete asks before one file too (several at once always ask)
        self.message = FloatingMessage(ui.feedMessage, ui.feedStatus, ui.feedListCard, bar=ui.feedProgress)
        # the ComfyUI settings: "show" (a box under the prompts), "hide", or "expand" (a bar that opens upwards)
        self.settings_mode = "expand"
        self.sheet = SettingsSheet(ui.feedDetailCard, "feedSettingsSheet")
        self.sheet.toggled.connect(self.sheet.choose)
        self.sheet.toggled.connect(lambda _on: self.changed.emit())
        self.sheet_over = (ui.feedDetailCard, ui.feedPositiveCopy, ui.feedNegativeCopy, ui.feedSettingsRoom)
        self.deleted = []  # for Undo, the newest last: each is a list of (where in the Recycle Bin, the file's path)

        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _folder: self.scan_timer.start())
        self.scan_timer = QTimer(self, singleShot=True, interval=SCAN_PAUSE)
        self.scan_timer.timeout.connect(self.rescan)
        self.again_timer = QTimer(self, interval=500)  # runs only while there are files to look at again
        self.again_timer.timeout.connect(self.look_again)
        self.maker = ThumbMaker(self, pack=True)
        self.maker.made.connect(self.thumb_made)
        self.maker.start()
        self.sharpener = ThumbMaker(self)  # reads the files in view again, at the size they are shown
        self.sharpener.made.connect(self.sharp_made)
        self.sharpener.start()
        self.sharp_timer = QTimer(self, singleShot=True, interval=150)
        self.sharp_timer.timeout.connect(self.look_sharp)

        view = ui.feedList
        view.setViewMode(QListView.ViewMode.IconMode)
        view.setResizeMode(QListView.ResizeMode.Adjust)  # the grid reflows when the window is resized
        view.setMovement(QListView.Movement.Static)
        RowWheel(view)
        view.setWordWrap(False)
        view.setSelectionMode(QListView.SelectionMode.ExtendedSelection)  # Ctrl or Shift to add several at once
        for moved in (view.verticalScrollBar().valueChanged, view.verticalScrollBar().rangeChanged):
            moved.connect(self.look_soon)
        self.list_area = view.viewport()
        self.list_area.installEventFilter(self)  # a larger window shows more files, and a file can be dragged out
        self.drag_from = None  # where the mouse was pressed on a selected file, to drag it out
        view.setItemDelegate(TickDelegate(self))
        ui.feedTitleTick.setProperty("iconSize", 16)
        theme.set_icon(ui.feedTitleTick, "check", GREEN)  # in front of the name of a file that is in a gallery
        view.currentItemChanged.connect(lambda *_: self.show_details())
        view.itemSelectionChanged.connect(self.show_buttons)
        view.itemDoubleClicked.connect(lambda _row: self.double_clicked())
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        view.customContextMenuRequested.connect(self.file_menu)
        ui.feedFolderList.currentRowChanged.connect(lambda _row: self.fill_list())
        ui.feedAddFolderButton.clicked.connect(self.add_folder)
        ui.feedRemoveFolderButton.clicked.connect(self.remove_folder)
        ui.feedFolderList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        ui.feedFolderList.customContextMenuRequested.connect(self.folder_menu)
        QShortcut(QKeySequence(Qt.Key.Key_F2), ui.feedFolderList, self.rename_folder, context=Qt.ShortcutContext.WidgetShortcut)
        # the search row, as in the Gallery
        self.search_bar = FindBar(ui, "feed", self)
        self.finder = TextFinder([ui.feedPositiveView, ui.feedNegativeView, ui.feedSettingsView, self.sheet.view],
                                 self.sheet, each_word=True)
        self.filter = ""  # what is searched for in all the files; only those that have it are shown
        self.kind = 0  # which files that looks through: 0 all, 1 images, 2 videos
        self.everywhere = False  # in every watched folder, not only the chosen one
        self.texts = SearchTexts()  # everything a search looks in, per file
        self.read_task = None  # reading them in the background
        self.refill_timer = QTimer(self, singleShot=True, interval=REFILL_PAUSE)
        self.refill_timer.timeout.connect(self.fill_list)
        self.typing_timer = QTimer(self, singleShot=True, interval=TYPING_PAUSE)
        self.typing_timer.timeout.connect(self.find_changed)
        ui.feedFindCount.ensurePolished()
        ui.feedFindCount.setFixedWidth(ui.feedFindCount.fontMetrics().horizontalAdvance("8888 found · 88888 to read") + 8)
        self.spinner = Spinner(ui.feedFindBar)  # turns after the count while the search isn't done
        row = ui.feedFindBar.layout()
        row.insertWidget(row.indexOf(ui.feedFindCount) + 1, self.spinner)
        self.search_bar.changed.connect(self.typed_search)
        self.search_bar.stepped.connect(self.step_search)
        ui.feedFindThisButton.toggled.connect(self.pick_scope)
        ui.feedFindScopeCombo.activated.connect(self.scope_chosen)
        ui.feedFindFoldersButton.toggled.connect(self.find_changed)
        ui.feedFindFoldersButton.toggled.connect(lambda _on: self.changed.emit())
        ui.feedFindScopeCombo.setItemDelegate(QStyledItemDelegate(ui.feedFindScopeCombo))
        for key, text, _by in SORTS:  # not remembered: Newest at every start
            ui.feedSortCombo.addItem(text, key)
        ui.feedSortCombo.setItemDelegate(QStyledItemDelegate(ui.feedSortCombo))
        ui.feedSortCombo.activated.connect(lambda _row: self.sort_chosen())
        for check in (ui.feedImagesCheck, ui.feedVideosCheck, ui.feedHideAddedCheck):
            check.toggled.connect(lambda _on: self.fill_list())
            check.toggled.connect(lambda _on: self.changed.emit())
        ui.feedNamesCheck.toggled.connect(self.show_names)
        ui.feedSpacingSlider.valueChanged.connect(self.show_spacing)
        self.place_timer = QTimer(self, singleShot=True, interval=100)  # thumbnails arrive in a stream: one new
        self.place_timer.timeout.connect(self.place_again)  # layout for many of them
        ui.feedSizeSlider.valueChanged.connect(self.size_moved)
        for name in SIZES:
            getattr(ui, name).clicked.connect(lambda _=False, name=name: self.pick_size(name))
        self.count_text = ""  # how many files there are, in full; a small window may show less of it
        ui.feedListCard.installEventFilter(self)  # the row above the files is fitted to its width
        self.size_timer = QTimer(self, singleShot=True, interval=150)  # redraw once the slider stops moving
        self.size_timer.timeout.connect(lambda: self.resize_thumbs(self.ui.feedSizeSlider.value()))
        wrap_buttons(ui.feedFileButtons)
        ui.feedOpenButton.clicked.connect(self.open_file)
        ui.feedShowButton.clicked.connect(self.show_file)
        ui.feedNoteButton.clicked.connect(lambda: self.chosen() and self.noteWanted.emit(
            [str(path) for path in self.chosen()], ui.feedNoteButton))
        ui.feedPromptButton.clicked.connect(lambda: self.chosen() and self.promptWanted.emit(
            [str(path) for path in self.chosen()], ui.feedPromptButton))
        ui.feedGenerateButton.clicked.connect(lambda: self.can_generate() and self.generateWanted.emit(self.current(), None))
        ui.feedQuickClipButton.clicked.connect(lambda: self.chosen() and self.quickClipWanted.emit(
            [str(path) for path in self.chosen()], ui.feedQuickClipButton))
        ui.feedShareButton.clicked.connect(lambda: self.share_copy())
        ui.feedDeleteButton.clicked.connect(lambda: self.delete_files())
        ui.feedUndoButton.clicked.connect(lambda: self.undo_delete())
        ui.feedUndoButton.hide()
        ui.feedSettingsView.anchorClicked.connect(lambda url: copy_setting(ui.feedSettingsView, url))
        ui.feedCopySettingsButton.clicked.connect(
            lambda: copy_text(settings_text(shown_settings(ui.feedSettingsView)), ui.feedCopySettingsButton))
        for button, box in ((ui.feedPositiveCopy, ui.feedPositiveView), (ui.feedNegativeCopy, ui.feedNegativeView)):
            theme.set_icon(button, "copy", "#8b93a3")
            button.clicked.connect(lambda _=False, box=box, button=button: copy_text(box.toPlainText(), button))
            box.textChanged.connect(lambda box=box, button=button: button.setEnabled(bool(box.toPlainText())))
        self.divider = PromptDivider(ui.feedDetailLayout, ui.feedPositiveView, ui.feedNegativeView,
                                     ui.feedSettingsView, 0.7, self.sheet)
        self.divider.moved.connect(self.changed)
        for widget in self.sheet_over:
            widget.installEventFilter(self)  # the bar keeps its place between the prompts and the gallery folder
        self.show_settings_as(self.settings_mode)
        # only while the list has the keyboard, so Delete in a text box still deletes text
        for keys, action in ((QKeySequence.StandardKey.Delete, self.delete_files),
                             (QKeySequence.StandardKey.Undo, self.undo_delete)):
            QShortcut(QKeySequence(keys), view, context=Qt.ShortcutContext.WidgetShortcut).activated.connect(action)
        ui.feedAddButton.clicked.connect(lambda: self.add_to_gallery())
        ui.feedToItemButton.clicked.connect(lambda: self.add_to_item())
        ui.feedRemoveButton.clicked.connect(lambda: self.remove_from_gallery())
        ui.feedPreview.installEventFilter(self)  # double-click opens the file, as on the list
        ui.feedGalleryCombo.activated.connect(self.gallery_picked)
        ui.feedGalleryCombo.setItemDelegate(QStyledItemDelegate(ui.feedGalleryCombo))
        self.gallery.changed.connect(self.show_galleries)  # its folder list may have changed
        self.gallery.filesAdded.connect(self.files_added)
        self.show_spacing(ui.feedSpacingSlider.value())
        self.resize_thumbs(ui.feedSizeSlider.value(), remember=False)
        self.show_folders()
        self.show_galleries()
        self.show_details()

    def eventFilter(self, watched, event):
        if watched is self.ui.feedPreview and event.type() == QEvent.Type.MouseButtonDblClick:
            self.double_clicked()
            return True
        if watched is self.list_area and not self.closing and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            self.look_soon()
            if not self.place_timer.isActive():
                self.place_timer.start()  # wide pictures may have more or less room now
        if watched is self.list_area:
            return self.mouse_on_list(event)
        if watched is self.ui.feedListCard and event.type() == QEvent.Type.Resize:
            self.fit_row()
        if watched in self.sheet_over and event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
            self.place_sheet()
        return False

    # ----- the right-click menu
    def file_menu(self, place):
        """The menu of the file under the mouse, or of all the selected files when it is one of them. Most rows click the
        button that does the same, so the two can't come to differ. What the files can't be used for is left out."""
        ui, row = self.ui, self.ui.feedList.itemAt(place)
        if row is None:
            return
        flags = QItemSelectionModel.SelectionFlag
        ui.feedList.setCurrentItem(row, flags.NoUpdate if row.isSelected() else flags.ClearAndSelect)
        paths = [str(path) for path in self.chosen()]
        one, clips, added = len(paths) == 1, sum(map(is_video, paths)), len(self.in_gallery())
        menu = QMenu(ui)
        if one:
            menu.addAction("View", self.double_clicked)
            menu.addAction("Show in folder", self.show_file)
            menus.add_copy_path(menu, *paths)
            menu.addSeparator()
        elif len(paths) == 2 and all(is_image(path) and Path(path).is_file() for path in paths):
            menu.addAction("Compare", lambda: self.open_compare(
                [Picture(path, Path(path).name, partial(self.texts_in, path)) for path in paths]))
            menu.addSeparator()
        menu.addAction("Add to gallery" if one else f"Add {len(paths)} files to gallery", ui.feedAddButton.click)
        if added:
            menu.addAction("Remove from gallery" if one else
                           f"Remove {added} file{'s' if added > 1 else ''} from gallery", ui.feedRemoveButton.click)
        menu.addAction("Add to item…", ui.feedToItemButton.click)
        menu.addAction("Add to note…", ui.feedNoteButton.click)
        pictures = [path for path in paths if is_image(path)]
        chosen, kind = (pictures, "image") if pictures else ([path for path in paths if is_video(path)], "clip")
        if chosen:
            number = len(chosen)
            self.fill_storyboard_menu(menu.addMenu("Add to storyboard" if one else f"Add {number} {kind}{'s' if number > 1 else ''} "
                                                   "to storyboard"), chosen, self.say)
        menu.addAction("Save as prompt", ui.feedPromptButton.click)
        menu.addSeparator()
        if not one:
            menus.add_copy_path(menu, *paths)
        if one and ui.feedPositiveView.toPlainText():
            menu.addAction("Copy positive prompt", ui.feedPositiveCopy.click)
        if one and ui.feedNegativeView.toPlainText():
            menu.addAction("Copy negative prompt", ui.feedNegativeCopy.click)
        if self.comfy_on and self.can_generate():
            menu.addAction("Generate again…", ui.feedGenerateButton.click)
        if clips:
            self.fill_quick_clip_menu(
                menu.addMenu("Quick-Clip" if one else f"Quick-Clip ({clips} clip{'s' if clips > 1 else ''})"), paths, ui.window())
        self.fill_share_menu(menu.addMenu("Share"), ui.window(),
                             lambda: [path for path in paths if Path(path).is_file()], self.share_said)
        menu.addSeparator()
        delete = menu.addAction("Delete" if one else f"Delete {len(paths)} files", lambda: self.delete_files())
        delete.setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    # ----- dragging files out of the list
    def mouse_on_list(self, event):
        """A file is dragged out by pressing the mouse on it and moving. Pressed between the files, or with Ctrl or Shift,
        Qt draws its selection rectangle as usual. True: the event is taken care of here."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress:
            point = event.position().toPoint()
            on_file = self.ui.feedList.itemAt(point) is not None
            plain = event.button() == Qt.MouseButton.LeftButton and event.modifiers() == Qt.KeyboardModifier.NoModifier
            self.drag_from = point if on_file and plain else None
        elif kind == QEvent.Type.MouseButtonRelease:
            self.drag_from = None
        elif kind == QEvent.Type.MouseMove and self.drag_from is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.position().toPoint() - self.drag_from).manhattanLength() >= QApplication.startDragDistance():
                row = self.ui.feedList.itemAt(self.drag_from)
                self.drag_from = None
                if row is not None:
                    self.drag_out(row)
            return True  # or Qt would start its rectangle
        return False

    def drag_out(self, row):
        """Drag the selected files to another page of Kexvyn, or to another program. They are copied there, never moved."""
        paths = [path for path in self.chosen() if Path(path).is_file()]
        if not paths:
            return
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        drag = QDrag(self.ui.feedList)
        drag.setMimeData(data)
        put_label(drag, Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} files", self.ui.feedList)
        drag.exec(Qt.DropAction.CopyAction)

    # ----- remembered between runs
    def save(self):
        ui = self.ui
        self.keep_viewer_place()  # it may still be open when Kexvyn is closed
        return {"feed_folders": self.folders, "feed_folder_names": self.folder_names,
                "feed_without_subfolders": self.alone, "feed_notifications": self.new_files.save(),
                "feed_size": ui.feedSizeSlider.value(),
                "feed_names": ui.feedNamesCheck.isChecked(), "feed_spacing": ui.feedSpacingSlider.value(),
                "feed_images": ui.feedImagesCheck.isChecked(), "feed_videos": ui.feedVideosCheck.isChecked(),
                "feed_hide_added": ui.feedHideAddedCheck.isChecked(), "feed_double_click": self.open_with,
                "viewer_size": self.viewer_size, "viewer_side": self.viewer_side, "viewer_place": self.viewer_place,
                "viewer_again": self.viewer_again, "viewer_follow": self.viewer_follow, "viewer_heard": self.viewer_heard,
                "viewer_prompt": self.viewer_prompt, "viewer_sound": self.viewer_sound_start,
                "viewer_settings": self.viewer_settings, "viewer_prompt_split": self.viewer_split,
                "viewer_top_bar": self.viewer_top_bar,
                "feed_search_all_folders": ui.feedFindFoldersButton.isChecked(),
                "feed_search_remember": self.texts.remember,
                "feed_prompt_split": self.divider.share,
                "viewer_volume": self.viewer_volume, "viewer_volume_start": self.viewer_volume_start,
                "viewer_end_sound": self.end_sound.name, "viewer_end_volume": self.end_sound.volume,
                "edit_save_ask": self.save_ask, "edit_save_mode": self.save_mode,
                "feed_delete_ask": self.delete_ask}

    def restore(self, data):
        ui = self.ui
        if isinstance(data.get("feed_folders"), list):
            self.folders = [folder for folder in data["feed_folders"] if isinstance(folder, str) and folder]
        if isinstance(data.get("feed_folder_names"), dict):
            self.folder_names = {folder: name for folder, name in data["feed_folder_names"].items()
                                 if folder in self.folders and isinstance(name, str) and name.strip()}
        if isinstance(data.get("feed_without_subfolders"), list):
            self.alone = [folder for folder in self.folders if folder in data["feed_without_subfolders"]]
        self.new_files.restore(data.get("feed_notifications"))
        if isinstance(data.get("feed_names"), bool):
            ui.feedNamesCheck.setChecked(data["feed_names"])
        if type(data.get("feed_spacing")) is int:
            ui.feedSpacingSlider.setValue(data["feed_spacing"])  # the slider keeps it within its limits
        if type(data.get("feed_size")) is int:
            ui.feedSizeSlider.setValue(max(ui.feedSizeSlider.minimum(), min(ui.feedSizeSlider.maximum(), data["feed_size"])))
            self.size_timer.stop()
            self.resize_thumbs(ui.feedSizeSlider.value(), remember=False)  # straight away, not after the pause
        for name, check in (("feed_images", ui.feedImagesCheck), ("feed_videos", ui.feedVideosCheck),
                            ("feed_hide_added", ui.feedHideAddedCheck)):
            if isinstance(data.get(name), bool):
                check.blockSignals(True)
                check.setChecked(data[name])
                check.blockSignals(False)
        if data.get("feed_double_click") in (VIEWER, WINDOWS):
            self.open_with = data["feed_double_click"]
        if data.get("viewer_size") in (SIZE_WINDOW, SIZE_MAXIMIZED, SIZE_PICTURE, SIZE_LAST):
            self.viewer_size = data["viewer_size"]
        if data.get("viewer_side") in (SIDE_LEFT, SIDE_CENTER, SIDE_RIGHT, SIDE_KEXVYN):
            self.viewer_side = data["viewer_side"]
        if data.get("viewer_heard") in (HEARD_FRONT, HEARD_ALL):
            self.viewer_heard = data["viewer_heard"]
        if data.get("viewer_again") in (AGAIN_SAME, AGAIN_ANOTHER, AGAIN_ASK):
            self.viewer_again = data["viewer_again"]
        if data.get("viewer_follow") in (FOLLOW_EACH, FOLLOW_STAY):
            self.viewer_follow = data["viewer_follow"]
        if isinstance(data.get("viewer_place"), str):
            self.viewer_place = data["viewer_place"]
        if isinstance(data.get("viewer_prompt"), bool):
            self.viewer_prompt = data["viewer_prompt"]
        self.divider.set_share(data.get("feed_prompt_split"))
        self.viewer_split = data.get("viewer_prompt_split")  # checked by the divider when the viewer opens
        if isinstance(data.get("viewer_settings"), bool):
            self.viewer_settings = data["viewer_settings"]
        if isinstance(data.get("feed_search_all_folders"), bool):
            self.ui.feedFindFoldersButton.setChecked(data["feed_search_all_folders"])
        if data.get("feed_search_remember") is True:
            self.texts.remember = True
            self.texts.load()
        if isinstance(data.get("viewer_top_bar"), bool):
            self.viewer_top_bar = data["viewer_top_bar"]
        if isinstance(data.get("viewer_sound"), bool):
            self.viewer_sound = self.viewer_sound_start = data["viewer_sound"]
        if data.get("viewer_end_sound") in SOUNDS:
            self.end_sound.name = data["viewer_end_sound"]
        if type(data.get("viewer_end_volume")) is int and 0 < data["viewer_end_volume"] <= 100:
            self.end_sound.volume = data["viewer_end_volume"]
        if type(data.get("viewer_volume")) is int and 0 < data["viewer_volume"] <= 100:
            self.viewer_volume = data["viewer_volume"]
        if type(data.get("viewer_volume_start")) is int and 0 < data["viewer_volume_start"] <= 100:
            self.viewer_volume = self.viewer_volume_start = data["viewer_volume_start"]
        if isinstance(data.get("edit_save_ask"), bool):
            self.save_ask = data["edit_save_ask"]
        if isinstance(data.get("feed_delete_ask"), bool):
            self.delete_ask = data["feed_delete_ask"]
        if data.get("edit_save_mode") in (SAVE_NEW, SAVE_ORIGINAL):
            self.save_mode = data["edit_save_mode"]
        self.show_folders()
        self.watch()

    @property
    def viewer(self):
        """The viewer in front, or None when none is open."""
        return self.viewers[-1] if self.viewers else None

    def shut_down(self):
        self.closing = True
        self.new_files.shut_down()
        for viewer in list(self.viewers):
            viewer.close()
        self.close_compares()
        self.scan_timer.stop()
        self.sharp_timer.stop()
        self.refill_timer.stop()
        self.typing_timer.stop()
        self.maker.stop()
        self.sharpener.stop()
        for task in self.tasks:
            task.wait()
        self.shapes.save({file_key(found[0]) for found in self.files} if self.scanned else None)
        self.save_texts()

    def save_texts(self):
        """Forget the files that are gone. A watched folder that can't be reached now, such as an unplugged drive,
        keeps what was read of its files."""
        if not self.scanned:  # the folders weren't looked at: nothing is known to be gone
            self.texts.save()
            return
        here = {file_key(found[0]) for found in self.files}
        away = tuple(os.path.join(file_key(folder), "") for folder in self.folders if not Path(folder).is_dir())
        self.texts.save(lambda key: key in here or key.startswith(away))

    def shown(self):
        """The page came into view: catch up on what changed meanwhile."""
        self.show_galleries()
        self.find_known()
        if self.dirty or not self.scanned:
            self.rescan()

    # ----- watched folders
    def add_folder(self):
        start = self.folders[-1] if self.folders else ""
        folder = QFileDialog.getExistingDirectory(self.ui, "Watch a folder, such as ComfyUI's output folder", start)
        if not folder:
            return
        folder = str(Path(folder))
        if not any(same_folder(folder, known) for known in self.folders):
            inside = self.ask_subfolders(folder) if has_subfolders(folder) else True
            if inside is None:
                return  # Cancel
            self.folders.append(folder)
            if not inside:
                self.alone.append(folder)
        self.show_folders(select=folder)
        self.watch()
        self.rescan()
        self.changed.emit()

    def ask_subfolders(self, folder):
        """The question for a new folder: True with its subfolders, False without them, or None for Cancel."""
        box = QMessageBox(QMessageBox.Icon.Question, "Add folder", f"“{Path(folder).name or folder}” has subfolders. Include them too?",
                          parent=self.ui)
        box.setInformativeText("You can change this later: right-click the folder in the list.")
        include = box.addButton("Include subfolders", QMessageBox.ButtonRole.AcceptRole)
        only = box.addButton("Only this folder", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(include)
        box.exec()
        return {include: True, only: False}.get(box.clickedButton())

    def remove_folder(self):
        row = self.ui.feedFolderList.currentItem()
        folder = row.data(PATH_ROLE) if row else ALL
        if folder == ALL:
            return
        name = self.folder_name(folder)
        self.folders.remove(folder)
        self.folder_names.pop(folder, None)
        self.alone = [other for other in self.alone if other != folder]
        self.new_files.choices.pop(folder, None)
        self.new_files.refresh()
        self.show_folders()
        self.watch()
        self.rescan()
        self.say(f"Stopped watching {name}. Nothing was deleted.")
        self.changed.emit()

    def folder_name(self, folder):
        """What a watched folder is called here: the user's own name for it, or else the folder's."""
        return self.folder_names.get(folder) or Path(folder).name or folder

    def rename_folder(self):
        """Give the chosen folder another name in Kexvyn. Without a name it has the folder's own again."""
        folder = self.chosen_folder()
        if folder == ALL:
            return
        name, accepted = QInputDialog.getText(self.ui, "Rename folder", "Name, only in Kexvyn. The folder itself keeps its own:",
                                              text=self.folder_name(folder))
        if accepted:
            self.name_folder(folder, name.strip()[:100])

    def name_folder(self, folder, name=""):
        if name and name != Path(folder).name:
            self.folder_names[folder] = name
        else:
            self.folder_names.pop(folder, None)
        self.show_folders()
        self.show_details()  # it is named there too
        self.changed.emit()

    def include_subfolders(self, folder, on):
        """Show the files in this folder's subfolders too, or only its own."""
        self.alone = [other for other in self.alone if other != folder] + ([] if on else [folder])
        self.new_files.refresh(again=[folder])  # the files that are looked at now aren't new
        self.show_folders()
        self.rescan()
        self.say(f"{'With' if on else 'Without'} the subfolders of {self.folder_name(folder)}")
        self.changed.emit()

    def folder_menu(self, place):
        """The right-click menu of a watched folder."""
        view = self.ui.feedFolderList
        row = view.itemAt(place)
        folder = row.data(PATH_ROLE) if row else ALL
        if folder == ALL:
            return
        view.setCurrentItem(row)
        menu = QMenu(view)
        menu.addAction("Rename…\tF2", self.rename_folder)
        if folder in self.folder_names:
            menu.addAction(f"Use its own name, {Path(folder).name[:40]}", lambda: self.name_folder(folder))
        menu.addAction("Open folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder))).setEnabled(Path(folder).is_dir())
        inside = menu.addAction("Include subfolders", lambda: self.include_subfolders(folder, folder in self.alone))
        inside.setCheckable(True)
        inside.setChecked(folder not in self.alone)
        menu.addAction("Notifications…", lambda: self.ask_notifications(folder))
        menu.addSeparator()
        menu.addAction("Stop watching", self.remove_folder)
        self.show_menu(menu)
        menu.deleteLater()

    def ask_notifications(self, folder):
        """What should happen when new files come into this folder?"""
        window = NotifyWindow(self.ui, self.folder_name(folder), self.new_files.choice(folder), self.new_files.sounds_folder)
        if window.exec() == NotifyWindow.DialogCode.Accepted:
            choice = window.choice()
            self.new_files.set_choice(folder, choice)
            self.show_folders()  # its tip says it too
            self.say(f"Notifications are {'on' if choice.on else 'off'} for {self.folder_name(folder)}")
            self.changed.emit()
        window.deleteLater()

    def choose_folder(self, folder):
        """Show this watched folder's files. From a notification."""
        view = self.ui.feedFolderList
        for row in range(view.count()):
            if folder != ALL and view.item(row).data(PATH_ROLE) == folder:
                view.setCurrentRow(row)

    def show_folders(self, select=None):
        """The folder list: All folders first, then each watched folder by its name here, with its whole path on hover."""
        view = self.ui.feedFolderList
        before = view.currentItem().data(PATH_ROLE) if view.currentItem() else ALL
        select = before if select is None else select
        view.blockSignals(True)
        view.clear()
        if self.folders:
            QListWidgetItem("All folders", view).setData(PATH_ROLE, ALL)
        for folder in self.folders:
            row = QListWidgetItem(self.folder_name(folder), view)
            row.setData(PATH_ROLE, folder)
            notifies = self.new_files.tip(folder)
            row.setToolTip((folder if Path(folder).is_dir() else f"Not found: {folder}") +
                           ("\nWithout its subfolders" if folder in self.alone else "") + (f"\n{notifies}" if notifies else ""))
            if not Path(folder).is_dir():
                row.setText(f"{row.text()}  (not found)")
        rows = [view.item(i) for i in range(view.count())]
        view.setCurrentItem(next((row for row in rows if row.data(PATH_ROLE) == select), rows[0] if rows else None))
        view.blockSignals(False)
        self.ui.feedRemoveFolderButton.setEnabled(bool(self.folders))

    def chosen_folder(self):
        row = self.ui.feedFolderList.currentItem()
        return row.data(PATH_ROLE) if row else ALL

    def watch(self, subfolders=()):
        """Tell the watcher which folders to keep an eye on: the watched ones and their subfolders."""
        wanted = [folder for folder in self.folders if Path(folder).is_dir()] + list(subfolders)[:MOST_WATCHED]
        old = self.watcher.directories()
        # the watcher writes folders its own way (C:/a), so they are compared by file_key
        wanted_keys, old_keys = {file_key(folder) for folder in wanted}, {file_key(folder) for folder in old}
        gone = [folder for folder in old if file_key(folder) not in wanted_keys]
        new = [folder for folder in wanted if file_key(folder) not in old_keys]
        if gone:
            self.watcher.removePaths(gone)
        if new:
            self.watcher.addPaths(new)

    def rescan(self):
        """Read the watched folders again, and show what is new. Only while the page is in view;
        otherwise it is done when the page is shown."""
        if self.closing:
            return
        if not self.ui.isVisible():
            self.dirty = True
            return
        self.dirty = False
        self.scanned = True
        files, subfolders = scan([folder for folder in self.folders if Path(folder).is_dir()], alone=self.alone)
        files.sort(key=lambda found: found[2], reverse=True)  # newest first
        self.files = files
        self.watch(subfolders)
        self.fill_list()

    # ----- the list of files
    def candidates(self):
        """The files a list or a search looks at: of the chosen folder and kind, in the chosen order."""
        ui, folder = self.ui, self.chosen_folder()
        images, videos = ui.feedImagesCheck.isChecked(), ui.feedVideosCheck.isChecked()
        if self.filter:  # the search's own dropdown chooses the kind, and it can look in every folder
            images, videos = self.kind == 1, self.kind == 2
            folder = ALL if self.everywhere else folder
        hide_added = ui.feedHideAddedCheck.isChecked()
        shown = []
        for path, root, changed, size in self.files:
            if folder != ALL and root != folder:
                continue
            if images != videos and not (is_image if images else is_video)(path):
                continue
            if hide_added and file_key(path) in self.known:
                continue
            shown.append((path, root, changed, size))
        return self.in_order(shown)

    def in_order(self, files):
        key, _text, by = SORTS[max(0, self.ui.feedSortCombo.currentIndex())]
        if key == "newest":
            return files  # as the folders were read
        return sorted(files, key=by, reverse=key in BACKWARDS)

    def sort_chosen(self):
        view = self.ui.feedList
        self.fill_list()
        if view.currentItem() and view.currentItem().isSelected():
            view.scrollToItem(view.currentItem())
        else:
            view.scrollToTop()

    def wanted(self):
        """The files to show: while searching, those that have the words."""
        shown = self.candidates()
        if self.filter:
            shown = [found for found in shown if self.matches(found[0], found[2])]
        return shown

    def matches(self, path, changed):
        """While a file is still unread, only its name can match."""
        text = self.texts.get(file_key(path), changed)
        if text is None:
            text = Path(path).name.casefold()
        return has_words(text, self.filter)

    # ----- the search row
    def unread(self):
        return [(path, changed) for path, _root, changed, _size in self.candidates()
                if self.texts.get(file_key(path), changed) is None]

    def start_reading(self):
        """Read the prompts of the files not read yet, in the background, SHAPE_BATCH seconds at a time."""
        if self.read_task is not None or self.closing or not self.filter:
            return
        waiting = self.unread()
        if not waiting:
            return

        def work():
            found, stop = [], time.perf_counter() + SHAPE_BATCH
            with ThreadPoolExecutor(READERS) as readers:
                for start in range(0, len(waiting), READERS):
                    group = waiting[start:start + READERS]
                    texts = readers.map(searchable, [path for path, _changed in group])
                    found += [(path, changed, text) for (path, changed), text in zip(group, texts)]
                    if self.closing or time.perf_counter() > stop:
                        break
            return found
        self.tasks = [task for task in self.tasks if not task.isFinished()]
        self.read_task = Task(work, self)
        self.tasks.append(self.read_task)
        self.read_task.done.connect(self.texts_read)
        self.read_task.start()

    def texts_read(self, task):
        self.read_task = None
        if self.closing or not task.result:
            return
        for path, changed, text in task.result:
            self.texts.put(file_key(path), changed, text)
        # the list is only filled again when one of them belongs on it, and not for every batch
        new = self.filter and any(self.would_show(path, changed, text) for path, changed, text in task.result)
        self.start_reading()
        done = self.read_task is None
        if new and (done or not self.rows) or done and self.refill_timer.isActive():
            self.fill_list()  # the first matches, or the last
            return
        if new and not self.refill_timer.isActive():
            self.refill_timer.start()
        self.show_search_count()

    def would_show(self, path, changed, text):
        """A match that isn't on the list yet, and is new enough to be on it."""
        if file_key(path) in self.rows or not has_words(text, self.filter):
            return False
        view = self.ui.feedList
        if view.count() < MOST_SHOWN:
            return True
        last = view.item(view.count() - 1).data(PATH_ROLE)
        both = [found for found in self.files if found[0] in (path, last)]
        return len(both) == 2 and self.in_order(both)[0][0] == path

    def pick_scope(self, *_):
        """This file, or the All files dropdown; the one in use is blue."""
        combo = self.ui.feedFindScopeCombo
        active = not self.ui.feedFindThisButton.isChecked()
        self.ui.feedFindFoldersButton.setEnabled(active)  # This file looks in one file only
        if combo.property("active") != active:
            combo.setProperty("active", active)
            combo.style().unpolish(combo)  # so the style sheet sees the change
            combo.style().polish(combo)
        self.find_changed()

    def scope_chosen(self, _index):
        this = self.ui.feedFindThisButton
        if this.isChecked():
            this.setChecked(False)  # pick_scope follows
        else:
            self.pick_scope()

    def typed_search(self, term):
        """With many files, searching all of them waits for a pause in the typing."""
        if term and not self.ui.feedFindThisButton.isChecked() and len(self.files) >= TYPING_MANY:
            self.typing_timer.start()  # again with every letter
            self.spinner.set_busy(True)
        else:
            self.find_changed()

    def find_changed(self, *_):
        self.typing_timer.stop()
        ui, term = self.ui, self.search_bar.term()
        every = "" if ui.feedFindThisButton.isChecked() else term.casefold()
        kind = ui.feedFindScopeCombo.currentIndex() if every else 0
        everywhere = bool(every) and ui.feedFindFoldersButton.isChecked()
        if (every, kind, everywhere) != (self.filter, self.kind, self.everywhere):
            self.filter, self.kind, self.everywhere = every, kind, everywhere
            for check in (ui.feedImagesCheck, ui.feedVideosCheck):
                check.setEnabled(not every)  # the dropdown chooses while searching
            self.fill_list()  # also marks the selected file, through show_details
            if every and ui.feedList.currentRow() < 0 and ui.feedList.count():
                ui.feedList.setCurrentRow(0)  # so its matches show
            elif not every and ui.feedList.currentItem():
                ui.feedList.scrollToItem(ui.feedList.currentItem())  # what was found stays in view
        else:
            self.mark_search()

    def mark_search(self):
        """Colour what is searched for in the selected file's prompts and settings."""
        self.finder.search(self.search_bar.term())
        self.show_search_count()

    def show_search_count(self):
        term, path = self.search_bar.term(), self.current()
        text, found = self.finder.position()
        reading = len(self.unread()) if self.filter else 0
        if not found and term and path:
            known = self.texts.known.get(file_key(path))
            searched = known[1] if known else searchable(path)
            if has_words(searched, term):
                text, found = "Found outside the prompts", True  # its name, or settings that aren't shown
        listed = self.ui.feedList.count()
        if reading:
            text, found = f"{listed} found · {reading} to read", True
        elif self.filter and not path and listed:  # no file is selected, so there is no match to count
            text, found = f"{listed} found", True
        self.spinner.set_busy(bool(reading) or self.typing_timer.isActive())
        self.search_bar.show_count(text if term else "", found)

    def step_search(self, direction):
        """The next or previous match. When searching all files, on from one file to the next."""
        if self.typing_timer.isActive():
            self.find_changed()  # Enter doesn't wait
            return
        view = self.ui.feedList
        inside = 0 <= self.finder.index + direction < len(self.finder.matches)
        if self.filter and not inside and view.count() > 1:
            view.setCurrentRow((view.currentRow() + direction) % view.count())  # its matches are marked
            if direction < 0:
                self.finder.go_to(-1)
        else:
            self.finder.step(direction)
        self.show_search_count()

    def fill_list(self):
        ui, view = self.ui, self.ui.feedList
        self.refill_timer.stop()  # whatever it waited for is put on the list now
        shown = self.wanted()
        total = len(shown)
        shown = shown[:MOST_SHOWN]
        self.read_shapes(shown)
        ui.feedEmptyLabel.setVisible(not shown)
        view.setVisible(bool(shown))
        ui.feedListCard.layout().activate()  # so the list has its real width before the files are laid out in it
        selected = {row.data(PATH_ROLE) for row in view.selectedItems()}
        current = view.currentItem().data(PATH_ROLE) if view.currentItem() else None
        scroll = view.verticalScrollBar().value()
        view.blockSignals(True)
        view.clear()
        self.rows = {}
        waiting = []
        for path, _root, changed, _size in shown:
            row = QListWidgetItem(Path(path).name, view)
            row.setData(PATH_ROLE, path)
            row.setData(CHANGED_ROLE, changed)
            row.setData(ADDED_ROLE, file_key(path) in self.known)
            row.setToolTip(self.tip_for(path))
            row.setSizeHint(self.cell(path, changed))
            self.rows[file_key(path)] = row
            if path in selected:
                row.setSelected(True)
            if path == current:
                view.setCurrentItem(row, QItemSelectionModel.SelectionFlag.NoUpdate)  # keeps the selection as it is
            thumb = self.thumbs.get(file_key(path))
            if (not thumb or thumb[0] != changed) and self.failed.get(file_key(path), (None,))[0] != changed:
                waiting.append((path, changed, THUMB_SIDE))
        view.blockSignals(False)
        view.verticalScrollBar().setValue(scroll)
        self.maker.want(waiting)
        self.look_soon()
        ui.feedEmptyLabel.setText(
            "No files found" if self.filter and self.files else
            "Add a folder to watch, such as ComfyUI's output folder." if not self.folders else
            "No pictures or clips here yet. New ones show up by themselves." if not self.files else
            "Nothing to show with these choices.")
        count = f"{total} file{'s' if total != 1 else ''}" if self.folders else ""
        if total > MOST_SHOWN:
            count = f"The first {MOST_SHOWN} of {total} files"
        self.count_text = count
        self.fit_row()
        self.show_details()
        self.show_buttons()
        self.start_reading()

    # ----- the files' shapes, read before their thumbnails are made
    def read_shapes(self, shown):
        """The newest at once, as many as there is time for; the rest in the background."""
        files = [(path, changed) for path, _root, changed, _size in shown]
        self.shapes_quick, self.shapes_slow = [file for file in files if self.shape_unknown(*file)], []
        stop, found = time.perf_counter() + SHAPE_TIME, []
        for path, changed in self.shapes_quick:
            if time.perf_counter() > stop:
                break
            found.append((path, changed, shapes.quick(path)))
        self.keep_shapes(found, quick=True)
        self.guess_shape(files)
        self.start_shapes()

    def shape_unknown(self, path, changed):
        key = file_key(path)
        return self.shapes.get(key, changed) is None and (key, changed) not in self.shapeless

    def guess_shape(self, files):
        """What a file probably looks like until its shape is read: the middle one of those known."""
        known = [shape for path, changed in files if (shape := self.shapes.get(file_key(path), changed))]
        self.usual_shape = statistics.median_low(known) if known else 1.0

    def keep_shapes(self, found, quick):
        """Keep what was read: (path, time changed, shape). A clip quick couldn't read is tried the slow way later."""
        done = {(path, changed) for path, changed, _shape in found}
        self.shapes_quick = [file for file in self.shapes_quick if file not in done]
        self.shapes_slow = [file for file in self.shapes_slow if file not in done]
        for path, changed, shape in found:
            if shape is not None:
                self.shapes.put(file_key(path), changed, shape)
            elif self.shape_unknown(path, changed):  # its thumbnail may have told it meanwhile
                if quick and is_video(path):
                    self.shapes_slow.append((path, changed))
                else:
                    self.shapeless.add((file_key(path), changed))

    def start_shapes(self):
        """Read the shapes still missing in the background, SHAPE_BATCH seconds at a time: the quick ones, then
        the slow ones."""
        # a thumbnail may have told some of them meanwhile
        self.shapes_quick = [file for file in self.shapes_quick if self.shape_unknown(*file)]
        self.shapes_slow = [file for file in self.shapes_slow if self.shape_unknown(*file)]
        quick, wanted = bool(self.shapes_quick), self.shapes_quick or self.shapes_slow
        if self.shape_task is not None or self.closing or not wanted:
            return
        read = shapes.quick if quick else shapes.slow

        def work():
            found, stop = [], time.perf_counter() + SHAPE_BATCH
            for path, changed in wanted:
                found.append((path, changed, read(path)))
                if self.closing or time.perf_counter() > stop:
                    break
            return found
        self.tasks = [task for task in self.tasks if not task.isFinished()]
        self.shape_task = Task(work, self)
        self.tasks.append(self.shape_task)
        self.shape_task.done.connect(lambda task: self.shapes_read(task, quick))
        self.shape_task.start()

    def shapes_read(self, task, quick):
        self.shape_task = None
        if self.closing:
            return
        self.keep_shapes(task.result or (), quick)
        self.guess_shape([(row.data(PATH_ROLE), row.data(CHANGED_ROLE)) for row in self.rows.values()])
        self.place_again()
        if task.result:
            self.start_shapes()

    def where(self, path):
        """The gallery a file is in, as "Cats 0003", or ""."""
        found = self.known.get(file_key(path))
        return f"{Path(found[0]).name} {found[1]}" if found else ""

    def tip_for(self, path):
        where = self.where(path)
        return path + (f"\nAlready in the gallery: {where}" if where else "")

    def picture_size(self, path, changed):
        """How large a file is drawn: as high as the size chosen, and as wide as the picture then is, so no
        room is wasted beside it. Until its shape is known, as wide as most others."""
        side = self.ui.feedSizeSlider.value()
        shape = self.shapes.get(file_key(path), changed)
        if shape is None:
            shape = self.usual_shape
        width, height = side * drawn_shape(shape), side
        view = self.ui.feedList
        room = max(80, view.width() - 42 - 2 * view.spacing())  # 42: the scroll bar, the list's edges and a name's frame
        if width > room:  # wider than the list: smaller, so all of it shows
            width, height = room, height * room / width
        if self.ui.feedNamesCheck.isChecked():
            width = max(width, min(side, NAME_ROOM))
        return QSize(round(width), round(height))

    def cell(self, path, changed):
        """The room a file takes in the list: with names, a frame around it and a line for the name too."""
        size = self.picture_size(path, changed)
        return size + QSize(12, 34) if self.ui.feedNamesCheck.isChecked() else size

    def icon_for(self, path, changed):
        """The file as it is drawn in the list, centred in its place (see picture_size). Drawn when the file comes
        into view, and kept for next time: the sharp one when it is there (see look_sharp), else the thumbnail.
        A file still waiting for its thumbnail gets a grey place that is drawn once and shared."""
        size, ratio = self.picture_size(path, changed), self.ui.devicePixelRatioF()
        for sharp in (True, False):
            key = self.icon_key(path, changed, size, sharp)
            if key in self.icons:
                self.icons.move_to_end(key)  # used just now: the last to be dropped
                return self.icons[key][0]
        kind = "film" if is_video(path) else "image"
        thumb = self.thumbs.get(file_key(path))
        if thumb and thumb[0] == changed:
            return self.keep_icon(key, self.draw_icon(thumb[1].image(), size, kind))
        shared = ("square", kind, size.width(), size.height(), ratio, theme.color("#1d2027").name())  # a new one in light or dark mode
        if shared not in self.drawn:
            self.drawn[shared] = self.draw_icon(None, size, kind)
        return self.drawn[shared]

    def icon_key(self, path, changed, size, sharp):
        return file_key(path), changed, size.width(), size.height(), self.ui.devicePixelRatioF(), sharp

    def keep_icon(self, key, icon):
        """Keep a drawn file, and drop those not seen for the longest time when they take too much memory."""
        _path, _changed, width, height, ratio, sharp = key
        for old in (key, (*key[:-1], False)) if sharp else (key,):  # the soft one isn't needed beside a sharp one
            if old in self.icons:
                self.icons_size -= self.icons.pop(old)[1]
        self.icons[key] = icon, round(width * height * ratio * ratio) * 4  # 4 bytes for each pixel
        self.icons_size += self.icons[key][1]
        while self.icons_size > ICON_ROOM and len(self.icons) > 1:
            self.icons_size -= self.icons.popitem(last=False)[1][1]
        return icon

    def draw_icon(self, image, size, kind):
        """A picture in its place, with its badge and the Gallery's line around it. No image: a grey square."""
        ratio = self.ui.devicePixelRatioF()
        square = QPixmap(round(size.width() * ratio), round(size.height() * ratio))
        square.fill(Qt.GlobalColor.transparent)
        frame = self.gallery.frame
        edge = frame_edge(frame, ratio)
        room = square.rect().adjusted(edge, edge, -edge, -edge)  # a little smaller, so the line covers nothing of it
        painter = QPainter(square)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if image is not None:
            shown = image.scaled(room.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
            near_x, near_y = (max(2, side * SAME_SHAPE) for side in (room.width(), room.height()))
            if 0 < room.width() - shown.width() <= near_x or 0 < room.height() - shown.height() <= near_y:
                # a rounding error: fill the place, so no hairline shows beside the picture
                shown = image.scaled(room.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation)
            left, top = (square.width() - shown.width()) // 2, (square.height() - shown.height()) // 2
            painter.drawImage(left, top, shown)
            picture = shown.rect().translated(left, top)
        else:  # not made yet, or it can't be read
            painter.fillRect(room, theme.color("#1d2027"))
            painter.setPen(theme.color("#6b7280"))
            painter.drawText(square.rect(), Qt.AlignmentFlag.AlignCenter, "Video" if kind == "film" else "Image")
            picture = room
        painter.save()
        painter.translate(picture.left() - edge, picture.top() - edge)
        draw_frame(painter, picture.width() + 2 * edge, picture.height() + 2 * edge, frame, ratio)
        painter.restore()
        # a small badge in the picture's top right corner: a film frame for a clip, a picture for an image
        badge, gap = round(22 * ratio), round(5 * ratio)
        if picture.width() > badge + 2 * gap and picture.height() > badge + 2 * gap:
            box = picture.adjusted(picture.width() - badge - gap, gap, 0, 0)
            box.setSize(QSize(badge, badge))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 150))  # dark see-through, readable on light and dark pictures
            painter.drawRoundedRect(box, 6 * ratio, 6 * ratio)
            mark = self.drawn.get(("mark", kind, ratio))
            if mark is None:  # drawn from its shape once, then reused
                mark = icons.pixmap(kind, "#ffffff", 14, ratio)
                mark.setDevicePixelRatio(1)  # this square is drawn in real pixels until it is finished
                self.drawn[("mark", kind, ratio)] = mark
            painter.drawPixmap(box.x() + (badge - mark.width()) // 2, box.y() + (badge - mark.height()) // 2, mark)
        painter.end()
        square.setDevicePixelRatio(ratio)
        return QIcon(square)

    def draw_again(self):
        """Every picture again, after another line around them was picked, or light or dark mode."""
        self.icons.clear()
        self.icons_size = 0
        self.drawn.clear()
        self.fill_list()

    def redraw(self, row):
        self.ui.feedList.viewport().update(self.ui.feedList.visualItemRect(row))

    def thumb_made(self, path, small, changed, _side):
        key, row = file_key(path), self.rows.get(file_key(path))
        if row is not None and row.data(CHANGED_ROLE) != changed:
            return  # the file has changed since, and its new thumbnail is asked for
        if not small.data:
            self.failed[key] = (changed, None)
        known = self.again.get(key)
        if small.data and time.time() - changed > FRESH:
            self.again.pop(key, None)
        elif known is None or known.changed != changed:
            self.again[key] = Again(path, changed)
            self.again_timer.start()
        if not small.data:
            return
        self.thumbs[key] = (changed, small)
        self.failed.pop(key, None)
        known, shape = self.shapes.get(key, changed), small.width / small.height
        if known is None or abs(drawn_shape(shape) / drawn_shape(known) - 1) > SAME_SHAPE:
            self.shapes.put(key, changed, shape)  # its shape isn't read yet, or not right
        if row is not None:
            if row.sizeHint() != self.cell(path, changed):
                row.setSizeHint(self.cell(path, changed))
                if not self.place_timer.isActive():
                    self.place_timer.start()
            self.redraw(row)
            self.look_soon()
            if row is self.ui.feedList.currentItem():
                self.show_preview(path)

    def look_again(self):
        """The Feed often sees a file while ComfyUI is still writing it, or while another program holds it, and Windows
        doesn't tell when that is over. So look at such a file again, a few times, with longer and longer pauses."""
        now = time.monotonic()
        for key, file in list(self.again.items()):
            if file.due is None or file.due > now:
                continue
            try:
                found = os.stat(file.path)
            except OSError:  # it is gone
                del self.again[key]
                continue
            state, failed = (found.st_mtime, found.st_size), key in self.failed
            if state != file.state and (file.state or found.st_mtime != file.changed):  # it grows: wait until it is finished
                file.tries, file.due = 0, now + AGAIN[0]
            elif found.st_mtime == file.changed and not failed:
                del self.again[key]  # finished, and its thumbnail is there
                continue
            else:
                file.tries += 1
                file.due = now + AGAIN[file.tries] if file.tries < len(AGAIN) else None  # None: that was the last time
                if found.st_mtime != file.changed:
                    self.scan_timer.start()  # finished since: read it as a changed file
                elif file.changed == self.failed[key][0]:
                    del self.failed[key]
                    self.maker.add((file.path, file.changed, THUMB_SIDE))
            file.state = state
        if not any(file.due for file in self.again.values()):
            self.again_timer.stop()

    # ----- sharp pictures: drawn larger than its thumbnail, a file in view is read again, at the size it is shown
    def sharp_side(self, path, changed):
        """How many pixels the file needs on its longer side, or 0 when its thumbnail is sharp enough."""
        size = self.picture_size(path, changed)
        side = round(max(size.width(), size.height()) * self.ui.devicePixelRatioF())
        return side if side > THUMB_SIDE * 1.1 else 0

    def look_soon(self, *_):
        if not self.sharp_timer.isActive():
            self.sharp_timer.start()

    def look_sharp(self):
        """The files in view: make their thumbnails first, and ask for those that aren't sharp yet. What was asked for
        before and has scrolled away is not read."""
        view, wanted, in_view = self.ui.feedList, [], set()
        if self.closing or not view.isVisible():
            return
        seen = view.viewport().rect()
        for row in self.rows.values():
            if not view.visualItemRect(row).intersects(seen):
                continue
            path, changed = row.data(PATH_ROLE), row.data(CHANGED_ROLE)
            in_view.add(path)
            side = self.sharp_side(path, changed)
            if not side:
                continue
            key = self.icon_key(path, changed, self.picture_size(path, changed), True)
            if key in self.icons:
                self.icons.move_to_end(key)  # in view: the last to be dropped
            elif (file_key(path), changed) not in self.unreadable:
                wanted.append((path, changed, side))
        self.maker.first(in_view)
        self.sharpener.want(wanted)

    def sharp_made(self, path, image, changed, side):
        row = self.rows.get(file_key(path))
        if image.isNull():
            self.unreadable.add((file_key(path), changed))  # its thumbnail is shown instead
        elif row is not None and row.data(CHANGED_ROLE) == changed:
            if side != self.sharp_side(path, changed):  # the size was changed meanwhile
                self.look_soon()
                return
            size = self.picture_size(path, changed)
            icon = self.draw_icon(image, size, "film" if is_video(path) else "image")
            self.keep_icon(self.icon_key(path, changed, size, True), icon)
            self.redraw(row)

    def pick_size(self, name):
        """Small, Medium or Large: that size at once, and the slider moves there."""
        self.set_size(SIZES[name])

    def set_size(self, size):
        slider = self.ui.feedSizeSlider
        slider.blockSignals(True)  # no redraw for each step: one, right away
        slider.setValue(size)
        slider.blockSignals(False)
        self.size_timer.stop()
        self.resize_thumbs(size)

    def mark_size(self, size):
        """The button for this size is blue; with the slider anywhere else, none is."""
        for name, side in SIZES.items():
            getattr(self.ui, name).setChecked(side == size)
        self.ui.feedSizeSlider.setToolTip(f"Thumbnail size: {size} px")

    def fit_row(self):
        """The row above the files, fitted to the width there is."""
        ui = self.ui
        fixed = (ui.feedSortCombo, ui.feedNamesCheck, ui.feedSmallButton, ui.feedMediumButton, ui.feedLargeButton)
        fit_row(ui.feedListCard, ui.feedListTop, fixed, ui.feedCountLabel, self.count_text, ui.feedSpacingTitle,
                (ui.feedSizeSlider, ui.feedSpacingSlider))

    def size_moved(self, value):
        self.mark_size(value)
        self.size_timer.start()  # starts again with every step, so the grid is redrawn only when it stops

    def resize_thumbs(self, value, remember=True):
        ui = self.ui
        self.mark_size(value)
        ui.feedList.setIconSize(QSize(value, value))
        if self.rows:
            self.fill_list()
        if remember:
            self.changed.emit()

    def show_names(self, on):
        """Filenames on or off: without them there is no line for the name, and no frame around each file."""
        self.ui.feedList.itemDelegate().names = on
        self.resize_thumbs(self.ui.feedSizeSlider.value())

    def show_spacing(self, value):
        self.ui.feedSpacingSlider.setToolTip(f"The space between the files: {value} px")
        self.ui.feedList.setSpacing(value)
        self.changed.emit()

    def place_again(self):
        """Lay the files out again after their shapes became known or the window was resized, with the same
        file still at the top."""
        view = self.ui.feedList
        if self.closing:
            return
        top = next((view.item(i) for i in range(view.count())
                    if view.visualItemRect(view.item(i)).bottom() > 0), None) if view.verticalScrollBar().value() else None
        for row in self.rows.values():
            size = self.cell(row.data(PATH_ROLE), row.data(CHANGED_ROLE))
            if row.sizeHint() != size:
                row.setSizeHint(size)
        view.doItemsLayout()
        self.look_soon()
        if top is not None:
            view.scrollToItem(top, QListView.ScrollHint.PositionAtTop)

    # ----- the chosen file
    def chosen(self):
        """The selected files, in the order shown."""
        view = self.ui.feedList
        return [view.item(i).data(PATH_ROLE) for i in range(view.count()) if view.item(i).isSelected()]

    def current(self):
        row = self.ui.feedList.currentItem()
        return row.data(PATH_ROLE) if row else None

    def in_gallery(self, paths=None):
        """The selected files (or these) that are in a gallery, as (file, gallery folder, id)."""
        return [(path, *self.known[file_key(path)]) for path in (paths or self.chosen()) if file_key(path) in self.known]

    def can_generate(self):
        """One file is selected, and the workflow ComfyUI ran is in it. It was looked for when the prompt was read."""
        return self.chosen() == [self.runs] and self.runs == self.current()

    def show_buttons(self):
        ui, chosen = self.ui, self.chosen()
        ui.feedAddButton.setEnabled(bool(chosen))
        ui.feedNoteButton.setEnabled(bool(chosen))
        ui.feedPromptButton.setEnabled(bool(chosen))
        ui.feedGenerateButton.setEnabled(self.can_generate())
        ui.feedShareButton.setEnabled(bool(chosen))
        ui.feedDeleteButton.setEnabled(bool(chosen))
        many = len(chosen) > 1
        ui.feedShareButton.setToolTip(
            (f"Share {len(chosen)} files: save or copy them" if many else "Share: save or copy it") + " without the prompt, "
            f"workflow or other hidden data. The original{'s are' if many else ' is'} not changed")
        ui.feedQuickClipButton.setEnabled(any(is_video(path) for path in chosen))
        ui.feedAddButton.setText(f"+ Gallery ({len(chosen)})" if len(chosen) > 1 else "+ Gallery")
        ui.feedAddButton.setToolTip(f"Add {len(chosen)} files to the gallery folder above" if len(chosen) > 1 else
                                    "Add to the gallery folder above")
        ui.feedToItemButton.setEnabled(bool(chosen))
        ui.feedToItemButton.setToolTip(f"Add {f'{len(chosen)} files' if many else 'it'} to an item that is already in the "
                                       "gallery folder above. You choose which one")
        # − Gallery (remove from it): only for files that are in one; the tooltip names the gallery
        found = self.in_gallery()
        galleries = {file_key(root): Path(root).name for _path, root, _id in found}
        button = ui.feedRemoveButton
        button.setEnabled(bool(found))
        where = (next(iter(galleries.values())) if len(galleries) == 1 else "galleries" if galleries else "gallery")
        button.setText(f"− Gallery ({len(found)})" if len(found) > 1 else "− Gallery")
        button.setToolTip(f"Remove from {where}. The gallery's copy is removed; your own file here is not touched."
                          if found else "Select a file that is in a gallery (it has a green tick)")

    def show_details(self):
        ui, path = self.ui, self.current()
        for button in (ui.feedOpenButton, ui.feedShowButton):
            button.setEnabled(bool(path))
        ui.feedPreview.setToolTip("Double-click to see it large" if path else "")
        if not path:
            ui.feedPreview.clear()
            ui.feedTitle.setText("Nothing selected")
            ui.feedTitle.setToolTip("")
            ui.feedTitleTick.hide()
            ui.feedMeta.setText("")
            ui.feedFacts.setText("")
            ui.feedPositiveView.setPlainText("")
            ui.feedNegativeView.setPlainText("")
            for view in (ui.feedPositiveView, ui.feedNegativeView):
                view.setPlaceholderText("")
            self.show_rows([], "")
            self.mark_search()
            return
        ui.feedTitle.setText(Path(path).name)
        ui.feedTitle.setToolTip(path)
        ui.feedTitleTick.setVisible(file_key(path) in self.known)
        found = next((entry for entry in self.files if entry[0] == path), None)
        parts = []
        if found:
            _path, root, changed, size = found
            inside = Path(path).parent
            parts.append(self.folder_name(root) + ("" if same_folder(inside, root) else f" / {inside.relative_to(root)}"))
            parts.append(strftime("%Y-%m-%d %H:%M", localtime(changed)))
            parts.append(f"{size / 1e6:.1f} MB" if size >= 1e5 else f"{size / 1e3:.0f} KB")
        where = self.where(path)
        if where:
            parts.append(f"In the gallery: {where}")
        ui.feedMeta.setText("   ·   ".join(parts))
        ui.feedFacts.setText(shapes.facts(path))
        positive, negative, settings = self.read_prompt(path)
        self.runs = path if self.sendable else None
        ui.feedGenerateButton.setEnabled(self.can_generate())
        self.show_rows(settings, "No settings found in this file")
        ui.feedPositiveView.setPlainText(positive)
        ui.feedNegativeView.setPlainText(negative)
        ui.feedPositiveView.setPlaceholderText("No prompt found in this file")
        ui.feedNegativeView.setPlaceholderText("No negative prompt found in this file")
        self.show_preview(path)
        self.mark_search()

    # ----- the ComfyUI settings
    def show_rows(self, rows, nothing):
        show_settings(self.ui.feedSettingsView, rows)
        self.ui.feedSettingsView.setPlaceholderText(nothing)
        self.ui.feedCopySettingsButton.setEnabled(bool(rows))
        self.sheet.show_rows(rows, nothing)
        self.place_sheet()

    def show_settings_as(self, mode):
        """As chosen in the main Settings: "show", "hide" or "expand"."""
        ui, self.settings_mode = self.ui, mode
        for widget in (ui.feedSettingsLabel, ui.feedCopySettingsButton, ui.feedSettingsView):
            widget.setVisible(mode == "show")
        ui.feedSettingsRoom.setVisible(mode == "expand")  # an empty place in the layout, where the closed bar lies
        self.sheet.setVisible(mode == "expand")
        self.place_sheet()

    def place_sheet(self):
        ui = self.ui
        tight = self.settings_mode == "show" or not ui.feedFindBar.isHidden()  # the settings' box, or the search row
        height = 90 if tight and ui.feedDetailCard.height() < 700 else 140  # in a low window they need the room
        if ui.feedPreview.minimumHeight() != height:
            ui.feedPreview.setMinimumHeight(height)
            QTimer.singleShot(0, self, lambda: self.current() and self.show_preview(self.current()))  # at its new size
        if self.settings_mode == "expand":
            below = ui.feedDetailCard.height() - ui.feedSettingsRoom.geometry().bottom() - 1
            self.sheet.place(ui.feedNegativeCopy.y() - 4, ui.feedPositiveCopy.y() - 4, below)

    def read_prompt(self, path):
        try:
            positive, negative, settings, graphs = comfy.read_all(path)
        except Exception:  # noqa: BLE001  a file being written, or not one ComfyUI made
            positive, negative, settings, graphs = "", "", [], {}
        self.sendable = "prompt" in graphs
        self.prompt = (path, positive, negative, settings)
        return positive, negative, settings

    @staticmethod
    def texts_in(path):
        """As read_prompt(), for a file that isn't the selected one: the Feed's own details don't change."""
        try:
            return comfy.read_all(path)[:3]
        except Exception:  # noqa: BLE001  as above
            return "", "", []

    def prompt_of(self, path):
        """The file's positive and negative prompt and settings, for the viewer. Mostly read already, for the Feed."""
        return self.prompt[1:] if self.prompt[0] == path else self.read_prompt(path)

    def show_preview(self, path):
        """The selected file, bigger. A picture is read again at this size; a clip shows its thumbnail."""
        label = self.ui.feedPreview
        ratio = label.devicePixelRatioF()
        box = QSize(max(1, label.width() - 8), max(1, label.height() - 8)) * ratio
        image = QImage()
        if is_image(path):
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            if reader.size().isValid():
                reader.setScaledSize(reader.size().scaled(box, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
        if image.isNull():
            thumb = self.thumbs.get(file_key(path))
            image = thumb[1].image() if thumb else QImage()
        if image.isNull():
            label.setText("Loading…" if is_video(path) else "This file can't be shown")
            return
        picture = QPixmap.fromImage(image.scaled(box, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
        picture.setDevicePixelRatio(ratio)
        label.setPixmap(picture)

    def double_clicked(self):
        """A double-click on a file: Kexvyn's viewer, or the Windows program, as chosen in Settings."""
        if self.open_with == WINDOWS:
            self.open_file()
        else:
            self.open_viewer()

    def set_open_with(self, choice):
        if choice in (VIEWER, WINDOWS) and choice != self.open_with:
            self.open_with = choice
            self.changed.emit()

    def set_viewer_size(self, size):
        self.viewer_size = size
        self.changed.emit()

    def set_viewer_again(self, again):
        self.viewer_again = again
        self.changed.emit()

    def set_viewer_follow(self, follow):
        """From Settings: whether the page selects each file you go to in the viewer. Now too."""
        self.viewer_follow = follow
        if self.viewer is not None:
            self.viewer.follow()
        self.changed.emit()

    def set_viewer_heard(self, heard):
        """From Settings: only the viewer in front plays sound, or all that are open. Now too."""
        self.viewer_heard = heard
        for viewer in self.viewers:
            viewer.sound_on = self.viewer_sound
        self.hear_viewers()
        self.changed.emit()

    def set_viewer_side(self, side):
        self.viewer_side = side
        self.changed.emit()

    def set_viewer_sound(self, on):
        """From Settings: clips play with sound, or not. Now, and each time Kexvyn starts."""
        self.viewer_sound = self.viewer_sound_start = on
        for viewer in self.viewers:
            viewer.sound_on = on
        self.use_viewer_sound()

    def set_end_sound(self, name=None, volume=None):
        """From Settings: the sound at the first and last file, and how loud."""
        sound = self.end_sound
        sound.name, sound.volume = name or sound.name, volume or sound.volume
        self.changed.emit()

    def set_viewer_volume_start(self, percent):
        """From Settings: the volume Kexvyn starts with (and has from now), or None for the last used."""
        self.viewer_volume_start = percent
        if percent:
            self.viewer_volume = percent
        self.use_viewer_sound()

    def use_viewer_sound(self):
        for viewer in self.viewers:
            viewer.volume = self.viewer_volume
            viewer.set_sound(viewer.wants_sound())
        self.changed.emit()

    def keep_viewer_volume(self, percent):
        self.viewer_volume = percent
        self.changed.emit()

    def keep_viewer_place(self, viewer=None):
        """Remember this viewer's size and place (else the one in front's), for Last used."""
        viewer = viewer or self.viewer
        place = viewer.place() if viewer is not None and viewer.isVisible() else None
        if place and place != self.viewer_place:
            self.viewer_place = place
            self.changed.emit()

    def set_save_choice(self, ask=None, mode=None):
        """Whether the viewer's Save asks, and where it saves when it doesn't (from Settings or the question)."""
        if ask is not None:
            self.save_ask = ask
        if mode in (SAVE_NEW, SAVE_ORIGINAL):
            self.save_mode = mode
        self.changed.emit()

    def set_delete_ask(self, ask):
        self.delete_ask = ask
        self.changed.emit()

    def open_viewer(self):
        """The chosen file large, in the viewer, which steps through the files the Feed shows, in its order."""
        path = self.current()
        if not path:
            return
        view = self.ui.feedList
        paths = [view.item(i).data(PATH_ROLE) for i in range(view.count())]
        self.show_viewer(paths, paths.index(path))

    def open_kept(self, paths, start, kept):
        """For the Gallery and the Notes page: their files in the viewer. False when Settings says the Windows
        program instead."""
        if self.open_with == WINDOWS:
            return False
        self.show_viewer(paths, start, kept)
        return True

    def open_compare(self, pictures):
        """Two pictures in a Compare window, for the Feed and the Gallery."""
        window = CompareWindow(self.ui.window(), pictures)
        self.compares.append(window)
        window.closed.connect(lambda: self.compares.remove(window) if window in self.compares else None)
        window.show()

    def close_compares(self):
        for window in list(self.compares):
            window.close()

    def close_kept_viewer(self):
        """The Gallery or the Notes page is about to move or rename files: Windows can't do that with one a viewer holds open.
        False when a viewer has unsaved changes and Cancel was picked: then they must leave the files alone."""
        return all(viewer.close() for viewer in list(self.viewers) if viewer.kept)

    def show_viewer(self, paths, start, kept=None, outside=False):
        """Show paths[start] in a viewer. With one open already: in its place, in another window or after asking, as
        Settings says."""
        if self.viewers and (self.viewer_again != AGAIN_SAME or len(self.viewers) > 1):
            wanted = file_key(paths[start])
            for viewer in self.viewers:
                if viewer.shown and file_key(viewer.shown) == wanted:
                    self.bring_forward(viewer)  # never the same file in two
                    return
        again = self.viewer_again if self.viewers else AGAIN_SAME
        if again == AGAIN_ASK:
            again = self.ask_again()
            if again is None:
                return  # Cancel
        if again == AGAIN_ANOTHER:
            self.new_viewer(paths, start, kept, outside)
            return
        old = self.viewer
        if old is None:
            self.new_viewer(paths, start, kept, outside)
        elif old.take(paths, start, kept, self.viewer_size):  # not when it has unsaved changes, and Cancel was picked
            self.bring_forward(old)

    def ask_again(self):
        """The question, when a viewer is open already: AGAIN_ANOTHER, AGAIN_SAME, or None for Cancel."""
        box = QMessageBox(QMessageBox.Icon.Question, "Kexvyn", "A viewer is already open.",
                          parent=QApplication.activeWindow() or over(self.ui))
        box.setInformativeText("Settings > Viewer can stop this question.")
        same = box.addButton("Use the same window", QMessageBox.ButtonRole.AcceptRole)
        another = box.addButton("Open another", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(same)
        box.exec()
        return {same: AGAIN_SAME, another: AGAIN_ANOTHER}.get(box.clickedButton())

    def new_viewer(self, paths, start, kept=None, outside=False):
        """One more viewer, in front of any that are open."""
        before = self.viewer
        viewer = Viewer(self, paths, start, kept, outside)
        self.viewers.append(viewer)
        viewer.destroyed.connect(lambda: self.forget_viewer(viewer))  # when it goes without being closed
        self.hear_viewers()  # the one before may fall silent
        viewer.show_sized(self.viewer_size, self.viewer_place, self.viewer_side)
        if before is not None:
            viewer.step_aside(before)
        return viewer

    def hear_viewers(self):
        """Sound for the clip in the viewer in front and none for the others, or for all: as Settings says."""
        for viewer in self.viewers:
            if viewer.clip_shown():
                viewer.set_sound(viewer.wants_sound())

    def is_front(self, viewer):
        """Also true for one that is being made and isn't on the list yet."""
        return viewer not in self.viewers or self.viewers[-1] is viewer

    def came_forward(self, viewer):
        """This viewer was clicked or brought up: now it has the sound, and the page is about its file."""
        if viewer in self.viewers and self.viewers[-1] is not viewer:
            self.viewers.remove(viewer)
            self.viewers.append(viewer)
            self.hear_viewers()
            viewer.follow()

    def bring_forward(self, viewer):
        self.came_forward(viewer)
        viewer.setWindowState(viewer.windowState() & ~Qt.WindowState.WindowMinimized)
        viewer.raise_()
        viewer.activateWindow()

    def forget_viewer(self, viewer):
        """Closed: off the list, and the one now in front has the sound."""
        if viewer in self.viewers:
            front = self.viewers[-1] is viewer
            self.viewers.remove(viewer)
            if front and self.viewers and not self.closing:
                self.hear_viewers()

    def editing(self, path, but):
        """Another viewer that is correcting this file, or None."""
        return next((viewer for viewer in self.viewers if viewer is not but and viewer.edit is not None
                     and file_key(viewer.shown) == file_key(path)), None)

    def select_only(self, path):
        """Select this file alone (the viewer shows it), so the details and buttons are about it."""
        row = self.rows.get(file_key(path))
        if row is not None:
            self.ui.feedList.setCurrentItem(row, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.ui.feedList.scrollToItem(row)

    def open_file(self):
        path = self.current()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def show_file(self):
        path = self.current()
        if path:
            show_in_folder(path)

    def share_copy(self, button=None, find_files=None):
        """The Share menu for the selected files, or for what find_files() gives (the viewer): see share.py."""
        chosen = self.chosen()
        self.shareWanted.emit(button or self.ui.feedShareButton, lambda: [
            path for path in (find_files() if find_files else chosen) if Path(path).is_file()], self.share_said)

    def share_said(self, text, state):
        self.say(text, busy=state in ("saving", "copying"))
        for viewer in self.viewers:
            viewer.share_said(text, state)

    # ----- deleting files
    def sure(self, text):
        """The question before deleting. Cancel is the button Enter presses."""
        box = QMessageBox(QMessageBox.Icon.Warning, "Feed", text, parent=QApplication.activeWindow() or over(self.ui))
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        return box.clickedButton() is delete

    def delete_files(self, paths=None):
        """Move the selected files (or these) to the Recycle Bin. Never deletes for good: a file that can't go
        there stays where it is. A copy in a gallery or a note is another file, and is not touched."""
        paths = [path for path in (paths or self.chosen()) if Path(path).is_file()]
        if not paths:
            return
        if len(paths) > 1 or self.delete_ask:
            what = Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} files"
            if not self.sure(f"Delete {what}?\n\nMoved to the {TRASH_NAME}. Undo puts "
                             f"{'it' if len(paths) == 1 else 'them'} back."):
                return
        if not self.let_go(paths):
            return  # a viewer has unsaved changes, and Cancel was picked
        gone, failed = [], []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for path in paths:
                home = kept_in(path)
                if home:  # a watched folder can be a gallery or the notes folder
                    failed.append(f"{Path(path).name}: it belongs to {home}. Remove it there instead")
                    continue
                self.letGoWanted.emit(path)  # Windows can't move a file that is open on the Video page
                try:
                    gone.append((trash_file(path), path))
                except OSError as error:
                    failed.append(f"{Path(path).name}: {error}")
        finally:
            QApplication.restoreOverrideCursor()
        if gone:
            self.deleted.append(gone)
            self.forget_files({path for _where, path in gone})
            self.say(f"Moved {Path(gone[0][1]).name if len(gone) == 1 else f'{len(gone)} files'} to the {TRASH_NAME}.", undo=True)
        for viewer in list(self.viewers):
            if not viewer.kept:
                viewer.files_gone([path for _where, path in gone])
        if failed:
            QMessageBox.warning(QApplication.activeWindow() or over(self.ui), "Feed", "Not deleted:\n\n" + "\n".join(failed[:10]))

    def let_go(self, paths):
        """Every viewer closes these files, as they are about to be deleted. False when one has unsaved changes and
        Cancel was picked: then all of them show their files again."""
        released = []
        for viewer in list(self.viewers):
            had = viewer.shown in paths
            if not viewer.let_go(paths):
                for other in released:
                    other.go(other.index)
                return False
            if had:
                released.append(viewer)
        return True

    def forget_files(self, gone):
        """Take deleted files off the list, and select the file that comes after them."""
        view = self.ui.feedList
        first = next((row for row in range(view.count()) if view.item(row).data(PATH_ROLE) in gone), 0)
        self.files = [found for found in self.files if found[0] not in gone]
        self.fill_list()
        if view.count() and not view.selectedItems():
            view.setCurrentRow(min(first, view.count() - 1))

    def undo_delete(self):
        """Put back what the last Delete moved to the Recycle Bin."""
        if not self.deleted:
            return
        back, failed = [], []
        for where, path in self.deleted.pop():
            try:
                back.append((path, untrash_file(where, path)))
            except (OSError, ValueError) as error:
                failed.append(f"{Path(path).name}: {error}")
        self.say("")
        self.rescan()
        if back:
            self.select_only(back[0][1])
            self.say(f"Put {Path(back[0][1]).name if len(back) == 1 else f'{len(back)} files'} back.", undo=True)
            # each viewer that lost one of them gets it back; with none that did, the one in front shows it
            open_ones = [viewer for viewer in self.viewers if not viewer.kept]
            lost = [viewer for viewer in open_ones if any(old in viewer.gone for old, _new in back)]
            for viewer in lost or open_ones[-1:]:
                viewer.files_back([(old, new) for old, new in back if old in viewer.gone] if lost else back)
        if failed:
            QMessageBox.warning(QApplication.activeWindow() or over(self.ui), "Feed", "Not put back:\n\n" + "\n".join(failed[:10]))

    def say(self, text, busy=False, undo=False, percent=None):
        """A short message over the bottom of the list. busy: it stays until the next one. undo: with the Undo button, when
        there is something to put back, and for longer. Ctrl+Z works after that too. percent: with a progress bar."""
        undo = undo and bool(self.deleted)
        self.ui.feedUndoButton.setVisible(undo)
        self.message.show(text, 0 if busy else self.gallery.undo_seconds if undo else 5, percent)

    # ----- the Gallery
    def show_galleries(self):
        """The gallery folders to add to: the Gallery page's list, with the folder it shows chosen."""
        combo, gallery = self.ui.feedGalleryCombo, self.gallery
        combo.blockSignals(True)
        combo.clear()
        for folder in gallery.folders:
            combo.addItem(Path(folder).name or folder, folder)
            combo.setItemData(combo.count() - 1, folder, Qt.ItemDataRole.ToolTipRole)
        if not gallery.folders:
            combo.addItem("No gallery folder yet: add one", "")
        shown = gallery.listed(gallery.gallery.root) if gallery.gallery else None
        if shown:
            combo.setCurrentIndex(gallery.folders.index(shown))
        combo.blockSignals(False)

    def gallery_picked(self, index):
        folder = self.ui.feedGalleryCombo.itemData(index)
        if folder:
            self.gallery.switch_to(folder)  # the Gallery page shows the same folder
        else:
            self.gallery.choose_folder()
        self.show_galleries()

    def has_gallery(self):
        """There is a gallery folder to add to. If not, the user is asked to choose one."""
        if not self.gallery.gallery:
            QMessageBox.information(over(self.ui), "Feed", "Choose a gallery folder to add to first.")
            self.gallery.choose_folder()
            self.show_galleries()
        return bool(self.gallery.gallery)

    def add_to_item(self):
        """+ To item: choose an item of the gallery folder, and copy the selected files into it."""
        paths = [path for path in self.chosen() if Path(path).is_file()]
        if not paths or not self.has_gallery() or not self.gallery.ready():
            return
        items = self.gallery.reload()
        name = self.gallery.gallery.root.name
        if not items:
            self.say(f"There are no items in {name} yet. Use + Gallery to make one.")
            return
        item = ItemWindow(paths, over(self.ui), items, self.gallery.gallery.root, self.gallery.selected).ask()
        if item is None:
            return
        self.say("Adding…", busy=True)

        def added(count):
            self.say(f"Added {count} file{'s' if count != 1 else ''} to {item['id']} in {name}." if count else "")
            if count == len(paths):
                flash_saved(self.ui.feedToItemButton)
        self.gallery.add_to(item, paths, then=added)

    def add_to_gallery(self, paths=None, button=None):
        """Add the selected files (or these) to the chosen gallery folder. The Gallery asks for the category, starting with
        the one used last,
        and copies them in the background; files_added() then ticks them here. button: the one clicked, when it
        isn't this page's; it turns green when every file is saved."""
        paths = [path for path in (paths or self.chosen()) if Path(path).is_file()]
        if not paths or not self.has_gallery():
            return
        self.say("Adding…", busy=True)

        def saved(ids):
            if len(ids) == len(paths):
                flash_saved(button or self.ui.feedAddButton)
        if not self.gallery.add(paths, then=saved, use_last=True):
            self.say("")  # cancelled in the category window

    def files_added(self, root, pairs):
        name = Path(root).name
        for source, item_id in pairs:
            self.known[file_key(source)] = (root, item_id)
            row = self.rows.get(file_key(source))
            if row is not None:
                row.setData(ADDED_ROLE, True)
                row.setToolTip(self.tip_for(source))
        self.say(f"Added {len(pairs)} file{'s' if len(pairs) != 1 else ''} to {name}.")
        if self.ui.feedHideAddedCheck.isChecked():
            self.fill_list()
        else:
            self.show_details()
            self.show_buttons()

    def remove_from_gallery(self, paths=None):
        """Take the selected files out of the gallery they are in. The gallery's copies go where the
        Gallery's Delete puts them, so its Undo can put them back. The files here are not touched."""
        found = self.in_gallery(paths)
        if not found:
            return
        names = Path(found[0][0]).name if len(found) == 1 else f"{len(found)} files"
        galleries = sorted({Path(root).name for _path, root, _id in found})
        if not self.gallery.confirm(f"Remove {names} from {' and '.join(galleries)}?\n\n"
                                    f"The gallery's copy is moved to the {TRASH_NAME}; Undo on the Gallery page "
                                    "puts it back. Your own file here is not touched.", "Remove"):
            return
        by_gallery = {}
        for path, root, item_id in found:
            by_gallery.setdefault(root, []).append((path, item_id))
        removed = 0
        for root, pairs in by_gallery.items():
            done = set(self.gallery.take_back(root, [item_id for _path, item_id in pairs]))
            for path, item_id in pairs:
                if item_id in done or not Path(root).is_dir():
                    self.known.pop(file_key(path), None)
                    removed += item_id in done
        self.say(f"Removed {removed} file{'s' if removed != 1 else ''} from {' and '.join(galleries)}." if removed else
                 "Those files were no longer in the gallery.")
        self.fill_list()
        self.find_known()  # a file may also be in another gallery folder: it keeps its tick then

    def find_known(self):
        """Which files are already in a gallery: read from every gallery folder's notes, in the background."""
        folders = list(self.gallery.folders)

        def work():
            known = {}
            for folder in folders:
                if self.closing:
                    break
                gallery = Gallery(folder)
                try:
                    items = gallery.load()["items"]
                except (OSError, ValueError):
                    continue
                for item in items:
                    source = gallery.info(item["id"]).get("source")
                    if isinstance(source, str) and source:
                        known[file_key(source)] = (folder, item["id"])
            return known
        self.tasks = [task for task in self.tasks if not task.isFinished()]
        task = Task(work, self)
        self.tasks.append(task)
        task.done.connect(self.known_found)
        task.start()

    def known_found(self, task):
        if self.closing or task.result is None:
            return
        if task.result != self.known:
            self.known = task.result
            if self.ui.feedHideAddedCheck.isChecked():
                self.fill_list()  # files come and go
            else:
                self.show_known()
            for viewer in self.viewers:
                viewer.show_buttons()

    def show_known(self):
        """Put the green ticks where they belong, without building the grid again."""
        for key, row in self.rows.items():
            added = key in self.known
            if bool(row.data(ADDED_ROLE)) != added:
                row.setData(ADDED_ROLE, added)
                row.setToolTip(self.tip_for(row.data(PATH_ROLE)))
        self.show_details()
        self.show_buttons()
