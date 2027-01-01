"""The Gallery page: saved videos and pictures, with the prompts that made them."""
import base64
import binascii
import html
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QItemSelectionModel, QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QDesktopServices, QDrag, QIcon, QImage, QKeySequence, QLinearGradient, QPainter,
                           QPen, QPixmap, QShortcut)
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QInputDialog, QListWidgetItem, QMessageBox,
                               QSizePolicy, QLabel, QMenu, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidgetItem, QWidget)

from . import civitai, comfy, dividers, highlight, icons, menus, overlay, shapes, subcategory_window, theme
from .compare import Picture
from .find import FindBar, TextFinder
from .drag_label import put_label
from .gallery import (IMAGE_EXTS, NO_CATEGORY, THUMBS, TRASH_NAME, VERSIONS, Gallery, default_times, in_place, place_of, export_file, export_name,
                      grab_frame, is_image, is_video, same, seconds_of)
from .marks import MARKS, dot_icon, draw_dot, mark_of
from .video import VIDEO_EXTS
from .viewer import Kept
from .prompt_panel import EDGE, HEADER, SettingsSheet, show_borrowed
from .widgets import (FOLDER_ROLE, ClickOpens, FloatingMessage, FolderCombo, PromptDivider, RowWheel, TreeHold, copy_setting, copy_text, fit_row, load_ui, over, settings_text, show_settings, shown_settings,
                      wrap_buttons)

ROLE = Qt.ItemDataRole.UserRole
ALL = "", "", ""  # in the tree: every category, see GalleryPage.view
MARKED = "\0marked"  # in place of a category there: every marked item, or with a colour after it only those. No category is called this
KINDS = ("items", "images", "videos")  # the All files dropdown, for the find bar's count
NO_POSITIVE = "No prompt found in this file"
NO_NEGATIVE = "No negative prompt found in this file"
NO_SETTINGS = "No settings found in this file"
VERSION_THUMB = 84  # the height of the pictures in the Versions strip
VERSION_THUMB_SMALLEST = 44  # and in a small window
TEXT_PAUSE = 600  # ms after the last typing before a title or comments are saved, as on the Notes page
BADGE_SIZES = (22, 33, 44)  # pixels across: Small, Medium and Large
# The badges on thumbnails: the ring and the symbol in the Kexvyn logo's colours, until changed in Settings
BADGE_DEFAULT = {"ring": "#3e88ff", "mark": "#3b82f6", "size": 44}
BADGE_ICONS = {"merge": "merge", "edit": "pencil"}  # a merged clip, and a file with edited versions
# The thin frame around each thumbnail: its colour, and its width in pixels (0 is off), until changed in Settings
FRAME_DEFAULT = {"colour": "#3e88ff", "size": 1}
FRAME_SIZES = (0, 1, 2, 3, 4)
# The orders the list can be in, as on the Feed: (its key, what the dropdown says)
SORTS = (("newest", "Newest"), ("oldest", "Oldest"), ("name", "Name A–Z"), ("name_back", "Name Z–A"),
         ("largest", "Largest file"), ("smallest", "Smallest file"))
BACKWARDS = {"newest", "name_back", "largest"}


def frame_edge(look, ratio):
    """How much room the frame takes on each side: its own width, and a pixel outside it in the background's colour,
    so a blue frame still shows on the blue of a selected item."""
    return round((look["size"] + 1) * ratio) if look["size"] else 0


def draw_frame(painter, width, height, look, ratio):
    """The frame just inside width x height."""
    if not look["size"]:
        return
    outer, inner = round(ratio), round(look["size"] * ratio)
    for inset, thick, colour in ((0, outer, theme.color("#1d2027")), (outer, inner, QColor(look["colour"]))):
        for x, y, w, h in ((inset, inset, width - 2 * inset, thick),
                           (inset, height - inset - thick, width - 2 * inset, thick),
                           (inset, inset, thick, height - 2 * inset),
                           (width - inset - thick, inset, thick, height - 2 * inset)):
            painter.fillRect(x, y, w, h, colour)


def frame_picture(look, ratio=2.0):
    """A small framed square, as Settings shows it."""
    side = round(max(BADGE_SIZES) * ratio)
    picture = QPixmap(side, side)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    edge = frame_edge(look, ratio)
    painter.fillRect(edge, edge, side - 2 * edge, side - 2 * edge, QColor("#6b7280"))
    draw_frame(painter, side, side, look, ratio)
    painter.end()
    picture.setDevicePixelRatio(ratio)
    return picture


def ring_gradient(colour, start, end):
    """A ring that shines like the logo's frame: the colour at start, fading to near black at end."""
    gradient, base = QLinearGradient(start, end), QColor(colour)
    for at, strength in ((0, 1), (0.5, 0.635), (1, 0.165)):
        gradient.setColorAt(at, QColor(round(base.red() * strength), round(base.green() * strength),
                                       round(base.blue() * strength)))
    return gradient


def badge_picture(kind, look, ratio=2.0):
    """One badge alone, in the middle of a square as big as the largest one, as Settings shows it."""
    side = max(BADGE_SIZES)
    picture = QPixmap(round(side * ratio), round(side * ratio))
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    gap = (side - look["size"]) / 2 * ratio
    draw_badge(painter, picture.width() - gap, gap, 1, ratio, kind, look)
    painter.end()
    picture.setDevicePixelRatio(ratio)
    return picture


def badge_width(painter, count, ratio, size):
    """How wide a badge is, with its number when there is more than one. Also sets the number's font."""
    font = painter.font()
    font.setPixelSize(max(1, round((8 + size * 0.18) * ratio)))
    font.setBold(True)
    painter.setFont(font)
    number = painter.fontMetrics().horizontalAdvance(str(count)) + round(size * 0.18 * ratio) if count > 1 else 0
    return round(size * ratio) + number


def draw_badge(painter, right, top, count, ratio, kind, look, size=None):
    """A dark badge with a ring like the K logo's frame (bright, fading to near black), a symbol, and the number
    when count is more than one. right, top: where its corner is. Returns where it starts, for the next one."""
    size = size or look["size"]
    width, side = badge_width(painter, count, ratio, size), round(size * ratio)
    box = QRectF(right - width, top, width, side)
    line = max(1.5, 3 * size / 44) * ratio
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(0, 0, 0, 200))
    painter.setPen(QPen(QBrush(ring_gradient(look["ring"], box.topLeft(), box.bottomRight())), line))
    painter.drawRoundedRect(box.adjusted(line / 2, line / 2, -line / 2, -line / 2), (side - line) / 2, (side - line) / 2)
    symbol, gap = size * 14 / 22, size * 4 / 22 * ratio
    # into an exact square: the icon is made for sharp screens and would otherwise be drawn at its own size
    drawn = icons.pixmap(BADGE_ICONS[kind], look["mark"], symbol, ratio)
    place = QRectF(box.left() + gap, top + gap, symbol * ratio, symbol * ratio)
    painter.drawPixmap(place, drawn, QRectF(drawn.rect()))
    if count > 1:
        painter.setPen(QColor("#ffffff"))
        painter.drawText(QRectF(box.left() + side - gap * 0.6, top, width - side + gap * 0.6, side),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, str(count))
    return box.left()


VERSION_WIDTH = 150  # the room for one version in the strip: its picture, then its name and date below
GALLERY_DRAG = "application/x-kexvyn-gallery"  # marks a drag that started in the Gallery, so it isn't added again
HOLD_EDGE, HOLD_STEP = 28, 12  # pixels: files held this close to the top or bottom of the list scroll it, this much at a time
REMOVE_FOLDER = "\0remove"  # the folder dropdown's last entry; no folder is called this
REBUILD_FOLDER = "\0rebuild"  # the entry above it
ADD_FOLDER = "\0add"  # the entry under the folders


def same_folder(a, b):
    """Two spellings of one folder (C:/a and c:\\A on Windows)."""
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def show_in_folder(path):
    """Open the folder a file is in, with the file selected where the system can do that."""
    if sys.platform == "win32":
        subprocess.Popen(f'explorer /select,"{Path(path).resolve()}"')  # Explorer wants exactly this quoting
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))
FILTER = f"Videos and images ({' '.join('*' + ext for ext in VIDEO_EXTS + IMAGE_EXTS)})"


def clock(seconds):
    return f"{int(seconds) // 60}:{seconds % 60:04.1f}"


class Task(QThread):
    """Runs one function in the background."""
    done = Signal(object)  # this task

    def __init__(self, work, parent=None):
        super().__init__(parent)
        self.work, self.result, self.error = work, None, ""

    def run(self):
        try:
            self.result = self.work()
        except Exception as exc:  # noqa: BLE001  shown to the user
            self.error = str(exc) or type(exc).__name__
        self.done.emit(self)


class AddDialog(QObject):
    """Asks for a category, and for one video also which three frames to show."""

    def __init__(self, parent, paths, data, place, at=None):
        """place: the (category, subcategory, sub-subcategory) chosen at first.
        at: the three moments picked before, for an item that is in the gallery already."""
        super().__init__()
        self.ui = ui = load_ui("gallery_add.ui", parent)
        self.path, self.data = paths[0], data
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        self.tasks = []
        self.open = True
        ui.fileLabel.setText(Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} files")
        ui.categoryCombo.addItems(sorted(data["categories"], key=str.casefold))
        ui.categoryCombo.currentTextChanged.connect(self.show_subcategories)
        ui.subcategoryCombo.currentTextChanged.connect(self.show_subsubcategories)
        ui.categoryCombo.setCurrentText(place[0] or NO_CATEGORY)
        self.show_subcategories()
        ui.subcategoryCombo.setCurrentText(place[1])
        self.show_subsubcategories()
        ui.subsubcategoryCombo.setCurrentText(place[2])
        for combo in (ui.categoryCombo, ui.subcategoryCombo, ui.subsubcategoryCombo):
            ClickOpens(combo)
        ui.saveButton.clicked.connect(ui.accept)
        ui.cancelButton.clicked.connect(ui.reject)

        self.shots = [ui.startShot, ui.middleShot, ui.endShot]
        self.sliders = [ui.startSlider, ui.middleSlider, ui.endSlider]
        self.clocks = [ui.startClock, ui.middleClock, ui.endClock]
        seconds = (seconds_of(self.path) or 0) if len(paths) == 1 and is_video(self.path) else 0
        self.pick_frames = seconds > 0.3
        ui.framesBox.setVisible(self.pick_frames)
        self.timers = []
        if self.pick_frames:
            if not (isinstance(at, list) and len(at) == 3 and all(isinstance(t, (int, float)) for t in at)):
                at = default_times(seconds)
            for index, moment in enumerate(at):
                timer = QTimer(self, singleShot=True, interval=200)  # wait until the slider rests
                timer.timeout.connect(lambda i=index: self.grab(i))
                self.timers.append(timer)
                slider = self.sliders[index]
                slider.setRange(0, int(max(0, seconds - 0.1) * 10))  # tenths of a second
                slider.setValue(round(moment * 10))
                slider.valueChanged.connect(lambda _value, i=index: self.moved(i))
                self.moved(index)
        self.first_times = self.times()  # as the window opened, to tell whether a slider was moved
        ui.adjustSize()

    @staticmethod
    def inside(names, name, nothing):
        """What this dictionary has under the name, whatever its capitals."""
        return next((found for other, found in names.items() if same(other, name)), nothing)

    def show_subcategories(self, *_):
        subs = self.inside(self.data["subcategories"], self.ui.categoryCombo.currentText().strip(), [])
        self.ui.subcategoryCombo.clear()
        self.ui.subcategoryCombo.addItems(["", *sorted(subs, key=str.casefold)])

    def show_subsubcategories(self, *_):
        """Those of the chosen subcategory. Without a subcategory there is nothing to choose."""
        ui, sub = self.ui, self.ui.subcategoryCombo.currentText().strip()
        names = self.inside(self.inside(self.data["subsubcategories"], ui.categoryCombo.currentText().strip(), {}), sub, [])
        ui.subsubcategoryCombo.clear()
        ui.subsubcategoryCombo.addItems(["", *sorted(names, key=str.casefold)])
        ui.subsubcategoryCombo.setEnabled(bool(sub))

    def times(self):
        return [slider.value() / 10 for slider in self.sliders] if self.pick_frames else None

    def moved(self, index):
        self.clocks[index].setText(clock(self.sliders[index].value() / 10))
        self.timers[index].start()

    def grab(self, index):
        at = self.sliders[index].value() / 10
        dest = Path(self.temp.name) / f"{len(self.tasks)}.jpg"
        task = Task(lambda: (index, at, QImage(str(dest)) if grab_frame(self.path, dest, at) else QImage()), self)
        self.tasks.append(task)
        task.done.connect(self.grabbed)
        task.start()

    def grabbed(self, task):
        index, at, image = task.result or (0, -1, QImage())
        if self.open and at == self.sliders[index].value() / 10 and not image.isNull():  # not moved again meanwhile
            shot = self.shots[index]
            shot.setPixmap(QPixmap.fromImage(image).scaled(shot.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                           Qt.TransformationMode.SmoothTransformation))

    def ask(self):
        """((category, subcategory, sub-subcategory), times), or None if cancelled."""
        ui = self.ui
        accepted = ui.exec()
        answer = (tuple(combo.currentText().strip() for combo in (ui.categoryCombo, ui.subcategoryCombo,
                                                                  ui.subsubcategoryCombo)), self.times())
        self.open = False
        for timer in self.timers:
            timer.stop()
        for task in self.tasks:
            task.wait()
        self.temp.cleanup()
        self.ui.deleteLater()
        return answer if accepted else None


SIZES = {"gallerySmallButton": 70, "galleryMediumButton": 100, "galleryLargeButton": 170}  # thumbnail heights


class FactsDelegate(dividers.DividerDelegate):
    """Draws an item of the Gallery's list as usual, with its resolution along the bottom of its pictures, and the dividers."""

    def __init__(self, page):
        super().__init__(page.ui.galleryList, lambda: page.dividers.look)
        self.page = page

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        facts, item = self.page.overlay, index.data(ROLE)
        if facts is None or not facts.look["on"] or not item:
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else QApplication.style()
        room = style.subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, opt, opt.widget)
        place = QStyle.alignedRect(opt.direction, opt.decorationAlignment, opt.icon.actualSize(opt.decorationSize), room)
        edge = frame_edge(self.page.frame, 1)
        text = facts.text(self.page.gallery_of(item).shown(item))
        overlay.draw(painter, place.adjusted(edge, edge, -edge, -edge), text.split(overlay.APART)[0], facts.look)


class GalleryPage(QObject):
    changed = Signal()  # something worth remembering
    metadataWanted = Signal(str)  # a file whose metadata should be shown
    letGoWanted = Signal(str)  # a file or folder about to be removed: nothing may hold it open
    editWanted = Signal(str, str, str, str)  # a file to edit, on which page ("video" or "image"), its gallery and item
    noteWanted = Signal(list, object)  # files to add to a note, and the button clicked
    generateWanted = Signal(str, object)  # a file to make again with ComfyUI, and None: no viewer
    promptWanted = Signal(list, object)  # files to make new prompts of, on the Prompts page, and the button clicked
    shareWanted = Signal(object, object, object)  # the button for the Share menu, what gives the files, what is told how it goes
    filesAdded = Signal(str, list)  # the gallery folder, and [(the file added from, its new id), ...]

    def __init__(self, ui, parent=None):
        super().__init__(parent)
        self.sheet_over = ()  # what the ComfyUI settings' sheet keeps its place by
        self.ui = ui
        self.gallery = None
        self.open_in_viewer = None  # the Feed's open_kept(), set by app.py
        self.open_compare = lambda _pictures: None  # the Feed's too
        self.fill_share_menu = lambda *_: None  # put the rows of the Share and Quick-Clip menus in a menu: set by app.py
        self.fill_quick_clip_menu = lambda *_: None
        self.fill_storyboard_menu = lambda *_: None  # put the storyboards in a menu: storyboards_page.py's, set by app.py
        self.close_viewer = lambda: True  # the Feed's close_kept_viewer(): before a file is renamed or moved
        self.data = {"categories": [], "subcategories": {}, "subsubcategories": {}, "items": []}
        self.selected = None  # the selected item's key(): its id, with its folder when that isn't the one shown
        self.tree_area = ui.galleryTree.viewport()  # kept for eventFilter(), which is called from here on
        self.list_area, self.strip_area = ui.galleryList.viewport(), ui.galleryVersionsList.viewport()
        self.compare_first = None  # Compare with…: the picture chosen first, while the click on the other one is waited for
        self.view = ALL  # category, subcategory, sub-subcategory; "" from some level on: everything in the one above
        self.removed = []  # for undo: (gallery, what its remove() returned)
        self.undo_offered = False  # the Undo button is there for a while after something was removed
        self.last_places = {}  # a gallery folder -> the category, subcategory and sub-subcategory last saved in
        self.start_with_last = True  # files added from the Feed and the viewer start with that one: chosen in Settings
        self.marked_place = "bottom"  # where Marked is among the categories, or "top": chosen in Settings
        self.undo_seconds = 10  # how long, and its message: chosen in Settings
        self.everywhere = False  # searching every gallery folder, with All folders
        self.others = {}  # folder -> Gallery, for the other folders' items found while searching
        self.problem = ""
        self.tried = set()  # folders that complete() has been through
        self.tasks = []
        self.filling = False
        self.closing = False
        self.waiting = []  # list rows whose pictures are still to be loaded
        self.badges = {kind: dict(BADGE_DEFAULT) for kind in BADGE_ICONS}  # their colours and sizes, set in Settings
        self.frame = dict(FRAME_DEFAULT)  # the thumbnails' frame, set in Settings
        self.dividers = dividers.Dividers(self)  # app.py puts the one of all pages here
        self.picture_timer = QTimer(self, interval=0)
        self.picture_timer.timeout.connect(self.load_some_pictures)

        self.folders = []  # every gallery folder the user has added, as text; self.gallery is the one shown
        # the top row's Add button: a menu with the two things that can be added
        self.add_menu = QMenu(ui.galleryAddButton)
        self.add_folder_action = self.add_menu.addAction("Folder…")
        self.add_file_action = self.add_menu.addAction("File…")
        for action, icon in ((self.add_folder_action, "folder"), (self.add_file_action, "image")):
            action.setProperty("icon_name", icon)
        self.add_folder_action.triggered.connect(lambda _checked: self.browse_folder())
        self.add_file_action.triggered.connect(lambda _checked: self.browse())
        ui.galleryFolderCombo.activated.connect(self.folder_picked)
        # its list draws with the style sheet's item colours, not the white of the blue box
        FolderCombo(ui.galleryFolderCombo, "Gallery…")
        ui.galleryAddButton.clicked.connect(lambda: menus.open_menu(
            self.add_menu, ui.galleryAddButton.mapToGlobal(QPoint(0, ui.galleryAddButton.height() + 4))))
        self.sizes = {}  # key(item) -> bytes of all its files, read when the list is sorted by size
        for key, text in SORTS:  # not remembered: Newest at every start, as on the Feed
            ui.gallerySortCombo.addItem(text, key)
        ui.gallerySortCombo.setItemDelegate(QStyledItemDelegate(ui.gallerySortCombo))
        ui.gallerySortCombo.activated.connect(lambda _row: self.sort_chosen())
        ui.galleryImagesCheck.toggled.connect(self.refresh)
        ui.galleryVideosCheck.toggled.connect(self.refresh)
        ui.galleryEditedCheck.toggled.connect(self.refresh)
        ui.galleryEditedCheck.toggled.connect(lambda _on: self.changed.emit())
        ui.galleryMergedCheck.toggled.connect(self.refresh)
        ui.galleryMergedCheck.toggled.connect(lambda _on: self.changed.emit())
        ui.galleryMadeFromLabel.linkActivated.connect(self.show_made_from)
        ui.galleryInfoWarning.linkActivated.connect(lambda _link: self.rebuild_folder())
        ui.galleryInfoWarning.hide()
        ui.galleryTree.currentItemChanged.connect(self.pick_view)
        ui.newCategoryButton.clicked.connect(lambda: self.new_category())
        ui.newSubcategoryButton.clicked.connect(lambda: self.new_category(*self.view[:2]))
        ui.renameCategoryButton.clicked.connect(self.rename_category)
        ui.deleteCategoryButton.clicked.connect(self.delete_category)
        self.overlay = None  # the text on the thumbnails (overlay.py), set by app.py
        ui.galleryList.setItemDelegate(FactsDelegate(self))
        ui.galleryList.currentItemChanged.connect(self.pick_item)
        ui.galleryList.itemActivated.connect(lambda _item: self.open_item())
        for view, menu in ((ui.galleryList, self.item_menu), (ui.galleryVersionsList, self.version_menu)):
            view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            view.customContextMenuRequested.connect(menu)
        wrap_buttons(ui.galleryItemButtons)
        ui.galleryOpenButton.clicked.connect(lambda: self.open_item(alone=True))
        ui.galleryEditButton.clicked.connect(self.edit_item)
        ui.galleryFilingButton.clicked.connect(self.edit_filing)
        ui.galleryNoteButton.clicked.connect(lambda: self.send_item(
            lambda path: self.noteWanted.emit([path], ui.galleryNoteButton)))
        ui.galleryPromptButton.clicked.connect(lambda: self.send_item(
            lambda path: self.promptWanted.emit([path], ui.galleryPromptButton)))
        self.workflows = None  # knows which files can be made again (generate.py's WorkflowFinder), set by app.py
        self.comfy_on = False  # Connect to ComfyUI, from Settings
        ui.galleryGenerateButton.clicked.connect(lambda: self.send_item(lambda path: self.generateWanted.emit(path, None)))
        self.item_title = ""  # the title line of the selected item, before a version is picked
        self.picked = (None, "")  # (the item, the version picked in its strip), kept when the list is filled again
        ui.galleryVersionsList.currentRowChanged.connect(lambda _row: (self.version_picked(), self.show_prompts()))
        strip = ui.galleryVersionsList
        strip.setIconSize(QSize(VERSION_WIDTH - 8, VERSION_THUMB))
        strip.setSpacing(4)
        strip.setMinimumHeight(VERSION_THUMB_SMALLEST + 68)  # lower in a small window, with smaller pictures
        strip.setMaximumHeight(VERSION_THUMB + 68)
        strip.installEventFilter(self)
        policy = ui.galleryVersionsBox.sizePolicy()  # no higher than its largest pictures need
        policy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
        ui.galleryVersionsBox.setSizePolicy(policy)
        # the prompts and settings ask for no height of their own: the strip gets its share first (its stretch in the
        # layout is far the largest), then they share the rest, by their own stretch
        for view in (ui.galleryPositiveView, ui.galleryNegativeView, ui.gallerySettingsView):
            view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        ui.galleryVersionsLeftButton.clicked.connect(lambda: self.scroll_versions(-1))
        ui.galleryVersionsRightButton.clicked.connect(lambda: self.scroll_versions(1))
        strip.horizontalScrollBar().rangeChanged.connect(lambda *_: self.show_version_arrows())
        strip.horizontalScrollBar().valueChanged.connect(lambda *_: self.show_version_arrows())
        self.version_thumbs = {}  # (file, when it changed) -> its small picture, made once
        self.version_temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        ui.galleryThumbnailButton.clicked.connect(self.use_as_thumbnail)
        ui.galleryVersionsList.itemActivated.connect(lambda _row: self.open_item(alone=True))
        ui.gallerySourceButton.clicked.connect(self.open_source)
        ui.galleryRenameFileButton.clicked.connect(self.rename_file)
        ui.galleryMetadataButton.clicked.connect(self.show_metadata)
        self.texts = {"positive": "", "negative": ""}  # of the selected item, for copying
        ui.galleryCopyPositiveButton.clicked.connect(
            lambda: copy_text(self.texts["positive"], ui.galleryCopyPositiveButton))
        ui.galleryCopyNegativeButton.clicked.connect(
            lambda: copy_text(self.texts["negative"], ui.galleryCopyNegativeButton))
        ui.galleryCopySettingsButton.clicked.connect(
            lambda: copy_text(settings_text(shown_settings(ui.gallerySettingsView)), ui.galleryCopySettingsButton))
        ui.gallerySettingsView.anchorClicked.connect(lambda url: copy_setting(ui.gallerySettingsView, url))
        self.find = FindBar(ui, "gallery", self)
        # an item's own title and comments: saved after a short pause, as on the Notes page
        self.pending = None  # typing that isn't saved yet: (gallery, item id, title, comments)
        self.text_of = None  # (gallery folder, item id) of the item in the two boxes
        self.borrowed = False  # the prompts shown are the original's, under a picked version
        self.comments_open = False  # the comments box is folded away until the user opens it
        self.text_timer = QTimer(self, singleShot=True, interval=TEXT_PAUSE)
        self.text_timer.timeout.connect(self.save_text_now)
        for box in (ui.galleryNameEdit, ui.galleryCommentsEdit):
            box.setAcceptDrops(False)  # files dropped on the page go into the gallery, not as text into a box
        ui.galleryNameEdit.textEdited.connect(self.text_typed)
        ui.galleryCommentsEdit.textChanged.connect(self.text_typed)
        ui.galleryCommentsButton.clicked.connect(lambda: self.open_comments(not self.comments_open))
        theme.set_icon(ui.galleryCommentsButton, "chevron-up")
        # the ComfyUI settings: "show" (a box under the prompts), "hide", or "expand" (a bar at the bottom that opens upwards)
        self.settings_mode = "show"
        self.sheet = SettingsSheet(ui.galleryDetailCard, "gallerySettingsSheet")
        self.sheet.hide()
        self.sheet_over = (ui.galleryDetailCard, ui.galleryPositiveLabel, ui.galleryNegativeLabel)
        self.divider = PromptDivider(ui.galleryDetailLayout, ui.galleryPositiveView, ui.galleryNegativeView,
                                     ui.gallerySettingsView, 0.6, self.sheet)
        self.divider.moved.connect(self.changed)
        for widget in self.sheet_over:
            widget.installEventFilter(self)  # it keeps its place under the negative prompt's title
        self.sheet.toggled.connect(self.sheet.choose)
        self.finder = TextFinder([ui.galleryCommentsEdit, ui.galleryPositiveView, ui.galleryNegativeView, ui.gallerySettingsView, self.sheet.view],
                                 self.sheet)
        self.filter = ""  # lower case; with All files, only items whose text has it are shown, from every category
        self.kind = 0  # what All files looks through: 0 every file, 1 images, 2 videos (KINDS)
        self.view_before = None  # the category to go back to when the search ends
        self.search_texts = {}  # key(item) -> everything searchable, lower case
        self.shown_texts = {}  # key(item) -> the texts its boxes show, lower case, for counting matches
        self.land_on_last = False  # stepping back into an item starts at its last match
        # room for the longest count, so the centred bar keeps still as the count changes
        count = ui.galleryFindCount
        count.ensurePolished()  # take the font from the style sheet
        count.setFixedWidth(count.fontMetrics().horizontalAdvance("Match 999 of 999 · in 999 of 999 items") + 8)
        self.find.changed.connect(self.search)
        self.find.stepped.connect(self.step_search)
        ui.galleryFindThisButton.toggled.connect(self.pick_scope)
        ui.galleryFindScopeCombo.activated.connect(self.scope_chosen)
        ui.galleryFindFoldersButton.toggled.connect(self.search)
        ui.galleryFindFoldersButton.toggled.connect(lambda _on: self.changed.emit())
        # its list draws with the style sheet's item colours, not the white of the blue box
        ui.galleryFindScopeCombo.setItemDelegate(QStyledItemDelegate(ui.galleryFindScopeCombo))
        ui.galleryRemoveButton.clicked.connect(self.remove)
        ui.galleryAddFileButton.clicked.connect(self.add_to_item)
        ui.galleryExportButton.clicked.connect(self.export_item)
        ui.galleryShareButton.clicked.connect(self.share_item)
        self.export_folder = ""  # where the last export went; the next one starts there
        self.export_how = "file"  # the last choice: "file", "all" or "zip"
        ui.galleryUndoButton.clicked.connect(self.undo)
        QShortcut(QKeySequence.StandardKey.Undo, ui.galleryPage, self.undo,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)  # a text box keeps its own
        ui.galleryUndoButton.hide()
        # messages float over the bottom of the list, with Undo for a while when there is something to put back
        self.message = FloatingMessage(ui.galleryMessage, ui.galleryStatus, ui.galleryListCard, keep=ui.galleryUndoButton,
                                       bar=ui.galleryProgress)
        self.message.timer.timeout.connect(self.undo_time_up)
        for name in SIZES:
            getattr(ui, name).clicked.connect(lambda _=False, name=name: self.pick_size(name))
        ui.gallerySizeSlider.valueChanged.connect(self.resize_thumbs)
        ui.gallerySpacingSlider.valueChanged.connect(self.show_spacing)
        self.show_spacing(ui.gallerySpacingSlider.value())
        self.count_text = ""  # how many files are shown, in full; a small window may show less of it
        ui.galleryListCard.installEventFilter(self)  # the row above the files is fitted to its width
        self.widths = ""  # of the page's three parts, as the settings file keeps them
        ui.gallerySplitter.splitterMoved.connect(lambda *_: self.changed.emit())
        for check in (ui.galleryImagesCheck, ui.galleryVideosCheck):
            check.toggled.connect(lambda _on: self.changed.emit())
        # Models: the models and LoRAs the files were made with; clicking one shows only its files
        self.model, self.lora = "", ""  # the ones picked; "" shows every file
        self.uses = {}  # key(item) -> ([models], [LoRAs]), read from its saved settings once
        ui.galleryModelsPanel.setVisible(False)
        ui.galleryModelsButton.toggled.connect(self.show_models_panel)
        ui.galleryModelsSearch.textChanged.connect(self.fill_models)
        ui.galleryModelsList.itemClicked.connect(lambda row: self.pick_use("model", row))
        ui.galleryLorasList.itemClicked.connect(lambda row: self.pick_use("lora", row))
        ui.galleryModelsClearButton.clicked.connect(self.show_every_use)
        self.drag_from = None  # where the mouse was pressed on a thumbnail, to drag the file out
        ui.galleryList.viewport().installEventFilter(self)
        self.set_up_compare()
        RowWheel(ui.galleryList)
        self.set_up_details_drop()
        self.set_up_list_drop()
        self.set_up_tree_drop()
        self.refresh()

    # ----- files dropped on the selected item's details
    def set_up_details_drop(self):
        card = self.ui.galleryDetailCard
        for inside in card.findChildren(QWidget):
            inside.setAcceptDrops(False)  # or a box would take the drop for itself
        card.setAcceptDrops(True)
        card.installEventFilter(self)
        self.drop_mark = self.make_drop_mark(card, 18)  # covers the details while files are held over them

    @staticmethod
    def make_drop_mark(parent, size):
        """The blue "Add to 0001". size: of its text, in pixels."""
        mark = QLabel(parent)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        mark.setStyleSheet("background: rgba(30, 58, 138, 215); color: #ffffff; border: 2px dashed #93c5fd;"
                           f" border-radius: {size - 4}px; font-size: {size}px; font-weight: bold;")
        mark.hide()
        return mark

    def drag_on_details(self, event):
        """Files held over the details are added to the selected item, like its + Item button does. With nothing
        selected they become new items, as anywhere else on the page. An item dragged from the Gallery is ignored."""
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.drop_mark.hide()
            return True
        data = event.mimeData()
        paths = [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
        if not paths or data.hasFormat(GALLERY_DRAG):
            event.ignore()
            return True
        event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
        event.accept()
        item = self.current()
        if kind == QEvent.Type.Drop:
            self.drop_mark.hide()
            # not inside the drop itself: a window that opens would freeze the program the files came from
            QTimer.singleShot(0, self, (lambda: self.add_to(item, paths)) if item else (lambda: self.add(paths)))
        elif item:
            self.drop_mark.setText(f"Add to {item['id']}")
            self.drop_mark.setGeometry(self.ui.galleryDetailCard.rect())
            self.drop_mark.raise_()
            self.drop_mark.show()
        return True

    # ----- files dropped on an item in the list
    def set_up_list_drop(self):
        area = self.ui.galleryList.viewport()
        area.setAcceptDrops(True)
        self.item_mark = self.make_drop_mark(area, 13)  # covers the item that files are held over
        self.held_at = None  # where in the list they are held
        self.hold_timer = QTimer(self, interval=40)  # held near the top or bottom, the list scrolls
        self.hold_timer.timeout.connect(self.scroll_held)

    def drag_on_list(self, event):
        """Files let go on an item in the list are added to it. Between the items they become new items, as anywhere else
        on the page. An item dragged from the Gallery is ignored."""
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.end_hold()
            return True
        data = event.mimeData()
        paths = [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
        if not paths or data.hasFormat(GALLERY_DRAG):
            event.ignore()
            return True
        event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
        event.accept()
        point = event.position().toPoint()
        if kind != QEvent.Type.Drop:
            self.hold_over(point)
            return True
        self.end_hold()
        row = dividers.card_at(self.ui.galleryList, point)
        item = row.data(ROLE) if row else None
        if row:
            self.ui.galleryList.setCurrentItem(row)  # so the added files are seen under Versions
        # not inside the drop itself: a window that opens would freeze the program the files came from
        QTimer.singleShot(0, self, (lambda: self.add_to(item, paths)) if item else (lambda: self.add(paths)))
        return True

    def hold_over(self, point):
        """Mark the item under the files, and scroll when they are held near the top or bottom."""
        view, self.held_at = self.ui.galleryList, point
        row = dividers.card_at(view, point)
        if row:
            self.item_mark.setText(f"Add to {row.data(ROLE)['id']}")
            self.item_mark.setGeometry(view.visualItemRect(row))
            self.item_mark.raise_()
        self.item_mark.setVisible(row is not None)
        if HOLD_EDGE <= point.y() <= view.viewport().height() - HOLD_EDGE:
            self.hold_timer.stop()
        elif not self.hold_timer.isActive():
            self.hold_timer.start()

    def scroll_held(self):
        bar = self.ui.galleryList.verticalScrollBar()
        bar.setValue(bar.value() + (-HOLD_STEP if self.held_at.y() < HOLD_EDGE else HOLD_STEP))
        self.hold_over(self.held_at)  # another item is under the mouse now

    def end_hold(self):
        self.hold_timer.stop()
        self.item_mark.hide()

    # ----- an item, or files from elsewhere, dragged onto a category
    def set_up_tree_drop(self):
        self.tree_area.setAcceptDrops(True)
        self.tree_area.installEventFilter(self)
        self.dragged = None  # the item being dragged out of the list
        self.tree_hold = TreeHold(self.ui.galleryTree, self.mark_held, self.show_held)

    def place_for_dragged(self, row):
        """The place of this line in the tree, if what is dragged can go there. Otherwise None."""
        place = tuple(row.data(0, ROLE)) if row else ALL
        if place == ALL or place[0] == MARKED or self.everywhere:
            return None
        return None if self.dragged and place == place_of(self.dragged) else place  # an item is there already

    def drag_on_tree(self, event):
        """An item dragged over the categories: the one under the mouse is marked, and takes it when it is let go.
        With files from elsewhere, such as the Feed, the Add window then starts at that category."""
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self.end_tree_hold()
            return False
        data, item = event.mimeData(), self.dragged
        own = data.hasFormat(GALLERY_DRAG)
        paths = [] if own else [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
        if not paths and not (own and item):
            return False
        point = event.position().toPoint()
        place = self.place_for_dragged(self.ui.galleryTree.itemAt(point))
        event.setDropAction(Qt.DropAction.CopyAction)  # files stay where they are
        event.setAccepted(bool(paths) or place is not None or kind == QEvent.Type.DragEnter)  # refused on entering, the rest wouldn't come
        if kind != QEvent.Type.Drop:
            self.tree_hold.hold(point)
            return True
        self.end_tree_hold()
        # when the dragging is over: a window that opens would freeze the program the files came from
        if paths:
            QTimer.singleShot(0, self, lambda: self.add(paths, place=place))
        elif place:
            QTimer.singleShot(0, self, lambda: self.move_to(item, place))
        return True

    def show_held(self, row):
        """Files from elsewhere were held over this category for a moment: show what is in it, so they can be let go on
        one of its items. While an item of the Gallery is dragged, the list stays as it is."""
        if not self.dragged:
            self.ui.galleryTree.setCurrentItem(row)

    def mark_held(self, row):
        """Colour the category under the mouse. The list doesn't change: it follows the tree's current line."""
        tree = self.ui.galleryTree
        shown = row if self.place_for_dragged(row) else tree.currentItem()
        tree.selectionModel().select(tree.indexFromItem(shown), QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def end_tree_hold(self):
        self.tree_hold.end()
        self.mark_held(None)  # back to the category that is shown

    def move_to(self, item, place):
        """Put an item in this place. The category shown stays, so several can be moved one after the other."""
        self.change_and_go_on(lambda: self.gallery.refile(item["id"], place),
                              f"Moved {item['id']} to {' › '.join(name[:30] for name in place if name)}")

    def mark(self, item, mark):
        """Mark an item with a colour, or with "" take its mark away."""
        self.change_and_go_on(lambda: self.gallery_of(item).set_mark(item["id"], mark),
                              f"Marked {item['id']} {mark}" if mark else f"{item['id']} is no longer marked")

    def change_and_go_on(self, action, text):
        """Change the selected item in a way that can take it out of the list."""
        rows = self.ui.galleryList
        number = dividers.number_of_current(rows)
        if self.change(action):
            self.say(text)
        if self.current() is None and rows.count():  # it left this category: the next one is selected, to go on with
            dividers.select(rows, number)

    # ----- remembered between runs
    def save(self):
        splitter = self.ui.gallerySplitter
        if any(splitter.sizes()):  # all 0 until the page has been opened: then the widths from last time are kept
            self.widths = splitter.saveState().toBase64().toStdString()
        return {"gallery": str(self.gallery.root) if self.gallery else "", "gallery_folders": self.folders,
                "gallery_search_all_folders": self.ui.galleryFindFoldersButton.isChecked(),
                "gallery_split": self.widths, "gallery_prompt_split": self.divider.share,
                "gallery_comments_open": self.comments_open, "gallery_marked_place": self.marked_place,
                "gallery_export_folder": self.export_folder, "gallery_export_how": self.export_how,
                "gallery_last_places": self.last_places, "gallery_start_with_last": self.start_with_last,
                **{f"{kind}_badge_{part}": value for kind, look in self.badges.items() for part, value in look.items()},
                **{f"gallery_frame_{part}": value for part, value in self.frame.items()}}

    def restore_size(self, data):
        """Marks Small, Medium or Large when that was the size. The size itself is restored with the other sliders."""
        size = data.get("gallery_thumb")
        if type(size) is int:
            self.mark_size(size)

    def restore(self, data):
        self.restore_size(data)
        self.divider.set_share(data.get("gallery_prompt_split"))
        self.open_comments(data.get("gallery_comments_open") is True)
        for kind, look in self.badges.items():
            for part in ("ring", "mark"):
                colour = data.get(f"{kind}_badge_{part}")
                if isinstance(colour, str) and QColor.isValidColorName(colour):
                    look[part] = colour
            if data.get(f"{kind}_badge_size") in BADGE_SIZES:
                look["size"] = int(data[f"{kind}_badge_size"])
        if data.get("gallery_marked_place") in ("top", "bottom"):
            self.marked_place = data["gallery_marked_place"]
        if isinstance(data.get("gallery_last_places"), dict):
            self.last_places = {root: place for root, place in data["gallery_last_places"].items() if isinstance(place, list)
                                and len(place) == 3 and all(isinstance(name, str) for name in place)}
        if isinstance(data.get("gallery_start_with_last"), bool):
            self.start_with_last = data["gallery_start_with_last"]
        colour = data.get("gallery_frame_colour")
        if isinstance(colour, str) and QColor.isValidColorName(colour):
            self.frame["colour"] = colour
        if data.get("gallery_frame_size") in FRAME_SIZES:
            self.frame["size"] = int(data["gallery_frame_size"])
        if isinstance(data.get("gallery_export_folder"), str):
            self.export_folder = data["gallery_export_folder"]
        if data.get("gallery_export_how") in ("file", "all", "zip"):
            self.export_how = data["gallery_export_how"]
        split = data.get("gallery_split")
        if isinstance(split, str):
            self.widths = split
            try:
                self.ui.gallerySplitter.restoreState(QByteArray(base64.b64decode(split, validate=True)))
            except (binascii.Error, ValueError):
                pass
        if isinstance(data.get("gallery_search_all_folders"), bool):
            self.ui.galleryFindFoldersButton.setChecked(data["gallery_search_all_folders"])
        folders = data.get("gallery_folders")
        if isinstance(folders, list):
            self.folders = [folder for folder in folders if isinstance(folder, str) and folder]
        if isinstance(data.get("gallery"), str) and data["gallery"]:
            self.gallery = Gallery(data["gallery"])
            if not self.listed(data["gallery"]):  # saved before there was a list
                self.folders.insert(0, data["gallery"])
        self.refresh()

    def shut_down(self):
        self.save_text_now()
        self.closing = True
        self.picture_timer.stop()
        for task in self.tasks:
            task.wait()
        self.version_temp.cleanup()

    def eventFilter(self, watched, event):
        if watched is self.ui.galleryDetailCard:
            if event.type() in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.DragLeave, QEvent.Type.Drop):
                return self.drag_on_details(event)
            return False
        kind = event.type()
        if watched is self.strip_area or watched is self.list_area and self.compare_first:
            # Compare with… waits for a click on the other picture
            if self.compare_first and kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self.compare_picked(watched, event.position().toPoint())
                return True
            if watched is self.strip_area:
                return False
        if watched is self.ui.galleryListCard:
            if kind == QEvent.Type.Resize:
                self.fit_row()
            return False
        if watched in self.sheet_over:
            if kind in (QEvent.Type.Resize, QEvent.Type.Move):
                self.place_sheet()
            return False
        if watched is self.ui.galleryVersionsList:
            if kind == QEvent.Type.Resize:
                QTimer.singleShot(0, self, self.fit_strip)
            return False
        dragging = kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.DragLeave, QEvent.Type.Drop)
        if watched is self.tree_area:  # not asked of the tree: events still come while the window closes, when it is gone
            return self.drag_on_tree(event) if dragging else False
        if dragging:
            return self.drag_on_list(event)
        if kind == QEvent.Type.Resize:
            QTimer.singleShot(0, self, self.fit)
        elif kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.drag_from = event.position().toPoint()
        elif kind == QEvent.Type.MouseButtonRelease:
            self.drag_from = None
        elif (kind == QEvent.Type.MouseMove and self.drag_from is not None
              and event.buttons() & Qt.MouseButton.LeftButton
              and (event.position().toPoint() - self.drag_from).manhattanLength() >= QApplication.startDragDistance()):
            row = dividers.card_at(self.ui.galleryList, self.drag_from)
            self.drag_from = None
            if row is not None:
                self.drag_out(row)
                return True
        return False

    # ----- the right-click menus
    def item_menu(self, place):
        """The menu of the item under the mouse. It is for the item itself, so a version picked in its strip is let go."""
        row = dividers.card_at(self.ui.galleryList, place)
        if row is None:
            return
        self.ui.galleryList.setCurrentItem(row)
        if self.version():
            self.ui.galleryVersionsList.setCurrentRow(0)
        self.file_menu(whole=True)

    def version_menu(self, place):
        """The menu of the file under the mouse in the Versions strip, for that file only."""
        row = self.ui.galleryVersionsList.itemAt(place)
        if row is not None:
            self.ui.galleryVersionsList.setCurrentItem(row)
            self.file_menu(whole=False)

    def file_menu(self, whole):
        """The rows click the buttons that do the same, so the two can't come to differ. A row is left out when its
        button is grey. whole: with what is for the whole item, and not for one of its files."""
        ui, item, version = self.ui, self.current(), self.version()
        gallery = self.gallery_of(item)
        path = version or gallery.media(item)
        menu = QMenu(ui)

        def add(text, button):
            if button.isEnabled():
                menu.addAction(text, button.click)
        if ui.galleryOpenButton.isEnabled():
            menu.addAction("View", lambda: self.open_item(alone=not whole))  # as a double-click there
        add("Edit", ui.galleryEditButton)
        seen = gallery.shown(item) if whole else path  # what its thumbnail shows
        if seen and is_image(seen) and Path(seen).is_file():
            menu.addAction("Compare with…", lambda: self.compare_with(item, seen))
        add("Show in folder", ui.gallerySourceButton)
        if path.is_file():
            menus.add_copy_path(menu, path)
        menu.addSeparator()
        if whole:
            if not self.everywhere:  # an item found in another gallery folder isn't moved from here, as with dragging
                menus.fill_places(menu.addMenu("Move to category"), self.places(), place_of(item),
                                  lambda place: self.move_to(item, place), lambda: self.move_to_new(item))
            self.fill_marks(menu.addMenu("Mark"), item)
            if is_video(gallery.shown(item)):  # for a picture it would only be the category again
                add("Category and thumbnails…", ui.galleryFilingButton)
        elif not ui.galleryVersionsBox.isHidden():
            add("Use as thumbnail", ui.galleryThumbnailButton)
        add("Rename file…", ui.galleryRenameFileButton)
        if whole:
            add("Add files to item…", ui.galleryAddFileButton)
        menu.addSeparator()
        add("Add to note…", ui.galleryNoteButton)
        if (is_image(path) or is_video(path)) and path.is_file():
            self.fill_storyboard_menu(menu.addMenu("Add to storyboard"), [str(path)], self.say)
        add("Save as prompt", ui.galleryPromptButton)
        add("Copy positive prompt", ui.galleryCopyPositiveButton)
        add("Copy negative prompt", ui.galleryCopyNegativeButton)
        add("Generate again…", ui.galleryGenerateButton)
        menu.addSeparator()
        add("Metadata…", ui.galleryMetadataButton)
        if whole:
            add("Export…", ui.galleryExportButton)
        if is_video(path) and path.is_file():
            self.fill_quick_clip_menu(menu.addMenu("Quick-Clip"), [str(path)], ui.window(), (str(gallery.root), item["id"]))
        if path.is_file():
            self.fill_share_menu(menu.addMenu("Share"), ui.window(), lambda: [str(path)],
                                 lambda text, _state: self.say(text))
        menu.addSeparator()
        if whole:
            add("Delete item", ui.galleryRemoveButton)
        elif version:  # not on the original: without it there is no item
            kind = "file" if gallery.is_added(item, version) else "version"
            add(f"{'Delete' if self.is_inside(item, gallery, version) else 'Remove'} this {kind}", ui.galleryRemoveButton)
        if whole or version:
            menu.actions()[-1].setProperty("icon_name", "bin")
        self.show_menu(menu)
        menu.deleteLater()

    # ----- Compare with…
    def set_up_compare(self):
        self.strip_area.installEventFilter(self)
        self.compare_escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.ui, self.cancel_compare)
        self.compare_escape.setEnabled(False)

    def compare_picture(self, item, path):
        gallery = self.gallery_of(item)
        return Picture(str(path), f"{item['id']}: {Path(path).name}", lambda: self.texts_in(gallery, item, str(path)))

    def compare_with(self, item, path):
        """The other picture is the next one clicked, in the list or the Versions strip."""
        first = self.compare_picture(item, path)
        self.stop_comparing()
        self.compare_first = first
        self.compare_escape.setEnabled(True)
        for area in (self.list_area, self.strip_area):
            area.setCursor(Qt.CursorShape.CrossCursor)
        self.message.show(f"Click the picture to compare {item['id']} with. Esc cancels.", 0)

    def stop_comparing(self):
        if self.compare_first:
            self.compare_first = None
            self.compare_escape.setEnabled(False)
            for area in (self.list_area, self.strip_area):
                area.unsetCursor()

    def cancel_compare(self):
        self.stop_comparing()
        self.message.show("", 0)

    def compare_picked(self, area, point):
        """Clicked while the other picture is waited for. Between the pictures, or on something that can't be compared, it
        goes on waiting."""
        if area is self.strip_area:
            row, item = self.ui.galleryVersionsList.itemAt(point), self.current()
            path = row and Path(row.data(ROLE))
        else:
            row = dividers.card_at(self.ui.galleryList, point)
            item = row and row.data(ROLE)
            path = item and self.gallery_of(item).shown(item)  # the one its thumbnail shows
        if not row or not item or not path:
            return
        if not is_image(path) or not Path(path).is_file():
            self.message.show("Only pictures can be compared. Click a picture, or press Esc to cancel.", 0)
        elif str(path) == self.compare_first.path:
            self.message.show("That is the same picture. Click another one, or press Esc to cancel.", 0)
        else:
            pictures = [self.compare_first, self.compare_picture(item, path)]
            self.cancel_compare()
            QTimer.singleShot(0, self, lambda: self.open_compare(pictures))  # when the click is over

    def show_menu(self, menu):
        """Open a menu where the mouse is. The tests answer it in its place."""
        menus.open_menu(menu, QCursor.pos())

    def fill_marks(self, menu, item):
        """A row for each colour, with a tick in the one the item has."""
        now = mark_of(item)
        for mark in MARKS:
            row = menu.addAction(dot_icon(mark, mark == now), mark.capitalize(), lambda mark=mark: self.mark(item, mark))
            row.setIconVisibleInMenu(True)
            row.setProperty("own_icon", True)
        if now:
            menu.addSeparator()
            menu.addAction("No mark", lambda: self.mark(item, ""))

    def places(self):
        """Every category, each followed by what is inside it, in the order of the list on the left."""
        order = lambda name: (name[:1].isalpha(), name.casefold())  # noqa: E731
        found = []
        for category in sorted(self.data["categories"], key=order):
            found.append((category, "", ""))
            for sub in sorted(self.data["subcategories"].get(category, []), key=order):
                found.append((category, sub, ""))
                thirds = self.data["subsubcategories"].get(category, {}).get(sub, [])
                found += [(category, sub, third) for third in sorted(thirds, key=order)]
        return found

    def move_to_new(self, item):
        """New category… in the menu: it is made when the item moves there."""
        name = self.ask_name("New category")
        if name:
            self.move_to(item, (name, "", ""))

    # ----- dragging an item out
    def drag_out(self, row):
        """Drag the file the thumbnail shows (the item's own, or the version chosen with Use as thumbnail) to another
        program, for example ComfyUI in the browser, which then opens the workflow saved in it. The file is copied
        there, never moved.
        Let go on one of the categories, the item moves to it."""
        item = row.data(ROLE)
        gallery = self.gallery_of(item)
        path = gallery.shown(item) if gallery else None
        if path is None or not Path(path).is_file():
            return
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path))])
        data.setData(GALLERY_DRAG, QByteArray(b"1"))
        drag = QDrag(self.ui.galleryList)
        drag.setMimeData(data)
        put_label(drag, str(item.get("title") or "").strip() or Path(path).name, self.ui.galleryList)
        self.dragged = item
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.dragged = None

    def shown(self):
        self.refresh()  # the old Kexvyn may have changed it
        self.complete()

    # ----- helpers
    def say(self, text, busy=False, percent=None):
        """A message for a few seconds, with Undo beside it for longer when there is something to put back. One
        ending in …, or a busy one, stays until the next. percent: with a progress bar."""
        if percent and self.compare_first:
            return  # the next step of a clip being saved: the message of Compare with… stays
        self.stop_comparing()  # something else is done now, and its message takes the place of that one
        self.undo_offered = bool(self.removed)
        self.ui.galleryUndoButton.setVisible(self.undo_offered)
        self.message.show(text, 0 if busy or text.endswith("…") else self.undo_seconds if self.undo_offered else 5, percent)

    def undo_time_up(self):
        self.undo_offered = False  # Ctrl+Z still puts it back

    def complain(self, text):
        QMessageBox.warning(over(self.ui), "Gallery", str(text))

    def ready(self):
        if self.gallery and self.gallery.root.is_dir():
            return True
        QMessageBox.information(over(self.ui), "Gallery", "Choose a gallery folder first.")
        return False

    def change(self, action):
        """Run something that changes the gallery, and show the result. False if it failed."""
        self.save_text_now()  # before an item can go
        try:
            action()
        except (OSError, ValueError) as exc:
            self.complain(exc)
            self.refresh()
            return False
        self.refresh()
        return True

    def run(self, work, then):
        self.tasks = [task for task in self.tasks if not task.isFinished()]
        task = Task(work, self)
        self.tasks.append(task)
        task.done.connect(then)
        task.start()

    # ----- folder
    def choose_folder(self, _clicked=False, window=None):
        """Add folder: a new gallery folder joins the list and is shown. window: the one asking, when it isn't this page."""
        start = str(self.gallery.root.parent) if self.gallery else ""
        folder = QFileDialog.getExistingDirectory(window or over(self.ui), "Add a gallery folder", start)
        if folder:
            self.use_folder(folder)

    def use_folder(self, folder):
        """Put a folder on the list, if it isn't there, and show it."""
        if not self.listed(folder):
            self.folders.append(str(Path(folder)))
        self.switch_to(self.listed(folder))

    def gallery_of(self, item):
        """The gallery an item belongs to: the one shown, or, while searching All folders, another one."""
        root = item.get("root")
        if not root:
            return self.gallery
        if root not in self.others:
            self.others[root] = Gallery(root)
        return self.others[root]

    @staticmethod
    def key(item, root=""):
        """What tells items apart: the id, and the folder for an item of a folder that isn't shown
        (two folders can both have a 0001)."""
        root = root or item.get("root") or ""
        return f"{root}|{item['id']}" if root else item["id"]

    def listed(self, folder):
        """The list's own spelling of this folder, or None when it isn't on the list."""
        return next((known for known in self.folders if same_folder(known, folder)), None)

    def switch_to(self, folder):
        """Show another gallery folder. Nothing in the folder that was shown changes."""
        self.save_text_now()
        if not (self.gallery and same_folder(self.gallery.root, folder)):
            self.gallery = Gallery(folder)
            self.view, self.selected, self.removed = ALL, None, []
            self.say("")
        self.refresh()
        self.complete()
        self.changed.emit()

    def show_folders(self):
        """The folder dropdown: each gallery folder by its name, then a way to add one, and to rebuild the shown one
        or take it off the list."""
        combo = self.ui.galleryFolderCombo
        combo.blockSignals(True)
        combo.clear()
        names = [Path(folder).name or folder for folder in self.folders]
        for folder, name in zip(self.folders, names):
            if names.count(name) > 1:  # two folders of the same name: their parent folders tell them apart
                name = f"{name}  ({Path(folder).parent.name})"
            if not Path(folder).is_dir():
                name += "  (not found)"
            combo.addItem(name, folder)
            combo.setItemData(combo.count() - 1, folder, Qt.ItemDataRole.ToolTipRole)
            combo.setItemData(combo.count() - 1, folder, FOLDER_ROLE)
        shown = self.listed(self.gallery.root) if self.gallery else None
        if shown:
            combo.setCurrentIndex(self.folders.index(shown))
            name = combo.currentText().split('  (')[0]
        if self.folders:
            combo.insertSeparator(combo.count())
        combo.addItem("Add folder…", ADD_FOLDER)
        if shown:
            if self.gallery.root.is_dir():
                combo.addItem(f"Rebuild “{name}”…", REBUILD_FOLDER)
            combo.addItem(f"Remove “{name}” from the list…", REMOVE_FOLDER)
        metrics = combo.view().fontMetrics()
        widest = max((metrics.horizontalAdvance(f"{combo.itemText(i)}{combo.itemData(i, FOLDER_ROLE) or ''}") + 50
                      for i in range(combo.count())), default=0)
        combo.view().setMinimumWidth(min(widest, 700))
        # the whole path, when the window cuts it short
        combo.setToolTip("No folder chosen" if not self.gallery else
                         str(self.gallery.root) if self.gallery.root.is_dir() else f"Folder not found: {self.gallery.root}")
        combo.blockSignals(False)

    def folder_picked(self, index):
        picked = self.ui.galleryFolderCombo.itemData(index)
        if picked == ADD_FOLDER:
            self.choose_folder()
            self.show_folders()  # also when cancelled: the dropdown goes back to the folder shown
        elif picked == REMOVE_FOLDER:
            self.remove_folder()
        elif picked == REBUILD_FOLDER:
            self.rebuild_folder()
        elif picked:
            self.switch_to(picked)

    def remove_folder(self):
        """Take the shown folder off the list. Its files and gallery stay where they are."""
        shown = self.listed(self.gallery.root)
        answer = QMessageBox.question(
            self.ui, "Remove from the list",
            f"Take this folder off the gallery list?\n\n{shown}\n\n"
            "Nothing is deleted: its files and gallery stay in the folder, and you can add it again with “Add folder…” in this list.")
        if answer != QMessageBox.StandardButton.Yes:
            self.refresh()  # the dropdown goes back to the folder shown
            return
        place = self.folders.index(shown)
        self.folders.remove(shown)
        if self.folders:  # the next one down, or the one above when it was the last
            self.switch_to(self.folders[min(place, len(self.folders) - 1)])
        else:
            self.gallery = None
            self.view, self.selected, self.removed = ALL, None, []
            self.say("")
            self.refresh()
            self.changed.emit()

    def rebuild_folder(self):
        """Make the shown folder's list again from its item folders, for when it was lost or damaged."""
        answer = QMessageBox.question(
            self.ui, "Rebuild the gallery",
            f"Look through this gallery folder and put every clip and picture in it back in the Gallery?\n\n"
            f"{self.gallery.root}\n\n"
            "Use this if the Gallery looks empty or damaged, for example after its list file was deleted. "
            "Categories, prompts and edited versions are kept where they can be found.\n\n"
            "Nothing is deleted. The list as it is now is saved as gallery.json.before-rebuild.")
        if answer != QMessageBox.StandardButton.Yes:
            self.refresh()  # the dropdown goes back to the folder shown
            return
        self.save_text_now()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            done = self.gallery.rebuild()
        except (OSError, ValueError) as exc:
            QApplication.restoreOverrideCursor()
            self.complain(f"Could not rebuild the gallery:\n{exc}")
            self.refresh()
            return
        QApplication.restoreOverrideCursor()
        self.tried.clear()  # new items get their thumbnails and lengths made
        self.refresh()
        put_back = done["backup"] + done["folders"]
        self.say(f"Rebuilt: {done['items']} items" + (f", {put_back} put back" if put_back else ", none were missing") +
                 (f", {done['versions']} edited versions found" if done["versions"] else "") +
                 (f", {done['repaired']} damaged or missing info {'file' if done['repaired'] == 1 else 'files'} "
                  "repaired" if done["repaired"] else "") + ". Nothing was deleted.")

    def complete(self):
        """Make missing thumbnails and lengths, in the background."""
        if self.gallery and self.gallery.root.is_dir():
            gallery = self.gallery
            # only the shown folder's own items: the others are just looked at while searching
            items = [item for item in self.data["items"]
                     if not item.get("root") and gallery.root / item["id"] not in self.tried]
            self.tried.update(gallery.root / item["id"] for item in items)
            if not items:
                return

            def work():
                changed = False
                for item in items:
                    if self.closing or gallery is not self.gallery:
                        break
                    try:
                        changed |= gallery.complete(item)
                    except (OSError, ValueError):  # removed or renamed meanwhile
                        pass
                return changed
            self.run(work, self.completed)

    def completed(self, task):
        if task.result:
            self.refresh()

    # ----- showing
    def wanted(self, item):
        file = item.get("file") or ""
        if not self.made_with(item):
            return False
        if self.ui.galleryEditedCheck.isChecked() and not self.versions_of(item):
            return False
        if self.ui.galleryMergedCheck.isChecked() and not item.get("merged"):
            return False
        if self.filter:  # the search's own choice of files, not the Images and Videos boxes
            return self.filter in self.search_text(item) and self.of_kind(item)
        images, videos = self.ui.galleryImagesCheck.isChecked(), self.ui.galleryVideosCheck.isChecked()
        return images == videos or (is_image if images else is_video)(file)

    # ----- models and LoRAs
    def uses_of(self, item):
        """The models and LoRAs the item was made with, from the settings saved when it was added."""
        key = self.key(item)
        if key not in self.uses:
            gallery = self.gallery_of(item)
            rows = gallery.details(item).get("settings") if gallery else None
            self.uses[key] = comfy.names_used(rows if isinstance(rows, list) else [])
        return self.uses[key]

    def made_with(self, item, model=None, lora=None):
        """True if the item was made with the picked model and LoRA (or the ones given)."""
        model = self.model if model is None else model
        lora = self.lora if lora is None else lora
        if not model and not lora:
            return True
        models, loras = self.uses_of(item)
        return (not model or model in models) and (not lora or lora in loras)

    def show_models_panel(self, on):
        """Models on: the lists take the place of the categories, and every category is shown."""
        ui = self.ui
        ui.galleryModelsPanel.setVisible(on)
        for widget in (ui.galleryTree, ui.newCategoryButton, ui.newSubcategoryButton,
                       ui.renameCategoryButton, ui.deleteCategoryButton):
            widget.setVisible(not on)
        if on:
            self.view = ALL
            self.fill_models()
            ui.galleryModelsSearch.setFocus()
        else:
            ui.galleryModelsSearch.clear()
            self.model = self.lora = ""
        self.show_filtered()

    def pick_use(self, kind, row):
        """Clicking a name shows only its files; clicking the picked one again shows them all."""
        name = row.data(ROLE)
        setattr(self, kind, "" if getattr(self, kind) == name else name)
        self.show_filtered()

    def show_every_use(self):
        self.model = self.lora = ""
        self.show_filtered()

    def show_filtered(self):
        self.fill_tree()
        self.fill_list()
        self.fill_models()

    def fill_models(self, *_):
        """The two lists, each name with how many files used it. A picked model counts only the files that
        also have the picked LoRA, and the other way round, so the numbers say what a click would show."""
        ui = self.ui
        if not ui.galleryModelsPanel.isVisibleTo(ui.galleryPage):
            return
        term = ui.galleryModelsSearch.text().strip().casefold()
        images, videos = ui.galleryImagesCheck.isChecked(), ui.galleryVideosCheck.isChecked()
        items = [item for item in self.data["items"]
                 if (images == videos or (is_image if images else is_video)(item.get("file") or ""))
                 and (self.versions_of(item) or not ui.galleryEditedCheck.isChecked())
                 and (item.get("merged") or not ui.galleryMergedCheck.isChecked())]
        for kind, view, picked in (("model", ui.galleryModelsList, self.model), ("lora", ui.galleryLorasList, self.lora)):
            counts = {}
            for item in items:
                if not (self.made_with(item, model="") if kind == "model" else self.made_with(item, lora="")):
                    continue
                for name in self.uses_of(item)[0 if kind == "model" else 1]:
                    counts[name] = counts.get(name, 0) + 1
            if picked:
                counts.setdefault(picked, 0)  # stays on the list while picked, so it can be clicked off
            view.clear()
            shown = {name: civitai.names.named(name, ask=True) for name in counts}  # a number from Civitai: its name
            for name in sorted(counts, key=lambda name: shown[name].casefold()):
                if term and term not in shown[name].casefold() and name != picked:
                    continue
                row = QListWidgetItem(f"{shown[name]}  ({counts[name]})", view)
                row.setData(ROLE, name)
                row.setToolTip("\n".join(filter(None, (shown[name], civitai.names.hint(shown[name])))))
                if name == picked:
                    row.setSelected(True)
                    view.setCurrentItem(row)
            if not view.count():
                row = QListWidgetItem("Nothing found" if term else
                                      ("No models found in these files" if kind == "model" else
                                       "No LoRAs found in these files"), view)
                row.setFlags(Qt.ItemFlag.NoItemFlags)
        ui.galleryModelsClearButton.setEnabled(bool(self.model or self.lora))

    def of_kind(self, item):
        file = item.get("file") or ""
        return self.kind == 0 or (is_image if self.kind == 1 else is_video)(file)

    # ----- find
    def search_text(self, item):
        """The item's file name, prompts and settings, read once."""
        key = self.key(item)
        if key not in self.search_texts:
            gallery = self.gallery_of(item)
            info = gallery.details(item) if gallery else {}
            rows = info.get("settings") if isinstance(info.get("settings"), list) else []
            parts = [item["id"], str(item.get("file") or ""), str(info.get("positive") or ""),
                     str(info.get("negative") or ""), str(item.get("title") or ""), str(item.get("comments") or "")]
            settings = [f"{row[0]}\n{civitai.names.named(str(row[1]))}" for row in rows if isinstance(row, list) and len(row) == 2]
            self.search_texts[key] = "\n".join(parts + settings).casefold()
            self.shown_texts[key] = (parts[2].casefold(), parts[3].casefold(), "\n".join(settings).casefold(),
                                     parts[5].casefold())
        return self.search_texts[key]

    def names_found(self):
        """Names came in from Civitai, or are no longer shown."""
        self.search_texts, self.shown_texts = {}, {}
        self.fill_models()
        self.search_selected()

    def matches_in(self, item, term):
        """How many matches the item's boxes would mark, the way the finder counts them."""
        self.search_text(item)
        positive, negative, settings, comments = self.shown_texts[self.key(item)]
        if self.settings_mode == "hide":
            settings = ""
        return sum(text.count(term) for text in (comments, positive, negative, settings))

    def show_settings_as(self, mode):
        """The ComfyUI settings, as chosen in the main Settings: "show", "hide" or "expand"."""
        ui, self.settings_mode = self.ui, mode
        for widget in (ui.gallerySettingsLabel, ui.galleryCopySettingsButton, ui.gallerySettingsView):
            widget.setVisible(mode == "show")
        layout = ui.galleryDetailLayout
        edges = layout.contentsMargins()
        edges.setBottom(EDGE + HEADER if mode == "expand" else edges.top())  # room for the bar
        layout.setContentsMargins(edges)
        self.sheet.setVisible(mode == "expand")
        self.place_sheet()
        self.search_selected()

    def place_sheet(self):
        if self.settings_mode == "expand":
            self.sheet.place(self.ui.galleryNegativeLabel.y() - 4, self.ui.galleryPositiveLabel.y() - 4)

    def list_items(self):
        return [row.data(ROLE) for row in dividers.cards(self.ui.galleryList)]

    def pick_scope(self, *_):
        """This file, or the All files dropdown; the one in use is blue."""
        combo = self.ui.galleryFindScopeCombo
        active = not self.ui.galleryFindThisButton.isChecked()
        self.ui.galleryFindFoldersButton.setEnabled(active)  # This file looks in one item only
        if combo.property("active") != active:
            combo.setProperty("active", active)
            combo.style().unpolish(combo)  # so the style sheet sees the change
            combo.style().polish(combo)
        self.search()

    def scope_chosen(self, _index):
        this = self.ui.galleryFindThisButton
        if this.isChecked():
            this.setChecked(False)  # pick_scope follows
        else:
            self.pick_scope()

    def search(self, *_):
        ui, term = self.ui, self.find.term()
        every = term.casefold() if not ui.galleryFindThisButton.isChecked() else ""
        kind = ui.galleryFindScopeCombo.currentIndex() if every else 0
        everywhere = bool(every) and ui.galleryFindFoldersButton.isChecked()
        if (every, kind, everywhere) != (self.filter, self.kind, self.everywhere):
            if every and not self.filter:  # a search starts: look in every category
                self.view_before, self.view = self.view, ALL
            elif self.filter and not every:  # it ends: back to where it began
                if self.view_before is not None:
                    self.view = self.view_before
                self.view_before = None
            other_folders = everywhere != self.everywhere
            self.filter, self.kind, self.everywhere = every, kind, everywhere
            for check in (ui.galleryImagesCheck, ui.galleryVideosCheck):
                check.setEnabled(not every)  # the dropdown chooses while searching
            if other_folders:
                self.refresh()  # reads the other folders' items, or leaves them again
            else:
                self.fill_tree()
                self.fill_list()  # also searches the selected item, through show_details
            if self.filter and self.ui.galleryList.currentRow() < 0:
                dividers.select(self.ui.galleryList, 0)  # so its matches show
        else:
            self.search_selected()

    def search_selected(self):
        term = self.find.term()
        # closed comments open for a match in them, and close again afterwards
        inside = bool(term) and term.casefold() in self.ui.galleryCommentsEdit.toPlainText().casefold()
        self.ui.galleryCommentsEdit.setVisible(self.comments_open or inside)
        self.fit_boxes()
        found = self.finder.search(term)
        highlight.widget(self.ui.galleryNameEdit, bool(term) and highlight.has([term], self.ui.galleryNameEdit.text()))
        if self.land_on_last:
            self.land_on_last = False
            self.finder.go_to(-1)
        self.show_search_count()
        return found

    def show_search_count(self):
        term = self.find.term()
        if not term:
            self.find.show_count("", True)
        elif self.filter:
            items, view = self.list_items(), self.ui.galleryList
            counts = [self.matches_in(item, self.filter) for item in items]
            row = dividers.number_of_current(view)
            if row >= 0:
                counts[row] = len(self.finder.matches)  # what is marked, should the two ever differ
            total = sum(counts)
            pool = sum(map(self.of_kind, self.data["items"]))
            noun = KINDS[self.kind] if pool != 1 else KINDS[self.kind][:-1]
            where = f"in {len(items)} of {pool} {noun}"
            if row >= 0 and self.finder.matches:
                self.find.show_count(f"Match {sum(counts[:row]) + self.finder.index + 1} of {total} · {where}", True)
            elif total:
                self.find.show_count(f"{total} {'match' if total == 1 else 'matches'} · {where}", True)
            else:
                self.find.show_count(where[0].upper() + where[1:] if items else "No matches", bool(items))
        else:
            self.find.show_count(*self.finder.position())

    def step_search(self, direction):
        """With All files, every match in turn: through the selected item, then on to the next item."""
        finder = self.finder
        if not self.filter:
            finder.step(direction)
            self.show_search_count()
            return
        view = self.ui.galleryList
        if not view.count():
            return
        row = dividers.number_of_current(view)
        inside = finder.matches and 0 <= finder.index + direction < len(finder.matches)
        if row >= 0 and inside:
            finder.step(direction)
            self.show_search_count()
            return
        items = self.list_items()
        start = row if row >= 0 else (-1 if direction > 0 else 0)
        for step in range(1, len(items) + 1):  # the next item with marked matches, round the list
            other = (start + direction * step) % len(items)
            if self.matches_in(items[other], self.filter) or step == len(items):
                if other == row:  # the only item with matches: round within it
                    finder.go_to(0 if direction > 0 else -1)
                    self.show_search_count()
                else:
                    self.land_on_last = direction < 0
                    dividers.select(view, other)
                    self.land_on_last = False
                return

    def refresh(self, *_):
        """Read the list again and show it."""
        self.save_text_now()  # first, or the item would be read back without the last typing
        ui = self.ui
        there = bool(self.gallery) and self.gallery.root.is_dir()
        self.show_folders()
        self.data = {"categories": [], "subcategories": {}, "subsubcategories": {}, "items": []}
        problem = ""
        if there:
            try:
                list_missing = not (self.gallery.root / "gallery.json").exists()
                found = self.gallery.adopt()  # e.g. restored by hand from the Recycle Bin, or the list was deleted
                if found and list_missing:
                    self.say(f"The Gallery's list was missing, so it was rebuilt: {len(found)} "
                             f"{'item' if len(found) == 1 else 'items'} put back. Nothing was deleted.")
                elif found:
                    self.say(f"Put back {', '.join(found)}, found in the gallery folder" if len(found) <= 5 else
                             f"Put back {len(found)} items found in the gallery folder")
                self.data = self.gallery.load()
            except (OSError, ValueError) as exc:
                problem = str(exc)
        if self.everywhere:
            self.data["items"] += self.other_folders_items()
        self.problem = problem if not self.everywhere else ""  # the other folders may still have matches
        self.search_texts, self.shown_texts, self.uses, self.sizes = {}, {}, {}, {}
        for part in (self.add_folder_action, self.add_file_action, ui.newCategoryButton):
            part.setEnabled(there and not problem)
        # each folder has its own categories, so they can't be picked while searching them all
        ui.galleryTree.setEnabled(not self.everywhere)
        self.fill_tree()
        self.fill_list()
        self.fill_models()

    def other_folders_items(self):
        """While searching All folders: the items of every other folder on the list, each marked with its
        folder. Only read, never changed; a folder that is gone or can't be read is left out."""
        items = []
        for folder in self.folders:
            if self.gallery and same_folder(folder, self.gallery.root) or not Path(folder).is_dir():
                continue
            try:
                found = self.gallery_of({"root": folder}).load()["items"]
            except (OSError, ValueError):
                continue
            items += [item | {"root": folder} for item in found]
        return items

    def row_text(self, item):
        """A list row: its id and length, and while searching All folders, its folder's name first."""
        seconds = item.get("seconds")
        text = f"{item['id']} - {int(seconds)}s" if isinstance(seconds, (int, float)) else item["id"]
        if self.everywhere:
            root = item.get("root") or (self.gallery.root if self.gallery else "")
            text = f"{Path(root).name} · {text}"
        title = " ".join(str(item.get("title") or "").split())
        if title:  # a long one is cut, or its row would get very wide
            short = self.ui.galleryList.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 160)
            text = f"{short} · {text}"
        return text

    @staticmethod
    def row_tip(item):
        title = str(item.get("title") or "").strip()
        return (f"{title}\n" if title else "") + str(item.get("file") or "") + \
            (f"\nin {item['root']}" if item.get("root") else "")

    # ----- an item's title and comments
    def show_text(self, item):
        """Put the item's title and comments in their boxes."""
        ui = self.ui
        of = (self.gallery_of(item).root, item["id"]) if item else None
        if self.pending and of != (self.pending[0].root, self.pending[1]):
            self.save_text_now()  # the one being left
        for box in (ui.galleryNameEdit, ui.galleryCommentsEdit, ui.galleryCommentsButton):
            box.setEnabled(item is not None)
        if self.pending and of == (self.pending[0].root, self.pending[1]):
            return  # being typed in: the boxes are newer than the list
        other, self.text_of = of != self.text_of, of
        title = str(item.get("title") or "") if item else ""
        comments = str(item.get("comments") or "") if item else ""
        if other or ui.galleryNameEdit.text() != title:  # or the cursor would jump
            ui.galleryNameEdit.setText(title)
            ui.galleryNameEdit.setCursorPosition(0)  # a long title is read from its start
        if other or ui.galleryCommentsEdit.toPlainText() != comments:
            ui.galleryCommentsEdit.blockSignals(True)  # filling it in isn't typing
            ui.galleryCommentsEdit.setPlainText(comments)
            ui.galleryCommentsEdit.blockSignals(False)
        self.mark_comments()

    def text_typed(self, *_):
        item = self.current()
        if not item:
            return
        ui = self.ui
        self.pending = self.gallery_of(item), item["id"], ui.galleryNameEdit.text(), ui.galleryCommentsEdit.toPlainText()
        self.mark_comments()
        self.text_timer.start()

    def save_text_now(self):
        """Write the title and comments, if there is typing that isn't saved yet."""
        self.text_timer.stop()
        if not self.pending:
            return
        (gallery, item_id, title, comments), self.pending = self.pending, None
        try:
            gallery.set_text(item_id, title, comments)
        except (OSError, ValueError) as exc:
            self.complain(f"The title and comments of {item_id} could not be saved:\n{exc}")
            return
        texts = {"title": title if title.strip() else "", "comments": comments if comments.strip() else ""}
        view = self.ui.galleryList
        for row in dividers.cards(view):
            item = row.data(ROLE)
            if item["id"] == item_id and self.gallery_of(item).root == gallery.root:
                item.update(texts)
                row.setData(ROLE, item)
                row.setText(self.row_text(item))
                row.setToolTip(self.row_tip(item))
        for item in self.data["items"]:
            if item["id"] == item_id and self.gallery_of(item).root == gallery.root:
                item.update(texts)
                self.search_texts.pop(self.key(item), None)  # searched as it is now

    def open_comments(self, on):
        """Show or fold away the comments box."""
        self.comments_open = on
        self.ui.galleryCommentsEdit.setVisible(on)
        self.fit_boxes()
        theme.set_icon(self.ui.galleryCommentsButton, "chevron-down" if on else "chevron-up")

    def fit_boxes(self):
        """In a small window the prompts and settings give up height for the Versions strip, the comments box and
        the amber note."""
        ui = self.ui
        comments = not ui.galleryCommentsEdit.isHidden()
        strip = not ui.galleryVersionsBox.isHidden()
        for view in (ui.galleryPositiveView, ui.galleryNegativeView, ui.gallerySettingsView):
            view.setMinimumHeight(22 if comments + self.borrowed + strip > 1 else 36 if comments or self.borrowed or strip
                                  else 50)
        if strip and not comments and not self.borrowed:  # room to read at least one setting
            ui.gallerySettingsView.setMinimumHeight(50)

    def mark_comments(self):
        """A dot on the button, and the text on the mouse, when there are comments."""
        text = self.ui.galleryCommentsEdit.toPlainText().strip()
        self.ui.galleryCommentsButton.setText("Comments •" if text else "Comments")
        self.ui.galleryCommentsButton.setToolTip(text[:600] or "Write comments about this item")

    def fill_tree(self):
        tree, items = self.ui.galleryTree, [item for item in self.data["items"] if self.wanted(item)]
        filtered = (self.ui.galleryImagesCheck.isChecked() != self.ui.galleryVideosCheck.isChecked() or bool(self.filter)
                    or self.ui.galleryEditedCheck.isChecked() or self.ui.galleryMergedCheck.isChecked())
        tops = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        lines = tops + [top.child(i) for top in tops for i in range(top.childCount())]
        closed = {tuple(line.data(0, ROLE)) for line in lines if line.childCount() and not line.isExpanded()}
        self.filling = True
        tree.clear()
        nodes = {}

        def node(parent, name, view, count):
            if filtered and not count and view[0] and view[0] != MARKED:
                return None
            nodes[view] = QTreeWidgetItem(parent, [f"{name} ({count})"])
            nodes[view].setData(0, ROLE, view)
            return nodes[view]

        def add_marked():
            """Always there, first or last, as chosen in Settings."""
            marks = [mark for mark in map(mark_of, items) if mark]
            top = node(tree, "Marked", (MARKED, "", ""), len(marks))
            for mark in MARKS:
                if mark in marks:  # only the colours in use
                    line = node(top, "", (MARKED, mark, ""), marks.count(mark))
                    line.setText(0, f"({marks.count(mark)})")
                    line.setIcon(0, dot_icon(mark))
                    line.setToolTip(0, mark.capitalize())
            top.setExpanded((MARKED, "", "") not in closed)
        if self.marked_place == "top":
            add_marked()
        node(tree, "All", ALL, len(items))
        # numbers and signs first, then A to Z
        order = lambda name: (name[:1].isalpha(), name.casefold())  # noqa: E731
        for category in sorted(self.data["categories"], key=order):
            inside = [item for item in items if item["category"] == category]
            parent = node(tree, category, (category, "", ""), len(inside))
            thirds = self.data["subsubcategories"].get(category, {})
            for sub in sorted(self.data["subcategories"].get(category, []), key=order) if parent else ():
                deeper = [item for item in inside if item["subcategory"] == sub]
                line = node(parent, sub, (category, sub, ""), len(deeper))
                for third in sorted(thirds.get(sub, []), key=order) if line else ():
                    node(line, third, (category, sub, third), sum(place_of(item)[2] == third for item in deeper))
                if line:
                    line.setExpanded((category, sub, "") not in closed)
            if parent:
                parent.setExpanded((category, "", "") not in closed)
        if self.marked_place == "bottom":
            add_marked()
        if self.view not in nodes:  # also a colour that was taken off its last item
            self.view = (MARKED, "", "") if self.shows_marked() else ALL
        tree.setCurrentItem(nodes[self.view])
        self.filling = False

    def shows_marked(self):
        """True while Marked or one of its colours is selected in place of a category."""
        return self.view[0] == MARKED

    def in_view(self, item):
        """Whether the item is in the category, or has the mark, that is selected."""
        if self.shows_marked():
            return bool(mark_of(item)) and self.view[1] in ("", mark_of(item))
        return in_place(item, self.view)

    def in_order(self, items):
        """The items in the order picked in the sort dropdown."""
        def number(item):  # two saved in the same minute: the one with the higher number is the newer
            return int(item["id"]) if item["id"].isdigit() else 0

        orders = {"newest": lambda item: (str(item.get("saved") or ""), number(item)),
                  "name": lambda item: str(item.get("title") or "").strip().casefold()
                  or str(item.get("file") or "").casefold(),
                  "largest": self.size_of}
        orders |= {"oldest": orders["newest"], "name_back": orders["name"], "smallest": orders["largest"]}
        key = self.ui.gallerySortCombo.currentData()
        return sorted(items, key=orders[key], reverse=key in BACKWARDS)

    def size_of(self, item):
        """How many bytes the item's files take together: the original, its versions and the files added to it."""
        key = self.key(item)
        if key not in self.sizes:
            gallery, total = self.gallery_of(item), 0
            for path in [gallery.media(item), *(gallery.edit_path(item, edit) for edit in self.edits_of(item))]:
                try:
                    total += path.stat().st_size
                except OSError:
                    pass  # moved or deleted since
            self.sizes[key] = total
        return self.sizes[key]

    def sort_chosen(self):
        self.fill_list()
        view = self.ui.galleryList
        if view.currentItem():
            view.scrollToItem(view.currentItem())
        else:
            view.scrollToTop()

    def fill_list(self):
        view = self.ui.galleryList
        scroll = view.verticalScrollBar().value()
        self.filling = True
        view.clear()
        self.waiting = []
        chosen = None
        blank = QPixmap(QSize(*(round(side * self.ui.gallerySizeSlider.value()) for side in (16 / 9, 1))))
        blank.fill(theme.color("#1d2027"))
        shown = [item for item in self.data["items"] if self.wanted(item) and self.in_view(item)]
        for name, group in self.dividers.groups(self.in_order(shown), self.view, place_of):
            dividers.add(view, name)
            for item in group:
                row = QListWidgetItem(QIcon(blank), self.row_text(item), view)
                row.setData(ROLE, item)
                row.setToolTip(self.row_tip(item))
                self.waiting.append(row)
                if self.key(item) == self.selected:
                    chosen = row
        self.count_text = f"{len(shown)} file{'s' if len(shown) != 1 else ''}" if self.gallery and not self.problem else ""
        self.fit_row()
        self.ui.galleryEmptyLabel.setText(self.problem or ("" if self.waiting else
                                          (f"No {KINDS[self.kind]} match “{self.find.term()}”" if self.kind else
                                           f"Nothing matches “{self.find.term()}”") +
                                          (" in any gallery folder." if self.everywhere else ".") if self.filter else
                                          "No files here were made with the picked model and LoRA." if self.model and self.lora else
                                          "No files here were made with the picked model." if self.model else
                                          "No files here were made with the picked LoRA." if self.lora else
                                          "No edited files here yet. Use Edit, then save."
                                          if self.ui.galleryEditedCheck.isChecked() and self.gallery else
                                          "No merged clips here yet. Merge clips with Merge / Edit and choose "
                                          "Add to the Gallery." if self.ui.galleryMergedCheck.isChecked() and self.gallery else
                                          "Nothing is marked yet. Right-click an item and choose Mark."
                                          if self.shows_marked() and self.gallery else
                                          "Nothing saved here yet. Add a file, or drop one on this page." if self.gallery
                                          else "Choose a folder to keep your videos and pictures in."))
        self.ui.galleryEmptyLabel.setVisible(not self.waiting)
        view.setVisible(bool(self.waiting))
        self.waiting.reverse()
        view.setCurrentItem(chosen)
        self.filling = False
        self.fit()
        view.verticalScrollBar().setValue(scroll)
        self.show_details()
        self.picture_timer.start()

    def load_some_pictures(self):
        """A few at a time, so a big gallery never freezes the window."""
        for _ in range(4):
            if not self.waiting:
                self.picture_timer.stop()
                return
            row = self.waiting.pop()
            row.setIcon(QIcon(self.picture(row.data(ROLE))))
            self.ui.galleryList.scheduleDelayedItemsLayout()  # it may be wider or narrower than the blank one

    def picture(self, item):
        """The item's thumbnails, side by side."""
        ratio = self.ui.devicePixelRatioF()
        height = round(self.ui.gallerySizeSlider.value() * ratio)
        edge = frame_edge(self.frame, ratio)
        inside = height - 2 * edge  # the pictures are a little smaller, so the frame covers nothing of them
        images = [image.scaledToHeight(inside, Qt.TransformationMode.SmoothTransformation)
                  for image in (QImage(str(path)) for path in self.gallery_of(item).thumbs(item)) if not image.isNull()]
        if not images:
            images = [QImage(round(inside * 16 / 9), inside, QImage.Format.Format_RGB32)]
            images[0].fill(theme.color("#1d2027"))
        gap = round(4 * ratio)
        width = sum(image.width() + gap for image in images) - gap
        whole = QPixmap(width + 2 * edge, height)
        whole.fill(Qt.GlobalColor.transparent)
        painter, x = QPainter(whole), edge
        for image in images:
            painter.drawImage(x, edge, image)
            x += image.width() + gap
        draw_frame(painter, whole.width(), height, self.frame, ratio)  # one around a clip's three together
        painter.translate(edge, edge)  # the badges sit inside the frame
        taken = self.draw_mark(painter, item, width, inside, ratio)
        self.draw_badges(painter, item, width - taken, inside, ratio)
        painter.end()
        whole.setDevicePixelRatio(ratio)
        return whole

    @staticmethod
    def draw_mark(painter, item, width, height, ratio):
        """The mark's dot in the top right corner. Returns how much of the width it takes, for the badges beside it."""
        mark = mark_of(item)
        if not mark:
            return 0
        size, pad = max(10 * ratio, min(20 * ratio, height * 0.15)), min(6 * ratio, height * 0.05)
        draw_dot(painter, width - pad - size, pad, size, mark, 1.5 * ratio)
        return round(size + pad)

    def draw_badges(self, painter, item, width, height, ratio):
        """In the top right corner, left of the mark: a merged clip's badge, and to the left of it, for a file with edited
        versions, a pencil with how many. On a small thumbnail they get smaller, so the picture still shows."""
        count = len(self.versions_of(item))
        shown = [("merge", 1)] if item.get("merged") else []
        shown += [("edit", count)] if count else []
        if not shown:
            return
        tallest = max(self.badges[kind]["size"] for kind, _many in shown) * ratio
        fit, pad = min(1, height / 2 / tallest), 6 * ratio
        while fit > 0.2 and sum(badge_width(painter, many, ratio, self.badges[kind]["size"] * fit) + pad * fit
                                for kind, many in shown) > width - pad * fit:
            fit *= 0.95  # a little smaller until they fit beside each other
        right, pad = width, pad * fit
        for kind, many in shown:
            look = self.badges[kind]
            right = draw_badge(painter, right - pad, pad, many, ratio, kind, look, look["size"] * fit)

    @staticmethod
    def edits_of(item):
        """The item's edited versions and added files: [{"path": ..., "saved": ...[, "added": True]}, ...]."""
        edits = item.get("edits")
        return [edit for edit in edits if isinstance(edit, dict) and isinstance(edit.get("path"), str)] \
            if isinstance(edits, list) else []

    def versions_of(self, item):
        """Only the edited versions, not the files added to the item: the pencil badge and the Edited filter."""
        return [edit for edit in self.edits_of(item) if edit.get("added") is not True]

    def fit(self, *_):
        """Wide rows of thumbnails shrink to fit the list. Room for the scroll bar is always kept: otherwise
        at some sizes the bar appearing shrinks the thumbnails, so they fit without it, so it goes, so they
        grow again, over and over (a flicker)."""
        view = self.ui.galleryList
        room = view.contentsRect().width() - view.verticalScrollBar().sizeHint().width()
        view.setIconSize(QSize(max(60, room - 30), self.ui.gallerySizeSlider.value()))

    def set_badge(self, kind, **look):
        """A badge's new ring, mark or size, from Settings: the thumbnails are drawn again."""
        if self.badges[kind] != self.badges[kind] | look:
            self.badges[kind] |= look
            self.fill_list()
            self.changed.emit()

    def set_marked_place(self, place):
        """Marked first ("top") or last ("bottom") in the category list, from Settings."""
        if self.marked_place != place:
            self.marked_place = place
            self.fill_tree()
            self.changed.emit()

    def set_frame(self, **look):
        """The frame's new colour or size, from Settings: the thumbnails are drawn again."""
        if self.frame != self.frame | look:
            self.frame |= look
            self.fill_list()
            self.changed.emit()

    def pick_size(self, name):
        """Small, Medium or Large: that size at once, and the slider moves there."""
        slider = self.ui.gallerySizeSlider
        slider.blockSignals(True)  # one redraw, below, also when the slider is there already
        slider.setValue(SIZES[name])
        slider.blockSignals(False)
        self.resize_thumbs(slider.value())

    def mark_size(self, size):
        """The button for this size is blue; with the slider anywhere else, none is."""
        for name, side in SIZES.items():
            getattr(self.ui, name).setChecked(side == size)
        self.ui.gallerySizeSlider.setToolTip(f"Thumbnail size: {size} px")

    def show_spacing(self, value):
        self.ui.galleryList.setSpacing(value)
        self.ui.gallerySpacingSlider.setToolTip(f"The space between the files: {value} px")
        self.changed.emit()

    def fit_row(self):
        """The row above the files, fitted to the width there is."""
        ui = self.ui
        fixed = (ui.gallerySortCombo, ui.gallerySmallButton, ui.galleryMediumButton, ui.galleryLargeButton)
        fit_row(ui.galleryListCard, ui.gallerySizeButtons, fixed, ui.galleryCountLabel, self.count_text,
                ui.gallerySpacingTitle, (ui.gallerySizeSlider, ui.gallerySpacingSlider))

    def resize_thumbs(self, value):
        self.mark_size(value)
        self.fill_list()
        self.changed.emit()

    def pick_view(self, node, _previous=None):
        if not self.filling and node:
            self.view = tuple(node.data(0, ROLE))
            self.fill_list()

    def pick_item(self, row, _previous=None):
        if not self.filling:
            self.selected = self.key(row.data(ROLE)) if row else None
            self.show_details()

    def current(self):
        row = self.ui.galleryList.currentItem()
        return row.data(ROLE) if row else None

    def show_details(self):
        ui, item = self.ui, self.current()
        category, sub, third = ALL if self.shows_marked() else self.view  # nothing to rename or delete there
        ui.newSubcategoryButton.setEnabled(bool(category) and not third)  # three levels at most
        own = bool(sub) or bool(category) and not same(category, NO_CATEGORY)
        ui.renameCategoryButton.setEnabled(own)
        ui.deleteCategoryButton.setEnabled(own)
        ui.galleryUndoButton.setVisible(self.undo_offered and bool(self.removed))
        self.message.update()
        if ui.galleryUndoButton.property("highlight") != bool(self.removed):
            ui.galleryUndoButton.setProperty("highlight", bool(self.removed))
            ui.galleryUndoButton.style().unpolish(ui.galleryUndoButton)  # so the style sheet sees the change
            ui.galleryUndoButton.style().polish(ui.galleryUndoButton)
        for button in (ui.galleryOpenButton, ui.galleryEditButton, ui.galleryRenameFileButton, ui.gallerySourceButton,
                       ui.galleryMetadataButton, ui.galleryExportButton, ui.galleryShareButton, ui.galleryNoteButton,
                       ui.galleryPromptButton, ui.galleryRemoveButton, ui.galleryFilingButton, ui.galleryAddFileButton):
            button.setEnabled(item is not None)
        ui.galleryGenerateButton.setEnabled(False)  # until show_generate() knows
        clip = bool(item) and is_video(self.gallery_of(item).shown(item))  # the file its thumbnail is of
        ui.galleryFilingButton.setToolTip("Category and thumbnails: move this item, or pick other frames to show"
                                          if clip else "Category: move this item")
        info = self.gallery_of(item).details(item) if item else {}
        ui.galleryTitle.setText(f"{item['id']}   {item.get('file', '')}" if item else "Nothing selected")
        if item and item.get("root"):  # found in another gallery folder
            ui.galleryTitle.setText(f"{ui.galleryTitle.text()}   ·   in {Path(item['root']).name}")
        self.item_title = ui.galleryTitle.text()
        self.show_text(item)
        self.fill_versions(item)
        self.version_picked()  # the buttons, and the Edit button's words, for the item or a picked version
        self.show_made_from_line(info)
        self.show_info_warning(item, info)
        ui.galleryMeta.setText("   ·   ".join(
            str(part) for part in (*place_of(item), item.get("saved")) if part) if item else "")
        self.show_prompts()

    def show_prompts(self):
        """The prompts and settings of the picked version, or of the item while the original is picked."""
        ui, item, path = self.ui, self.current(), self.version()
        info, borrowed = {}, False
        if item:
            gallery = self.gallery_of(item)
            info, borrowed = gallery.version_details(item, path) if path else (gallery.details(item), False)
        show_borrowed(ui.galleryVersionNote, (ui.galleryPositiveView, ui.galleryNegativeView), borrowed)
        self.borrowed = borrowed
        self.fit_boxes()
        ui.galleryDetailLayout.activate()  # the boxes are in their new places before Settings is put over them
        ui.galleryPositiveView.setPlainText(str(info.get("positive") or ""))
        ui.galleryNegativeView.setPlainText(str(info.get("negative") or ""))
        # greyed out in an empty box, and never copied or searched
        for view, text in ((ui.galleryPositiveView, NO_POSITIVE), (ui.galleryNegativeView, NO_NEGATIVE),
                           (ui.gallerySettingsView, NO_SETTINGS)):
            view.setPlaceholderText(text if item else "")
        rows = info.get("settings")
        rows = [row for row in rows if isinstance(row, list) and len(row) == 2] if isinstance(rows, list) else []
        show_settings(ui.gallerySettingsView, rows)
        self.sheet.show_rows(rows, NO_SETTINGS if item else "")
        self.place_sheet()
        self.texts = {"positive": str(info.get("positive") or ""), "negative": str(info.get("negative") or "")}
        ui.galleryCopyPositiveButton.setEnabled(bool(self.texts["positive"]))
        ui.galleryCopyNegativeButton.setEnabled(bool(self.texts["negative"]))
        ui.galleryCopySettingsButton.setEnabled(bool(shown_settings(ui.gallerySettingsView)))
        self.search_selected()

    def show_info_warning(self, item, info):
        """A warning when the item's info file (info.json) is missing or damaged: what is shown was read from
        the clip or picture itself, and Rebuild writes a new info file."""
        label = self.ui.galleryInfoWarning
        if not (item and info.get("from_file")):
            label.hide()
            return
        colour = "#b45309" if theme.light() else "#fbbf24"  # amber, readable in both modes
        here = self.gallery_of(item) is self.gallery
        fix = ('<a href="rebuild" style="color: %s; font-weight: bold;">Rebuild now</a> writes a new one '
               "and keeps the old one." % colour) if here else \
            f"Open its gallery folder ({html.escape(Path(item['root']).name)}) and pick Rebuild there."
        label.setText(f'<span style="color: {colour};">⚠ This item\'s info file is missing or damaged, so its prompts '
                      f"were read from the file itself. Its category, name and versions are safe.</span> {fix}")
        label.show()

    # ----- merged clips: what they were made from
    def show_made_from_line(self, info):
        """ "Made from: 0012 · 0015 · beach.mp4", where each Gallery item is a link to it."""
        label = self.ui.galleryMadeFromLabel
        parts = []
        made_from = info.get("made_from")
        for clip in made_from if isinstance(made_from, list) else []:
            if not isinstance(clip, dict):
                continue
            name = html.escape(str(clip.get("file") or ""))
            if clip.get("id") and clip.get("gallery"):
                link = html.escape(f"{clip['gallery']}|{clip['id']}", quote=True)
                # light blue on dark, darker blue in light mode: readable in both
                parts.append(f'<a href="{link}" style="color: {"#2563eb" if theme.light() else "#60a5fa"}; '
                             f'text-decoration: none; font-weight: bold;">{html.escape(str(clip["id"]))}</a> {name}')
            else:
                parts.append(name)
        label.setText("Made from: " + "  ·  ".join(parts) if parts else "")
        label.setVisible(bool(parts))

    def show_made_from(self, link):
        """A "Made from" link: show that item, in its own gallery folder."""
        root, _, item_id = link.rpartition("|")
        self.show_item(root, item_id)

    def show_item(self, root, item_id):
        """Select this item, in its own gallery folder, with nothing left on that could hide it."""
        if self.gallery is None or not same_folder(self.gallery.root, root):
            listed = self.listed(root)
            if listed is None:
                self.complain(f"Item {item_id} is in a gallery folder that is no longer on the list:\n{root}")
                return
            self.switch_to(listed)
        item = next((item for item in self.reload() if item["id"] == item_id), None)
        if item is None:
            self.complain(f"Item {item_id} is no longer in the gallery.")
            return
        for check in (self.ui.galleryEditedCheck, self.ui.galleryMergedCheck):  # or they could hide it
            check.setChecked(False)
        if self.find.term():
            self.find.close()
        self.model = self.lora = ""
        self.view = place_of(item)
        self.selected = item_id
        self.refresh()
        row = self.ui.galleryList.currentItem()
        if row:
            self.ui.galleryList.scrollToItem(row)

    # ----- adding
    def browse(self):
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add to the gallery", "", FILTER)
        self.add(paths)

    def browse_folder(self):
        """Add, Folder: copy the pictures and clips of a chosen folder in, all into one category.
        Folders inside it are not looked in."""
        folder = QFileDialog.getExistingDirectory(over(self.ui), "Add the pictures and clips in a folder")
        if not folder:
            return
        try:
            paths = sorted((str(path) for path in Path(folder).iterdir()
                            if (is_video(str(path)) or is_image(str(path))) and path.is_file()),
                           key=str.casefold)
        except OSError as exc:
            self.complain(f"The folder could not be read:\n{folder}\n\n{exc}")
            return
        if not paths:
            QMessageBox.information(
                over(self.ui), "Gallery",
                f"There are no pictures or clips in this folder:\n{folder}\n\nFolders inside it are not looked in. "
                "To show another gallery folder, use “Add folder…” in the folder dropdown.")
            return
        self.add(paths)

    def last_place(self):
        """The category, subcategory and sub-subcategory last saved in, in this gallery folder. None when nothing was saved
        yet or the category is gone. Without a part below it that is gone."""
        kept = self.last_places.get(str(self.gallery.root)) if self.gallery else None
        if not kept:
            return None
        category, sub, third = kept
        if not category or same(category, NO_CATEGORY):
            return ALL
        if not any(same(category, name) for name in self.data["categories"]):
            return None
        if not any(same(sub, name) for name in AddDialog.inside(self.data["subcategories"], category, [])):
            return category, "", ""
        thirds = AddDialog.inside(AddDialog.inside(self.data["subsubcategories"], category, {}), sub, [])
        return category, sub, third if any(same(third, name) for name in thirds) else ""

    def add(self, paths, made_from=None, root=None, then=None, place=None, use_last=False):
        """Ask for a category, then copy the files in, in the background. False if nothing was started.
        then: called with the new ids once the copying is done.
        place: the category chosen at first, otherwise the one that is shown. use_last: the one used last, when
        Settings says so.
        For a merged clip: made_from (what it was made of, see Gallery.add), root (the gallery folder it
        goes into, which is then shown)."""
        paths = [path for path in paths if (is_video(path) or is_image(path)) and Path(path).is_file()]
        if root and self.listed(root):
            self.switch_to(self.listed(root))
        if not paths or not self.ready():
            return False
        if self.problem:
            self.complain(self.problem)
            return False
        if use_last and self.start_with_last:
            place = place or self.last_place()
        answer = AddDialog(over(self.ui), paths, self.data, place or (ALL if self.shows_marked() else self.view)).ask()
        if answer is None:
            return False
        place, times = answer
        gallery = self.gallery
        self.last_places[str(gallery.root)] = list(place)
        self.changed.emit()
        self.say("Saving…")

        def work():
            added, failed, sources = [], [], []
            for path in paths:
                if self.closing:
                    break
                try:
                    added.append(gallery.add(path, *place, times=times, made_from=made_from))
                    sources.append(str(path))
                except Exception as exc:  # noqa: BLE001  one bad file must not stop the rest
                    failed.append(f"{Path(path).name}: {exc}")
            return added, failed, sources
        def finished(task):
            self.added(task, gallery)
            if then is not None:
                then(task.result[0] if task.result else [])
        self.run(work, finished)
        return True

    def added(self, task, gallery=None):
        added, failed, sources = task.result or ([], [task.error], [])
        if added and gallery is not None:
            self.filesAdded.emit(str(gallery.root), list(zip(sources, added)))
        if added and gallery is self.gallery:
            self.selected = added[-1]
            # show it, also when it went into another category
            items = {item["id"]: item for item in self.reload()}
            item = items.get(self.selected)
            if item and not self.in_view(item):
                self.view = place_of(item)
            self.show_kinds([items[name] for name in added if name in items])
        self.refresh()
        self.say(f"Saved {', '.join(added)}" if added else "")
        row = self.ui.galleryList.currentItem()
        if row:
            self.ui.galleryList.scrollToItem(row)
        if failed and not self.closing:
            self.complain("Could not save:\n\n" + "\n".join(failed))

    def show_kinds(self, items):
        """A video added while only images are shown switches to videos, and the other way round.
        Both kinds at once show everything."""
        ui = self.ui
        if self.filter or not items or all(self.wanted(item) for item in items):
            return
        files = [str(item.get("file") or "") for item in items]
        images, videos = all(is_image(file) for file in files), all(is_video(file) for file in files)
        for check, on in ((ui.galleryImagesCheck, images), (ui.galleryVideosCheck, videos)):
            check.blockSignals(True)  # one refresh afterwards, not one for each box
            check.setChecked(on)
            check.blockSignals(False)
        self.changed.emit()

    def add_to_item(self):
        """+ Item: choose other clips or pictures for the selected item."""
        item = self.current()
        if item:
            paths, _ = QFileDialog.getOpenFileNames(self.ui, f"Add files to {item['id']}", "", FILTER)
            self.add_to(item, paths)

    def add_to(self, item, paths, then=None):
        """Copy other clips or pictures into an item, in the background. then: told how many once it is done."""
        gallery = self.gallery_of(item)
        paths = [path for path in paths if (is_video(path) or is_image(path)) and Path(path).is_file()]
        if gallery is None or not paths:
            if then is not None:
                then(0)
            return
        self.save_text_now()
        key, item_id = self.key(item), item["id"]
        self.say("Adding…")

        def done(task):
            copies, failed = task.result or ([], [str(task.error)])
            current = self.current()
            if copies and current and self.key(current) == key:  # show the first one in the strip
                self.picked = (key, str(copies[0]))
            self.refresh()
            self.say(f"Added {len(copies)} {'file' if len(copies) == 1 else 'files'} to {item_id}" if copies else "")
            if then is not None:
                then(len(copies))
            if failed and not self.closing:
                self.complain("Could not add:\n\n" + "\n".join(failed))
        self.run(lambda: gallery.add_files(item_id, paths), done)

    def reload(self):
        try:
            return self.gallery.load()["items"]
        except (OSError, ValueError):
            return []

    # ----- the chosen item
    def open_item(self, alone=False):
        """From its card: the file its thumbnail shows, and the viewer has the other items too. alone: from the Versions
        strip or the button, the file picked there, and the viewer has only this item's files."""
        item = self.current()
        if item:
            gallery = self.gallery_of(item)
            path = (self.version() or gallery.media(item)) if alone else gallery.shown(item)
            if not path.is_file():
                self.complain("That file is no longer there.")
            elif not self.show_in_viewer(path, alone):  # Settings says the Windows program
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @staticmethod
    def texts_in(gallery, item, path):
        """(positive, negative, settings, borrowed) of one of an item's files. borrowed: they are the original's."""
        if path == str(gallery.media(item)):
            info, borrowed = gallery.details(item), False
        else:
            info, borrowed = gallery.version_details(item, path)
        rows = info.get("settings")
        return (str(info.get("positive") or ""), str(info.get("negative") or ""),
                [row for row in rows if isinstance(row, list) and len(row) == 2] if isinstance(rows, list) else [], borrowed)

    def show_in_viewer(self, chosen, alone=False):
        """Kexvyn's viewer with the files shown here, in their order, each followed by its edited versions. It starts at
        the chosen one (the selected item's file, or its picked version). alone: only the selected item's files.
        False when Settings says the Windows program."""
        if self.open_in_viewer is None:
            return False
        view, items = self.ui.galleryList, {}  # items: file -> (its gallery, its item)
        groups = {}  # an item's key -> its files: the original, then its versions as in the strip, newest first
        home = self.gallery.root  # another gallery folder may be shown before the viewer closes
        for item in [self.current()] if alone else self.list_items():
            gallery = self.gallery_of(item)
            files = [gallery.media(item)]
            files += [path for path in (gallery.edit_path(item, edit) for edit in reversed(self.edits_of(item)))
                      if path.is_file()]  # not one that was moved or deleted since
            group = groups[self.key(item)] = []
            for path in map(str, files):
                if path not in items:
                    items[path] = gallery, item
                    group.append(path)

        def part_of(path):
            """Which version or added file this is, in words. "" for an item with neither."""
            gallery, item = items[path]
            group = groups[self.key(item)]
            if len(group) < 2:
                return ""
            if path == group[0]:
                return "Original"
            added = gallery.is_added(item, path)
            alike = [other for other in group[1:] if gallery.is_added(item, other) == added]
            return f"{'Added' if added else 'Version'} {alike.index(path) + 1} of {len(alike)}"

        def follow(path):
            """Select the item and the version of the file shown. The list may have been filled again since."""
            if self.gallery is None or not same_folder(self.gallery.root, home):
                return
            key = self.key(items[path][1])
            current = self.current()
            if not current or self.key(current) != key:
                row = next((row for row in dividers.cards(view) if self.key(row.data(ROLE)) == key), None)
                if row is None:
                    return
                view.setCurrentItem(row)
            strip = self.ui.galleryVersionsList
            for number in range(strip.count()):
                if strip.item(number).data(ROLE) == path:
                    strip.setCurrentRow(number)

        def prompt_of(path):
            return self.texts_in(*items[path], path)

        def versions_folder(path):
            gallery, item = items[path]
            folder = gallery.root / item["id"] / VERSIONS
            folder.mkdir(exist_ok=True)  # an OSError when the item itself is gone
            return folder

        def saved(path, edited):
            gallery, item = items[path]

            def note():
                if not gallery.add_edit(item["id"], edited):
                    raise ValueError(f"The picture was saved, but its item {item['id']} is no longer in the gallery:\n{edited}")
            self.change(note)
            group = groups[self.key(item)]  # the viewer can go to it at once
            items[str(edited)] = gallery, item
            group.insert(1, str(edited))
            return group[0]
        paths = list(items)
        return self.open_in_viewer(paths, paths.index(str(chosen)), Kept(
            follow, versions_folder, saved, "a new version of this Gallery item", prompt_of, part_of=part_of))

    def open_source(self):
        """The gallery's own copy (or the picked version), not the file it was added from."""
        item = self.current()
        if item:
            path = self.version() or self.gallery_of(item).media(item)
            if path.is_file():
                show_in_folder(path)
            elif path.parent.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
            else:
                self.complain("Its folder in the gallery is no longer there.")

    def rename_file(self):
        """The gallery's own copy; the file it was added from keeps its name."""
        item = self.current()
        if not item:
            return
        gallery = self.gallery_of(item)
        if self.version():
            self.rename_version(item, gallery, self.version())
            return
        path = gallery.media(item)
        name, accepted = QInputDialog.getText(
            self.ui, "Rename", f"New name for the gallery's copy of {path.name}.\n"
            "The file it was added from keeps its name.", text=path.stem)
        if not accepted or name.strip() in ("", path.stem, path.name):
            return
        self.selected = self.key(item)
        renamed = []
        if not self.close_viewer():
            return
        if self.change(lambda: renamed.append(gallery.rename_file(item["id"], name))):
            self.say(f"Renamed {item['id']} to {renamed[0]}")

    def rename_version(self, item, gallery, path):
        kind = "added file" if gallery.is_added(item, path) else "version"
        name, accepted = QInputDialog.getText(self.ui, "Rename", f"New name for the {kind} {path.name}:",
                                              text=path.stem)
        if not accepted or name.strip() in ("", path.stem, path.name):
            return
        self.selected = self.key(item)
        renamed = []
        if not self.close_viewer():
            return
        if self.change(lambda: renamed.append(gallery.rename_edit(item["id"], path, name))):
            self.picked = (self.key(item), str(path.with_name(renamed[0])))
            self.fill_versions(self.current())  # read again: the list now has the new name
            self.version_picked()
            self.say(f"Renamed the {kind} to {renamed[0]}")

    def edit_filing(self):
        """The category, subcategory and sub-subcategory of the selected item, and for a clip which three frames it shows."""
        item = self.current()
        if not item:
            return
        gallery = self.gallery_of(item)
        media, chosen = gallery.shown(item), gallery.chosen(item)  # the file the thumbnail is of
        if not media.is_file():
            self.complain(f"{media.name} is no longer there.")
            return
        try:
            data = gallery.load()
        except (OSError, ValueError) as exc:
            self.complain(exc)
            return
        dialog = AddDialog(over(self.ui), [str(media)], data, place_of(item),
                           (chosen or gallery.info(item["id"])).get("thumb_at"))
        clip = is_video(media)
        dialog.ui.setWindowTitle("Category and thumbnails" if clip else "Category")
        answer = dialog.ask()
        if answer is None:
            return
        place, times = answer
        if times == dialog.first_times and all(path.is_file() for path in gallery.thumbs(item)):
            times = None  # not moved: the thumbnails stay as they are
        self.selected = self.key(item)

        def refile():
            now = gallery.refile(item["id"], place, times)
            if not self.shows_marked() and any(shown and shown != new for shown, new in zip(self.view, now)):
                self.view = now  # follow it, when the category shown no longer has it
        if self.change(refile):
            self.say(f"Saved {item['id']}")

    def use_as_thumbnail(self):
        """The file picked in the strip becomes the item's thumbnail in the list. Taking frames from a clip takes a moment,
        so it is done in the background."""
        item = self.current()
        if not item:
            return
        self.save_text_now()
        gallery, path = self.gallery_of(item), self.version()
        name = (path or gallery.media(item)).name
        self.ui.galleryThumbnailButton.setEnabled(False)  # refresh() below shows it as it should be
        self.say("Changing the thumbnail…")

        def done(task):
            self.refresh()
            self.say("" if task.error else f"The thumbnail of {item['id']} is now {name}")
            if task.error and not self.closing:
                self.complain(task.error)
        self.run(lambda: gallery.set_thumbnail(item["id"], path), done)

    def show_metadata(self):
        item = self.current()
        if item:
            self.metadataWanted.emit(str(self.version() or self.gallery_of(item).media(item)))

    def fill_versions(self, item):
        """The Versions list: the gallery's copy, then each edited version and added file, newest first. Shown only
        when there is at least one of either."""
        view = self.ui.galleryVersionsList
        wanted = self.picked  # clearing the strip picks nothing for a moment, which forgets it
        view.blockSignals(True)  # filling it is not picking: the caller shows what follows from the pick, once
        view.clear()
        edits = self.edits_of(item) if item else []
        self.ui.galleryVersionsBox.setVisible(bool(edits))
        if not edits:
            view.blockSignals(False)
            return
        gallery = self.gallery_of(item)
        self.ui.galleryVersionsLabel.setText("Versions" if self.versions_of(item) else "Added")
        original = QListWidgetItem(f"Original\n{item.get('file', '')}", view)
        original.setData(ROLE, str(gallery.media(item)))
        original.setToolTip("The gallery's copy")
        for edit in reversed(edits):
            path = gallery.edit_path(item, edit)
            place = "in this item" if not Path(edit["path"]).is_absolute() else f"in {path.parent.name or path.parent}"
            added = edit.get("added") is True
            when = f"Added {str(edit.get('saved', ''))[:10]}" if added else edit.get("saved", "")
            row = QListWidgetItem(f"{path.name}\n{when}", view)
            row.setData(ROLE, str(path))
            row.setToolTip(f"{path}\n{'Added' if added else 'Saved'} {edit.get('saved', '')}, {place}")
            if not path.is_file():  # moved or deleted since
                row.setText(f"{path.name}\nnot found")
                row.setForeground(theme.color("#6b7280"))
                row.setToolTip(f"Not found any more:\n{path}")
        for index in range(view.count()):
            self.show_version_thumb(view.item(index), item, original=index == 0)
        self.fit_strip()  # their sizes, and side by side
        rows = [view.item(index).data(ROLE) for index in range(view.count())]
        again = wanted[0] == self.key(item) and wanted[1] in rows
        # the original, so the buttons work on the item, unless a version of it was picked before
        view.setCurrentRow(rows.index(wanted[1]) if again else 0)
        view.blockSignals(False)
        self.show_version_arrows()

    def fit_strip(self):
        """The strip's pictures are as high as the room it has, so the text under them is never cut off."""
        view = self.ui.galleryVersionsList
        height = max(VERSION_THUMB_SMALLEST, min(VERSION_THUMB, view.height() - 68))
        view.setIconSize(QSize(VERSION_WIDTH - 8, height))
        for index in range(view.count()):
            view.item(index).setSizeHint(QSize(VERSION_WIDTH, height + 56))  # two lines of text below
        view.doItemsLayout()

    def show_version_thumb(self, row, item, original=False):
        """A small picture before each version. Pictures are read at once; for a video one frame from the
        middle is taken in the background, so the list never waits. Each is made only once."""
        path = Path(row.data(ROLE))
        if original:  # the gallery already has a picture of it
            folder = self.gallery_of(item).root / item["id"]
            path = next((folder / name for name in (THUMBS[1], THUMBS[0]) if (folder / name).is_file()), path)
        try:
            key = (str(path), path.stat().st_mtime)
        except OSError:
            return  # not found: no picture
        if key in self.version_thumbs:
            row.setIcon(self.version_thumbs[key])
        elif is_image(path):
            self.version_thumbs[key] = self.small_picture(QImage(str(path)))
            row.setIcon(self.version_thumbs[key])
        else:
            dest = Path(self.version_temp.name) / f"{len(self.version_thumbs)}.jpg"
            self.version_thumbs[key] = QIcon()  # being made: not started twice
            row_path = row.data(ROLE)

            def work():
                return QImage(str(dest)) if grab_frame(path, dest, (seconds_of(path) or 0) / 2) else None

            def done(task):
                self.version_thumbs[key] = self.small_picture(task.result)
                view = self.ui.galleryVersionsList
                for index in range(view.count()):  # the list may show another item by now
                    if view.item(index).data(ROLE) == row_path:
                        view.item(index).setIcon(self.version_thumbs[key])
            self.run(work, done)

    def small_picture(self, image):
        if image is None or image.isNull():
            return QIcon()
        ratio = self.ui.devicePixelRatioF()
        picture = QPixmap.fromImage(image.scaledToHeight(round(VERSION_THUMB * ratio),
                                                          Qt.TransformationMode.SmoothTransformation))
        picture.setDevicePixelRatio(ratio)
        return QIcon(picture)

    def scroll_versions(self, way):
        """The arrows: one strip's width to the left or right, keeping one version in sight."""
        bar = self.ui.galleryVersionsList.horizontalScrollBar()
        step = max(VERSION_WIDTH, self.ui.galleryVersionsList.viewport().width() - VERSION_WIDTH)
        bar.setValue(bar.value() + way * step)

    def show_version_arrows(self):
        """The arrows show only when the versions don't all fit, and each is greyed at its end."""
        bar = self.ui.galleryVersionsList.horizontalScrollBar()
        more = bar.maximum() > 0
        gap = self.ui.galleryVersionsList.spacing()  # with only the gap before the first one hidden, it is at the start
        for button, can in ((self.ui.galleryVersionsLeftButton, bar.value() > gap),
                            (self.ui.galleryVersionsRightButton, bar.value() < bar.maximum())):
            button.setVisible(more)
            button.setEnabled(can)

    def version(self):
        """The version picked in the strip, or None while the original is: the buttons work on that."""
        item, view = self.current(), self.ui.galleryVersionsList
        if not item or self.ui.galleryVersionsBox.isHidden() or view.currentRow() <= 0:
            return None
        return Path(view.currentItem().data(ROLE))

    def version_picked(self):
        """The title line and the buttons follow the picked version, or the item for the original."""
        ui, item, path = self.ui, self.current(), self.version()
        if not item:
            return
        self.picked = (self.key(item), str(path) if path else "")
        file = path if path else Path(str(item.get("file") or ""))
        added = bool(path) and self.gallery_of(item).is_added(item, path)
        kind = "added" if added else "version"
        ui.galleryTitle.setText(f"{self.item_title}   ·   {kind} {path.name}" if path else self.item_title)
        there = path is None or path.is_file()
        if not ui.galleryVersionsBox.isHidden():  # without versions there is no strip to write under
            file_here = path or self.gallery_of(item).media(item)
            ui.galleryVersionFacts.setText(shapes.facts(file_here))
            is_shown = same_folder(file_here, self.gallery_of(item).shown(item))
            ui.galleryThumbnailButton.setEnabled(file_here.is_file() and not is_shown)
            ui.galleryThumbnailButton.setToolTip("This file is the item's thumbnail in the list" if is_shown else
                                                 "Show this file as the item's thumbnail in the list")
        for button in (ui.galleryOpenButton, ui.galleryEditButton, ui.galleryRenameFileButton, ui.gallerySourceButton,
                       ui.galleryMetadataButton, ui.galleryExportButton, ui.galleryShareButton, ui.galleryNoteButton,
                       ui.galleryPromptButton):
            button.setEnabled(there)
        self.show_generate()
        ui.galleryRemoveButton.setEnabled(True)
        picture = is_image(file)
        theme.set_icon(ui.galleryEditButton, "image" if picture else "film")
        what = ("this file" if added else "this version") if path else "the gallery's copy"
        page = "Image" if picture else "Video"
        ui.galleryEditButton.setToolTip(f"Edit in {page}: add {what} to the {page} page to add a logo, text or color. "
                                        "The result becomes a version of this item")

    def show_generate(self):
        """Generate again, for the picked version or the gallery's copy, when ComfyUI's workflow is in that file."""
        button, item = self.ui.galleryGenerateButton, self.current()
        button.setVisible(self.comfy_on)
        button.setEnabled(self.comfy_on and bool(item) and self.workflows.has(
            "gallery", str(self.version() or self.gallery_of(item).media(item))))

    def edit_item(self):
        """Edit in Video or Edit in Image: the gallery's copy goes to that page's list."""
        item = self.current()
        gallery = self.gallery_of(item) if item else None
        if gallery is None:
            return
        path = self.version() or gallery.media(item)
        if not path.is_file():
            self.complain(f"{path.name} is no longer there.")
            return
        # the gallery and item go along, so what is saved from it becomes a version of this item
        self.editWanted.emit(str(path), "image" if is_image(path) else "video", str(gallery.root), item["id"])

    def send_item(self, send):
        """+ Note and + Prompt: the picked version, or the gallery's copy, goes to that page. send gets its path."""
        item = self.current()
        gallery = self.gallery_of(item) if item else None
        if gallery is None:
            return
        path = self.version() or gallery.media(item)
        if not path.is_file():
            self.complain(f"{path.name} is no longer there.")
            return
        send(str(path))

    def share_item(self):
        """The Share menu (share.py) for the picked version, or the gallery's copy."""
        item = self.current()
        gallery = self.gallery_of(item) if item else None
        if gallery is None:
            return
        path = self.version() or gallery.media(item)
        if not path.is_file():
            self.complain(f"{path.name} is no longer there.")
            return
        self.shareWanted.emit(self.ui.galleryShareButton, lambda: [str(path)], lambda text, _state: self.say(text))

    def export_item(self):
        """Export: a copy of the selected item somewhere else, as only the file, all its files, or a zip."""
        item = self.current()
        gallery = self.gallery_of(item) if item else None
        if gallery is None:
            return
        picked = self.version()
        media = picked or gallery.media(item)
        dialog = load_ui("gallery_export.ui", self.ui)
        kind = "added" if picked and gallery.is_added(item, picked) else "version"
        dialog.nameLabel.setText(f"{item['id']}   {kind} {media.name}" if picked else f"{item['id']}   {item.get('file', '')}")
        dialog.nameEdit.setText(media.stem)
        dialog.nameEdit.setPlaceholderText(media.stem)
        dialog.nameEdit.selectAll()
        choices = {"file": dialog.fileButton, "all": dialog.allButton, "zip": dialog.zipButton}
        endings = {"file": media.suffix, "all": "(folder)", "zip": ".zip"}  # shown after the name
        versions = [path for path in (gallery.edit_path(item, edit) for edit in self.edits_of(item)) if path.is_file()]
        if picked:  # a version is one file: no thumbnails or versions of its own
            versions = []
            for widget in (dialog.allButton, dialog.allHint, dialog.zipButton, dialog.zipHint):
                widget.hide()
        dialog.includeVersionsCheck.setVisible(bool(versions))
        extra = " and added files" if len(self.versions_of(item)) != len(self.edits_of(item)) else ""
        dialog.includeVersionsCheck.setText(f"Include versions{extra} ({len(versions)})")
        group = QButtonGroup(dialog)  # one choice at a time

        def how():
            return next(key for key, button in choices.items() if button.isChecked())

        for button in choices.values():
            group.addButton(button)
            button.toggled.connect(lambda: (dialog.nameEnding.setText(endings[how()]),
                                            dialog.includeVersionsCheck.setEnabled(how() != "file")))
        choices["file" if picked else self.export_how].setChecked(True)
        dialog.nameEnding.setText(endings[how()])
        dialog.includeVersionsCheck.setEnabled(how() != "file")
        chosen = []

        def export_now():
            typed = dialog.nameEdit.text().strip()
            try:  # empty keeps the file's own name
                chosen.append(export_name(typed, media.suffix if how() == "file" else ".zip" if how() == "zip" else "")
                              if typed else media.stem)
            except ValueError as exc:
                QMessageBox.warning(dialog, "Export", str(exc))  # the window stays open to fix the name
                return
            dialog.accept()
        dialog.exportButton.clicked.connect(export_now)
        dialog.cancelButton.clicked.connect(dialog.reject)
        dialog.adjustSize()
        dialog.exec()
        chosen_how = how()
        with_versions = dialog.includeVersionsCheck.isChecked() and chosen_how != "file"
        dialog.deleteLater()
        if not chosen:
            return
        name, how = chosen[0], chosen_how
        if not picked:
            self.export_how = how
        folder = QFileDialog.getExistingDirectory(self.ui, "Export to", self.export_folder or str(Path.home()))
        if not folder:
            return
        inside = Path(os.path.normcase(os.path.abspath(folder)))
        root = Path(os.path.normcase(os.path.abspath(gallery.root)))
        if inside == root or root in inside.parents:  # the gallery would take a stray folder for one of its own
            self.complain("Choose a folder outside the gallery folder.")
            return
        try:
            target = (export_file(picked, folder, name) if picked else
                      gallery.export(item, folder, how, name, versions if with_versions else ()))
        except (OSError, ValueError) as exc:
            self.complain(f"Could not export {item.get('file', '')}:\n{exc}")
            return
        self.export_folder = folder
        self.changed.emit()
        self.say(f"Exported to {target}")

    def confirm(self, text, action):
        box = QMessageBox(QMessageBox.Icon.Warning, "Gallery", text, parent=over(self.ui))
        chosen = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        box.exec()
        return box.clickedButton() is chosen

    def remove(self):
        item = self.current()
        if not item:
            return
        gallery = self.gallery_of(item)
        if self.version():
            self.remove_version(item, gallery, self.version())
            return
        if gallery.uses_system_trash():
            where = f"It is moved to the {TRASH_NAME}. Undo puts it back."
        else:
            where = (f"This drive has no {TRASH_NAME}, so it is moved to the Trash folder inside the gallery folder. "
                     "Undo puts it back.")
        folder = f" in {gallery.root.name}" if item.get("root") else ""
        inside = [edit for edit in self.edits_of(item)
                  if not Path(edit["path"]).is_absolute() and gallery.edit_path(item, edit).is_file()]
        added = sum(edit.get("added") is True for edit in inside)
        counts = [f"{count} {word}{'s' if count > 1 else ''}"
                  for count, word in ((len(inside) - added, "edited version"), (added, "added file")) if count]
        versions = (f"\n\nIts {' and '.join(counts)} in the gallery item "
                    f"{'go' if len(inside) > 1 else 'goes'} with it.") if inside else ""
        if self.confirm(f"Delete {item['id']}  {item.get('file', '')} from the gallery{folder}?{versions}\n\n{where}",
                        "Delete") and self.close_viewer():
            self.selected = None
            self.letGoWanted.emit(str(gallery.root / item["id"]))
            if self.change(lambda: self.removed.append((gallery, gallery.remove(item["id"])))):
                how = self.removed[-1][1][2] if self.removed else ""
                self.say(f"Moved {item['id']} to the {TRASH_NAME}" if how == "system" else
                         f"Moved {item['id']} to the gallery's Trash folder")

    def is_inside(self, item, gallery, path):
        """True when this version is kept in the item's own folder, False when it is the user's file somewhere else."""
        return any(not Path(edit["path"]).is_absolute() and same_folder(gallery.edit_path(item, edit), path)
                   for edit in self.edits_of(item))

    def remove_version(self, item, gallery, path):
        """A version in the item's versions folder goes to the trash; one elsewhere is the user's own file,
        so it is only taken off the list and stays where it is. Undo puts either back."""
        inside = self.is_inside(item, gallery, path)
        if inside:
            where = (f"It is moved to the {TRASH_NAME}." if gallery.uses_system_trash() else
                     f"This drive has no {TRASH_NAME}, so it is moved to the Trash folder inside the gallery folder.")
        else:
            where = f"It is only taken off the list. The file stays where it is:\n{path.parent}"
        action = "Delete" if inside else "Remove"  # only a file that really goes is said to be deleted
        kind = "added file" if gallery.is_added(item, path) else "version"
        if not self.confirm(f"{action} the {kind} {path.name} from {item['id']}?\n\n{where} Undo puts it back.", action) \
                or not self.close_viewer():
            return
        self.selected = self.key(item)
        self.picked = (None, "")
        self.letGoWanted.emit(str(path))
        if self.change(lambda: self.removed.append((gallery, gallery.remove_edit(item["id"], path)))):
            self.say(f"Deleted the {kind} {path.name}" if inside else
                     f"Removed the {kind} {path.name} from the list; the file is still there")

    def take_back(self, root, ids):
        """Remove items that were just added (the Feed's Undo). They go where Delete puts them, so the
        Gallery's own Undo can still put them back. Returns the ids taken out."""
        gallery = self.gallery if self.gallery and same_folder(self.gallery.root, root) else Gallery(root)
        done = []

        def remove():
            there = {item["id"] for item in gallery.load()["items"]}  # one removed here meanwhile is skipped
            for item_id in ids:
                if item_id in there:
                    self.removed.append((gallery, gallery.remove(item_id)))
                    done.append(item_id)
        if not self.close_viewer():
            return done
        if self.selected in ids:
            self.selected = None
        self.change(remove)
        self.say("")  # the Undo button, on this page
        return done

    def undo(self):
        if self.removed:
            gallery, removed = self.removed.pop()
            if removed[0] == "category":
                self.undo_category(gallery, *removed[1:])
                return
            put_back = []

            def restore():
                is_version = removed[0] == "version"  # what remove_edit() returns starts with "version"
                put_back.append(gallery.restore_edit(removed) if is_version else gallery.restore(removed))
                # it is selected again, in whichever folder it went back to
                root = next((folder for folder, other in self.others.items() if other is gallery), "")
                self.selected = self.key({"id": put_back[0]}, "" if gallery is self.gallery else root)
            if self.change(restore):
                if removed[0] == "version":
                    kind = "added file" if removed[2].get("added") is True else "version"
                    self.say(f"Restored the {kind} in {put_back[0]}")
                else:
                    self.say(f"Restored {put_back[0]}")

    def undo_category(self, gallery, name, places):
        """Take a category that was just made away again."""
        result = []

        def take_back():
            result.extend(gallery.take_back(name, places))
            if self.view in result[0]:  # it was shown: now the one above it
                above = tuple(filter(None, self.view))[:-1]
                self.view = (*above, "", "", "")[:3]
        if self.change(take_back):
            self.say(subcategory_window.taken_back(name, *result))

    # ----- categories
    def ask_name(self, title, text=""):
        name, accepted = QInputDialog.getText(self.ui, title, "Name", text=text)
        return name.strip() if accepted else ""

    def new_category(self, parent="", sub=""):
        """A new category, or a new one inside this parent, or inside this subcategory of it. The other categories can get
        the same one."""
        title = f"New sub-subcategory in {sub}" if sub else f"New subcategory in {parent}" if parent else "New category"
        above = tuple(filter(None, (parent, sub)))
        names = {}
        for category, inside, deeper in self.places():
            names.setdefault(category, []).extend([inside] if inside and not deeper else [])
        others = subcategory_window.other_places(names, *above) if above else []
        name, more = subcategory_window.ask(self.ui, title, above, others) if others else (self.ask_name(title), [])
        if name:
            place = (parent, sub, name) if sub else (parent, name, "") if parent else (name, "", "")
            before, self.view = self.view, place
            gallery = self.gallery
            if not self.change(lambda: self.removed.append(
                    (gallery, ("category", name, gallery.add_in_places(name, [above, *more]))))):
                self.view = before
                self.refresh()
                return
            self.say(subcategory_window.made(name, len(more) + 1))  # with Undo
            if parent and not more and (hint := self.dividers.hint()):
                self.message.show(hint, dividers.HINT_SECONDS)

    def rename_category(self):
        place = self.view
        level = sum(map(bool, place)) - 1  # 0 for a category, 1 and 2 for those inside it
        name = self.ask_name("Rename", place[level])
        if name and name != place[level]:
            self.view = (*place[:level], name, *place[level + 1:])
            if not self.change(lambda: self.gallery.rename_category(place, name)):
                self.view = place
                self.refresh()

    def delete_category(self):
        place = self.view
        level = sum(map(bool, place)) - 1
        # those of a category go to Uncategorized, the others one level up
        where = f" They move to “{place[level - 1]}”." if level else ""
        inside = self.data["subcategories"].get(place[0]) if not level else \
            self.data["subsubcategories"].get(place[0], {}).get(place[1]) if level == 1 else ()
        also = f"\n\nWhat is inside it is deleted too: {', '.join(inside)}." if inside else ""
        answer = QMessageBox.question(self.ui, "Gallery", f"Delete “{place[level]}”?\n\n"
                                      f"The saved files stay in the gallery, without this category.{where}{also}")
        if answer == QMessageBox.StandardButton.Yes:
            self.view = (*place[:level], "", "", "")[:3]
            self.change(lambda: self.gallery.delete_category(place))
