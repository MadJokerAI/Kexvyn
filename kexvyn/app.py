"""Loads the Designer layout and connects it to behaviour.

Positions, sizes, text and colours live in ui/main_window.ui. This file finds
widgets by their objectName, so keep those names when editing the layout.
"""
import math
import os
import re
import sys
import shutil
import tempfile
import traceback
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, QPoint, QRegularExpression, QStandardPaths, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QActionGroup, QColor, QCursor, QDesktopServices, QGuiApplication, QKeySequence, QShortcut, QFont, QFontDatabase, QIcon, QImage, QImageReader, QPixmap, QRegularExpressionValidator
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QSoundEffect, QVideoSink
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QColorDialog, QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QListWidgetItem, QMenu, QMessageBox, QSizePolicy, QToolTip, QWidget)

import starter

from . import __version__, browser_drag, audio_track, civitai, comfy, comfy_server, dividers, exiftool, generate, images, lossless, menus, moving_logo, overlay, page_order, presets, settings_choices, settings_file, sound_line, state, theme, thumbnail, video, websites
from . import merge as merging
from .audio_page import AudioPage
from .color import Grade
from .gallery import (IMAGE_EXTS, VERSIONS, Gallery, default_times, free_path, grab_frame, in_a_gallery, in_a_storyboard,
                      inside_a_gallery, is_video, seconds_of)
from .find import FindBar, TextFinder
from .merge_preview import Preview
from .feed_page import FeedPage
from .first_start import FirstStart
from .notes_page import NotesPage
from .outside import KexvynApp, files_beside, is_media, read_arguments
from .project_bar import ProjectBar
from .projects_page import ProjectsPage
from .storyboards_page import StoryboardsPage
from .prompt_panel import EDGE, HEADER, SettingsSheet
from .prompts_page import PromptsPage
from .share import ShareCopy
from .single import OnlyOne
from .viewer import SAVED, SIZE_PICTURE, SIZE_WINDOW
from .gallery_page import (BADGE_DEFAULT, FRAME_DEFAULT, GALLERY_DRAG, GalleryPage, Task, badge_picture, frame_picture,
                           same_folder, show_in_folder)
from .update_window import Updater
from .metadata import MODES, Metadata, describe, parse_date, parse_extra
from .metadata_window import SIZES, MetadataWindow, set_text_size
from .motion_controls import POSITIONS, MotionControls
from .text import SHAPES, TextStyle
from .text_controls import show_color, show_values
from .timeline import DEFAULT_SECONDS, MUSIC_TYPES, Audio, Clip, Gap, Timeline
from .sounds import OFF
from .error_log import log as error_log
from .model_files import models
from .widgets import (MARK_ROLE, WARN_ROLE, RemoveButtonDelegate, SettingGlow, StartProgress, TabGlow, TabScroll, copy_setting, copy_text,
                      draw_grip, load_ui, over, redraw_settings, settings_text, show_settings, shown_settings)

HERE = Path(__file__).resolve().parent
ICON_FILE = HERE / "assets" / "app.ico"
DONE_SOUND = HERE / "assets" / "done.wav"
VIDEO_TYPES, IMAGE_TYPES = (" ".join("*" + ext for ext in exts) for exts in (video.VIDEO_EXTS, IMAGE_EXTS))
VIDEO_FILTER = f"Videos ({VIDEO_TYPES})"
IMAGE_FILTER = f"Images ({IMAGE_TYPES})"
MUSIC_FILTER = "Audio (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma);;All files (*)"
VIDEO_HINT = "Drop videos or logos here"
IMAGE_HINT = "Drop images here"
MERGE_HINT = "Drop the clips to merge here"
PICTURE_FILTER = f"Images ({' '.join('*' + ext for ext in images.IMAGE_EXTS)})"  # the Image page reads TIFF too

# texts that differ on the Image page: widget, property, text there
IMAGE_TEXTS = (
    ("addVideoButton", "text", "+  Add images"),
    ("presetCombo", "toolTip", "Presets for pictures: your own sets of all the settings in the tabs. Pick one to fill in "
                               "every tab, or save the settings as a new one. The Video page has its own"),
    ("useLogoCheck", "text", "Add logo to images"),
    ("metadataKeepHint", "text", "The original metadata is kept. This is what the selected image has:"),
    ("metadataRemoveHint", "text", "Everything is removed: location, title, author, dates, camera and software "
                                   "details, and AI prompts. The color profile stays, so the colors look the same."),
    ("metaOwnDateCheck", "text", "Keep each image's own date"),
    ("outputFolderLabel", "text", "Save finished images to"),
    ("outputFolderEdit", "placeholderText", "Same folder as each image"),
)
MERGE_TEXTS = (
    ("addVideoButton", "text", "+  Add clips"),
    ("startButton", "text", "Merge"),
)
EXTRA_TAGS_HELP = (
    "<b>Extra tags</b> are your own details written into the video, beyond the boxes above.<br><br>"
    "Write one per line as <b>name=value</b>, for example:<br>"
    "<code>comment=Made with ComfyUI</code><br><code>genre=Travel</code><br><code>album=Summer 2026</code><br><br>"
    "Common names are comment, genre, album, artist, copyright and description. "
    "Some players show only some of them.")
FORMAT_HINTS = {
    "Same": "Each picture keeps its kind: JPEG stays JPEG, PNG stays PNG and WebP stays WebP. BMP, GIF and TIFF "
            "become PNG.",
    "JPEG": "Opens everywhere, and suits photos. See-through parts turn white.",
    "PNG": "Lossless, with see-through parts kept, so files are larger. Suits graphics, screenshots and pictures "
           "you want to keep exactly. ComfyUI prompts and workflows are kept.",
    "WebP": "About a third smaller than JPEG for the same look, with see-through parts kept. Opens in browsers "
            "and most programs.",
    "AVIF": "The smallest files, about half of JPEG for the same look, with see-through parts kept. Opens in "
            "browsers, Windows 11 and phones, but not yet in every program.",
}
PATH_ROLE = Qt.ItemDataRole.UserRole
# A row of the Video list is a piece: a whole file, or a part of one made with Split or Trim.
# Its name is what the cuts between pieces know it by: the file itself, or file|piece2 for another piece of it.
KEY_ROLE = Qt.ItemDataRole.UserRole + 2
SPAN_ROLE = Qt.ItemDataRole.UserRole + 3  # (start, end) seconds of a part; end None: to the end of the file
SOUND_ROLE = Qt.ItemDataRole.UserRole + 5  # its sound line: ((seconds in the file, percent), ...), or None
PIECE = "|piece"
# what a project doesn't keep: where things are saved and how the window looks belong to this computer, and the
# cuts, the logo and the music have a place of their own in it
NOT_IN_PROJECTS = ("merge_cuts", "music", "music_volume", "music_start", "music_length", "music_on", "logo_slot",
                   "folder", "timeline_height", "gpu",
                   "image_size", "image_canvas", "image_format")
SHORTEST_PIECE = 0.2  # seconds
VOLUME_PRESETS = (0, 50, 100, 150, 200)
SHORT_NAMES = {"Fade to black": "To black", "Fade to white": "To white", "Seamless cut": "Seamless"}
# the pages by the name used in the settings file
# the pages are in their default order, the same as in main_window.ui; Settings can change it (page_order.py)
CLIPS_HEIGHT = 108  # the least height of the list with Merge / Edit: four clips (more where the rows are higher, as on Mac)
TABS_LOWEST = 240  # the least height of the settings tabs there; they scroll when they need more
STATUS_ROOM = 80  # pixels for the words beside the Merge button, or its row is split in two
PAGE_BUTTONS = {"video": "videoPageButton", "images": "imagesPageButton", "gallery": "galleryPageButton",
                "feed": "feedPageButton", "projects": "projectsPageButton", "storyboards": "storyboardsPageButton",
                "prompts": "promptsPageButton", "audio": "audioPageButton", "notes": "notesPageButton", "metadata": "metadataPageButton"}
MODE_BUTTONS = {"video": "videoPageButton", "image": "imagesPageButton", "merge": "videoPageButton"}
# the settings saved before Video and Merge Clips became one page: the Merge tab's, which the Video page takes over
OLD_MERGE_KEYS = ("merge_transition", "merge_seconds", "merge_frames", "merge_cuts", "merge_size", "merge_name",
                  "merge_crossfade", "merge_fill")
NOT_IN_NAMES = merging.NOT_IN_NAMES


def file_of(key):
    """The file a piece is part of."""
    return key.split(PIECE)[0]


def span_text(start, end):
    return f"{start or 0:.1f}–{end:.1f} s" if end is not None else f"from {start or 0:.1f} s"


def page_of(mode):
    """The page a mode is on: Single / Batch and Merge / Edit are both the Video page."""
    return "image" if mode == "image" else "video"


def clock(seconds):
    seconds = round(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else \
        f"{seconds // 60}:{seconds % 60:02d}"


def volume_text(percent):
    return "Silent" if percent == 0 else f"{percent}%  ({20 * math.log10(percent / 100):+.1f} dB)"


def warmth_text(value):
    return "Neutral" if value == 0 else f"{'Warm' if value > 0 else 'Cool'} {abs(value)}"


def same_file(one, other):
    return os.path.normcase(os.path.abspath(one)) == os.path.normcase(os.path.abspath(other))


def finished_spans(lengths, overlaps):
    """(for each clip the moments of the merged video it is shown for, the video's length). In a transition the first
    half belongs to the clip before and the second to the clip after."""
    spans, at, before = [], 0.0, 0.0
    for length, after in zip(lengths, [*overlaps, 0.0]):
        spans.append((at + before / 2, at + length - after / 2))
        at += length - after
        before = after
    return spans, at


class ExportThread(QThread):
    progress = Signal(float)  # whole batch, 0..1
    saved = Signal(str, str)  # file, what it was saved as
    failed = Signal(str, str)  # file, reason

    def __init__(self, files, sources, settings, parent=None, pictures=False, folders=None, targets=None):
        super().__init__(parent)
        self.files, self.sources, self.settings = files, sources, settings
        self.folders = folders or {}  # file -> a folder of its own: a gallery item's versions folder
        self.targets = targets or {}  # file -> what to save it as, when that was asked
        self.exporter = images.Exporter() if pictures else video.Exporter()
        self.output_path = images.output_path if pictures else video.output_path
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        self.exporter.cancel()

    def run(self):
        taken = list(self.sources)
        for i, src in enumerate(self.files):
            try:
                folder = self.folders.get(src)
                if src in self.targets:
                    dst = self.targets[src]
                elif folder:  # a new version never replaces an older one: the names there are taken too
                    Path(folder).mkdir(parents=True, exist_ok=True)
                    dst = self.output_path(src, replace(self.settings, outdir=folder), taken + list(Path(folder).iterdir()))
                else:
                    dst = self.output_path(src, self.settings, taken)
                self.exporter.export(src, dst, self.settings,
                                     lambda f, i=i: self.progress.emit((i + f) / len(self.files)))
            except video.Cancelled:
                return
            except Exception as exc:  # noqa: BLE001  one bad file must not stop the rest
                self.failed.emit(src, str(exc))
            else:
                taken.append(dst)
                self.saved.emit(src, str(dst))
            self.progress.emit((i + 1) / len(self.files))


class MergeThread(QThread):
    """Merges the ticked videos into one. The same signals as ExportThread: every video gets the result."""
    progress = Signal(float)
    saved = Signal(str, str)
    failed = Signal(str, str)

    def __init__(self, files, settings, options, parent=None, pieces=None):
        super().__init__(parent)
        self.files, self.settings, self.options, self.pieces = files, settings, options, pieces or {}
        self.exporter = merging.Merger()
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        self.exporter.cancel()

    def run(self):
        try:
            dst = merging.output_path([file_of(name) for name in self.files], self.settings, self.options)
            self.exporter.merge(self.files, dst, self.settings, self.options, self.progress.emit, self.pieces)
        except video.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001  shown to the user
            for path in self.files:
                self.failed.emit(path, str(exc))
            return
        for path in self.files:
            self.saved.emit(path, str(dst))


class MainWindow(QObject):
    def __init__(self, state_file=state.STATE_FILE):
        super().__init__()
        self.ui = ui = load_ui("main_window.ui")
        self.state_file = state_file
        self.imported = None  # settings from another computer: they are saved instead of these when Kexvyn closes
        self.save_timer = QTimer(self, singleShot=True, interval=500)  # one write after a slider drag, not hundreds
        self.save_timer.timeout.connect(self.save_state)
        ui.setWindowTitle(f"Kexvyn {__version__}")
        ui.setWindowIcon(QIcon(str(ICON_FILE)))
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        self.logo = QImage()
        self.music_file = ""  # the added audio (Audio tab), "" for none
        self.music_seconds = 0.0  # its length, 0 when unknown
        self.logo_file = ""  # the PNG copy of it that FFmpeg reads
        self.logo_cache = {}  # (path, time changed) -> (picture, PNG copy, copy of the file when it moves)
        self.logo_film = ""  # that copy, for the logo in the chosen slot
        self.film_shown, self.film_tasks = "", []  # the one the preview has or is getting, and what reads it
        self.logo_slots = [""] * 5  # the files that were chosen
        self.logo_slot = 0
        self.logo_undo = []  # earlier (slots, chosen slot)
        self.worker = None
        self.failures = []
        self.current = ""  # the video or picture in the preview
        self.playing_all = False  # Play all: the ticked pieces one after another
        self.paused = False  # the space key: still playing, but held where it is
        self.next_piece = False  # Play all is moving on to the next piece: selecting it doesn't stop it
        self.marks_with = None  # the settings the marks in the list were saved with
        # "video" (Single / Batch), "merge" (Merge / Edit) or "image": all use the same controls.
        # Single / Batch and Merge / Edit are both the Video page: one list and one set of settings.
        self.mode = "video"
        self.video_kind = "video"  # which of the two the Video page shows
        self.page_data = {}  # the other page's settings, as saved in the settings file
        # each page's list: (path, ticked, mark, tooltip), the current row, and what the marks were saved with
        self.page_files = {"video": ([], -1, None), "image": ([], -1, None)}
        self.picture = QImage()  # the selected picture, upright
        self.picture_shown = None  # the options its canvas in the preview was made with
        self.video_texts = {}  # the Video page's texts, put back when leaving the Image page or Merge / Edit
        self.playing = False
        self.loading = False
        self.still_ms = 0
        self.first_still = 0  # the still shown when a clip is selected: nobody put the line there
        self.all_skip = 0.0  # Play all: seconds of the next piece that the transition before it takes
        self.all_from = None  # Play all: (the piece, the still_ms) to go back to when everything has played
        self.show_tags("Select a video to see its metadata.")
        self.prompt_path = ""
        self.prompt_threads = []  # the last one is for the file being shown
        self.overlay = overlay.Overlay(self)  # the resolution on the thumbnails of the Gallery and the Feed
        self.gallery = GalleryPage(ui, self)
        self.gallery.changed.connect(self.save_timer.start)
        self.gallery.metadataWanted.connect(self.show_metadata)
        self.gallery.editWanted.connect(self.edit_from_gallery)
        self.gallery.sheet.toggled.connect(lambda _on: self.save_timer.start())
        self.gallery.letGoWanted.connect(self.let_go)
        self.outside_gallery = ""  # where files from the gallery were last saved: never into the gallery itself
        self.edits_saved = False  # a save noted an edited version in a gallery
        self.from_gallery = {}  # a file sent by Edit in Video / Image -> (its gallery folder, its item id)
        # the Feed page lives in its own files (feed_page.py and ui/feed_page.ui) and is added to the pages here
        self.feed = FeedPage(self.gallery, ui)
        self.gallery.overlay = self.feed.overlay = self.overlay
        for view in (self.ui.galleryList, self.feed.ui.feedList):
            self.overlay.changed.connect(view.viewport().update)
        ui.pages.addWidget(self.feed.ui)
        self.feed.changed.connect(self.save_timer.start)
        self.notes = NotesPage(self.gallery, ui)  # Notes & Ideas: also in its own files (notes_page.py and .ui)
        ui.pages.addWidget(self.notes.ui)
        self.notes.changed.connect(self.save_timer.start)
        self.notes_handle = self.notes.split_handle
        self.notes_handle.installEventFilter(self)  # it draws a small grip
        self.gallery.noteWanted.connect(self.notes.add_from)  # + Note in the Gallery and the Feed
        self.feed.noteWanted.connect(self.notes.add_from)
        self.feed.letGoWanted.connect(self.let_go)
        self.feed.kexvynWanted.connect(self.open_kexvyn)
        self.feed.new_files.openWanted.connect(self.open_new_files)
        self.gallery.open_in_viewer = self.feed.open_kept
        self.gallery.open_compare = self.feed.open_compare
        self.gallery.close_viewer = self.feed.close_kept_viewer
        self.notes.open_in_viewer = self.feed.open_kept
        self.notes.close_viewer = self.feed.close_kept_viewer
        self.feed.quickClipWanted.connect(self.quick_clip_menu)
        self.share = ShareCopy(ui)  # the Share menu on the Feed, in the viewer and in the Gallery
        self.share.changed.connect(self.save_timer.start)
        self.share.logo_slots, self.share.set_logo_slots = lambda: self.logo_slots, self.set_logo_slots  # for its thumbnails
        self.gallery.shareWanted.connect(lambda *wanted: self.share.show_menu(*wanted, thumbnails=True))
        self.feed.shareWanted.connect(self.share.show_menu)
        self.feed.fill_share_menu = self.share.fill_menu  # the same two menus, inside the Feed's right-click menu
        self.feed.fill_quick_clip_menu = self.fill_quick_clip_menu
        self.gallery.fill_quick_clip_menu = self.fill_quick_clip_menu
        self.gallery.fill_share_menu = lambda *wanted: self.share.fill_menu(*wanted, thumbnails=True)
        self.projects = ProjectBar(self)  # Open and Save project with Merge / Edit: in project_bar.py
        self.projects_page = ProjectsPage(self.projects, ui)
        ui.pages.addWidget(self.projects_page.ui)
        self.prompts = PromptsPage(ui)  # saved prompts (prompts_page.py and .ui)
        self.prompts.undo_seconds = lambda: self.gallery.undo_seconds
        self.storyboards = StoryboardsPage(ui)  # videos planned as scenes (storyboards_page.py and .ui)
        self.storyboards.undo_seconds = lambda: self.gallery.undo_seconds
        self.storyboards.changed.connect(self.save_timer.start)
        self.feed.fill_storyboard_menu = self.gallery.fill_storyboard_menu = self.storyboards.fill_add_menu
        self.storyboards.open_in_viewer = self.feed.open_kept
        self.storyboards.close_viewer = self.feed.close_kept_viewer
        self.storyboards.let_go = self.projects.let_go
        self.storyboards.send_to_merge = self.clips_to_merge
        self.storyboards.gallery_place = self.gallery_place
        self.storyboards.show_in_gallery = self.show_gallery_item
        ui.pages.addWidget(self.storyboards.ui)
        for page in (self.projects_page, self.storyboards, self.prompts):
            page.row.frame = self.gallery.frame  # the same line around the pictures, set in Settings
        ui.pages.addWidget(self.prompts.ui)
        self.prompts.changed.connect(self.save_timer.start)
        self.prompts.comfy.addressesWanted.connect(self.show_comfy_settings)
        self.generator = generate.Generator(ui, self.prompts.comfy)
        self.prompts.comfy.changed.connect(self.generator.follow)
        self.feed.generateWanted.connect(self.generate_again)
        self.gallery.generateWanted.connect(self.generate_again)
        self.prompts.sendWanted.connect(self.send_prompt)
        self.prompts.ui.comfyQueueButton.clicked.connect(lambda: self.generator.show_queue())
        self.feed.workflows = self.gallery.workflows = self.generator.finder
        self.generator.finder.found.connect(self.gallery.show_generate)
        self.show_generate_buttons(False)  # until it is turned on in Settings
        self.prompts.open_in_viewer = self.feed.open_kept
        self.prompts.close_viewer = self.feed.close_kept_viewer
        self.gallery.promptWanted.connect(self.prompts.new_from_files)  # + Prompt in the Gallery, and on the Feed and its viewer
        self.feed.promptWanted.connect(self.prompts.new_from_files)
        self.audio_page = AudioPage(ui)  # saved sounds (audio_page.py and .ui)
        self.dividers = dividers.Dividers(self)  # between subcategories, the same on these five pages
        for page in (self.gallery, self.prompts, self.projects_page, self.storyboards, self.audio_page):
            page.dividers = self.dividers
        self.dividers.changed.connect(self.save_timer.start)
        ui.pages.addWidget(self.audio_page.ui)
        self.audio_page.undo_seconds = lambda: self.gallery.undo_seconds
        self.audio_page.changed.connect(self.save_timer.start)
        self.audio_page.useWanted.connect(self.use_as_music)
        self.quick_page = self.feed  # the page that says how far it is: the Feed, or the Gallery when it was started there
        self.quick = None  # the Quick-Clip being saved: (its ExportThread, preset name, saved, failed, skipped, gallery)
        self.metadata_window = None
        self.meta_points = 10  # text size of the metadata lists
        self.keep_tasks = []  # ExifTool reading the selected video, the last one for the video shown
        self.sample = None  # the smooth motion sample being made: (Task, Exporter)
        self.transitions = Preview(ui, self.temp.name)  # Preview with transitions (merge_preview.py)
        self.smooth_buttons = {"Off": ui.smoothOffButton, "2x": ui.smooth2xButton, "4x": ui.smooth4xButton,
                               "60 fps": ui.smooth60Button}
        self.quality_buttons = {"Maximum": ui.qualityMaximumButton, "High": ui.qualityHighButton,
                                "Balanced": ui.qualityBalancedButton,
                                "Small file": ui.qualitySmallButton}
        for buttons in (self.quality_buttons, self.smooth_buttons):
            group = QButtonGroup(self)  # one choice per row; both rows are on one tab
            for button in buttons.values():
                group.addButton(button)
        for button in self.smooth_buttons.values():
            button.toggled.connect(self.refresh)
        ui.smoothSampleButton.clicked.connect(self.make_sample)
        for name in video.rife_models():
            ui.smoothModelCombo.addItem(video.RIFE_MODEL_NAMES[name], name)
        if not video.RIFE:  # FFmpeg is all there is
            ui.smoothEngineCombo.model().item(video.ENGINES.index("RIFE")).setEnabled(False)
        ui.smoothGpuCombo.setItemData(0, None)
        self.wanted_gpu = ""  # the remembered card, chosen once the cards are known
        self.gpu_task = None
        if video.RIFE:  # asking RIFE takes a second, so it is done in the background
            self.gpu_task = Task(video.rife_gpus, self)
            self.gpu_task.done.connect(self.show_gpus)
            self.gpu_task.start()
        for combo in (ui.smoothEngineCombo, ui.smoothModelCombo, ui.smoothGpuCombo):
            combo.currentIndexChanged.connect(self.refresh)
        self.image_buttons = {
            "image_format": dict(zip(images.FORMATS, (ui.imageFormatSameButton, ui.imageFormatJpegButton,
                                                      ui.imageFormatPngButton, ui.imageFormatWebpButton,
                                                      ui.imageFormatAvifButton))),
            "image_quality": dict(zip(images.QUALITIES, (ui.imageQualityHighButton, ui.imageQualityBalancedButton,
                                                         ui.imageQualitySmallButton))),
            "image_sharpen": dict(zip(images.SHARPEN, (ui.imageSharpenOffButton, ui.imageSharpenLightButton,
                                                       ui.imageSharpenStrongButton))),
            "image_fill": dict(zip(images.FILLS, (ui.imageFillBlurredButton, ui.imageFillBlackButton,
                                                  ui.imageFillWhiteButton)))}
        for fmt, button in self.image_buttons["image_format"].items():
            if not images.can_save(fmt):  # this FFmpeg can't make it
                button.setEnabled(False)
                button.setToolTip(f"The FFmpeg Kexvyn uses can't save {fmt} pictures")
        for buttons in self.image_buttons.values():
            group = QButtonGroup(self)
            for button in buttons.values():
                group.addButton(button)
                button.toggled.connect(self.refresh)
        for combo in (ui.imageSizeCombo, ui.imageCanvasCombo):
            combo.currentIndexChanged.connect(self.refresh)
        ui.dropLocationCheck.toggled.connect(self.refresh)

        # Merge Clips
        self.merge_default = merging.Cut()  # for every cut that has no choice of its own
        self.merge_cuts = {}  # (the clip before, the clip after) -> the Cut chosen for that one
        self.video_cuts = {}  # the same, kept while the Image page is shown
        self.merge_selected = None  # the pair of the cut being edited; None: the default, for all the cuts
        self.clip_facts = {}  # video -> probe(), or None when it can't be read: for the merged length and sizes
        self.facts_task = None
        self.clip_frames = set()  # the clips whose frames were asked for
        self.frames_task = None
        self.merge_where = "original"  # where Merge saves: the "gallery", the "custom" folder, or the first ("original") clip's
        self.merge_lossless = False  # join clips without compressing the picture again, when they allow it
        self.lossless_now = False  # and for the merge being made
        self.merge_also_gallery = False  # with the custom folder: a copy goes into the Gallery too
        self.merging_to = "original"  # the same, for the merge being made
        self.saving_project = False  # Merge was started by Save to Gallery on the Projects page
        self.merge_to_gallery = ""  # the gallery folder the merge being made goes into afterwards, "" for none
        self.merged = ""  # the merged video just made
        self.merge_custom_folder = ""
        self.version_where = "item"  # where files from the Gallery are saved: in the "item", or the "custom" folder
        self.clip_fill = {}  # file -> how it is fitted in when it isn't the first clip's size (Blurred when missing)
        ui.mergeCrossfadeCheck.toggled.connect(self.refresh)
        ui.mergeNameEdit.textChanged.connect(self.refresh)
        self.timeline = Timeline(ui.timelineCard)
        ui.timelineLayout.addWidget(self.timeline)
        self.timeline.clipClicked.connect(self.timeline_clip)
        self.timeline.emptyClicked.connect(self.select_all_cuts)
        self.timeline.clipMoved.connect(self.move_clip)
        self.timeline.clipTrimmed.connect(self.trim_piece)
        self.timeline.splitRequested.connect(self.split_piece)
        self.timeline.playRequested.connect(self.play_from_handle)
        # the handle between the preview and the control bar: drag it to make the timeline taller or shorter
        self.timeline_height = 0  # the height of the bar and timeline as last dragged; 0: as small as they go
        splitter = ui.previewSplitter
        splitter.setStretchFactor(0, 1)  # a bigger window: the preview grows
        splitter.setStretchFactor(1, 0)
        handle = self.split_handle = splitter.handle(1)  # kept: looked up while closing, the splitter may be gone
        handle.setToolTip("Drag up for a taller timeline, down for a bigger preview")
        handle.installEventFilter(self)  # it draws a small grip
        splitter.splitterMoved.connect(self.timeline_dragged)
        self.control_bar = ui.controlBar  # kept for the same reason
        self.control_bar.installEventFilter(self)  # one row or two
        self.left_panel = ui.leftPanel
        self.left_panel.installEventFilter(self)  # room for the clips
        self.timeline.playheadNudged.connect(self.nudge_playhead)
        ui.splitButton.toggled.connect(self.timeline.set_cutting)  # on: the handle on the timeline is scissors
        ui.soundButton.toggled.connect(self.timeline.set_sounding)  # on: the clips show how loud they are
        self.timeline.soundChanged.connect(self.change_sound)
        ui.playAllButton.clicked.connect(self.play_all)
        ui.previewTransitionsButton.clicked.connect(self.preview_transitions)
        ui.undoPiecesButton.clicked.connect(self.undo_pieces)
        self.piece_count = 1  # for the names of new pieces
        self.audio_blocks = ()  # your audio on the timeline with Merge / Edit (audio_track.Block)
        self.selected_audio = 0  # the number of the chosen block, 0 for none
        self.copied_audio = None  # the block copied last, when a block was copied after any clip
        self.block_count = 0  # so each block gets a number of its own
        self.sound_shapes = {}  # audio file -> (its length in seconds, the task that reads its shape)
        self.piece_undo = []  # the list as it was before each Split, Trim, Paste, Delete or change of the sound: for Ctrl+Z
        self.copied_piece = None  # Ctrl+C on a piece: (its file, its (start, end) or None, its sound line). Kexvyn's own, not the clipboard
        self.timeline.cutMenuRequested.connect(self.cut_menu)
        self.timeline.lengthMenuRequested.connect(self.length_menu)
        self.timeline.clipMenuRequested.connect(self.clip_menu)
        self.timeline.audioClicked.connect(self.pick_audio)
        self.timeline.audioMoved.connect(self.move_audio)
        self.timeline.audioTrimmed.connect(self.trim_audio)
        self.timeline.audioSoundChanged.connect(self.change_audio_sound)
        self.timeline.audioMenuRequested.connect(self.audio_menu)
        self.timeline.audioDropped.connect(self.add_audio)
        ui.addAudioButton.clicked.connect(self.choose_audio)
        ui.fileList.model().rowsMoved.connect(lambda *_: self.refresh())
        ui.fileList.itemChanged.connect(lambda _item: self.refresh() if self.merging() else None)  # ticked or not
        ui.dropLocationCheck.hide()  # pictures only
        ui.settingsTabs.setTabVisible(ui.settingsTabs.indexOf(ui.imageTab), False)

        self.audio = QAudioOutput(self)
        self.sink = QVideoSink(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self.show_frame)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.errorOccurred.connect(self.media_error)
        self.player.durationChanged.connect(lambda _ms: self.refresh())  # the sliders of the added audio fit the clip
        # the added audio plays beside the clip in the preview: started and stopped by two timers
        self.music_audio = QAudioOutput(self)
        self.music_player = QMediaPlayer(self)
        self.music_player.setAudioOutput(self.music_audio)
        self.block_audio = QAudioOutput(self)  # the timeline's audio in the preview (play_blocks)
        self.block_player = QMediaPlayer(self)
        self.block_player.setAudioOutput(self.block_audio)
        self.block_player.mediaStatusChanged.connect(lambda _status: self.play_blocks())
        self.clip_starts = {}  # piece -> the second of the merged video it starts at
        self.merged_length = 0.0  # seconds
        self.music_start_timer = QTimer(self, singleShot=True)
        self.music_start_timer.timeout.connect(self.music_player.play)
        self.music_stop_timer = QTimer(self, singleShot=True)
        self.music_stop_timer.timeout.connect(self.music_player.stop)

        self.page_buttons = []
        # one group, so the button of the page shown stays blue when it is clicked again. Without it, Qt also counts
        # Single / Batch and Merge / Edit, further down in the window, and lets it be switched off
        self.page_group = QButtonGroup(self)
        self.drag_over = None  # the page button a file is held over
        self.drag_timer = QTimer(self, singleShot=True, interval=500)
        self.drag_timer.timeout.connect(lambda: self.drag_over is not None and self.drag_over.click())
        for button, page in ((ui.videoPageButton, ui.videoPage), (ui.imagesPageButton, ui.videoPage),
                             (ui.metadataPageButton, ui.metadataPage),
                             (ui.galleryPageButton, ui.galleryPage),
                             (ui.feedPageButton, self.feed.ui),
                             (ui.notesPageButton, self.notes.ui),
                             (ui.projectsPageButton, self.projects_page.ui),
                             (ui.storyboardsPageButton, self.storyboards.ui),
                             (ui.promptsPageButton, self.prompts.ui),
                             (ui.audioPageButton, self.audio_page.ui)):
            button.clicked.connect(lambda _=False, b=button, p=page: self.show_page(p, b))
            # hold a dragged file over a page button and that page opens, so it can be dropped there
            button.setAcceptDrops(True)
            button.installEventFilter(self)
            self.page_buttons.append(button)
            self.page_group.addButton(button)
        ui.saveEachButton.clicked.connect(lambda: self.set_mode("video"))
        ui.mergeIntoOneButton.clicked.connect(lambda: self.set_mode("merge"))
        ui.pages.setCurrentWidget(ui.videoPage)
        ui.videoPageButton.setChecked(True)
        ui.settingsTabs.setCurrentWidget(ui.logoTab)

        ui.setAcceptDrops(True)
        ui.installEventFilter(self)
        self.theme_mode = "Dark"
        self.page_order = list(PAGE_BUTTONS)  # the page buttons from left to right
        self.page_row = ui.findChild(QHBoxLayout, "pageButtons")
        # Kept although nothing else uses it: moving the buttons ties them to this widget in Python, and without a
        # lasting reference to it they would count as deleted a moment later.
        self.page_row_widget = self.page_row.parentWidget()
        self.start_page, self.last_page = "video", "video"  # last_page: the one open when Kexvyn was closed
        self.viewer_only = False  # opened for one file from outside: this window stays hidden
        self.kept_window = ""  # the window's size and place from last time, as text
        self.folders_unasked = False  # the first start was such a file: the folders are asked about later
        self.metadata_start = "last"  # or "Keep" or "Remove": what the Metadata tab is on when Kexvyn starts
        self.back_to_gallery = False  # Settings: open the Gallery after editing one of its files
        self.edited = None  # (file, its gallery folder, its item id) of the one Gallery file saved last, or None
        self.when_done = "nothing"  # or "sound" or "folder": what happens when a job is done
        self.sound = None  # made the first time it is played
        self.last_saved = ""  # the newest file of the job running
        self.settings_dialog = self.about_dialog = self.quality_dialog = None
        self.updater = Updater(ui, lambda: self.worker is not None, self)
        self.updater.status.connect(self.update_status)
        self.check_updates_at_start = False  # off unless chosen in Settings
        civitai.names.found.connect(self.names_found)
        civitai.names.settingsWanted.connect(self.show_names_setting)
        models.found.connect(self.names_found)
        ui.appSettingsButton.clicked.connect(self.show_app_settings)
        ui.aboutButton.clicked.connect(self.show_about)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        ui.browseButton.clicked.connect(self.browse_prompt_file)
        self.prompt_values = {"positive": "", "negative": ""}
        ui.copyPositiveButton.clicked.connect(lambda: copy_text(self.prompt_values["positive"], ui.copyPositiveButton))
        ui.copyNegativeButton.clicked.connect(lambda: copy_text(self.prompt_values["negative"], ui.copyNegativeButton))
        ui.copySettingsButton.clicked.connect(
            lambda: copy_text(settings_text(shown_settings(ui.promptSettingsView)), ui.copySettingsButton))
        ui.promptSettingsView.anchorClicked.connect(lambda url: copy_setting(ui.promptSettingsView, url))
        self.enable_prompt_copies()
        self.prompt_find = FindBar(ui, "prompt", self)
        # the ComfyUI settings: "show" (a box beside the prompts), "hide", or "expand" (a bar at the bottom that opens upwards)
        self.prompt_settings = "show"
        self.prompt_sheet = SettingsSheet(ui.promptCard, "promptSettingsSheet")
        self.prompt_sheet.hide()
        self.prompt_sheet.show_rows([], "")
        self.prompt_sheet.toggled.connect(self.prompt_sheet.choose)
        self.prompt_sheet.toggled.connect(lambda _on: self.save_timer.start())
        self.sheet_over = (ui.promptCard, ui.positiveLabel, ui.negativeLabel)
        for widget in self.sheet_over:
            widget.installEventFilter(self)  # it keeps its place under the negative prompt's title
        self.prompt_finder = TextFinder([ui.positiveView, ui.negativeView, ui.promptSettingsView, self.prompt_sheet.view],
                                        self.prompt_sheet)
        self.prompt_find.changed.connect(self.find_prompts)
        self.prompt_find.stepped.connect(self.step_prompts)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), ui, self.open_find)
        ui.topSearchButton.clicked.connect(self.search_clicked)
        ui.pages.currentChanged.connect(lambda _index: self.close_searches())
        self.prompt_find.toggled.connect(self.show_search_button)
        self.gallery.find.toggled.connect(self.show_search_button)
        self.projects_page.find.toggled.connect(self.show_search_button)
        self.storyboards.find.toggled.connect(self.show_search_button)
        self.prompts.search_bar.toggled.connect(self.show_search_button)
        self.feed.search_bar.toggled.connect(self.show_search_button)
        self.show_search_button()
        self.show_gallery_tools()
        self.fit_page_buttons()
        for tab in (ui.logoTab, ui.textTab, ui.colorTab, ui.metadataTab):  # the others have a scroll area of their own
            TabScroll(tab, ui.leftPanel.minimumWidth())
        self.fit_to_fonts()
        # on the Video page only; a text box keeps its own S and Ctrl+Z
        # Space plays and pauses the clip, wherever on the page the last click was. Off on the other pages and for
        # pictures, so there it still ticks a box or presses a button. A text box always keeps its own space
        self.space_key = QShortcut(QKeySequence(Qt.Key.Key_Space), ui, self.space_pressed)
        self.space_key.setAutoRepeat(False)
        ui.pages.currentChanged.connect(self.set_space_key)
        self.set_space_key()
        QShortcut(QKeySequence("S"), ui.videoPage, self.split_piece, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Undo), ui.videoPage, self.undo_pieces,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Copy), ui.videoPage, self.copy_piece,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Paste), ui.videoPage, self.paste,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.timeline, self.delete_piece,  # the list has its own
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        ui.saveToGalleryButton.clicked.connect(self.save_to_gallery)
        ui.saveToGalleryButton.setEnabled(False)
        ui.promptMetadataButton.setEnabled(False)
        ui.promptMetadataButton.clicked.connect(lambda: self.show_metadata(self.prompt_path))
        ui.fileList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        ui.fileList.customContextMenuRequested.connect(self.file_menu)
        ui.fileList.itemDoubleClicked.connect(self.open_saved)

        ui.addVideoButton.clicked.connect(self.add_videos)
        ui.metaExtraHelpButton.setToolTip(EXTRA_TAGS_HELP)
        ui.qualityInfoButton.clicked.connect(self.show_quality_info)
        ui.metaExtraHelpButton.clicked.connect(self.explain_extra_tags)
        ui.clearButton.clicked.connect(self.clear_clicked)
        self.remove_buttons = RemoveButtonDelegate(ui.fileList, VIDEO_HINT)
        ui.fileList.setItemDelegate(self.remove_buttons)
        self.show_merge_mode()
        self.remove_buttons.removeClicked.connect(lambda row: self.remove_video(row, undoable=self.merging()))
        self.remove_buttons.warnClicked.connect(self.fill_menu)
        ui.fileList.installEventFilter(self)  # the Delete key
        ui.fileList.currentItemChanged.connect(self.select_video)
        ui.loadLogoButton.clicked.connect(self.load_logo)
        ui.deleteLogoButton.clicked.connect(lambda: self.set_logo(""))
        ui.undoLogoButton.clicked.connect(self.undo_logo)
        self.slot_buttons = [getattr(ui, f"logoSlot{n}Button") for n in range(1, 6)]
        for index, button in enumerate(self.slot_buttons):
            button.clicked.connect(lambda _=False, i=index: self.pick_slot(i))
        ui.useLogoCheck.toggled.connect(self.refresh)
        for slider in (ui.sizeSlider, ui.marginSlider, ui.opacitySlider):
            slider.valueChanged.connect(self.refresh)
        self.motions = {"logo": MotionControls(ui, "", "br", self), "text": MotionControls(ui, "text", "bc", self)}
        for controls in self.motions.values():
            controls.changed.connect(self.refresh)
        ui.preview.placePicked.connect(self.place_picked)
        ui.preview.placeDragged.connect(lambda layer, place, where: self.motions[layer].set_place(place, where))
        ui.preview.areaDragged.connect(lambda layer, area: self.motions[layer].set_area(area))
        ui.settingsTabs.currentChanged.connect(self.show_active_layer)
        self.tab_glows = {"logo": TabGlow(ui.settingsTabs, ui.logoTab), "text": TabGlow(ui.settingsTabs, ui.textTab)}
        ui.preview.glowChanged.connect(self.show_glow)

        ui.useColorCheck.toggled.connect(self.refresh)
        self.color_sliders = {"brightness": ui.brightnessSlider, "contrast": ui.contrastSlider,
                              "saturation": ui.saturationSlider, "warmth": ui.warmthSlider}
        for slider in self.color_sliders.values():
            slider.valueChanged.connect(self.refresh)
        ui.resetColorsButton.clicked.connect(self.reset_colors)

        ui.useTextCheck.toggled.connect(self.refresh)
        ui.useTextCheck.clicked.connect(lambda on: ui.captionEdit.setFocus() if on else None)
        ui.captionEdit.textChanged.connect(self.refresh)
        ui.textFontCombo.currentFontChanged.connect(self.refresh)
        ui.textShapeCombo.currentIndexChanged.connect(self.refresh)
        for key, name in video.EFFECTS.items():
            ui.textEffectCombo.addItem(name, key)
        ui.textEffectCombo.currentIndexChanged.connect(self.refresh)
        for slider in (ui.textEffectSlider, ui.textSizeSlider, ui.textBoxSizeSlider, ui.textPaddingSlider, ui.textBendSlider,
                       ui.textMarginSlider, ui.textOpacitySlider, ui.boxOpacitySlider):
            slider.valueChanged.connect(self.refresh)
        self.colors = {"text_color": "#ffffff", "box_color": "#111827"}
        self.color_buttons = {"text_color": ui.textColorButton, "box_color": ui.boxColorButton}
        for key, button in self.color_buttons.items():
            button.clicked.connect(lambda _=False, k=key: self.pick_color(k))

        self.metadata_buttons = {mode: getattr(ui, f"metadata{mode}Button") for mode in MODES}
        for button in self.metadata_buttons.values():
            button.toggled.connect(self.refresh)
        self.metadata_edits = {"title": ui.metaTitleEdit, "artist": ui.metaArtistEdit, "comment": ui.metaCommentEdit,
                               "copyright": ui.metaCopyrightEdit, "description": ui.metaDescriptionEdit}
        for edit in (*self.metadata_edits.values(), ui.metaDateEdit, ui.metaExtraEdit):
            edit.textChanged.connect(self.refresh)
        ui.metaOwnDateCheck.toggled.connect(self.refresh)

        ui.volumeSlider.valueChanged.connect(self.refresh)
        ui.muteCheck.toggled.connect(self.refresh)
        ui.addMusicButton.clicked.connect(self.add_music)
        ui.removeMusicButton.clicked.connect(lambda: self.set_music(""))
        ui.musicOnCheck.toggled.connect(self.music_switched)
        for slider in (ui.musicVolumeSlider, ui.musicStartSlider, ui.musicLengthSlider):
            slider.valueChanged.connect(self.refresh)
        for percent in VOLUME_PRESETS:
            getattr(ui, f"volume{percent}Button").clicked.connect(
                lambda _=False, p=percent: ui.volumeSlider.setValue(p))
        ui.browseFolderButton.clicked.connect(self.pick_folder)
        # characters that are not allowed in file names on Windows, Mac or Linux
        ui.suffixEdit.setValidator(QRegularExpressionValidator(QRegularExpression(r'[^<>:"/\\|?*]*'), ui.suffixEdit))
        ui.suffixEdit.textChanged.connect(self.refresh)
        ui.outputFolderEdit.textChanged.connect(self.refresh)

        ui.previewButton.clicked.connect(self.toggle_playback)
        ui.startButton.clicked.connect(self.start)
        ui.showInGalleryButton.clicked.connect(self.show_in_gallery)
        ui.cancelButton.clicked.connect(self.cancel)
        ui.startButton.setEnabled(True)
        ui.cancelButton.setEnabled(False)
        ui.cancelButton.hide()  # only there while saving
        self.progress = StartProgress(ui.startButton, ui.statusLabel)
        self.player.positionChanged.connect(self.show_time)
        self.player.positionChanged.connect(lambda _ms: self.play_blocks())
        self.player.durationChanged.connect(self.show_time)
        self.presets = []  # named sets of the Video page's settings; see presets.py
        self.preset_name = ""  # the one picked last
        self.image_presets, self.image_preset_name = [], ""  # the same for the Image page
        self.preset_combo = ui.presetCombo  # beside + Add video: the tab row has no room left
        ui.presetCombo.activated.connect(self.preset_picked)
        self.restore_state()
        if self.video_kind == "merge":  # the Video page opens as it was left
            self.set_mode("merge")
        self.refresh()
        if self.check_updates_at_start:
            QTimer.singleShot(3000, self.check_at_start)

    # ----- remembered settings
    def remembered(self):
        """Widgets whose value each page keeps between sessions, by the name used in the file."""
        ui = self.ui
        sliders = {"size": ui.sizeSlider, "margin": ui.marginSlider, "opacity": ui.opacitySlider,
                   "text_size": ui.textSizeSlider, "text_box_size": ui.textBoxSizeSlider, "text_padding": ui.textPaddingSlider,
                   "text_bend": ui.textBendSlider, "text_margin": ui.textMarginSlider, "text_opacity": ui.textOpacitySlider,
                   "text_effect_length": ui.textEffectSlider,  # in tenths of a second
                   "box_opacity": ui.boxOpacitySlider, **self.color_sliders,
                   "volume": ui.volumeSlider, "music_volume": ui.musicVolumeSlider, "music_start": ui.musicStartSlider}
        checks = {"use_logo": ui.useLogoCheck, "mute": ui.muteCheck, "use_text": ui.useTextCheck,
                  "use_color": ui.useColorCheck, "meta_own_date": ui.metaOwnDateCheck,
                  "drop_location": ui.dropLocationCheck, "merge_crossfade": ui.mergeCrossfadeCheck,
                  "music_on": ui.musicOnCheck}
        choices = {"metadata": self.metadata_buttons, "smooth": self.smooth_buttons, "quality": self.quality_buttons,
                   **self.image_buttons}
        return sliders, checks, choices

    def shared(self):
        """Widgets both pages share: they are not part of the Video or Image page."""
        ui = self.ui
        return ({"gallery_thumb": ui.gallerySizeSlider, "gallery_spacing": ui.gallerySpacingSlider},
                {"gallery_images": ui.galleryImagesCheck, "gallery_videos": ui.galleryVideosCheck,
                 "gallery_edited": ui.galleryEditedCheck, "gallery_merged": ui.galleryMergedCheck})

    def page_state(self):
        """The settings of the page in use (Video or Images), as saved in the settings file."""
        ui = self.ui
        sliders, checks, choices = self.remembered()
        data = {name: slider.value() for name, slider in sliders.items()}
        data |= {name: check.isChecked() for name, check in checks.items()}
        data |= {name: next((key for key, button in buttons.items() if button.isChecked()), "")
                 for name, buttons in choices.items()}
        data |= self.motions["logo"].save() | self.motions["text"].save() | self.colors
        data |= {f"meta_{name}": edit.text() for name, edit in self.metadata_edits.items()}
        data |= {"meta_date": ui.metaDateEdit.text(), "meta_extra": ui.metaExtraEdit.toPlainText()}
        data |= {"caption": ui.captionEdit.toPlainText(), "text_font": ui.textFontCombo.currentFont().family(),
                 "text_shape": SHAPES[max(0, ui.textShapeCombo.currentIndex())],
                 "text_effect": ui.textEffectCombo.currentData()}
        data |= {"smooth_engine": video.ENGINES[ui.smoothEngineCombo.currentIndex()],
                 "smooth_model": ui.smoothModelCombo.currentData() or "",
                 "gpu": ui.smoothGpuCombo.currentText() if ui.smoothGpuCombo.currentIndex() > 0 else
                 self.wanted_gpu if self.gpu_task is not None else ""}
        data |= {"image_size": images.SIZES[ui.imageSizeCombo.currentIndex()],
                 "image_canvas": list(images.CANVASES)[ui.imageCanvasCombo.currentIndex()]}
        default = self.merge_default
        data |= {"merge_transition": default.transition, "merge_seconds": round(default.seconds * 10),
                 "merge_frames": default.frames,
                 # only the cuts between whole files: the list itself isn't kept, so pieces would mean nothing
                 "merge_cuts": [[a, b, cut.transition, cut.seconds, cut.frames] for (a, b), cut in self.merge_cuts.items()
                                if PIECE not in a + b],
                 "merge_name": ui.mergeNameEdit.text(), "timeline_height": self.timeline_height}
        # Plays for is kept in tenths of a second, and 0 for "to the end", whatever the clip's length
        data |= {"music": self.music_file, "music_length": round(self.settings().music_length * 10)}
        return data | {"logo_slot": self.logo_slot, "suffix": ui.suffixEdit.text(), "folder": ui.outputFolderEdit.text()}

    def save_state(self):
        self.save_timer.stop()
        if self.imported is not None:
            state.save(self.state_file, self.imported)
            return
        here = self.page_state()
        pages = {page: here if page_of(self.mode) == page else self.page_data.get(page) for page in ("video", "image")}
        data = dict(pages["video"] or {})
        if pages["image"]:
            data["images"] = pages["image"]
        sliders, checks = self.shared()
        data |= {name: slider.value() for name, slider in sliders.items()}
        data |= {name: check.isChecked() for name, check in checks.items()}
        data |= self.parts()
        data |= {"meta_text_size": self.meta_points, "logo_slots": self.logo_slots, "theme": self.theme_mode,
                 "check_updates_at_start": self.check_updates_at_start, "civitai_names": civitai.names.on,
                 "civitai_site": civitai.names.site,
                 "models_folder": models.folder,
                 "page_order": self.page_order, "start_page": self.start_page,
                 # a window that was never shown keeps the page that was open before
                 "last_page": self.last_page if self.viewer_only else self.page_name(),
                 "when_done": self.when_done, "back_to_gallery": self.back_to_gallery,
                 "message_seconds": self.gallery.undo_seconds,
                 "metadata_start": self.metadata_start,
                 "merge_where": self.merge_where, "merge_custom_folder": self.merge_custom_folder,
                 "merge_also_gallery": self.merge_also_gallery, "merge_lossless": self.merge_lossless,
                 "version_where": self.version_where, "version_custom_folder": self.outside_gallery,
                 "share_last_folder": self.share.folder, "websites": self.share.websites,
                 "share_thumbnail": self.share.thumbnail, "share_thumbnail_kind": self.share.thumbnail_kind,
                 **{f"share_thumbnail_{part}": kept for part, kept in self.share.thumbnail_settings.items()},
                 "video_merge": self.video_kind == "merge", "overlay": self.overlay.look, "dividers": self.dividers.save(),
                 "presets": self.presets, "preset": self.preset_name,
                 "image_presets": self.image_presets, "image_preset": self.image_preset_name,
                 "window": self.kept_window if self.viewer_only
                 else self.ui.saveGeometry().toBase64().toStdString()}
        if self.folders_unasked:
            data["ask_folders"] = True
        state.save(self.state_file, data | self.gallery.save() | self.feed.save() | self.notes.save()
                   | self.projects.save() | self.projects_page.save() | self.prompts.save()
                   | self.audio_page.save() | self.storyboards.save())

    def apply_page_state(self, data):
        """Set the page's controls from saved settings. Anything missing or unusable keeps its value."""
        ui = self.ui
        sliders, checks, choices = self.remembered()
        for name, slider in sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        for name, check in checks.items():
            if isinstance(data.get(name), bool):
                check.setChecked(data[name])
        for name, buttons in choices.items():
            for key, button in buttons.items():
                if data.get(name) == key and (name != "image_format" or images.can_save(key)):
                    button.setChecked(True)

        def text(name):
            return data[name] if isinstance(data.get(name), str) else None

        for controls in self.motions.values():
            controls.restore(data)
        for key in self.colors:
            if text(key) and re.fullmatch("#[0-9a-f]{6}", text(key)):
                self.colors[key] = text(key)
        for name, edit in (*self.metadata_edits.items(), ("date", ui.metaDateEdit)):
            if text(f"meta_{name}") is not None:
                edit.setText(text(f"meta_{name}"))
        if text("meta_extra") is not None:
            ui.metaExtraEdit.setPlainText(text("meta_extra"))
        if text("caption"):
            ui.captionEdit.setPlainText(text("caption"))
        if text("text_font") and QFontDatabase.hasFamily(text("text_font")):
            ui.textFontCombo.setCurrentFont(QFont(text("text_font")))
        if text("suffix") is not None:
            before = ui.suffixEdit.text()
            ui.suffixEdit.setText(text("suffix"))
            if not ui.suffixEdit.hasAcceptableInput():
                ui.suffixEdit.setText(before)
        if text("folder") is not None:
            ui.outputFolderEdit.setText(text("folder"))
        if text("smooth_engine") in video.ENGINES and (video.RIFE or text("smooth_engine") != "RIFE"):
            ui.smoothEngineCombo.setCurrentIndex(video.ENGINES.index(text("smooth_engine")))
        if ui.smoothModelCombo.findData(text("smooth_model")) >= 0:
            ui.smoothModelCombo.setCurrentIndex(ui.smoothModelCombo.findData(text("smooth_model")))
        if text("gpu") is not None:
            self.wanted_gpu = text("gpu")
            self.show_gpus()
        # saved before there was a Shape choice: the slider was Bend
        ui.textShapeCombo.setCurrentIndex(SHAPES.index(data["text_shape"]) if data.get("text_shape") in SHAPES else 0)
        # settings, presets and projects from before there were effects have none
        ui.textEffectCombo.setCurrentIndex(max(0, ui.textEffectCombo.findData(text("text_effect") or "none")))
        if data.get("image_size") in images.SIZES:
            ui.imageSizeCombo.setCurrentIndex(images.SIZES.index(data["image_size"]))
        if text("image_canvas") in images.CANVASES:
            ui.imageCanvasCombo.setCurrentIndex(list(images.CANVASES).index(text("image_canvas")))
        self.restore_cuts(data)
        if type(data.get("timeline_height")) is int and 0 <= data["timeline_height"] <= 2000:
            self.timeline_height = data["timeline_height"]
            self.fit_timeline()
        if text("merge_name") is not None:
            ui.mergeNameEdit.setText(text("merge_name"))
        if type(data.get("logo_slot")) is int and 0 <= data["logo_slot"] < 5:
            self.logo_slot = data["logo_slot"]
        if text("music") is not None:
            self.set_music(text("music"), quiet=True)
        if type(data.get("music_length")) is int:
            length = ui.musicLengthSlider
            length.setValue(length.maximum() if data["music_length"] <= 0 else
                            max(length.minimum(), min(length.maximum(), data["music_length"])))

    def restore_state(self):
        """Start with the saved settings. If they can't be used, start with their backup, and else with the first settings."""
        for data, self.settings_damaged in state.choices(self.state_file):
            try:
                self.use_settings(deepcopy(data))  # a copy, as what is used here may get changed
                break
            except Exception:  # a value of the wrong kind can go wrong anywhere
                error_log.write(traceback.format_exc())
        else:
            raise RuntimeError("Kexvyn can't start, not even with its first settings.")
        if data and not self.settings_damaged:
            state.save(state.backup_of(self.state_file), data)  # only now is it known that they are good

    def use_settings(self, data):
        """The Video page's settings are at the top of the file, the Image page's under "images"."""
        sliders, checks = self.shared()
        for name, slider in sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        for name, check in checks.items():
            if isinstance(data.get(name), bool):
                check.setChecked(data[name])
        self.restore_parts(data)
        self.overlay.restore(data.get("overlay"))
        self.dividers.restore(data.get("dividers"))
        if isinstance(data.get("merge_page"), dict):  # saved when Merge Clips was a page of its own
            data |= {key: value for key, value in data["merge_page"].items() if key in OLD_MERGE_KEYS}
        self.apply_page_state(data)
        if isinstance(data.get("images"), dict):
            self.page_data["image"] = data["images"]
        if data.get("video_merge") is True:
            self.video_kind = "merge"
        slots = data.get("logo_slots")
        if isinstance(slots, list) and len(slots) == 5 and all(isinstance(path, str) for path in slots):
            self.logo_slots = slots
        elif isinstance(data.get("logo"), str):  # saved before there were slots
            self.logo_slots[0] = data["logo"]
        self.show_logo()
        civitai.names.set_site(data.get("civitai_site"))
        civitai.names.start(data.get("civitai_names") is True, Path(self.state_file).with_suffix(".civitai.json"))
        models.start(data.get("models_folder"), Path(self.state_file).with_suffix(".models.json"))
        self.gallery.restore(data)
        self.feed.shapes.load(Path(self.state_file).with_suffix(".shapes.json"))
        self.feed.texts.file = Path(self.state_file).with_suffix(".searchtexts.json")
        self.feed.new_files.sounds_folder = Path(self.state_file).with_suffix(".sounds")
        self.feed.restore(data)
        if isinstance(data.get("share_last_folder"), str):
            self.share.folder = data["share_last_folder"]
        self.share.thumbnail = data.get("share_thumbnail") is True
        if data.get("share_thumbnail_kind") in thumbnail.KINDS:
            self.share.thumbnail_kind = data["share_thumbnail_kind"]
        self.share.thumbnail_settings = {part: data[f"share_thumbnail_{part}"] for part in ("text", "layout", "logo")
                                         if isinstance(data.get(f"share_thumbnail_{part}"), dict)}
        self.share.websites = websites.tidy(data.get("websites"))
        self.notes.restore(data)
        self.projects.restore(data)
        self.projects_page.restore(data)
        self.prompts.restore(data)
        self.show_generate_buttons(self.prompts.comfy_on)
        self.audio_page.restore(data)
        self.storyboards.restore(data)
        if type(data.get("meta_text_size")) is int:
            self.meta_points = max(SIZES[0], min(SIZES[1], data["meta_text_size"]))
        set_text_size(self.ui.metadataView, self.meta_points)
        if data.get("version_where") in ("item", "custom"):
            self.version_where = data["version_where"]
        if isinstance(data.get("version_custom_folder"), str):
            self.outside_gallery = data["version_custom_folder"]
        if data.get("merge_where") in ("gallery", "original", "custom"):
            self.merge_where = data["merge_where"]
        if isinstance(data.get("merge_also_gallery"), bool):
            self.merge_also_gallery = data["merge_also_gallery"]
        if isinstance(data.get("merge_lossless"), bool):
            self.merge_lossless = data["merge_lossless"]
        if isinstance(data.get("merge_custom_folder"), str):
            self.merge_custom_folder = data["merge_custom_folder"]
        self.presets = presets.tidy(data.get("presets"))
        self.preset_name = data["preset"] if presets.find(self.presets, data.get("preset")) else ""
        self.image_presets = presets.tidy(data.get("image_presets"))
        self.image_preset_name = (data["image_preset"]
                                  if presets.find(self.image_presets, data.get("image_preset")) else "")
        self.fill_presets()
        if data.get("metadata_start") in settings_choices.values("metadataStartCombo"):
            self.metadata_start = data["metadata_start"]
        self.start_metadata()
        if data.get("theme") in theme.MODES:
            self.theme_mode = data["theme"]
        self.apply_theme()
        self.set_page_order(page_order.tidy(data.get("page_order"), list(PAGE_BUTTONS)))
        if data.get("start_page") in (*PAGE_BUTTONS, "last"):
            self.start_page = data["start_page"]
        if data.get("when_done") in settings_choices.values("whenDoneCombo"):
            self.when_done = data["when_done"]
        if data.get("message_seconds") in settings_choices.values("messageTimeCombo"):
            self.gallery.undo_seconds = data["message_seconds"]
        if isinstance(data.get("back_to_gallery"), bool):
            self.back_to_gallery = data["back_to_gallery"]
        if data.get("last_page") in PAGE_BUTTONS:
            self.last_page = data["last_page"]
        self.folders_unasked = data.get("ask_folders") is True
        if isinstance(data.get("check_updates_at_start"), bool):
            self.check_updates_at_start = data["check_updates_at_start"]
        if isinstance(data.get("window"), str) and data["window"]:
            self.kept_window = data["window"]
            self.ui.restoreGeometry(QByteArray.fromBase64(data["window"].encode("utf-8")))

    def start_metadata(self):
        """At start: put the Metadata tab on Keep or Remove all when Settings says so, on both pages.
        A preset still chosen on a page goes back to its own choice instead."""
        if self.metadata_start == "last":
            return

        def wanted(preset):
            mode = preset["settings"].get("metadata") if preset else None
            return mode if mode in MODES else self.metadata_start
        self.metadata_buttons[wanted(presets.find(self.presets, self.preset_name))].setChecked(True)
        if self.page_data.get("image"):
            self.page_data["image"]["metadata"] = wanted(presets.find(self.image_presets, self.image_preset_name))

    def pick_metadata_start(self, mode):
        self.metadata_start = mode
        self.save_timer.start()

    # ----- app settings, light mode and About
    def parts(self):
        """How the ComfyUI settings are shown on the Metadata, Gallery and Feed page ("show", "hide" or "expand"), for the
        settings file. Up to 0.8.0 it only had the show_... names, with true or false."""
        return {"show_prompt_settings": self.prompt_settings != "hide", "prompt_settings": self.prompt_settings,
                "prompt_settings_open": self.prompt_sheet.wanted,
                "show_gallery_settings": self.gallery.settings_mode != "hide", "gallery_settings": self.gallery.settings_mode,
                "gallery_settings_open": self.gallery.sheet.wanted,
                "feed_settings": self.feed.settings_mode, "feed_settings_open": self.feed.sheet.wanted}

    def restore_parts(self, data):
        for name, combo, use in (("prompt_settings", "promptSettingsCombo", self.pick_prompt_settings),
                                 ("gallery_settings", "gallerySettingsCombo", self.pick_gallery_settings),
                                 ("feed_settings", "feedSettingsCombo", self.pick_feed_settings)):
            if data.get(name) in settings_choices.values(combo):
                use(data[name])
            elif isinstance(data.get(f"show_{name}"), bool):
                use("show" if data[f"show_{name}"] else "hide")
        for name, sheet in (("prompt_settings_open", self.prompt_sheet), ("gallery_settings_open", self.gallery.sheet),
                            ("feed_settings_open", self.feed.sheet)):
            if isinstance(data.get(name), bool):
                sheet.choose(data[name])

    def pick_prompt_settings(self, mode):
        ui, self.prompt_settings = self.ui, mode
        ui.promptSettingsCard.setVisible(mode == "show")  # without it, the prompts get the whole width
        edges = ui.promptCardLayout.contentsMargins()
        edges.setBottom(EDGE + HEADER if mode == "expand" else edges.top())  # room for the bar
        ui.promptCardLayout.setContentsMargins(edges)
        self.prompt_sheet.setVisible(mode == "expand")
        self.place_prompt_sheet()
        self.find_prompts()
        self.save_timer.start()

    def place_prompt_sheet(self):
        if self.prompt_settings == "expand":
            self.prompt_sheet.place(self.ui.negativeLabel.y() - 4, self.ui.positiveLabel.y() - 4)

    def pick_gallery_settings(self, mode):
        self.gallery.show_settings_as(mode)
        self.save_timer.start()

    def pick_feed_settings(self, mode):
        self.feed.show_settings_as(mode)
        self.save_timer.start()

    def apply_theme(self):
        theme.set_mode(self.theme_mode, self.ui, self.feed.ui, self.notes.ui, self.projects_page.ui, self.prompts.ui,
                       self.audio_page.ui, self.storyboards.ui,
                       *(window.ui for window in self.storyboards.windows.values()),
                       *self.generator.dialogs(),
                       *filter(None, (self.settings_dialog, self.about_dialog, self.quality_dialog)))
        for viewer in self.feed.viewers:
            viewer.setStyleSheet(self.ui.styleSheet())  # windows of their own: styled by hand
        for window in self.feed.compares:
            window.redraw()
        for window in self.storyboards.windows.values():
            window.redraw()
        self.prompts.comfy.show_state()
        self.generator.redraw()
        self.draw_frames()  # also the Feed's placeholder squares take the new colours
        self.ui.preview.update()
        redraw_settings()
        self.find_prompts()
        self.gallery.search_selected()
        self.gallery.fill_list()
        self.gallery.show_details()  # the Made from links' colour
        self.refresh()

    def system_theme_changed(self, *_):
        if self.theme_mode == "System":
            self.apply_theme()

    def pick_theme(self, mode):
        if mode != self.theme_mode:
            self.theme_mode = mode
            self.apply_theme()
            self.save_timer.start()

    def page_name(self):
        """The page shown now, by its name in PAGE_BUTTONS."""
        return next((name for name, button in PAGE_BUTTONS.items() if getattr(self.ui, button).isChecked()), "video")

    def go_to_page(self, name):
        getattr(self.ui, PAGE_BUTTONS[name]).click()

    def open_start_page(self):
        """Called once, when the window has been shown: opens the page chosen in Settings."""
        self.feed.new_files.start()
        page = self.last_page if self.start_page == "last" else self.start_page
        if page != self.page_name():
            self.go_to_page(page)
        self.ui.centralWidget().setFocus()  # or Qt gives the keyboard to the first button, Video, with a blue line around it

    def ask_folders(self):
        """The very first start: ask where everything is kept (first_start.py) and give the pages their folders."""
        use = {"gallery": self.gallery.use_folder, "notes": self.notes.set_root, "projects": self.projects.set_root,
               "prompts": self.prompts.set_root, "audio": self.audio_page.set_root,
               "storyboards": self.storyboards.set_root}
        for part, folder in FirstStart(self.ui).ask().items():
            use[part](folder)
        if self.folders_unasked:
            self.folders_unasked = False
            self.save_timer.start()

    def check_at_start(self):
        """The update check Settings asks for. Not when only the viewer was opened."""
        if not self.viewer_only:
            self.updater.check(quiet=True)

    # ----- a picture or clip opened from outside (outside.py)
    def started(self):
        """The window is there: tell the starter that this version works, and the user when a newer one didn't."""
        broken = starter.ready()
        if broken:
            QMessageBox.information(QApplication.activeWindow() or self.ui, "Kexvyn",
                                    f"Kexvyn {broken} could not start on this computer, so Kexvyn {__version__} is used "
                                    "instead.\n\nYour files and settings are not changed.")

    def open_outside(self, path):
        """Show this file in a viewer of its own, with the other pictures and clips of its folder. When Kexvyn's window
        isn't shown, Kexvyn ends once that viewer is closed."""
        if QApplication.activeModalWidget() is not None:  # a question is open: the file waits for its answer
            self.come_forward_question()
            QTimer.singleShot(500, self, lambda: self.open_outside(path))
            return
        if not is_media(path):
            return  # moved or deleted since
        if not self.ui.isVisible() and not self.viewer_only:
            self.viewer_only = True
            QApplication.setQuitOnLastWindowClosed(False)  # a copy may still be saving: quit_when_done() sees to it
            self.idle_ticks = 0
            self.quit_timer = QTimer(self, interval=200)
            self.quit_timer.timeout.connect(self.quit_when_done)
            self.quit_timer.start()
        self.feed.show_galleries()
        files, at = files_beside(path)
        self.feed.show_viewer(files, at, outside=True)
        self.feed.find_known()  # which of them are in a gallery already
        if self.feed.viewer is not None:
            self.feed.viewer.setWindowState(self.feed.viewer.windowState() & ~Qt.WindowState.WindowMinimized)
            self.feed.viewer.raise_()
            self.feed.viewer.activateWindow()

    def busy(self):
        """Something that must finish before Kexvyn ends is still going on."""
        return self.worker is not None or self.quick is not None or any(
            not task.isFinished() for task in self.gallery.tasks + self.share.tasks)

    def quit_when_done(self):
        """Only the viewer was opened: end when it is closed and nothing is being copied or saved."""
        if self.feed.viewer is not None or QApplication.activeModalWidget() is not None or self.busy():
            self.idle_ticks = 0
            return
        self.idle_ticks += 1
        if self.idle_ticks > 1:  # once more, so what the last task had to say has been heard
            self.quit_timer.stop()
            QApplication.quit()

    def show_main(self):
        """Kexvyn's own window, after only the viewer was opened."""
        if not self.viewer_only:
            return
        self.viewer_only = False
        self.quit_timer.stop()
        QApplication.setQuitOnLastWindowClosed(True)
        self.ui.show()
        for viewer in self.feed.viewers:
            viewer.open_button.hide()
        self.open_start_page()
        if self.folders_unasked:
            QTimer.singleShot(0, self.ask_folders)
        if self.check_updates_at_start:
            QTimer.singleShot(3000, self.check_at_start)

    def open_kexvyn(self):
        """The viewer's Open Kexvyn button. The viewer stays open, behind Kexvyn's window."""
        self.show_main()
        self.come_forward()

    def open_new_files(self, folder):
        """A notification was clicked: the Feed, which shows that folder. "": its icon was clicked, so only Kexvyn."""
        if folder and QApplication.activeModalWidget() is None:  # else a question that is open needs its answer first
            self.go_to_page("feed")
        self.come_forward()

    def asked_again(self, path):
        """Kexvyn was started again, with a file to open or without."""
        if path:
            self.open_outside(path)
        else:
            self.show_main()
            self.come_forward()

    def set_page_order(self, order):
        self.page_order = order
        page_order.put_in_order(self.page_row, [getattr(self.ui, PAGE_BUTTONS[page]) for page in order])
        self.save_timer.start()
        if self.settings_dialog is not None:
            self.show_start_page()  # its list has the same order

    def page_texts(self):
        """What each page's button says, by the page's name."""
        return {page: getattr(self.ui, button).text().replace("&&", "&") for page, button in PAGE_BUTTONS.items()}

    def show_start_page(self):
        combo = self.settings_dialog.startPageCombo
        settings_choices.fill_pages(combo, self.page_order, self.page_texts())
        settings_choices.show(combo, self.start_page)

    def pick_start_page(self, page):
        self.start_page = page
        self.save_timer.start()

    def pick_when_done(self, what):
        self.when_done = what
        self.save_timer.start()
        if what == "sound":
            self.play_done_sound()  # so you hear what it is

    def pick_message_time(self, seconds):
        self.gallery.undo_seconds = seconds  # the Feed's too
        self.save_timer.start()

    def pick_back_to_gallery(self, on):
        self.back_to_gallery = on
        self.save_timer.start()

    def pick_last_category(self, on):
        self.gallery.start_with_last = on
        self.save_timer.start()

    def play_done_sound(self):
        if self.sound is None:
            self.sound = QSoundEffect(self)
            self.sound.setSource(QUrl.fromLocalFile(str(DONE_SOUND)))
        self.sound.play()

    def job_done(self, saved):
        """After a job that wasn't cancelled: what Settings says. saved: the newest saved file, "" for none."""
        if self.when_done == "sound":
            self.play_done_sound()
        elif self.when_done == "folder" and saved and Path(saved).is_file():
            show_in_folder(saved)

    # ----- Settings: where notes (Folders) and merged clips (Saving & deleting) go. Changing a folder moves and deletes nothing.
    def show_folders(self):
        dialog = self.settings_dialog

        def show_path(label, folder, empty):
            """A long folder is shortened in the middle to fit one line; the whole of it shows on hover."""
            text = os.path.normpath(folder) if folder else empty
            label.setToolTip(text if folder else "")
            label.ensurePolished()  # with its real font, also the first time the window opens
            label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 250))
        show_path(dialog.galleryFolderPath, str(self.gallery.gallery.root) if self.gallery.gallery else "", "Not chosen yet")
        show_path(dialog.notesFolderPath, self.notes.chosen, "Not chosen yet")
        show_path(dialog.projectsFolderPath, self.projects.chosen, "Not chosen yet")
        show_path(dialog.promptsFolderPath, self.prompts.chosen, "Not chosen yet")
        show_path(dialog.storyboardsFolderPath, self.storyboards.chosen, "Not chosen yet")
        show_path(dialog.audioFolderPath, self.audio_page.chosen, "Not chosen yet")
        show_path(dialog.modelsFolderPath, models.folder, "Not chosen yet")
        dialog.modelsFolderNone.setVisible(bool(models.folder))
        show_path(dialog.mergeFolderPath, self.merge_custom_folder, "Not chosen yet")
        settings_choices.show(dialog.mergeWhereCombo, self.merge_where)
        for widget in (dialog.mergeFolderLabel, dialog.mergeFolderChange, dialog.mergeFolderPath):
            widget.setVisible(self.merge_where == "custom")  # only when merged clips go to a folder you choose
        # without a gallery folder, "The Gallery" can't be chosen
        settings_choices.allow(dialog.mergeWhereCombo, "gallery", bool(self.gallery.folders) or self.merge_where == "gallery")

    def change_gallery_folder(self):
        self.gallery.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def change_notes_folder(self):
        self.notes.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def change_projects_folder(self):
        self.projects.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def change_prompts_folder(self):
        self.prompts.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def change_storyboards_folder(self):
        self.storyboards.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def change_audio_folder(self):
        self.audio_page.choose_folder(window=self.settings_dialog)
        self.show_folders()

    def pick_merge_where(self, where):
        if where == "custom" and not self.merge_custom_folder:
            self.change_merge_folder()  # nothing to save in yet: pick it now
            return
        self.merge_where = where
        self.save_timer.start()
        self.show_folders()

    def change_merge_folder(self):
        folder = QFileDialog.getExistingDirectory(self.settings_dialog, "Save merged clips to", self.merge_custom_folder)
        if folder:
            self.merge_custom_folder, self.merge_where = folder, "custom"
            self.save_timer.start()
        self.show_folders()  # cancelled: the earlier choice is shown again

    # ----- the settings, to another computer (settings_file.py)
    SETTINGS_FILTER = f"Kexvyn settings (*{settings_file.ENDING})"

    def export_settings(self):
        dialog = self.settings_dialog
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        path, _ = QFileDialog.getSaveFileName(dialog, "Export settings", str(Path(documents) / f"Kexvyn settings{settings_file.ENDING}"),
                                              self.SETTINGS_FILTER)
        if not path:
            return
        path = path if path.lower().endswith(settings_file.ENDING) else path + settings_file.ENDING
        self.save_state()  # as they are now
        data = state.read(self.state_file)
        try:
            if not data:
                raise OSError("Kexvyn's settings could not be read.")
            missing = settings_file.export(data, path)
        except OSError as exc:
            QMessageBox.warning(dialog, "Export settings", f"The settings could not be exported.\n\n{exc}")
            return
        text = f"Saved as {Path(path).name}.\n\nOn the other computer, choose Import settings… in the same place."
        if missing:
            text += "\n\nThese logos could not be found, so they are not in it:\n" + "\n".join(missing[:10])
        QMessageBox.information(dialog, "Export settings", text)

    def import_settings(self):
        dialog = self.settings_dialog
        path, _ = QFileDialog.getOpenFileName(dialog, "Import settings", "", self.SETTINGS_FILTER)
        if not path:
            return
        try:
            data, logos = settings_file.read(path)
        except settings_file.NotSettings:
            QMessageBox.warning(dialog, "Import settings", f"{Path(path).name} is not a settings file from Kexvyn, or it is damaged.")
            return
        self.save_state()
        here = state.read(self.state_file) or {}
        data, missing = settings_file.fit(data, here)
        text = ("Use these settings instead of the ones Kexvyn has now?\n\nKexvyn then closes. Start it again, and it has "
                "the new settings. Nothing in your Gallery, notes, projects, storyboards, prompts or audio is changed.")
        if missing:
            text += ("\n\nThese folders are not on this computer, so what you have chosen here stays:\n" + "\n".join(missing[:10])
                     + (f"\nand {len(missing) - 10} more" if len(missing) > 10 else ""))
        box = QMessageBox(QMessageBox.Icon.Question, "Import settings", text, QMessageBox.StandardButton.Cancel, dialog)
        use = box.addButton("Import and close", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is not use:
            return
        file = Path(self.state_file)
        try:
            shutil.copyfile(file, file.with_suffix(".before-import.json"))
            data = settings_file.put_logos(data, logos, file.with_suffix(".logos"))
        except OSError as exc:
            QMessageBox.warning(dialog, "Import settings", f"The settings could not be imported.\n\n{exc}")
            return
        self.imported = data
        dialog.hide()
        if not self.ui.close():  # Cancel, because of unsaved changes in a project or a picture
            self.imported = None
            self.save_state()

    def pick_volume_start(self, which):
        self.pick_viewer_volume(self.settings_dialog.volumeFixedSlider.value() if which == "fixed" else None)

    def pick_viewer_volume(self, percent):
        self.feed.set_viewer_volume_start(percent)
        self.show_viewer_volume()

    def pick_end_sound(self, name):
        self.feed.set_end_sound(name)
        self.show_end_sound()
        self.feed.end_sound.play()  # to hear what it is

    def pick_end_volume(self, percent):
        self.feed.set_end_sound(volume=percent)
        self.show_end_sound()

    def show_end_sound(self):
        """Settings: the viewer's sound at the first and last file. The rest of the row counts only with a sound."""
        dialog, sound = self.settings_dialog, self.feed.end_sound
        settings_choices.show(dialog.endSoundCombo, sound.name)
        slider = dialog.endVolumeSlider
        slider.blockSignals(True)
        slider.setValue(sound.volume)
        slider.blockSignals(False)
        dialog.endVolumeValue.setText(f"{sound.volume}%")
        for widget in (dialog.endSoundPlayButton, dialog.endVolumeLabel, slider, dialog.endVolumeValue):
            widget.setEnabled(sound.name != OFF)

    def pick_viewer_size(self, size):
        self.feed.set_viewer_size(size)
        self.show_viewer_sides()

    def show_viewer_sides(self):
        """The place is grey when the size decides it: Maximized and Last used."""
        for widget in (self.settings_dialog.viewerSideLabel, self.settings_dialog.viewerSideCombo):
            widget.setEnabled(self.feed.viewer_size in (SIZE_WINDOW, SIZE_PICTURE))

    def show_viewer_volume(self):
        """Settings: the volume when Kexvyn starts. The slider counts only when a fixed volume is chosen."""
        dialog, fixed = self.settings_dialog, self.feed.viewer_volume_start
        settings_choices.show(dialog.volumeStartCombo, "fixed" if fixed else "last")
        slider = dialog.volumeFixedSlider
        slider.blockSignals(True)
        slider.setValue(fixed or self.feed.viewer_volume)
        slider.blockSignals(False)
        slider.setEnabled(bool(fixed))
        dialog.volumeFixedValue.setText(f"{slider.value()}%" if fixed else "")

    def pick_comfy(self, on):
        """Connect to ComfyUI (Settings > ComfyUI). Everything that contacts it is shown only while this is on."""
        self.settings_dialog.comfyAddresses.setEnabled(on)
        self.show_generate_buttons(on)
        if on != self.prompts.comfy_on:
            self.prompts.show_comfy(on)
            self.save_timer.start()
        if not on:
            self.generator.turn_off()

    def show_generate_buttons(self, on):
        """Generate again on the Feed, in the Gallery and in the viewers."""
        self.feed.comfy_on = self.gallery.comfy_on = on
        self.feed.ui.feedGenerateButton.setVisible(on)
        self.gallery.show_generate()
        for viewer in self.feed.viewers:
            viewer.show_buttons()

    def generate_again(self, path, viewer=None):
        problem = self.generator.open(path, viewer)
        if problem:
            QMessageBox.information(viewer or self.ui, "Generate again", problem)

    def send_prompt(self, prompt):
        problem = self.generator.open_prompt(prompt)
        if problem:
            QMessageBox.information(self.ui, "Send to ComfyUI", problem)

    def show_comfy_settings(self):
        """Settings, opened on its ComfyUI section."""
        self.show_app_settings()
        self.show_section(self.settings_dialog.comfySection)

    def show_section(self, section):
        """Choose a section in the list on the left in Settings: the list and the sections are in the same order."""
        dialog = self.settings_dialog
        dialog.settingsSections.setCurrentRow(dialog.settingsPages.indexOf(section))

    def show_app_settings(self):
        if self.settings_dialog is None:
            self.settings_dialog = dialog = load_ui("app_settings.ui", self.ui)
            # the list on the left chooses which section shows on the right: both are in the same order
            dialog.settingsSections.currentRowChanged.connect(dialog.settingsPages.setCurrentIndex)
            dialog.settingsSections.setCurrentRow(0)
            settings_choices.fill(dialog)
            settings_choices.break_tips(dialog)
            for combo, picked in ((dialog.themeCombo, self.pick_theme),
                                  (dialog.startPageCombo, self.pick_start_page),
                                  (dialog.whenDoneCombo, self.pick_when_done),
                                  (dialog.messageTimeCombo, self.pick_message_time),
                                  (dialog.metadataStartCombo, self.pick_metadata_start),
                                  (dialog.promptSettingsCombo, self.pick_prompt_settings),
                                  (dialog.gallerySettingsCombo, self.pick_gallery_settings),
                                  (dialog.feedSettingsCombo, self.pick_feed_settings),
                                  (dialog.markedPlaceCombo, self.gallery.set_marked_place),
                                  (dialog.openWithCombo, self.feed.set_open_with),
                                  (dialog.viewerSizeCombo, self.pick_viewer_size),
                                  (dialog.viewerSideCombo, self.feed.set_viewer_side),
                                  (dialog.viewerAgainCombo, self.feed.set_viewer_again),
                                  (dialog.viewerFollowCombo, self.feed.set_viewer_follow),
                                  (dialog.viewerHeardCombo, self.feed.set_viewer_heard),
                                  (dialog.volumeStartCombo, self.pick_volume_start),
                                  (dialog.endSoundCombo, self.pick_end_sound),
                                  (dialog.saveModeCombo, lambda mode: self.feed.set_save_choice(mode=mode)),
                                  (dialog.mergeWhereCombo, self.pick_merge_where)):
                # activated: picked by the user, not when it is only shown
                combo.activated.connect(lambda _row, c=combo, p=picked: p(c.currentData()))
            dialog.exportSettingsButton.clicked.connect(self.export_settings)
            dialog.importSettingsButton.clicked.connect(self.import_settings)
            dialog.errorLogButton.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(error_log.file))))
            dialog.checkUpdatesButton.clicked.connect(lambda: self.updater.check())
            dialog.checkUpdatesAtStartCheck.toggled.connect(self.pick_update_check)
            for kind in self.gallery.badges:
                ring, mark, size, default, _preview = self.badge_controls(kind)
                ring.clicked.connect(lambda _=False, k=kind: self.pick_badge_colour(k, "ring"))
                mark.clicked.connect(lambda _=False, k=kind: self.pick_badge_colour(k, "mark"))
                size.activated.connect(lambda _row, k=kind, s=size: self.change_badge(k, size=s.currentData()))
                default.clicked.connect(lambda _=False, k=kind: self.change_badge(k, **BADGE_DEFAULT))
            dialog.frameColourButton.clicked.connect(self.pick_thumb_frame_colour)
            dialog.frameSizeCombo.activated.connect(
                lambda _row: self.change_thumb_frame(size=dialog.frameSizeCombo.currentData()))
            dialog.frameDefaultButton.clicked.connect(lambda: self.change_thumb_frame(**FRAME_DEFAULT))
            dialog.overlayCheck.toggled.connect(lambda on: self.change_overlay(on=on))
            dialog.overlayColourButton.clicked.connect(self.pick_overlay_colour)
            dialog.overlaySizeCombo.activated.connect(
                lambda _row: self.change_overlay(size=dialog.overlaySizeCombo.currentData()))
            dialog.overlayDefaultButton.clicked.connect(lambda: self.change_overlay(**overlay.DEFAULT))
            dialog.dividersCheck.toggled.connect(lambda on: self.change_dividers(on=on))
            dialog.dividersColourButton.clicked.connect(self.pick_dividers_colour)
            for place, name in dividers.TEXT_PLACES:
                dialog.dividersTextCombo.addItem(name, place)
            dialog.dividersTextCombo.activated.connect(
                lambda _row: self.change_dividers(text=dialog.dividersTextCombo.currentData()))
            for choice, name in dividers.BACKGROUNDS:
                dialog.dividersBackgroundCombo.addItem(name, choice)
            dialog.dividersBackgroundCombo.activated.connect(
                lambda _row: self.change_dividers(background=dialog.dividersBackgroundCombo.currentData()))
            dialog.dividersDefaultButton.clicked.connect(
                lambda: self.change_dividers(**dividers.DEFAULT | {"on": self.dividers.look["on"]}))
            dialog.backToGalleryCheck.toggled.connect(self.pick_back_to_gallery)
            dialog.rememberSearchCheck.toggled.connect(self.pick_remember_search)
            dialog.civitaiNamesCheck.toggled.connect(self.pick_names)
            dialog.modelsFolderChange.clicked.connect(self.change_models_folder)
            dialog.modelsFolderNone.clicked.connect(lambda: self.set_models_folder(""))
            dialog.civitaiSiteCombo.activated.connect(
                lambda _row: self.pick_names_site(dialog.civitaiSiteCombo.currentData()))
            dialog.order_list = page_order.OrderList(dialog, list(PAGE_BUTTONS), self.page_texts())
            dialog.order_list.changed.connect(self.set_page_order)
            dialog.site_list = websites.SiteList(dialog)
            dialog.site_list.changed.connect(self.share.set_websites)
            dialog.comfyOnCheck.toggled.connect(self.pick_comfy)
            dialog.comfy_list = comfy_server.ServerList(dialog)
            dialog.comfy_list.changed.connect(self.prompts.set_servers)
            dialog.viewerSoundCheck.toggled.connect(self.feed.set_viewer_sound)
            dialog.volumeFixedSlider.valueChanged.connect(self.pick_viewer_volume)
            dialog.endSoundPlayButton.clicked.connect(lambda: self.feed.end_sound.play())
            dialog.endVolumeSlider.valueChanged.connect(self.pick_end_volume)
            dialog.endVolumeSlider.sliderReleased.connect(lambda: self.feed.end_sound.play())  # how loud it is now
            dialog.galleryFolderChange.clicked.connect(self.change_gallery_folder)
            dialog.notesFolderChange.clicked.connect(self.change_notes_folder)
            dialog.projectsFolderChange.clicked.connect(self.change_projects_folder)
            dialog.promptsFolderChange.clicked.connect(self.change_prompts_folder)
            dialog.storyboardsFolderChange.clicked.connect(self.change_storyboards_folder)
            dialog.audioFolderChange.clicked.connect(self.change_audio_folder)
            dialog.mergeFolderChange.clicked.connect(self.change_merge_folder)
            dialog.feedSaveAskCheck.toggled.connect(lambda on: self.feed.set_save_choice(ask=on))
            dialog.feedDeleteAskCheck.toggled.connect(self.feed.set_delete_ask)
            dialog.lastCategoryCheck.toggled.connect(self.pick_last_category)
            dialog.closeButton.clicked.connect(dialog.accept)
        dialog = self.settings_dialog
        dialog.feedDeleteAskCheck.setChecked(self.feed.delete_ask)
        dialog.lastCategoryCheck.setChecked(self.gallery.start_with_last)
        self.show_badges()
        self.show_thumb_frame()
        self.show_overlay()
        self.show_dividers()
        dialog.backToGalleryCheck.setChecked(self.back_to_gallery)
        dialog.rememberSearchCheck.setChecked(self.feed.texts.remember)
        dialog.civitaiNamesCheck.setChecked(civitai.names.on)
        settings_choices.show(dialog.civitaiSiteCombo, civitai.names.site)
        for part in (dialog.civitaiSite, dialog.modelsFolder):
            part.setEnabled(civitai.names.on)  # without the names there are no links
        dialog.errorLogButton.setEnabled(error_log.has_errors())
        dialog.errorLogHint.setText(LOG_HINT if error_log.has_errors() else "No errors so far. " + LOG_HINT)
        dialog.checkUpdatesAtStartCheck.setChecked(self.check_updates_at_start)
        self.show_start_page()
        for combo, value in ((dialog.themeCombo, self.theme_mode),
                             (dialog.whenDoneCombo, self.when_done), (dialog.metadataStartCombo, self.metadata_start),
                             (dialog.messageTimeCombo, self.gallery.undo_seconds),
                             (dialog.promptSettingsCombo, self.prompt_settings),
                             (dialog.gallerySettingsCombo, self.gallery.settings_mode),
                             (dialog.feedSettingsCombo, self.feed.settings_mode),
                             (dialog.markedPlaceCombo, self.gallery.marked_place),
                             (dialog.openWithCombo, self.feed.open_with), (dialog.viewerSizeCombo, self.feed.viewer_size),
                             (dialog.viewerSideCombo, self.feed.viewer_side), (dialog.saveModeCombo, self.feed.save_mode),
                             (dialog.viewerAgainCombo, self.feed.viewer_again),
                             (dialog.viewerFollowCombo, self.feed.viewer_follow),
                             (dialog.viewerHeardCombo, self.feed.viewer_heard)):
            settings_choices.show(combo, value)
        dialog.order_list.show(self.page_order)
        dialog.site_list.show(self.share.websites)
        dialog.comfy_list.show(self.prompts.comfy.servers)
        dialog.comfyOnCheck.setChecked(self.prompts.comfy_on)
        dialog.comfyAddresses.setEnabled(self.prompts.comfy_on)
        self.show_viewer_sides()
        dialog.viewerSoundCheck.blockSignals(True)
        dialog.viewerSoundCheck.setChecked(self.feed.viewer_sound_start)
        dialog.viewerSoundCheck.blockSignals(False)
        self.show_viewer_volume()
        self.show_end_sound()
        self.show_folders()
        dialog.feedSaveAskCheck.blockSignals(True)
        dialog.feedSaveAskCheck.setChecked(self.feed.save_ask)
        dialog.feedSaveAskCheck.blockSignals(False)
        # wide enough for every row: Qt opens a window at most two thirds as wide as the screen, which is too little on a
        # small one
        dialog.setMinimumWidth(dialog.minimumSizeHint().width())
        dialog.show()
        # tall enough for the longest section: texts on several lines are not counted by themselves
        pages = dialog.settingsPages
        pages.setMinimumHeight(max(pages.widget(row).layout().minimumHeightForWidth(pages.width())
                                   for row in range(pages.count())))
        dialog.raise_()
        dialog.activateWindow()

    def badge_controls(self, kind):
        """The Settings row of a Gallery badge: "merge" or "edit"."""
        name = {"merge": "badge", "edit": "editBadge"}[kind]
        return [getattr(self.settings_dialog, name + part)
                for part in ("RingButton", "MarkButton", "SizeCombo", "DefaultButton", "Preview")]

    def pick_badge_colour(self, kind, part):
        """Settings: the colour of a badge's ring or symbol ("mark"), from the colour picker."""
        colour = QColorDialog.getColor(QColor(self.gallery.badges[kind][part]), self.settings_dialog,
                                       "Ring color" if part == "ring" else "Symbol color")
        if colour.isValid():
            self.change_badge(kind, **{part: colour.name()})

    def change_badge(self, kind, **look):
        self.gallery.set_badge(kind, **look)
        self.show_badges()

    def show_badges(self):
        for kind, look in self.gallery.badges.items():
            _ring, _mark, size, default, preview = self.badge_controls(kind)
            preview.setPixmap(badge_picture(kind, look))
            settings_choices.show(size, look["size"])
            default.setEnabled(look != BADGE_DEFAULT)

    def pick_thumb_frame_colour(self):
        colour = QColorDialog.getColor(QColor(self.gallery.frame["colour"]), self.settings_dialog, "Frame color")
        if colour.isValid():
            self.change_thumb_frame(colour=colour.name())

    def change_thumb_frame(self, **look):
        self.gallery.set_frame(**look)
        self.draw_frames()
        self.show_thumb_frame()

    def draw_frames(self):
        """The line around the thumbnails again, on the pages that follow the Gallery's."""
        self.feed.draw_again()
        self.projects_page.row.draw(always=True)
        self.storyboards.row.draw(always=True)
        self.prompts.row.draw(always=True)

    def show_thumb_frame(self):
        dialog, look = self.settings_dialog, self.gallery.frame
        dialog.framePreview.setPixmap(frame_picture(look))
        settings_choices.show(dialog.frameSizeCombo, look["size"])
        dialog.frameColourButton.setEnabled(look["size"] > 0)
        dialog.frameDefaultButton.setEnabled(look != FRAME_DEFAULT)

    def pick_remember_search(self, on):
        if on != self.feed.texts.remember:
            self.feed.texts.set_remember(on)
            self.save_state()

    # ----- the names of Civitai's models (civitai.py)
    def pick_names(self, on):
        if on != civitai.names.on:
            if not on:
                models.shut_down()  # what it was reading isn't needed any more
            civitai.names.set_on(on)
            for part in (self.settings_dialog.civitaiSite, self.settings_dialog.modelsFolder):
                part.setEnabled(on)
            self.save_state()

    def change_models_folder(self):
        folder = QFileDialog.getExistingDirectory(self.settings_dialog, "ComfyUI's models folder", models.folder)
        if folder:
            self.set_models_folder(folder)

    def set_models_folder(self, folder):
        models.set_folder(folder)
        self.save_state()
        self.show_folders()

    def pick_names_site(self, site):
        """Which of Civitai's websites a click on a model opens."""
        civitai.names.set_site(site)
        self.save_state()

    def names_found(self):
        """Names came in, or are no longer shown: draw what shows them again."""
        redraw_settings()
        self.find_prompts()
        self.gallery.names_found()
        self.feed.mark_search()
        self.prompts.names_found()

    def show_names_setting(self):
        """Settings, opened on its Model names section, with the choice highlighted for a moment."""
        self.show_app_settings()
        dialog = self.settings_dialog
        self.show_section(dialog.modelNamesSection)
        dialog.civitaiNamesCheck.setFocus()
        if not hasattr(dialog, "names_glow"):
            dialog.names_glow = SettingGlow(dialog.civitaiNamesCheck, dialog.civitaiNamesHint)
        dialog.names_glow.start()

    def pick_overlay_colour(self):
        colour = QColorDialog.getColor(QColor(self.overlay.look["colour"]), self.settings_dialog, "Text color")
        if colour.isValid():
            self.change_overlay(colour=colour.name())

    def change_overlay(self, **look):
        self.overlay.set_look(**look)
        self.show_overlay()
        self.save_state()

    def show_overlay(self):
        dialog, look = self.settings_dialog, self.overlay.look
        dialog.overlayCheck.blockSignals(True)
        dialog.overlayCheck.setChecked(look["on"])
        dialog.overlayCheck.blockSignals(False)
        dialog.overlayPreview.setPixmap(overlay.preview(look))
        settings_choices.show(dialog.overlaySizeCombo, look["size"])
        for part in (dialog.overlayColourButton, dialog.overlaySizeCombo):
            part.setEnabled(look["on"])
        dialog.overlayDefaultButton.setEnabled(look != overlay.DEFAULT)

    def pick_dividers_colour(self):
        colour = QColorDialog.getColor(QColor(self.dividers.look["colour"]), self.settings_dialog, "Divider color")
        if colour.isValid():
            self.change_dividers(colour=colour.name())

    def change_dividers(self, **look):
        self.dividers.set_look(**look)
        self.show_dividers()
        self.gallery.fill_list()
        for page in (self.prompts, self.projects_page, self.storyboards, self.audio_page):
            page.fill()

    def show_dividers(self):
        dialog, look = self.settings_dialog, self.dividers.look
        dialog.dividersCheck.blockSignals(True)
        dialog.dividersCheck.setChecked(look["on"])
        dialog.dividersCheck.blockSignals(False)
        dialog.dividersPreview.setPixmap(dividers.preview(look, dialog.font()))
        dialog.dividersTextCombo.setCurrentIndex(dialog.dividersTextCombo.findData(look["text"]))
        dialog.dividersColourButton.setEnabled(look["on"])
        dialog.dividersTextCombo.setEnabled(look["on"])
        dialog.dividersBackgroundCombo.setCurrentIndex(dialog.dividersBackgroundCombo.findData(look["background"]))
        dialog.dividersBackgroundCombo.setEnabled(look["on"])
        dialog.dividersDefaultButton.setEnabled(look["on"] and look != dividers.DEFAULT | {"on": True})

    def pick_update_check(self, on):
        if on != self.check_updates_at_start:
            self.check_updates_at_start = on
            self.save_timer.start()

    def update_status(self, text):
        if self.settings_dialog is not None:
            self.settings_dialog.updatesStatusLabel.setText(text)

    @staticmethod
    def licenses_folder():
        """Where the installed program keeps the licence texts."""
        return Path(sys.executable).resolve().parent / "licenses"

    @staticmethod
    def make_room(dialog, text):
        """The fonts differ between computers: a window whose text would scroll gets taller, as far as the screen allows."""
        missing = math.ceil(text.document().size().height()) - text.viewport().height()
        if missing > 0:
            room = dialog.screen().availableGeometry().height() - 60  # its title bar and a little air
            dialog.resize(dialog.width(), min(dialog.height() + missing, room))

    def show_quality_info(self):
        """The information icon on the Quality & Motion tab. The text is in quality_info.ui."""
        if self.quality_dialog is None:
            self.quality_dialog = load_ui("quality_info.ui", self.ui)
            self.quality_dialog.closeButton.clicked.connect(self.quality_dialog.accept)
        self.quality_dialog.show()
        self.make_room(self.quality_dialog, self.quality_dialog.qualityInfoText)
        self.quality_dialog.raise_()

    def show_about(self):
        if self.about_dialog is None:
            self.about_dialog = dialog = load_ui("about.ui", self.ui)
            dialog.aboutVersionLabel.setText(f"Version {__version__}  ·  Free software")
            folder = self.licenses_folder()
            dialog.licensesButton.setVisible(folder.is_dir())
            dialog.licensesButton.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
            for button in (dialog.githubIconButton, dialog.supportIconButton):
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.clicked.connect(lambda _=False, b=button: QDesktopServices.openUrl(QUrl(b.property("url"))))
            dialog.closeButton.clicked.connect(dialog.accept)
        self.about_dialog.show()
        self.make_room(self.about_dialog, self.about_dialog.aboutText)
        self.about_dialog.raise_()
        self.about_dialog.activateWindow()

    # ----- every metadata tag
    def show_metadata(self, path):
        if not path:
            return
        if self.metadata_window is None:
            self.metadata_window = MetadataWindow(self.ui, self.meta_points, self)
            self.metadata_window.zoomed.connect(self.metadata_zoomed)
        self.metadata_window.show_file(path)

    def metadata_zoomed(self, points):
        self.meta_points = points
        set_text_size(self.ui.metadataView, points)
        self.save_timer.start()

    def file_menu(self, where):
        files = self.ui.fileList
        item = files.itemAt(where)
        if item is None:
            return
        menu = QMenu(files)
        mark = item.data(MARK_ROLE)
        if mark and mark[0] == "saved":
            menu.addAction("Open saved file", lambda: self.open_saved(item))
            menu.addAction("Show in folder", lambda: self.show_in_folder(mark[1]))
            menus.add_copy_path(menu, mark[1], text="Copy the saved file's path")
            menu.addAction("Show the saved file's metadata", lambda: self.show_metadata(mark[1]))
            menu.addSeparator()
        elif mark:
            menu.addAction("Why it wasn't saved", lambda: QMessageBox.warning(
                self.ui, "Kexvyn", f"{item.text()} was not saved:\n\n{mark[1]}"))
            menu.addSeparator()
        menus.add_copy_path(menu, file_of(item.data(PATH_ROLE)), text="Copy the original's path" if mark and mark[0] == "saved" else "Copy path")
        menu.addAction("Show the original's metadata" if mark and mark[0] == "saved" else "Show all metadata",
                       lambda: self.show_metadata(item.data(PATH_ROLE)))
        menus.open_menu(menu, files.viewport().mapToGlobal(where))

    def read_keep_tags(self, path):
        """Replace FFmpeg's short list in the Keep tab with ExifTool's full one, when it is there."""
        if exiftool.EXIFTOOL:
            self.keep_tasks = [task for task in self.keep_tasks if not task.isFinished()]
            task = Task(lambda: exiftool.read_all(path), self)
            task.path = path
            self.keep_tasks.append(task)
            task.done.connect(self.show_keep_tags)
            task.start()

    def show_keep_tags(self, task):
        if task is self.keep_tasks[-1] and task.path == self.current and task.result:
            self.show_tags(task.result)

    # ----- settings
    def show_active_layer(self, *_):
        """The layer whose route and handles the preview shows."""
        self.ui.preview.set_active("text" if self.ui.settingsTabs.currentWidget() is self.ui.textTab else "logo")

    def show_glow(self, strength):
        """After Edit in the Gallery: the Logo and Text tabs light up together with what they put on the file."""
        layers = self.ui.preview.layers()
        for name, glow in self.tab_glows.items():
            glow.show_strength(strength if name in layers else 0)

    def place_picked(self, layer, place):
        if layer != self.ui.preview.active:  # grabbing the text while the Logo tab is open, or the reverse
            self.ui.settingsTabs.setCurrentWidget(self.ui.textTab if layer == "text" else self.ui.logoTab)
        self.motions[layer].pick_place(place)

    def pick_color(self, key):
        title = "Text color" if key == "text_color" else "Box color"
        color = QColorDialog.getColor(QColor(self.colors[key]), self.ui, title)
        if color.isValid():
            self.colors[key] = color.name()
            self.refresh()

    def show_tags(self, text):
        self.ui.metadataView.setPlainText(text)

    def metadata(self):
        """Raises ValueError, with a message for the user, if something typed can't be used."""
        ui = self.ui
        mode = next((m for m, button in self.metadata_buttons.items() if button.isChecked()), "Keep")
        if mode != "Replace":
            return Metadata(mode)
        tags = tuple((name, edit.text().strip()) for name, edit in self.metadata_edits.items() if edit.text().strip())
        try:
            tags += parse_extra(ui.metaExtraEdit.toPlainText())
        except ValueError as exc:
            raise ValueError(f"Write each extra tag as name=value. This line can't be used:\n{exc}") from None
        own_date, date = ui.metaOwnDateCheck.isChecked(), ui.metaDateEdit.text().strip()
        if date and not own_date:
            try:
                date = parse_date(date)
            except ValueError:
                raise ValueError("Write the creation date like 2026-12-31 or 2026-12-31 18:30.") from None
        return Metadata(mode, tags, own_date, "" if own_date else date)

    def reset_colors(self):
        for name, slider in self.color_sliders.items():
            slider.setValue(int(getattr(Grade(), name)))

    def show_controls(self, s):
        """Make the Logo, Text and Color tabs match the settings."""
        ui = self.ui
        self.motions["logo"].show_state(s.use_logo)
        self.motions["text"].show_state(s.use_text)
        for widget in (*self.slot_buttons, ui.loadLogoButton, ui.sizeSlider, ui.opacitySlider):
            widget.setEnabled(s.use_logo)
        for widget in (ui.captionEdit, ui.textFontCombo, ui.textSizeSlider, ui.textBoxSizeSlider, ui.textPaddingSlider,
                       ui.textEffectCombo, ui.textShapeCombo, ui.textBendSlider, ui.textColorButton, ui.boxColorButton, ui.textOpacitySlider,
                       ui.boxOpacitySlider):
            widget.setEnabled(s.use_text)
        for widget in (ui.textEffectLengthLabel, ui.textEffectSlider, ui.textEffectValue):
            widget.setEnabled(s.use_text and s.text_effect != "none")
        ui.textEffectValue.setText(f"{s.text_effect_seconds:.1f} s")
        # the distance from the edge only matters on the position buttons, so it is greyed out otherwise
        self.show_edge_distance(ui.marginSlider, ui.marginLabel, ui.marginValue, s.use_logo, s.motion)
        self.show_edge_distance(ui.textMarginSlider, ui.textMarginLabel, ui.textMarginValue, s.use_text, s.text_motion)
        mode = next((m for m, button in self.metadata_buttons.items() if button.isChecked()), "Keep")
        ui.metadataStack.setCurrentIndex(MODES.index(mode))
        ui.metaDateEdit.setEnabled(not ui.metaOwnDateCheck.isChecked())
        ui.deleteLogoButton.setEnabled(s.use_logo and bool(self.logo_slots[self.logo_slot]))
        ui.undoLogoButton.setEnabled(s.use_logo and bool(self.logo_undo))
        for widget in (*self.color_sliders.values(), ui.resetColorsButton):
            widget.setEnabled(s.use_color)
        ui.brightnessValue.setText(f"{s.grade.brightness:+d}" if s.grade.brightness else "0")
        ui.contrastValue.setText(f"{s.grade.contrast}%")
        ui.saturationValue.setText(f"{s.grade.saturation}%")
        ui.warmthValue.setText(warmth_text(s.grade.warmth))
        ui.sizeValue.setText(f"{s.size_pct}% of width")
        ui.marginValue.setText(f"{s.margin_pct:.1f}%")
        ui.opacityValue.setText(f"{s.opacity}%")
        show_values(ui, s.text, s.text_margin_pct)
        for key, button in self.color_buttons.items():
            show_color(button, self.colors[key])

    @staticmethod
    def show_edge_distance(slider, label, value, on, motion):
        usable = on and motion.uses_edge_distance()
        for widget in (slider, label, value):
            widget.setEnabled(usable)
        hint = "" if usable or not on else "Works when the position buttons are used (not the centre, a dragged spot or Bounce)."
        for widget in (slider, label, value):
            widget.setToolTip(hint)

    def settings(self):
        ui = self.ui
        return video.Settings(
            use_logo=ui.useLogoCheck.isChecked(), logo=self.logo_file, logo_film=self.logo_film,
            logo_dims=(self.logo.width(), self.logo.height()),
            motion=self.motions["logo"].motion(),
            size_pct=ui.sizeSlider.value(),
            margin_pct=ui.marginSlider.value() / 10,  # the slider counts in tenths of a percent
            opacity=ui.opacitySlider.value(),
            use_color=ui.useColorCheck.isChecked(),
            grade=Grade(**{name: slider.value() for name, slider in self.color_sliders.items()}),
            use_text=ui.useTextCheck.isChecked(),
            text=TextStyle(
                caption=ui.captionEdit.toPlainText(), font=ui.textFontCombo.currentFont().family(),
                size_pct=ui.textSizeSlider.value() / 10, box_pct=ui.textBoxSizeSlider.value(),
                color=self.colors["text_color"], box_color=self.colors["box_color"],
                opacity=ui.textOpacitySlider.value(), box_opacity=ui.boxOpacitySlider.value(),
                padding_pct=ui.textPaddingSlider.value(), bend=ui.textBendSlider.value(),
                shape=SHAPES[max(0, ui.textShapeCombo.currentIndex())]),
            text_margin_pct=ui.textMarginSlider.value() / 10, text_motion=self.motions["text"].motion(),
            text_effect=ui.textEffectCombo.currentData(), text_effect_seconds=ui.textEffectSlider.value() / 10,
            volume=ui.volumeSlider.value(), mute=ui.muteCheck.isChecked(),
            # turned off on the Audio tab: kept there, but left out of the preview and the saved video
            # a merged video has the audio on the timeline, and not the Audio tab's
            blocks=self.audio_blocks if self.merging() else (),
            music=self.music_file if ui.musicOnCheck.isChecked() and not self.merging() else "",
            music_volume=ui.musicVolumeSlider.value(),
            music_start=ui.musicStartSlider.value() / 10,  # the sliders count in tenths of a second
            # all the way to the right means "to the end of the clip", for clips of any length
            music_length=0.0 if ui.musicLengthSlider.value() >= ui.musicLengthSlider.maximum()
            else ui.musicLengthSlider.value() / 10,
            crf=video.QUALITY[next((key for key, button in self.quality_buttons.items() if button.isChecked()), "High")],
            smooth=next((key for key, button in self.smooth_buttons.items() if button.isChecked()), "Off"),
            smooth_engine=video.ENGINES[ui.smoothEngineCombo.currentIndex()],
            smooth_model=ui.smoothModelCombo.currentData() or "", gpu=ui.smoothGpuCombo.currentData(),
            image=self.image_options(),
            suffix=ui.suffixEdit.text().strip(), outdir=ui.outputFolderEdit.text().strip())

    def fingerprint(self):
        """Everything a saved file depends on, to tell when the marks in the list stop being true."""
        order = [(self.key_of(item), self.span_of(item), item.data(SOUND_ROLE), item.checkState() == Qt.CheckState.Checked)
                 for item in self.items()]
        return repr((self.mode, self.page_state(), self.logo_slots, (order, self.audio_blocks) if self.merging() else None))

    def clear_marks(self):
        self.marks_with = None
        for item in self.items():
            if item.data(MARK_ROLE):
                item.setData(MARK_ROLE, None)
                item.setToolTip(item.data(PATH_ROLE))

    def image_options(self):
        ui = self.ui

        def chosen(name):
            return next(key for key, button in self.image_buttons[name].items() if button.isChecked())
        return images.ImageOptions(
            format=chosen("image_format"), quality=chosen("image_quality"), sharpen=chosen("image_sharpen"),
            fill=chosen("image_fill"), long_side=images.SIZES[ui.imageSizeCombo.currentIndex()],
            canvas=list(images.CANVASES)[ui.imageCanvasCombo.currentIndex()],
            drop_location=ui.dropLocationCheck.isChecked())

    def refresh(self, *_):
        self.save_timer.start()
        if self.marks_with is not None and self.worker is None and self.marks_with != self.fingerprint():
            self.clear_marks()
        s = self.settings()
        self.show_controls(s)
        self.show_merge(s)
        self.ui.preview.set_settings(s, self.logo)
        self.load_logo_film(s.logo_film if s.use_logo and self.mode != "image" else "")
        self.ui.volumeValue.setText("Removed" if s.mute else volume_text(s.volume))
        self.ui.smoothSampleButton.setEnabled(s.smooth != "Off" and bool(self.current) and self.sample is None
                                              and self.worker is None)
        rife = bool(video.RIFE) and s.smooth_engine != "FFmpeg"
        self.ui.smoothModelCombo.setEnabled(rife and self.ui.smoothModelCombo.count() > 1)
        self.ui.smoothGpuCombo.setEnabled(rife and self.ui.smoothGpuCombo.count() > 1)
        self.ui.volumeHint.setText(
            "Above 100%, a limiter keeps the sound from clipping. The preview can't play louder than 100%; "
            "you'll hear the boost in the finished video."
            if s.volume > 100 and not s.mute else "You can change this while the preview plays.")
        self.set_volume()
        self.show_music(s)
        if self.mode == "image":
            o = s.image
            self.ui.imageFormatHint.setText(FORMAT_HINTS[o.format] + (
                "" if o.format in ("PNG", "Same") else " ComfyUI prompts in PNG files are only kept when saving as PNG."))
            self.ui.imageQualityHint.setText(
                "PNG is always lossless, so Quality doesn't change it." if o.format == "PNG" else
                "<b>High:</b> looks the same as the original. <b>Balanced:</b> hard to tell apart, and clearly "
                "smaller. <b>Small file:</b> the smallest, with slightly softer fine detail." +
                (" PNG files saved as PNG stay lossless." if o.format == "Same" else ""))
            for button in self.image_buttons["image_fill"].values():
                button.setEnabled(o.canvas != "Original")
            self.ui.suffixExample.setText(
                f"Example:  photo.jpg  →  {images.output_path('photo.jpg', s).name}")
            if self.picture_shown != (o.canvas, o.fill, o.long_side) and not self.picture.isNull():
                self.show_picture()
        else:
            self.ui.suffixExample.setText(
                f"Example:  filename.mp4  →  {video.output_path('filename.mp4', s).name}")

    def show_page(self, page, button=None):
        if page is not self.ui.videoPage:
            self.stop_playback()
        elif button is not None:
            self.set_mode("image" if button is self.ui.imagesPageButton else self.video_kind)
        self.ui.pages.setCurrentWidget(page)
        if page is self.ui.galleryPage:
            self.gallery.shown()
        if page is self.feed.ui:
            self.feed.shown()
        if page is self.projects_page.ui:
            self.projects_page.shown()
        else:
            self.projects_page.save_notes()
        if page is self.storyboards.ui:
            self.storyboards.shown()
        else:
            self.storyboards.save_notes()
        if page is self.prompts.ui:
            self.prompts.shown()
        else:
            self.prompts.save_now()
        if page is self.audio_page.ui:
            self.audio_page.shown()
        else:
            self.audio_page.save_notes()
            self.audio_page.stop()  # no sound from a page that isn't seen
        if page is self.notes.ui:
            self.notes.shown()
        else:
            self.notes.save_note()  # typing not saved yet is kept when the page is left

    def set_mode(self, mode):
        """Video (Single / Batch or Merge / Edit) or Images: one page with the same controls. Video and Images
        each have their own settings and list; Single / Batch and Merge / Edit share the Video page's."""
        ui = self.ui
        if mode == self.mode:
            return
        if self.worker is not None or self.sample is not None:  # the list must not change while saving
            getattr(ui, MODE_BUTTONS[self.mode]).setChecked(True)
            ui.saveEachButton.setChecked(self.mode != "merge")
            ui.mergeIntoOneButton.setChecked(self.mode == "merge")
            return
        self.stop_playback()
        if mode != "image":
            self.video_kind = mode
        if page_of(mode) == page_of(self.mode):  # Single / Batch <-> Merge / Edit: the same list stays
            self.mode = mode
            self.show_mode()
            self.progress.clear()  # "Project saved" and the like are about the other one
            if self.merging():
                self.probe_clips()
                self.load_frames()
            ui.fileList.viewport().update()  # the numbers in front of the names come or go
            self.show_logo()  # it refreshes
            return
        page = page_of(self.mode)
        self.page_data[page] = self.page_state()
        self.page_files[page] = ([(item.data(PATH_ROLE), item.checkState(), item.data(MARK_ROLE),
                                   item.toolTip(), self.key_of(item), item.data(SPAN_ROLE), item.data(SOUND_ROLE))
                                  for item in self.items()],
                                 ui.fileList.currentRow(), self.marks_with)
        if page == "video":
            self.video_cuts = self.merge_cuts  # with those between pieces, which page_state() leaves out
        self.mode = mode
        self.set_space_key()
        if self.page_data.get(page_of(mode)):
            self.apply_page_state(self.page_data[page_of(mode)])
        if mode != "image":
            self.merge_cuts = self.video_cuts
        # the first time, the Image page starts from the Video page's settings
        self.show_mode()
        ui.fileList.blockSignals(True)
        ui.fileList.clear()
        files, row, marks_with = self.page_files[page_of(mode)]
        for path, ticked, mark, tip, key, span, sound in files:
            item = self.new_row(path, key, sound)
            ui.fileList.addItem(item)
            if span:
                self.set_span(item, *span)
            item.setCheckState(ticked)
            if mark:
                item.setData(MARK_ROLE, mark)
                item.setToolTip(tip)
        self.marks_with = marks_with
        ui.fileList.setCurrentRow(row)
        ui.fileList.blockSignals(False)
        self.select_video(ui.fileList.currentItem())
        if self.merging():
            self.probe_clips()
            self.load_frames()
        self.progress.clear()
        self.show_logo()  # its slot may differ, and it refreshes

    def show_mode(self):
        """The controls and words for the page in use."""
        ui, pictures = self.ui, self.mode == "image"
        tabs = ui.settingsTabs
        for tab, shown in ((ui.audioTab, not pictures), (ui.motionTab, not pictures), (ui.imageTab, pictures)):
            tabs.setTabVisible(tabs.indexOf(tab), shown)
        if not tabs.isTabVisible(tabs.currentIndex()):
            tabs.setCurrentWidget(ui.logoTab)
        if pictures:  # a picture can't move
            for motion in self.motions.values():
                motion.set_move("Still")
        for name in ("movePicker", "moveHint", "textMovePicker", "textMoveHint", "textEffectPicker",
                     "previewButton", "previewTimeLabel"):
            getattr(ui, name).setVisible(not pictures)
        ui.dropLocationCheck.setVisible(pictures)
        self.fill_presets()  # Single / Batch and Merge / Edit share theirs, and the Image page has its own
        self.show_merge_mode()
        wanted = {(name, prop): text for name, prop, text in {"image": IMAGE_TEXTS, "merge": MERGE_TEXTS}.get(self.mode, ())}
        for name, prop, _text in IMAGE_TEXTS + MERGE_TEXTS:
            widget = getattr(ui, name)
            if (name, prop) not in self.video_texts:
                self.video_texts[(name, prop)] = widget.property(prop)
            widget.setProperty(prop, wanted.get((name, prop), self.video_texts[(name, prop)]))
        ui.imagesPageButton.setChecked(pictures)
        ui.videoPageButton.setChecked(not pictures)
        for button, kind in ((ui.saveEachButton, "video"), (ui.mergeIntoOneButton, "merge")):
            button.setVisible(not pictures)
            button.setChecked(self.mode == kind)
        self.remove_buttons.set_hint(IMAGE_HINT if pictures else MERGE_HINT if self.mode == "merge" else VIDEO_HINT)

    # ----- presets: named sets of the page's settings. The Video page and the Image page each have their own
    def page_presets(self):
        """The presets of the page in use."""
        return self.image_presets if self.mode == "image" else self.presets

    def chosen_preset(self):
        """The name of the preset picked last on the page in use, or ""."""
        return self.image_preset_name if self.mode == "image" else self.preset_name

    def choose_preset(self, name):
        if self.mode == "image":
            self.image_preset_name = name
        else:
            self.preset_name = name

    def fill_presets(self):
        """The Preset dropdown: the presets, then what can be done with them."""
        combo, saved, chosen = self.preset_combo, self.page_presets(), self.chosen_preset()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(chosen or "Preset…", "")  # shown when closed
        for preset in saved:
            combo.addItem(preset["name"], ("pick", preset["name"]))
        if saved:
            combo.insertSeparator(combo.count())
        combo.addItem("Save current settings as new preset…", ("new", ""))
        if chosen:
            for action, words in (("update", "Update “{}” with the current settings"), ("rename", "Rename “{}”…"),
                                  ("gallery", "Quick-Clip adds “{}” clips to the Gallery"), ("delete", "Delete “{}”…")):
                if action == "gallery" and self.mode == "image":
                    continue  # Quick-Clip is for clips
                combo.addItem(words.format(chosen), (action, chosen))
                if action == "gallery":
                    combo.setItemData(combo.count() - 1, Qt.CheckState.Checked if presets.find(
                        saved, chosen)["gallery"] else Qt.CheckState.Unchecked,
                        Qt.ItemDataRole.CheckStateRole)
        combo.setItemData(0, "Your presets: pick one to fill in every tab", Qt.ItemDataRole.ToolTipRole)
        combo.setCurrentIndex(0)
        # the first row only names the shown preset; the list itself starts below it
        combo.view().setRowHidden(0, True)
        combo.blockSignals(False)

    def preset_picked(self, index):
        picked = self.preset_combo.itemData(index)
        if not picked:
            return
        action, name = picked
        preset = presets.find(self.page_presets(), name)
        if action == "pick":
            self.use_preset(preset)
        elif action == "new":
            self.new_preset()
        elif action == "update" and preset:
            answer = QMessageBox.question(self.ui, "Update preset",
                                          f"Save the current settings in “{preset['name']}”? Its old settings are replaced.")
            if answer == QMessageBox.StandardButton.Yes:
                preset["settings"] = self.preset_settings()
                self.ui.statusLabel.setText(f"Preset “{preset['name']}” updated")
        elif action == "rename" and preset:
            self.rename_preset(preset)
        elif action == "gallery" and preset:
            preset["gallery"] = not preset["gallery"]
        elif action == "delete" and preset:
            answer = QMessageBox.question(self.ui, "Delete preset",
                                          f"Delete the preset “{preset['name']}”? The settings on the page stay as they are.")
            if answer == QMessageBox.StandardButton.Yes:
                self.page_presets().remove(preset)
                self.choose_preset("")
        self.fill_presets()
        self.save_timer.start()

    def preset_settings(self):
        return presets.from_page(self.page_state(), self.logo_slots[self.logo_slot], self.mode == "image")

    def ask_preset_name(self, title, text, keep=None):
        """A name typed by the user, checked; "" when cancelled."""
        name = text
        while True:
            name, ok = QInputDialog.getText(self.ui, title, "Name:", text=name)
            if not ok:
                return ""
            problem = presets.check_name(self.page_presets(), name, keep)
            if not problem:
                return name.strip()
            QMessageBox.warning(self.ui, title, problem)

    def new_preset(self):
        name = self.ask_preset_name("New preset", "")
        if name:
            self.page_presets().append({"name": name, "settings": self.preset_settings(), "gallery": False})
            self.choose_preset(name)
            self.ui.statusLabel.setText(f"Saved the settings as the preset “{name}”")

    def rename_preset(self, preset):
        name = self.ask_preset_name("Rename preset", preset["name"], keep=preset)
        if name:
            preset["name"] = name
            self.choose_preset(name)

    def use_preset(self, preset):
        """Set the page from a preset. A setting it doesn't hold stays as it is."""
        if preset is None:
            return
        self.set_from_preset(preset)
        self.choose_preset(preset["name"])
        self.ui.statusLabel.setText(f"Using the preset “{preset['name']}”")

    def set_from_preset(self, preset):
        settings = preset["settings"]
        self.apply_page_state(settings)
        logo = settings.get("logo_path")
        if isinstance(logo, str) and logo:
            if logo in self.logo_slots:
                self.logo_slot = self.logo_slots.index(logo)
            else:  # into an empty slot when there is one, so no logo of the user's is pushed out
                empty = next((index for index, path in enumerate(self.logo_slots) if not path), None)
                if empty is not None:
                    self.logo_slot = empty
                self.set_logo(logo)
        self.show_logo()

    def preset_changes(self):
        """What is set differently on the page than in the preset chosen there; see presets.changes()."""
        preset, ui = presets.find(self.page_presets(), self.chosen_preset()), self.ui
        if preset is None:
            return []
        settings, unused = dict(preset["settings"]), set()
        if self.merging():  # it asks where to save, and has its own audio on the timeline
            unused |= {"folder", "music", "music_on", "music_volume", "music_start", "music_length"}
        if ui.mergeCrossfadeCheck.isHidden():
            unused.add("merge_crossfade")
        # these two sliders end where the clip does: a short clip doesn't count as a change
        start, length = settings.get("music_start"), settings.get("music_length")
        if type(start) is int:
            settings["music_start"] = min(start, ui.musicStartSlider.maximum())
        if type(length) is int and length >= ui.musicLengthSlider.maximum():
            settings["music_length"] = 0
        return presets.changes(settings, self.preset_settings(), unused)

    def go_on_with_changes(self):
        """Start and Merge: when settings differ from the chosen preset, show which. False when the user cancels."""
        changed = self.preset_changes()
        if not changed:
            return True
        dialog = load_ui("preset_changed.ui", self.ui)
        dialog.questionLabel.setText(f"{len(changed)} setting{'s differ' if len(changed) != 1 else ' differs'} from the preset")
        dialog.presetLabel.setText(self.chosen_preset())
        grid = dialog.changesInside.layout()
        for row, (tab, name, old, new) in enumerate([("", "Setting", "Preset", "Now"), *changed]):
            for column, text in enumerate((f"{tab}: {name}" if tab else name, old, new)):
                label = QLabel(dialog.changesInside)
                label.setTextFormat(Qt.TextFormat.PlainText)
                line = " ".join(text.split())  # a text box can have several lines
                label.setText(label.fontMetrics().elidedText(line, Qt.TextElideMode.ElideMiddle, 190))
                label.setToolTip(text if label.text() != text else "")
                label.setProperty("muted", not tab or column == 1)
                grid.addWidget(label, row, column)
        grid.setRowStretch(len(changed) + 1, 1)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        dialog.changesArea.setMinimumHeight(min(320, grid.sizeHint().height() + 4))  # more than that scrolls
        dialog.continueButton.clicked.connect(dialog.accept)
        dialog.cancelButton.clicked.connect(dialog.reject)
        dialog.adjustSize()
        go_on = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        return go_on

    # ----- Quick-Clip: clips from the Feed or the Gallery saved with a preset, without changing the Video page
    def quick_clip_menu(self, paths, button):
        menu = QMenu(button)
        self.fill_quick_clip_menu(menu, paths, button.window())
        self.show_menu(menu, button.mapToGlobal(QPoint(0, button.height())))

    def fill_quick_clip_menu(self, menu, paths, window, item=None):
        """Put the presets in this menu: the button's own, or the one inside a right-click menu. item: see quick_clip."""
        for preset in self.presets:
            menu.addAction(preset["name"], lambda preset=preset: self.quick_clip(paths, preset, window, item))
        if not self.presets:
            menu.addAction("Make a preset on the Video page first").setEnabled(False)
            menu.addAction("Go to the Video page", self.go_to_video_page)

    def go_to_video_page(self):
        self.show_main()  # it may not be shown: only the viewer was opened
        for viewer in list(self.feed.viewers):
            if not viewer.close():  # out of the way
                return  # Cancel, because of unsaved changes
        self.ui.videoPageButton.click()
        self.come_forward()

    def preset_export_settings(self, preset):
        """The settings a preset saves with, read by setting the page from it for a moment and then back.
        Returns (settings, "") or (None, what is wrong)."""
        ui = self.ui
        before, caption = self.page_state(), ui.captionEdit.toPlainText()
        slots, slot, undo, name = list(self.logo_slots), self.logo_slot, list(self.logo_undo), self.preset_name
        try:
            self.set_from_preset(preset)
            settings = self.settings()
            if settings.use_logo and not settings.logo:
                return None, f"The logo of “{preset['name']}” was not found. Pick the preset on the Video page and load its logo again."
            if settings.use_text and not video.has_text(settings):
                return None, f"“{preset['name']}” adds a text box without any text. Pick it on the Video page and type some."
            try:
                return replace(settings, metadata=self.metadata()), ""
            except ValueError as exc:
                return None, str(exc)
        finally:
            self.apply_page_state(before)
            ui.captionEdit.setPlainText(caption)  # an empty one is not set from saved settings
            self.logo_slots, self.logo_slot, self.logo_undo, self.preset_name = slots, slot, undo, name
            self.show_logo()

    def ask_quick_clip_target(self, clips, settings, window):
        """Where Quick-Clip saves: {clip: file} for one clip, whose name can be changed, {clip: folder} for several,
        and {} when it was cancelled. It starts in the preset's folder, or else beside the clip."""
        first = Path(clips[0])
        item = self.gallery_item_of(clips[0])
        start = first.parent
        if settings.outdir and Path(settings.outdir).is_absolute():
            start = Path(settings.outdir)
        elif item and len(clips) == 1:
            start = Path(*item, VERSIONS)  # shown with the item in the Gallery
        new = not start.is_dir()
        try:
            start.mkdir(parents=True, exist_ok=True)
        except OSError:  # a drive that isn't there, for example
            start, new = first.parent, False
        found = {}
        if len(clips) > 1:
            folder = QFileDialog.getExistingDirectory(window, f"Save {len(clips)} clips in", str(start))
            found = dict.fromkeys(clips, folder) if folder else {}
        else:
            name = free_path(start, video.output_path(first, settings).name)
            typed, _kind = QFileDialog.getSaveFileName(window, "Save the clip as", str(name), "MP4 video (*.mp4)")
            if typed:
                target = Path(typed)
                if target.suffix.lower() != ".mp4":
                    target = free_path(target.parent, target.name + ".mp4")
                found = {clips[0]: target}
        if new and not any(start.iterdir()) and not found:
            start.rmdir()  # made for the window only
        return found

    def quick_clip(self, paths, preset, window=None, item=None):
        """item: (gallery folder, item id) when it is started on the Gallery page. The new clip becomes a version of it."""
        feed, window = self.feed, window or self.feed.ui
        clips = [path for path in paths if is_video(path)]
        if self.quick is not None:
            QMessageBox.information(window, "Quick-Clip", "A Quick-Clip is still being saved. Try again when it's done.")
            return
        if not video.FFMPEG:
            QMessageBox.critical(window, "Quick-Clip", "FFmpeg was not found. Install it, then restart Kexvyn.")
            return
        settings, problem = self.preset_export_settings(preset)
        if problem:
            QMessageBox.information(window, "Quick-Clip", problem)
            return
        if item:
            self.from_gallery[os.path.normcase(os.path.abspath(clips[0]))] = item
        where = self.ask_quick_clip_target(clips, settings, window) if clips else {}
        if not where:
            return
        target = where[clips[0]]
        if len(clips) == 1 and same_file(target, clips[0]):
            QMessageBox.information(window, "Quick-Clip", "That is the clip itself. Choose another name, so the "
                                                          "original is kept.")
            return
        worker = ExportThread(clips, clips, settings, self, **({"targets": where} if len(clips) == 1 else
                                                              {"folders": where}))
        saved, failed = [], []
        self.quick_page = self.gallery if item else self.feed
        self.quick = (worker, preset["name"], saved, failed, len(paths) - len(clips), preset["gallery"])
        worker.progress.connect(lambda fraction: self.quick_clip_progress(preset["name"], round(fraction * 100)))
        worker.saved.connect(lambda source, made: self.quick_clip_saved(source, made, saved))
        worker.failed.connect(lambda path, reason: failed.append(f"{Path(path).name}: {reason}"))
        worker.finished.connect(self.quick_clip_done)
        self.quick_clip_progress(preset["name"], 0)
        worker.start()

    def quick_clip_progress(self, name, percent):
        self.quick_page.say(f"Quick-Clip with “{name}”: {percent}%", busy=True, percent=percent)
        for viewer in self.feed.viewers:
            viewer.quick_said(f"{percent}%")

    def quick_clip_saved(self, source, made, saved):
        saved.append(made)
        belongs = self.gallery_item_of(source)
        if belongs:
            try:
                Gallery(belongs[0]).add_edit(belongs[1], made)
            except (OSError, ValueError):
                pass  # the saved file is fine; only the note in the gallery is missing

    def quick_clip_done(self):
        worker, name, saved, failed, skipped, to_gallery = self.quick
        self.quick = None
        worker.deleteLater()
        words = f"{len(saved)} {'clip' if len(saved) == 1 else 'clips'} saved with “{name}”"
        if worker.cancelled:
            words = f"Quick-Clip stopped: {words}"
        if skipped:
            words += f". {skipped} {'picture was' if skipped == 1 else 'pictures were'} left out: Quick-Clip is for clips"
        self.quick_page.say(words)
        for viewer in self.feed.viewers:
            viewer.quick_said(SAVED if saved and not failed and not worker.cancelled else "")
        if not worker.cancelled:
            self.job_done(saved[-1] if saved else "")
        if any(self.gallery_item_of(path) for path in worker.files):
            self.gallery.refresh()  # the new versions' badges
        if failed:
            QMessageBox.warning(over(self.quick_page.ui), "Quick-Clip", "Some clips were not saved:\n\n" + "\n\n".join(failed))
        if saved and to_gallery and not worker.cancelled:
            self.gallery.add(saved)

    def explain_extra_tags(self):
        """The ? next to Extra tags: the help, shown at once below it."""
        button = self.ui.metaExtraHelpButton
        QToolTip.showText(button.mapToGlobal(QPoint(0, button.height() + 4)), EXTRA_TAGS_HELP, button)

    def noun(self, plural=False):
        word = {"image": "image", "merge": "clip"}.get(self.mode, "video")
        return word + "s" if plural else word

    sheet_over = ()  # what the Settings bar on the Metadata page keeps its place by, once it is there

    def eventFilter(self, watched, event):
        if watched in self.sheet_over:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Move):
                self.place_prompt_sheet()
            return False
        if watched is self.ui and event.type() == QEvent.Type.Show:
            QTimer.singleShot(0, self.fit_timeline)  # the sizes are known once it is shown
        if watched is self.ui and event.type() == QEvent.Type.Close:
            # the open viewers close with Kexvyn, or it would go on without its own window
            if not self.projects.may_close() or not all(viewer.close() for viewer in list(self.feed.viewers)):
                event.ignore()  # Cancel, because of unsaved changes
                return True
            self.storyboards.close_windows()
            self.feed.close_compares()
        if watched is self.left_panel:
            if event.type() == QEvent.Type.Resize:
                self.fit_clip_list()
            return False
        if watched is self.control_bar:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):  # also when a button comes or goes
                self.fit_control_bar()
            return False
        if watched in (self.split_handle, self.notes_handle):
            if event.type() == QEvent.Type.Paint:
                self.paint_grip(watched)
                return True
            if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
                watched.update()
            return False
        if watched is self.ui.fileList and event.type() == QEvent.Type.KeyPress:
            if (self.merging() and event.modifiers() == Qt.KeyboardModifier.AltModifier
                    and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down)):
                self.move_video(-1 if event.key() == Qt.Key.Key_Up else 1)
                return True
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.ui.fileList.currentRow() >= 0:
                self.remove_video(self.ui.fileList.currentRow(), undoable=self.merging())
                return True
            return False
        if watched in self.page_buttons and event.type() in (
                QEvent.Type.DragEnter, QEvent.Type.DragLeave, QEvent.Type.Drop):
            return self.drag_on_page_button(watched, event)
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.Drop):
            if (event.mimeData().hasFormat(GALLERY_DRAG)
                    and self.ui.pages.currentWidget() is self.ui.galleryPage):
                return False  # dragged from the Gallery and let go on it again: nothing to add
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths:
                event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
                event.accept()
                if event.type() == QEvent.Type.Drop:
                    self.drop(paths)
                return True
            if self.ui.pages.currentWidget() is self.ui.metadataPage and browser_drag.from_browser(event.mimeData()):
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()
                if event.type() == QEvent.Type.Drop:
                    self.drop_from_browser(event.mimeData())
                return True
        return False

    def drop_from_browser(self, data):
        """A picture from a browser, on the Metadata page."""
        why = "Your browser only gave its address, not the picture itself."
        try:
            path = browser_drag.save(data, self.temp.name)
        except OSError as exc:
            path, why = None, str(exc)
        if path:
            self.read_prompts(path)
        else:  # not inside the drop itself: the window would freeze the browser
            QTimer.singleShot(0, self, lambda: QMessageBox.information(
                self.ui, "Kexvyn", f"This picture could not be read from the drag.\n\n{why}\n\nSave the picture first, with the "
                "website's download button if it has one, and drag the file here."))

    def drag_on_page_button(self, button, event):
        """A file held over a page button opens that page after a moment; let go on it and it opens at once,
        and the files are dropped on that page."""
        if event.type() == QEvent.Type.DragLeave:
            self.drag_timer.stop()
            self.drag_over = None
            return True
        if not any(url.isLocalFile() for url in event.mimeData().urls()):
            return False
        event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
        event.accept()
        if event.type() == QEvent.Type.DragEnter:
            self.drag_over = button
            self.drag_timer.start()
            return True
        self.drag_timer.stop()  # let go on the button
        self.drag_over = None
        if not button.isChecked():
            button.click()
        if not (event.mimeData().hasFormat(GALLERY_DRAG) and self.ui.pages.currentWidget() is self.ui.galleryPage):
            self.drop([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])
        return True

    def drop(self, paths):
        ui = self.ui
        if ui.pages.currentWidget() is ui.metadataPage:
            self.read_prompts(paths[0])
        elif ui.pages.currentWidget() is self.notes.ui:
            # not inside the drop itself: copying could freeze the program the files came from
            QTimer.singleShot(0, lambda: self.notes.add_files(paths))
        elif ui.pages.currentWidget() is self.prompts.ui:
            QTimer.singleShot(0, lambda: self.prompts.add_files(paths))  # as above
        elif ui.pages.currentWidget() is self.audio_page.ui:
            QTimer.singleShot(0, lambda: self.audio_page.add_files(paths))  # as above
        elif ui.pages.currentWidget() is ui.galleryPage:
            # not inside the drop itself: the dialog would freeze the program the files came from
            QTimer.singleShot(0, lambda: self.gallery.add(paths))
        elif ui.pages.currentWidget() is ui.videoPage and self.mode == "image":
            self.add_paths([path for path in self.with_folders(paths) if images.is_image(path)])
        elif ui.pages.currentWidget() is ui.videoPage:
            found = self.with_folders(paths)
            self.add_paths([path for path in found if path.lower().endswith(video.VIDEO_EXTS)])
            if self.merging():
                sounds = [path for path in paths if path.lower().endswith(MUSIC_TYPES)]
                if sounds:  # not inside the drop itself, as a file that can't be read is told
                    QTimer.singleShot(0, ui, lambda: self.add_audio(sounds))
            pictures = [path for path in found if images.is_image(path)]
            if pictures:  # not inside the drop itself: the window would freeze the program the files came from
                QTimer.singleShot(0, ui, lambda: self.ask_about_pictures(pictures))  # not after the window closed

    def ask_about_pictures(self, pictures):
        """Pictures dropped on the Video page: a logo (in which slot), or pictures for the Image page?"""
        ui = self.ui
        dialog = load_ui("picture_drop.ui", ui)
        first = images.read(pictures[0])
        if not first.isNull():
            ratio = dialog.devicePixelRatioF()
            small = QPixmap.fromImage(first.scaled(round(88 * ratio), round(88 * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))
            small.setDevicePixelRatio(ratio)
            dialog.pictureLabel.setPixmap(small)
        name = Path(pictures[0]).name
        if len(pictures) == 1:
            dialog.nameLabel.setText(name)
        else:
            dialog.questionLabel.setText("What are these pictures for?")
            dialog.nameLabel.setText(f"{len(pictures)} pictures, starting with {name}")
            dialog.slotHint.setText(dialog.slotHint.text() + " Only the first picture becomes the logo.")
        choice = []

        def choose(what):
            choice.append(what)
            dialog.accept()
        for index, mine in enumerate(self.slot_buttons):
            button = getattr(dialog, f"slot{index + 1}Button")
            button.setIcon(mine.icon())
            button.setText(mine.text())
            button.setToolTip(f"Slot {index + 1}: " + ("empty" if not self.logo_slots[index] else mine.toolTip()))
            button.clicked.connect(lambda _=False, i=index: choose(i))
        dialog.imagesButton.clicked.connect(lambda: choose("images"))
        dialog.cancelButton.clicked.connect(dialog.reject)
        if self.worker is not None or self.sample is not None:  # the lists must not change while saving
            dialog.imagesButton.setEnabled(False)
            dialog.imagesButton.setToolTip("Wait until saving has finished")
        dialog.adjustSize()
        dialog.exec()
        dialog.deleteLater()
        if not choice:
            return
        if choice[0] == "images":
            self.show_page(ui.videoPage, ui.imagesPageButton)
            self.add_paths(pictures, select=False)
            ui.fileList.setCurrentItem(self.item_of(pictures[0]))
        else:
            self.logo_slot = choice[0]
            self.use_logo_file(pictures[0])
            if self.logo_slots[self.logo_slot] == pictures[0]:
                ui.useLogoCheck.setChecked(True)
            ui.settingsTabs.setCurrentWidget(ui.logoTab)
            self.show_logo()

    @staticmethod
    def with_folders(paths):
        """Dropped files, with a dropped folder replaced by the files in it (not its subfolders), by name."""
        found = []
        for path in paths:
            if Path(path).is_dir():
                found += sorted((str(child) for child in Path(path).iterdir() if child.is_file()), key=str.casefold)
            else:
                found.append(path)
        return found

    # ----- Metadata page
    def browse_prompt_file(self):
        path, _ = QFileDialog.getOpenFileName(self.ui, "Choose a video or image", "",
                                              f"Videos and images ({VIDEO_TYPES} {IMAGE_TYPES})")
        if path:
            self.read_prompts(path)

    def read_prompts(self, path):
        ui = self.ui
        ui.promptFileLabel.setText(Path(path).name)
        ui.promptFileLabel.setToolTip(path)
        for view in (ui.positiveView, ui.negativeView, ui.promptSettingsView):
            view.setPlainText("Reading…")
        self.prompt_values = {"positive": "", "negative": ""}
        show_settings(ui.promptSettingsView, [])
        ui.promptSettingsView.setPlainText("Reading…")
        self.prompt_sheet.show_rows([], "Reading…")
        self.place_prompt_sheet()
        self.enable_prompt_copies()
        self.prompt_path = path
        ui.saveToGalleryButton.setEnabled(True)
        ui.promptMetadataButton.setEnabled(True)
        thread = Task(lambda: comfy.read(path), self)
        self.prompt_threads.append(thread)
        # connected to a method of this object, not a lambda: Qt then calls it in the window's own thread
        thread.done.connect(self.show_prompts)
        thread.start()

    def show_prompts(self, thread):
        assert QThread.currentThread() is self.thread()
        if thread is self.prompt_threads[-1]:  # otherwise another file was chosen meanwhile
            positive, negative, rows = thread.result or ("", "", [])
            problem = f"This file could not be read.\n\n{thread.error}" if thread.error else ""
            self.prompt_values = {"positive": positive or "", "negative": negative or ""}
            self.ui.positiveView.setPlainText(positive or problem or "No positive prompt was found in this file.")
            self.ui.negativeView.setPlainText(negative or problem or "No negative prompt was found in this file.")
            nothing = problem or "No settings were found in this file."
            show_settings(self.ui.promptSettingsView, rows)
            if not rows:
                self.ui.promptSettingsView.setPlainText(nothing)
            self.prompt_sheet.show_rows(rows, nothing)
            self.place_prompt_sheet()
            self.enable_prompt_copies()
            self.find_prompts()

    # ----- find
    # ----- searching: the button in the top row, and Ctrl+F, search the page that is shown
    def find_bar(self):
        """The find bar of the page shown, or None."""
        page = self.ui.pages.currentWidget()
        return {self.ui.metadataPage: self.prompt_find, self.ui.galleryPage: self.gallery.find,
                self.projects_page.ui: self.projects_page.find,
                self.storyboards.ui: self.storyboards.find,
                self.prompts.ui: self.prompts.search_bar,
                self.feed.ui: self.feed.search_bar}.get(page)

    def search_field(self):
        """The search field above the list of the page shown, or None."""
        page = self.ui.pages.currentWidget()
        return {self.notes.ui: self.notes.ui.notesSearchEdit,
                self.audio_page.ui: self.audio_page.ui.audioSearchEdit}.get(page)

    def open_find(self):
        bar, field = self.find_bar(), self.search_field()
        if bar:
            bar.open()
        elif field:
            field.setFocus()
            field.selectAll()

    def search_clicked(self, pressed):
        bar = self.find_bar()
        if bar and not pressed:  # it was open
            bar.close()
        else:
            self.open_find()
        self.show_search_button()

    def close_searches(self):
        """Another page is shown: a find bar left open closes. Its words are there when it is opened again."""
        self.prompt_find.close()
        self.gallery.find.close()
        self.projects_page.find.close()
        self.storyboards.find.close()
        self.prompts.search_bar.close()
        self.feed.search_bar.close()
        self.show_search_button()
        self.show_gallery_tools()

    def fit_to_fonts(self):
        """Fonts are wider on some computers (Linux). There the top row's buttons and the size buttons get less
        space beside their text, as far as needed for the window to still fit 1100 pixels, and the Gallery's list gets
        wide enough for the row above it."""
        ui = self.ui
        buttons = [getattr(ui, name) for name in (*PAGE_BUTTONS.values(), "galleryAddButton", "galleryModelsButton")]
        gallery_sizes = [ui.gallerySmallButton, ui.galleryMediumButton, ui.galleryLargeButton]
        size_buttons = gallery_sizes + [getattr(self.feed.ui, name) for name in ("feedSmallButton", "feedMediumButton",
                                                                                 "feedLargeButton")]
        parts = ui.findChildren(QWidget)
        for part in (ui, *parts):  # sizes are only right once the style is applied
            part.ensurePolished()

        def fit_gallery_list():
            """Wide enough for the row above it."""
            sizes = (ui.gallerySortCombo, *gallery_sizes)
            margins = ui.galleryListLayout.contentsMargins()
            row = sum(part.sizeHint().width() for part in sizes) + ui.galleryCountLabel.minimumWidth()
            row += ui.gallerySizeSlider.minimumWidth() + ui.gallerySpacingSlider.minimumWidth()
            row += ui.gallerySizeButtons.spacing() * (len(sizes) + 3)  # the empty space is one more part
            ui.galleryListCard.setMinimumWidth(max(300, row + margins.left() + margins.right()))

        def smallest_width():
            """While the window is hidden, Qt doesn't tell the window when a part inside it gets a new size. So every
            layout is worked out again here, from the innermost out to the window."""
            for part in reversed(parts):  # the list has each part before the parts inside it
                if part.layout() is not None and not part.isWindow():
                    part.layout().invalidate()
                    part.layout().activate()
            ui.layout().invalidate()
            return ui.minimumSizeHint().width()

        # The tabs are as high on every tab. Without this, the tabs that can scroll shrink a little in a small window,
        # and the file list above them changes height from tab to tab
        for tab in ui.settingsTabs.findChildren(TabScroll):
            tab.updateGeometry()  # Qt still has the height from before the style
        self.tabs_height = ui.settingsTabs.sizeHint().height()
        ui.settingsTabs.setMinimumHeight(self.tabs_height)
        fit_gallery_list()
        for padding in (5, 3, 1):
            if smallest_width() <= 1100:
                break
            for button in (*buttons, *size_buttons):
                button.setStyleSheet(f"padding-left: {padding}px; padding-right: {padding}px;")
            fit_gallery_list()
        smallest_width()
        ui.layout().activate()  # the window gets its new smallest size, before its saved size is put back

    def fit_page_buttons(self):
        """The page buttons are 96 pixels wide when there is room, and narrow down to their text when there isn't:
        in a small window the Gallery's controls share the top row with them."""
        for name in PAGE_BUTTONS.values():
            button = getattr(self.ui, name)
            button.setMinimumWidth(0)
            button.setMaximumWidth(max(96, button.sizeHint().width()))
            policy = button.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
            policy.setHorizontalStretch(1)  # they are filled up before the empty space beside them
            button.setSizePolicy(policy)

    def show_gallery_tools(self):
        """The top row's folder dropdown, Add and Models are the Gallery's: only shown with it. On the other pages
        their room stays empty, so the page buttons are the same size on every page."""
        on = self.ui.pages.currentWidget() is self.ui.galleryPage
        for part in (self.ui.galleryFolderCombo, self.ui.galleryAddButton, self.ui.galleryModelsButton):
            policy = part.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            part.setSizePolicy(policy)
            part.setVisible(on)

    def show_search_button(self):
        """Grey on a page without a search, and pressed while the page's find bar is open."""
        bar = self.find_bar()
        self.ui.topSearchButton.setEnabled(bool(bar or self.search_field()))
        self.ui.topSearchButton.setChecked(bool(bar) and not bar.bar.isHidden())

    def find_prompts(self, *_):
        term = self.prompt_find.term()
        self.prompt_finder.search(term)
        if term:
            self.prompt_find.show_count(*self.prompt_finder.position())
        else:
            self.prompt_find.show_count("", True)

    def step_prompts(self, direction):
        self.prompt_finder.step(direction)
        self.prompt_find.show_count(*self.prompt_finder.position())

    def enable_prompt_copies(self):
        ui = self.ui
        ui.copyPositiveButton.setEnabled(bool(self.prompt_values["positive"]))
        ui.copyNegativeButton.setEnabled(bool(self.prompt_values["negative"]))
        ui.copySettingsButton.setEnabled(bool(shown_settings(ui.promptSettingsView)))

    def save_to_gallery(self):
        self.ui.galleryPageButton.click()
        self.gallery.add([self.prompt_path])

    # ----- videos
    def items(self):
        return [self.ui.fileList.item(i) for i in range(self.ui.fileList.count())]

    # ----- pieces: the rows of the Video list, each a whole file or a part of one
    @staticmethod
    def key_of(item):
        return item.data(KEY_ROLE) or item.data(PATH_ROLE)

    @staticmethod
    def span_of(item):
        """(start, end) of a piece in its file, in seconds; (None, None) for a whole file."""
        span = item.data(SPAN_ROLE)
        return tuple(span) if span else (None, None)

    def set_span(self, item, start, end):
        """Make a row a part of its file, or the whole file again; its name in the list says which."""
        length = self.file_seconds(item.data(PATH_ROLE))
        if end is not None and length and end >= length - 0.05:
            end = None  # to the end
        if start is not None and start <= 0.05:
            start = None
        whole = start is None and end is None
        item.setData(SPAN_ROLE, None if whole else (start, end))
        name = Path(item.data(PATH_ROLE)).name
        item.setText(name if whole else f"{name}  ·  {span_text(start, end)}")

    def file_seconds(self, path):
        facts = self.clip_facts.get(path)
        return facts["duration"] if facts else None

    def piece_seconds(self, item):
        """How long a piece is, or None while its file's length isn't known."""
        start, end = self.span_of(item)
        if end is None:
            length = self.file_seconds(item.data(PATH_ROLE))
            return None if length is None else max(0.0, length - (start or 0))
        return end - (start or 0)

    def pieces(self):
        """For merging: name -> (file, start, end) of each ticked row that is part of its file."""
        return {self.key_of(item): (item.data(PATH_ROLE), *self.span_of(item))
                for item in self.items() if item.checkState() == Qt.CheckState.Checked and item.data(SPAN_ROLE)}

    def current_key(self):
        item = self.ui.fileList.currentItem()
        return self.key_of(item) if item is not None else ""

    def gallery_item_of(self, path):
        """The gallery and item a file belongs to: one sent by Edit in Video / Image (also a version),
        or the gallery's own copy of an item. None for any other file."""
        known = self.from_gallery.get(os.path.normcase(os.path.abspath(path)))
        if known:
            return known
        if in_a_gallery(path):
            return str(Path(path).parent.parent), Path(path).parent.name
        return None

    def edit_from_gallery(self, path, mode, root, item_id):
        """Edit in Video / Edit in Image: switch to that page, add the file and select it."""
        self.from_gallery[os.path.normcase(os.path.abspath(path))] = (root, item_id)
        getattr(self.ui, MODE_BUTTONS[mode]).click()
        if mode == "video":  # a saved version is made by Single / Batch, not by Merge / Edit
            self.set_mode("video")
        if self.mode != mode or self.ui.pages.currentWidget() is not self.ui.videoPage:
            return  # busy saving: the page can't change now
        self.add_paths([path])
        for item in self.items():  # already listed: select it
            if item.data(PATH_ROLE) == path:
                item.setCheckState(Qt.CheckState.Checked)
                self.ui.fileList.setCurrentItem(item)
        self.ui.preview.highlight()  # a logo or text still on from last time is easy to miss

    def clips_to_merge(self, name, paths, note="", choice=None):
        """A storyboard's finished clips, in order, on the Merge / Edit list. name: the storyboard's. note: said after it.
        choice: "new" or "add", when it was answered before."""
        ui = self.ui
        if self.worker is not None or self.sample is not None:  # the list must not change while saving
            QMessageBox.information(QApplication.activeWindow() or self.ui, "Merge / Edit", "Wait until saving has finished, and try again.")
            return
        self.go_to_video_page()
        ui.mergeIntoOneButton.click()
        if not self.merging() or ui.pages.currentWidget() is not ui.videoPage:
            return  # a viewer with unsaved changes stayed open
        # the real place: a clip on the list can have been reached through a folder link
        same = lambda path: os.path.normcase(os.path.realpath(path))  # noqa: E731
        if ui.fileList.count():
            choice = choice or self.clips_dialog(name)
            if choice == "cancel":
                return
            if choice == "new":
                if not self.projects.ask_unsaved(f"The clips of “{name}” replace those on the list.",
                                                 lambda: self.clips_to_merge(name, paths, note, "new")):
                    return
                self.projects.forget()
                self.clear_videos()
        listed = {same(item.data(PATH_ROLE)) for item in self.items()}
        there = [path for path in paths if same(path) in listed]
        paths = [path for path in paths if same(path) not in listed]
        self.piece_undo.clear()
        used, first = set(), None
        for path in paths:
            key = path
            if same(path) in used:  # two scenes with the same clip: it is there twice, as a copied piece is
                self.piece_count += 1
                key = f"{path}{PIECE}{self.piece_count}"
            used.add(same(path))
            item = self.new_row(path, key)
            ui.fileList.addItem(item)
            first = first or item
        if first:
            ui.fileList.setCurrentItem(first)
            self.probe_clips()
            self.load_frames()
        said = [f"Added {len(paths)} clip{'' if len(paths) == 1 else 's'} from “{name[:40]}”"]
        if there:
            said.append(f"{len(there)} {'was' if len(there) == 1 else 'were'} on the list already")
        ui.statusLabel.setText(". ".join(said + ([note] if note else [])))

    def clips_dialog(self, name):
        """There are clips on the list already: "new", "add" or "cancel". Tests answer it in its place."""
        box = QMessageBox(QMessageBox.Icon.Question, "Merge / Edit", "There are clips on the Merge / Edit list already.",
                          parent=self.ui)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText(f"Replace them with the clips of “{name}”, or add these after them?")
        replace_them = box.addButton("Replace", QMessageBox.ButtonRole.DestructiveRole)
        add = box.addButton("Add after them", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(add)
        box.exec()
        clicked = box.clickedButton()
        return "new" if clicked is replace_them else "add" if clicked is add else "cancel"

    def add_videos(self):
        if self.mode == "image":
            paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add images", "", PICTURE_FILTER)
        else:
            paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add video", "", VIDEO_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths, select=True):
        self.piece_undo.clear()
        listed = {item.data(PATH_ROLE) for item in self.items()}
        added = None
        for path in paths:
            if path in listed:
                continue
            item = self.new_row(path)
            self.ui.fileList.addItem(item)
            added = added or item
        if added and select:
            self.ui.fileList.setCurrentItem(added)
        if added and self.merging():
            self.probe_clips()
            self.load_frames()

    def new_row(self, path, key=None, sound=None):
        """A row for the list: the whole file, ticked."""
        item = QListWidgetItem(Path(path).name)
        item.setData(PATH_ROLE, path)
        item.setData(KEY_ROLE, key or path)
        item.setData(SOUND_ROLE, sound)
        item.setToolTip(path)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
        return item

    def remove_video(self, row, undoable=False):
        """Take one video off the list. The file itself stays. Undoable: with Merge / Edit, Ctrl+Z brings it back."""
        if self.worker is not None:  # the list must not change while saving
            return
        files = self.ui.fileList
        was_current = row == files.currentRow()
        if undoable:
            self.remember_pieces()
        else:
            self.piece_undo.clear()
        files.takeItem(row)
        if was_current:
            files.setCurrentRow(min(row, files.count() - 1))
            if files.count() == 0:
                self.select_video(None)

    def let_go(self, path):
        """Before the Gallery or the Feed removes a file or an item's folder: take it off the Video, Images and Merge
        lists, so the player here doesn't hold it open (Windows can't move a file that is open)."""
        gone = os.path.normcase(os.path.abspath(path))

        def inside(other):
            other = os.path.normcase(os.path.abspath(other))
            return other == gone or other.startswith(gone + os.sep)
        if any(inside(block.file) for block in self.audio_blocks):
            self.audio_blocks = tuple(block for block in self.audio_blocks if not inside(block.file))
            self.piece_undo.clear()
            self.refresh()
        for row in reversed(range(self.ui.fileList.count())):
            if inside(self.ui.fileList.item(row).data(PATH_ROLE)):
                self.remove_video(row)
        for mode, (files, row, marks_with) in self.page_files.items():  # the lists of the other pages
            kept = [entry for entry in files if not inside(entry[0])]
            self.page_files[mode] = (kept, min(row, len(kept) - 1), marks_with)

    def clear_clicked(self):
        if self.mode != "image":  # the Image page's list has nothing to do with the open project
            if not self.projects.ask_unsaved("Clear takes its clips off the list.", self.clear_clicked):
                return
            self.projects.forget()
        self.clear_videos()

    def clear_videos(self):
        self.piece_undo.clear()
        self.audio_blocks, self.selected_audio = (), 0
        self.ui.fileList.clear()
        self.select_video(None)

    def clear_video_page(self):
        """Empty the Video page's list, also while the Image page shows its own."""
        if self.mode == "image":
            self.page_files["video"] = ([], -1, None)
        else:
            self.clear_videos()

    def select_video(self, item, _previous=None):
        self.stop_music()
        if not self.next_piece:
            self.playing_all = False
        self.playing = self.paused = False
        self.style_play_button()
        self.current = item.data(PATH_ROLE) if item else ""
        if self.edited and self.edited[0] != self.current:
            self.set_edited(None)
        self.loading = False
        self.player.setSource(QUrl())
        self.ui.previewButton.setEnabled(False)
        self.show_tags(f"Select {'an image' if self.mode == 'image' else 'a video'} to see its metadata.")
        self.picture, self.picture_shown = QImage(), None
        self.show_merge(self.settings())  # the selected clip on the timeline
        if self.mode == "image":
            self.select_picture()
            return
        self.ui.smoothSampleButton.setEnabled(bool(self.current) and self.settings().smooth != "Off"
                                              and self.sample is None and self.worker is None)
        if not self.current:
            self.ui.preview.set_video((1920, 1080), f"Add {'a clip' if self.merging() else 'a video'} to see it here")
            return
        if not video.FFPROBE:
            self.ui.preview.set_video((1920, 1080), "FFmpeg was not found")
            return
        try:
            info = video.probe(self.current)
        except Exception:  # noqa: BLE001
            self.ui.preview.set_video((1920, 1080), "This video could not be read")
            return
        self.show_tags(describe(info["tags"]))
        self.read_keep_tags(self.current)
        start, end = self.preview_span()
        length = (end if end is not None else info["duration"]) - start
        self.still_ms = self.first_still = int((start + min(1.0, length * 0.1)) * 1000)
        self.ui.preview.set_video((info["width"], info["height"]), "Loading", info["duration"], info["luma"])
        self.loading = True
        self.player.setSource(QUrl.fromLocalFile(self.current))

    def select_picture(self):
        if not self.current:
            self.ui.preview.set_video((1920, 1080), "Add an image to see it here")
            return
        self.picture = images.read(self.current)
        if self.picture.isNull():
            self.ui.preview.set_video((1920, 1080), "This image could not be opened")
            return
        self.show_tags("Reading…" if exiftool.EXIFTOOL else "ExifTool was not found, so the metadata can't be shown.")
        self.read_keep_tags(self.current)
        self.show_picture()

    def show_picture(self):
        """The picture on its canvas, as it will be saved."""
        o = self.image_options()
        (_w, _h), size = images.sizes(self.picture.width(), self.picture.height(), o)
        self.picture_shown = (o.canvas, o.fill, o.long_side)
        self.ui.preview.set_video(size, "", 0.0, images.LUMA_RGB)
        self.ui.preview.set_frame(images.preview(self.picture, o))

    # ----- preview
    def show_frame(self, frame):
        if self.playing:
            self.set_volume()  # with every frame, so a glide in the sound line is smooth
        if self.current and self.mode != "image" and frame.isValid():
            image = frame.toImage()
            if not image.isNull():
                # startTime is in microseconds, and negative when the video doesn't say
                time = frame.startTime() / 1e6 if frame.startTime() >= 0 else self.player.position() / 1000
                if self.playing:
                    self.ui.preview.set_frame(image, *self.finished_time(time))
                else:
                    self.ui.preview.set_frame(image)

    def finished_time(self, time):
        """Where this moment of the clip is in the saved video, and how long that is (None: as long as the clip).
        They differ in a merged video, where the logo and the text move over the whole of it."""
        start = self.clip_starts.get(self.current_key()) if self.merging() else None
        if start is None:
            return time, self.player.duration() / 1000 if self.merging() else None
        return max(0.0, start + time - self.preview_span()[0]), self.merged_length

    def show_still(self):
        self.player.pause()
        self.player.setPosition(self.still_ms)

    def media_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.loading:
            self.loading = False  # seeking reports LoadedMedia again
            self.set_volume()
            self.ui.previewButton.setEnabled(self.worker is None)
            if self.playing_all:  # the next piece of Play all
                self.start_playing(self.preview_span()[0] + self.all_skip)
            else:
                self.show_still()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.piece_ended()

    def media_error(self, _error, _text):
        self.stop_music()
        self.playing = self.paused = False
        self.style_play_button()
        self.ui.previewButton.setEnabled(False)
        self.ui.preview.set_video(self.ui.preview.video_size, "This video can't be previewed, but it may still export")

    def toggle_playback(self):
        if self.playing:
            self.stop_playback()
            return
        self.start_playing()
        self.start_music()

    def set_space_key(self, *_):
        self.space_key.setEnabled(self.ui.pages.currentWidget() is self.ui.videoPage and self.mode != "image")

    def space_pressed(self):
        """Space on the Video page: play the clip, pause it where it is, or go on from there."""
        if not self.playing:
            if self.ui.previewButton.isEnabled():
                self.toggle_playback()
            return
        self.paused = not self.paused
        if self.paused:
            self.player.pause()
        else:
            self.player.play()
        self.hold_music(self.paused)
        self.style_play_button()

    def start_playing(self, at=None):
        """Play the selected piece: from its start, or from at (seconds in its file)."""
        self.playing, self.paused = True, False
        self.style_play_button()
        self.player.setPosition(int((self.preview_span()[0] if at is None else at) * 1000))
        self.player.play()
        self.play_blocks()

    def play_from_handle(self):
        """The play handle on the timeline: play from where the line is (from the start when it is at the end),
        or stop."""
        if self.playing:
            self.stop_playback()
            return
        if not self.current or self.loading:
            return
        start, end = self.preview_span()
        end = end if end is not None else self.player.duration() / 1000
        at = self.still_ms / 1000
        self.start_playing(at if start <= at < end - 0.1 else None)
        self.start_music()

    def play_all(self):
        """The ticked pieces one after another in the preview, as they are on the timeline (cuts, no transitions), from
        where the line is."""
        if self.playing_all:
            self.stop_playback()
            return
        rows = [item for item in self.items() if item.checkState() == Qt.CheckState.Checked]
        if not rows or self.worker is not None:
            return
        self.stop_playback()
        first, at = self.play_all_start(rows)
        self.all_skip = 0.0
        self.playing_all = True
        self.style_play_button()
        if first is self.ui.fileList.currentItem() and not self.loading and self.player.duration() > 0:
            self.all_from = self.current_key(), self.still_ms
            self.start_playing(at)
        else:
            self.next_piece = True
            self.ui.fileList.setCurrentItem(first)  # it plays once loaded
            self.next_piece = False
            self.all_from = self.current_key(), self.still_ms

    def play_all_start(self, rows):
        """(the first piece Play all plays, the second in its file to start at or None for the piece's start). It starts
        where the line is. When nobody has put it in this clip, at the clip's start. With the line at a clip's end or on a
        clip that isn't ticked: at the next ticked one, and after the last one at the first."""
        current = self.ui.fileList.currentItem()
        if current is None or self.loading:
            return (current if current in rows else rows[0]), None
        start, end = self.preview_span()
        end, at = end if end is not None else self.player.duration() / 1000, self.still_ms / 1000
        if current in rows and at < end - 0.1:
            return current, None if self.still_ms == self.first_still or at < start else at
        later = [item for item in rows if self.ui.fileList.row(item) > self.ui.fileList.row(current)]
        return (later or rows)[0], None

    def preview_transitions(self):
        """The ticked clips merged into a small temporary video, played in a window of its own."""
        if self.worker is not None:
            return
        if not video.FFMPEG or not video.FFPROBE:
            QMessageBox.critical(self.ui, "Kexvyn", "FFmpeg was not found. Install it, then restart Kexvyn.")
            return
        chosen = self.ticked()
        if not self.ready_to_merge(chosen):
            return
        settings = self.checked_settings()
        if settings is None:
            return
        self.stop_playback()
        self.transitions.show(chosen, settings, self.merge_options(), self.pieces(), muted=self.audio.isMuted())

    def piece_ended(self):
        """The end of the piece playing: with Play all, on to the next ticked one."""
        if self.playing_all:
            rows = [item for item in self.items() if item.checkState() == Qt.CheckState.Checked]
            current = self.ui.fileList.currentItem()
            later = rows[rows.index(current) + 1:] if current in rows else []
            if later:
                # in the merged video a transition lies over the end of this piece and the start of the next. This one was
                # played to its end, so that part of the next is over: else the added audio would play it once more
                starts, here = self.clip_starts, self.current_key()
                end = starts.get(here, 0.0) + (self.piece_seconds(current) or 0.0)
                self.all_skip = max(0.0, end - starts.get(self.key_of(later[0]), end))
                self.next_piece = True
                self.ui.fileList.setCurrentItem(later[0])
                self.next_piece = False
                return
        back, self.all_from = self.all_from if self.playing_all else None, None
        self.stop_playback()
        item = next((item for item in self.items() if back and self.key_of(item) == back[0]), None)
        if item is not None:  # everything has played: the line goes back to where it started, to play it again
            self.ui.fileList.setCurrentItem(item)
            self.still_ms = back[1]
            if not self.loading:  # else it is shown once the clip is loaded
                self.show_still()

    def stop_playback(self):
        if self.playing_all:
            self.playing_all = False
            self.style_play_button()
        self.stop_music()
        if self.playing:
            self.playing = self.paused = False
            self.style_play_button()
            self.ui.preview.set_frame(self.ui.preview.frame)  # back to the editing view
            self.show_still()

    def style_play_button(self):
        """The small button left of the time: play, or stop while playing."""
        button = self.ui.previewButton
        theme.set_icon(button, "stop" if self.playing else "play")
        button.setToolTip(("Stop. Space goes on from here" if self.paused else "Stop. Space pauses") if self.playing else
                          "Preview (Space)")
        theme.set_icon(self.ui.playAllButton, "stop" if self.playing_all else "playall")
        self.timeline.set_playing(self.playing)  # the play handle shows stop

    def preview_span(self):
        """(start, end) seconds of the selected piece in its file; end None: to the end of the file."""
        item = self.ui.fileList.currentItem()
        start, end = self.span_of(item) if item is not None else (None, None)
        return start or 0.0, end

    def show_time(self, *_):
        """Where the preview is, beside the play button: 0:03 / 0:12. For a piece, counted from its start."""
        if self.playing:
            self.set_volume()
        start, end = self.preview_span()
        position, length = self.player.position() / 1000, self.player.duration() / 1000
        if self.playing and end is not None and position >= end:  # the piece ends here
            self.piece_ended()
            return
        length = (end if end is not None else length) - start
        self.ui.previewTimeLabel.setText(f"{clock(max(0.0, position - start))} / {clock(length)}"
                                         if self.current and length > 0 else "")
        self.show_playhead()

    def set_volume(self):
        """The preview's volume: the Audio tab's, and with Merge / Edit the clip's sound line at this moment. The player
        can't go above 100%. Not while a clip is loaded or unloaded: Qt's threads are busy with the sound then, and the two
        could wait for each other forever. media_status() sets it when the clip is ready."""
        if self.loading:
            return
        ui, item = self.ui, self.ui.fileList.currentItem()
        line = item.data(SOUND_ROLE) if self.merging() and item is not None else None
        level = sound_line.level_at(line, self.player.position() / 1000) / 100
        self.audio.setVolume(0 if ui.muteCheck.isChecked() else min(1.0, ui.volumeSlider.value() / 100 * level))

    def show_playhead(self):
        if self.merging():
            start, _end = self.preview_span()
            loaded = self.current and self.player.duration() > 0
            self.timeline.set_playhead(self.current_key() if loaded else "", self.player.position() / 1000 - start)

    # ----- added audio (Audio tab)
    def add_music(self):
        start = str(Path(self.music_file).parent) if self.music_file else ""
        path, _ = QFileDialog.getOpenFileName(self.ui, "Add audio", start, MUSIC_FILTER)
        if path:
            self.set_music(path)

    def set_music(self, path, quiet=False):
        """Use this audio file, or none with "". quiet: no message when it can't be read (when restoring)."""
        seconds = 0.0
        if path and video.FFPROBE:
            try:
                seconds = video.audio_length(path)
            except Exception as exc:  # noqa: BLE001  not a sound file, or gone
                if not quiet:
                    QMessageBox.warning(self.ui, "Add audio", f"This file can't be used as audio:\n\n{exc}")
                    return
        self.stop_playback()
        self.music_file, self.music_seconds = path, seconds
        self.refresh()

    def music_switched(self):
        """The audio's On box: the preview starts again, so it is heard (or not) at once."""
        self.stop_playback()
        self.refresh()

    def music_room(self):
        """Seconds the added audio can play in: the selected video's length, 0 when not known yet."""
        return self.player.duration() / 1000 if self.current else 0.0

    def show_music(self, s):
        ui = self.ui
        merging_now = self.merging()
        for widget in (ui.addMusicButton, ui.musicFileLabel, ui.musicOnCheck, ui.removeMusicButton, ui.musicVolumeLabel,
                       ui.musicVolumeValue, ui.musicVolumeSlider, ui.musicStartLabel, ui.musicStartValue,
                       ui.musicStartSlider, ui.musicLengthLabel, ui.musicLengthValue, ui.musicLengthSlider):
            widget.setVisible(not merging_now)
        if merging_now:
            ui.musicTimeHint.setText("With Merge / Edit your own audio goes on the timeline: click + Audio, or drop a file "
                                     "on the row under the clips.")
            ui.musicTimeHint.setVisible(True)
            return
        room = self.music_room()
        # the sliders reach to the end of the clip (a minute when its length isn't known yet)
        tenths = max(10, round(room * 10)) if room else 600
        for slider in (ui.musicStartSlider, ui.musicLengthSlider):
            if slider.maximum() != tenths:
                to_the_end = slider is ui.musicLengthSlider and slider.value() >= slider.maximum()
                slider.blockSignals(True)
                slider.setMaximum(tenths)
                if to_the_end:
                    slider.setValue(tenths)
                slider.blockSignals(False)
                s = self.settings()
        have = bool(self.music_file)  # added, whether it is on or off
        on = bool(s.music)  # added and on
        name = Path(self.music_file).name
        ui.musicFileLabel.setText(name if have and self.music_seconds else
                                  f"Not found: {name}" if have else "No audio added")
        ui.musicFileLabel.setToolTip(self.music_file)
        ui.removeMusicButton.setEnabled(have)
        ui.musicOnCheck.setEnabled(have)
        for widget in (ui.musicVolumeLabel, ui.musicVolumeValue, ui.musicVolumeSlider, ui.musicStartLabel,
                       ui.musicStartValue, ui.musicStartSlider, ui.musicLengthLabel, ui.musicLengthValue,
                       ui.musicLengthSlider):
            widget.setEnabled(on)
        ui.musicVolumeValue.setText(volume_text(s.music_volume))
        ui.musicStartValue.setText(f"{s.music_start:.1f} s")
        ui.musicLengthValue.setText("To the end" if s.music_length <= 0 else f"{s.music_length:.1f} s")
        if have and not on:
            hint = "Turned off: it isn't heard in the preview or the saved video. Tick On to use it again."
        elif not on:
            hint = ""
        elif room:
            start, length = video.music_window(s, room, self.music_seconds)
            hint = (f"Plays from {start:.1f} s to {start + length:.1f} s of this video ({room:.1f} s long)."
                    if length > 0 else "Starts after the end of this video, so it isn't heard.")
            if self.music_seconds and length >= self.music_seconds - 0.05 and start + length < room - 0.05:
                hint += f" The audio file is only {self.music_seconds:.1f} s long."
        else:
            hint = "" if self.current else "Select a video to see where it plays."
        if on and s.music_volume > 100:
            hint += " The preview can't play it louder than 100%."
        ui.musicTimeHint.setText(hint)
        ui.musicTimeHint.setVisible(bool(hint))
        self.music_audio.setVolume(min(1.0, s.music_volume / 100))

    def start_music(self):
        """The added audio in the preview, from its start for its length, in time with the clip."""
        s = self.settings()
        room = self.player.duration() / 1000
        if not s.music or not self.music_seconds or room <= 0:
            return
        start, length = video.music_window(s, room, self.music_seconds)
        if length <= 0:
            return
        # opened only while the preview plays, so the file can still be moved or deleted meanwhile
        self.music_player.setSource(QUrl.fromLocalFile(s.music))
        self.music_start_timer.start(round(start * 1000))
        self.music_stop_timer.start(round((start + length) * 1000))

    def hold_music(self, hold):
        """Pause the added audio together with the clip, or let it go on: its two timers keep the time they had left."""
        self.play_blocks()  # paused or going on
        if self.music_player.source().isEmpty():
            return
        timers = (self.music_start_timer, self.music_stop_timer)
        if hold:
            self.music_left = [timer.remainingTime() for timer in timers]  # -1: it has gone off already
            for timer in timers:
                timer.stop()
            self.music_player.pause()
            return
        to_start, to_stop = self.music_left
        if to_start >= 0:
            self.music_start_timer.start(to_start)
        elif to_stop >= 0:
            self.music_player.play()
        if to_stop >= 0:
            self.music_stop_timer.start(to_stop)

    def play_blocks(self):
        """The timeline's audio with the preview: the block at this moment of the merged video, at its place in its
        file and as loud as its sound line says. Called again and again while playing, so it follows from clip to
        clip with Play all."""
        player, block, at = self.block_player, None, 0.0
        if self.playing and not self.paused and not self.loading and self.merging():
            start = self.clip_starts.get(self.current_key())
            if start is not None:
                at = start + self.player.position() / 1000 - self.preview_span()[0]
                block = next((block for block in self.audio_blocks if block.at <= at < block.end), None)
        if block is None or not Path(block.file).is_file():
            if player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                player.pause()
            return
        source = QUrl.fromLocalFile(block.file)
        if player.source() != source:
            player.setSource(source)  # this is called again when it is loaded
        if player.mediaStatus() in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia,
                                    QMediaPlayer.MediaStatus.InvalidMedia):
            return
        seconds = block.start + at - block.at  # into the file
        going = player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        if not going or abs(player.position() / 1000 - seconds) > 0.25:  # only then, or it would stutter
            player.setPosition(round(seconds * 1000))
        self.block_audio.setMuted(self.audio.isMuted())
        self.block_audio.setVolume(min(1.0, sound_line.level_at(block.line, seconds) / 100))
        if not going:
            player.play()

    def stop_music(self):
        if self.next_piece:  # Play all goes on to the next clip: the timeline's audio only waits for it
            self.block_player.pause()
        elif not self.block_player.source().isEmpty():
            self.block_player.blockSignals(True)  # or play_blocks() is called by it and opens the file again
            self.block_player.stop()
            self.block_player.setSource(QUrl())  # lets go of the file
            self.block_player.blockSignals(False)
        self.music_start_timer.stop()
        self.music_stop_timer.stop()
        if self.music_player.source().isEmpty():
            return  # nothing loaded: left alone (on a computer without sound, asking it to stop can hang)
        self.music_player.stop()
        self.music_player.setSource(QUrl())

    # ----- logo
    def read_logo(self, path):
        """The picture, the PNG copy of it for FFmpeg, and for an animated one a copy of its file (else ""). None if it
        can't be opened."""
        try:
            key = (path, Path(path).stat().st_mtime_ns)
        except OSError:
            return None
        if key not in self.logo_cache:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            image = reader.read()
            # FFmpeg gets a PNG copy, so the export uses exactly the pixels shown in the preview.
            # Each has its own file: an export may still be reading another one.
            copy = Path(self.temp.name) / f"logo_{len(self.logo_cache)}.png"
            if image.isNull() or not image.save(str(copy)):
                return None
            film = ""
            if moving_logo.moves(path):
                film = str(copy.with_suffix(Path(path).suffix))
                try:
                    shutil.copyfile(path, film)
                except OSError:
                    return None
            self.logo_cache[key] = image, str(copy), film
        return self.logo_cache[key]

    def load_logo_film(self, path):
        """Give the preview the pictures of an animated logo. They are read in the background; "" for none."""
        if path == self.film_shown:
            return
        self.film_shown = path
        self.ui.preview.set_logo_film(None)
        if path:
            task = Task(lambda: moving_logo.Film(path, lambda: self.film_shown != path), self)
            task.done.connect(lambda done: self.logo_film_read(done, path))
            self.film_tasks.append(task)
            task.start()

    def logo_film_read(self, task, path):
        self.film_tasks.remove(task)
        if path == self.film_shown and task.result and task.result.images:
            self.ui.preview.set_logo_film(task.result)

    def load_logo(self):
        path, _ = QFileDialog.getOpenFileName(self.ui, "Choose a logo", "", IMAGE_FILTER)
        if path:
            self.use_logo_file(path)

    def use_logo_file(self, path):
        if not self.set_logo(path):
            QMessageBox.warning(self.ui, "Kexvyn", f"Could not open this image:\n{path}")

    def set_logo(self, path):
        """Put a logo in the chosen slot. An empty path clears the slot."""
        if path and self.read_logo(path) is None:
            return False
        if path != self.logo_slots[self.logo_slot]:
            self.logo_undo.append((list(self.logo_slots), self.logo_slot))
            self.logo_slots[self.logo_slot] = path
        self.show_logo()
        return True

    def pick_slot(self, index):
        self.logo_slot = index
        self.show_logo()

    def set_logo_slots(self, slots):
        """The five logos as they were changed in the thumbnail window. Undo takes them back."""
        if slots != self.logo_slots:
            self.logo_undo.append((list(self.logo_slots), self.logo_slot))
            self.logo_slots = list(slots)
            self.show_logo()

    def undo_logo(self):
        if self.logo_undo:
            self.logo_slots, self.logo_slot = self.logo_undo.pop()
            self.show_logo()

    def show_logo(self):
        """Use the logo in the chosen slot, and draw the slots."""
        for index, (button, path) in enumerate(zip(self.slot_buttons, self.logo_slots)):
            found = self.read_logo(path) if path else None
            icon = QIcon()
            if found:
                icon = QIcon(QPixmap.fromImage(found[0].scaled(
                    button.iconSize() * button.devicePixelRatioF(), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)))
            button.setIcon(icon)
            button.setText("" if found else "?" if path else str(index + 1))
            button.setToolTip(path if found else f"Logo not found: {path}" if path else "Empty")
            button.setChecked(index == self.logo_slot)
        path = self.logo_slots[self.logo_slot]
        # a missing logo keeps its slot: it may be on a drive that is not connected right now
        self.logo, self.logo_file, self.logo_film = (self.read_logo(path) if path else None) or (QImage(), "", "")
        name = Path(path).name
        self.ui.logoLabel.setText("No logo in this slot" if not path else name if self.logo_file else f"Logo not found: {name}")
        self.refresh()

    # ----- export
    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self.ui, f"Save finished {self.noun(True)} to",
                                                  self.ui.outputFolderEdit.text())
        if folder:
            self.ui.outputFolderEdit.setText(folder)

    def checked_settings(self):
        """The settings to save with, or None after saying what is missing."""
        settings = self.settings()
        if settings.use_logo and not settings.logo:
            QMessageBox.information(self.ui, "Kexvyn", f"Load a logo, or switch off 'Add logo to {self.noun(True)}'.")
            return None
        if settings.use_text and not video.has_text(settings):
            QMessageBox.information(self.ui, "Kexvyn", "Type some text, or switch off 'Add a text box'.")
            return None
        try:
            return replace(settings, metadata=self.metadata())
        except ValueError as exc:
            QMessageBox.information(self.ui, "Kexvyn", str(exc))
            return None

    # ----- Merge Clips
    def merging(self):
        return self.mode == "merge"

    def paint_grip(self, handle):
        """A short line in the middle of the handle above the control bar: blue under the mouse."""
        if handle.isEnabled():
            draw_grip(handle)

    def timeline_dragged(self, *_):
        if self.merging():
            self.timeline_height = self.ui.previewSplitter.sizes()[1]

    def fit_clip_list(self):
        """In a low window with Merge / Edit, the list is only as tall as its clips, at least four and at most as tall as
        usual. The settings tabs get the rest."""
        ui, tallest = self.ui, 200
        if self.merging():
            row = max(ui.fileList.sizeHintForRow(0), 0)
            lowest = max(CLIPS_HEIGHT, 4 * row + 8)  # 8: the list's own edges
            ui.fileList.setMaximumHeight(max(ui.fileList.maximumHeight(), lowest))
            ui.fileList.setMinimumHeight(lowest)  # the tabs below give up the difference
            others = ui.filesCard.sizeHint().height() - ui.fileList.sizeHint().expandedTo(
                ui.fileList.minimumSize()).boundedTo(ui.fileList.maximumSize()).height()
            room = ui.leftPanel.height() - ui.leftPanel.layout().spacing() - others - self.tabs_height
            clips = ui.fileList.count() * row + 10
            tallest = min(200, max(lowest, clips, room))
        if ui.fileList.maximumHeight() != tallest:
            ui.fileList.setMaximumHeight(tallest)

    def fit_control_bar(self):
        """The buttons above the timeline in one row, or in two when the window is too narrow for one."""
        ui = self.ui
        bar, tools, finish = ui.controlBar.layout(), ui.controlTools, ui.controlFinish
        tools_wide, finish_wide = tools.minimumSize().width(), finish.minimumSize().width()
        one = tools_wide + bar.spacing() + finish_wide + STATUS_ROOM <= ui.controlBar.width()
        way = QBoxLayout.Direction.LeftToRight if one else QBoxLayout.Direction.TopToBottom
        ui.controlBar.setMinimumWidth(max(tools_wide, finish_wide))  # what two rows need
        if bar.direction() != way:
            bar.setDirection(way)
            QTimer.singleShot(0, self.fit_timeline)  # another height, known once Qt is done with it

    def fit_timeline(self):
        """With Merge / Edit, the timeline as tall as it was last dragged; otherwise only the control bar,
        and nothing to drag."""
        ui = self.ui
        splitter, pane, merging_now = ui.previewSplitter, ui.timelinePane, self.merging()
        splitter.handle(1).setEnabled(merging_now)
        splitter.handle(1).setCursor(Qt.CursorShape.SplitVCursor if merging_now else Qt.CursorShape.ArrowCursor)
        if merging_now:  # as tall as the biggest blocks, and no taller
            grow = self.timeline.maximumHeight() - self.timeline.minimumHeight()
            pane.setMaximumHeight(pane.minimumSizeHint().height() + grow)
        else:
            pane.setMaximumHeight(ui.controlBar.sizeHint().height())
        total = sum(splitter.sizes())
        # Merge / Edit: the timeline as tall as it was dragged. Otherwise only the bar, right above the footer
        wanted = max(pane.minimumSizeHint().height(), self.timeline_height) if merging_now else pane.maximumHeight()
        if total > wanted:
            splitter.setSizes([total - wanted, wanted])

    def show_merge_mode(self):
        """What is only there with Merge / Edit."""
        ui, merging_now = self.ui, self.merging()
        # a low window: with Merge / Edit there is more above the tabs, so they scroll, and at least four clips are seen.
        # They may shrink before the rest is shown, and grow again after it is hidden, or the window would get taller
        ui.fileList.setMinimumHeight(CLIPS_HEIGHT if merging_now else 40)
        if merging_now:
            ui.settingsTabs.setMinimumHeight(min(TABS_LOWEST, self.tabs_height))
        for widget in (ui.mergeSummaryLabel, ui.mergeNameLabel, ui.mergeNameEdit, ui.mergeNameExample, ui.timelineCard,
                       ui.projectRow, ui.splitButton, ui.soundButton, ui.addAudioButton, ui.undoPiecesButton, ui.playAllButton, ui.previewTransitionsButton):
            widget.setVisible(merging_now)
        if not merging_now:  # shown again by show_merge() when needed
            ui.mergeSizeWarning.hide()
            ui.mergeCrossfadeCheck.hide()
        for widget in (ui.outputFolderLabel, ui.outputFolderEdit, ui.browseFolderButton):  # Merge asks where instead
            widget.setVisible(not merging_now)
        # the merged order is the list's: drag a clip, or Alt+Up and Alt+Down
        ui.fileList.setDragDropMode(ui.fileList.DragDropMode.InternalMove if merging_now
                                    else ui.fileList.DragDropMode.NoDragDrop)
        ui.fileList.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.remove_buttons.set_numbered(merging_now)
        if not merging_now:
            ui.settingsTabs.setMinimumHeight(self.tabs_height)
        self.fit_clip_list()
        self.fit_control_bar()
        self.fit_timeline()

    def pairs(self):
        chosen = self.ticked()
        return list(zip(chosen, chosen[1:]))

    def cut_of(self, pair):
        return merging.cut_for(self.merge_options(), *pair)

    def edited_cut(self):
        """The selected cut, or the default for the cuts without a choice of their own."""
        return self.cut_of(self.merge_selected) if self.merge_selected else self.merge_default

    def pick_transition(self, name):
        """Choose the transition of the selected cut, or of every cut without its own choice."""
        pairs = self.pairs()
        if self.merge_selected in pairs:
            self.set_cut(pairs.index(self.merge_selected), transition=name)
        else:
            self.merge_default = replace(self.merge_default, transition=name)
            self.refresh()

    def set_cut(self, index, transition=None, seconds=None, frames=None):
        """Choose how the cut after the index-th ticked clip is made."""
        pairs = self.pairs()
        if not 0 <= index < len(pairs):
            return
        self.merge_selected = pairs[index]
        before = self.edited_cut()
        self.merge_cuts[pairs[index]] = merging.Cut(transition or before.transition,
                                                    before.seconds if seconds is None else seconds,
                                                    before.frames if frames is None else frames)
        self.refresh()

    def use_for_all(self):
        self.merge_default = self.edited_cut()
        self.merge_cuts.clear()
        self.merge_selected = None
        self.refresh()

    def select_cut(self, index):
        pairs = self.pairs()
        if self.worker is not None or not 0 <= index < len(pairs):
            return
        self.merge_selected = pairs[index]
        self.refresh()

    def select_all_cuts(self):
        if self.merge_selected is not None or self.selected_audio:
            self.merge_selected, self.selected_audio = None, 0
            self.refresh()

    def restore_cuts(self, data):
        """The default and the cuts chosen one by one, from saved settings. Anything unusable is left out."""
        def number(value, low, high):
            return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high

        def known(name):
            return isinstance(name, str) and (name in merging.TRANSITIONS or name in merging.MORE)

        seconds, frames = data.get("merge_seconds"), data.get("merge_frames")
        default = self.merge_default
        self.merge_default = merging.Cut(
            data["merge_transition"] if known(data.get("merge_transition")) else default.transition,
            seconds / 10 if number(seconds, 2, 30) else default.seconds,
            frames if number(frames, 2, 12) else default.frames)
        self.merge_cuts = {}
        for item in data.get("merge_cuts") if isinstance(data.get("merge_cuts"), list) else []:
            if (isinstance(item, list) and len(item) == 5 and isinstance(item[0], str) and isinstance(item[1], str)
                    and known(item[2]) and number(item[3], 0.2, 3) and number(item[4], 2, 12)):
                self.merge_cuts[(item[0], item[1])] = merging.Cut(item[2], float(item[3]), int(item[4]))
        self.merge_selected = None

    def merge_options(self):
        ui, default = self.ui, self.merge_default
        return merging.MergeOptions(
            transition=default.transition, seconds=default.seconds, frames=default.frames,
            crossfade=ui.mergeCrossfadeCheck.isChecked(),
            fills=tuple(self.clip_fill.items()),
            name=ui.mergeNameEdit.text().strip(),
            cuts=tuple((a, b, cut.transition, cut.seconds, cut.frames) for (a, b), cut in self.merge_cuts.items()),
            sounds=tuple((self.key_of(item), item.data(SOUND_ROLE)) for item in self.items() if item.data(SOUND_ROLE)))

    def ticked(self):
        """The ticked rows, by name (see KEY_ROLE): with Single / Batch, simply their files."""
        return [self.key_of(item) for item in self.items() if item.checkState() == Qt.CheckState.Checked]

    def move_video(self, step):
        files = self.ui.fileList
        row = files.currentRow()
        if row < 0 or not 0 <= row + step < files.count() or self.worker is not None:
            return
        files.blockSignals(True)  # the preview stays on it
        files.insertItem(row + step, files.takeItem(row))
        files.setCurrentRow(row + step)
        files.blockSignals(False)
        self.refresh()

    def move_clip(self, path, index):
        """A clip dragged on the timeline: put it at that place among the ticked clips."""
        files = self.ui.fileList
        item = self.item_of(path)
        if item is None or self.worker is not None:
            return
        current = files.currentItem()
        files.blockSignals(True)
        files.takeItem(files.row(item))
        rows = [row for row in range(files.count()) if files.item(row).checkState() == Qt.CheckState.Checked]
        files.insertItem(rows[index] if index < len(rows) else (rows[-1] + 1 if rows else files.count()), item)
        files.setCurrentItem(current)
        files.blockSignals(False)
        self.refresh()

    def timeline_clip(self, key, where=None):
        """A click on a clip: select it, and show the moment clicked (where: 0 to 1 along it)."""
        item = self.item_of(key)
        if item is None:
            return
        self.merge_selected = None
        if self.timeline.strip.scrub is None:  # dragging the handle keeps a chosen audio block, to split it there
            self.selected_audio = 0
        if self.playing:  # the line was dragged or a clip clicked: stop, and show that moment
            self.stop_playback()
        was_current = item is self.ui.fileList.currentItem()
        self.ui.fileList.setCurrentItem(item)  # the preview shows it
        seconds = self.piece_seconds(item)
        if where is not None and seconds and not self.playing:
            self.still_ms = int((self.preview_span()[0] + seconds * max(0.0, min(1.0, where))) * 1000)
            if was_current and not self.loading:
                self.show_still()
        self.refresh()

    def nudge_playhead(self, step, by_second):
        """An arrow key on the timeline: the preview one frame (or, with Shift, one second) on or back."""
        item = self.ui.fileList.currentItem()
        if self.paused:  # on from where it was paused
            self.still_ms = self.player.position()
            self.stop_playback()
        if item is None or self.playing or self.loading or not self.current:
            return
        facts = self.clip_facts.get(item.data(PATH_ROLE)) or {}
        seconds = 1.0 if by_second else 1 / (facts.get("fps") or 30.0)
        start, end = self.preview_span()
        end = end if end is not None else self.file_seconds(item.data(PATH_ROLE))
        if end is None:
            return
        at = self.still_ms / 1000 + step * seconds  # from where it was put, even before the preview catches up
        self.still_ms = round(max(start, min(end, at)) * 1000)
        self.show_still()

    # ----- Split, Trim and their Undo
    def split_piece(self):
        """Split the selected piece where the preview is: two pieces, with a plain cut between them."""
        files, item = self.ui.fileList, self.ui.fileList.currentItem()
        if not self.merging() or item is None or self.worker is not None:
            return
        if self.split_audio():
            return
        start, end = self.preview_span()
        end = end if end is not None else self.file_seconds(item.data(PATH_ROLE))
        at = self.player.position() / 1000
        if end is None or self.loading or not start + SHORTEST_PIECE <= at <= end - SHORTEST_PIECE:
            QMessageBox.information(self.ui, "Kexvyn", "Click the spot in the clip on the timeline where it should be "
                                                       "split, or play it and press Split at that moment.")
            return
        self.remember_pieces()
        key = self.key_of(item)
        self.piece_count += 1
        second = self.new_row(item.data(PATH_ROLE), f"{file_of(key)}{PIECE}{self.piece_count}", item.data(SOUND_ROLE))
        second.setCheckState(item.checkState())
        files.blockSignals(True)
        files.insertItem(files.row(item) + 1, second)
        _start, old_end = self.span_of(item)
        self.set_span(item, start, at)
        self.set_span(second, at, old_end)
        files.blockSignals(False)
        # the cut that came after the piece now comes after its second part; between the two: a plain cut
        for (before, after), cut in list(self.merge_cuts.items()):
            if before == key:
                self.merge_cuts[(self.key_of(second), after)] = self.merge_cuts.pop((before, after))
        self.merge_cuts[(key, self.key_of(second))] = replace(self.merge_default, transition="Cut")
        self.merge_selected = None
        self.still_ms = int(at * 1000)
        self.refresh()

    def trim_piece(self, key, side, moved):
        """A side of a clip dragged on the timeline: its start or end moves by that many seconds."""
        item = self.item_of(key)
        if item is None or self.worker is not None:
            return
        length = self.file_seconds(item.data(PATH_ROLE))
        if length is None:
            return
        start, end = self.span_of(item)
        before = start, end = start or 0.0, end if end is not None else length
        if side == "start":
            start = max(0.0, min(start + moved, end - SHORTEST_PIECE))
        else:
            end = min(length, max(end + moved, start + SHORTEST_PIECE))
        if (start, end) == before:  # already as far as it goes
            return
        self.remember_pieces()
        self.set_span(item, start, end)
        if item is self.ui.fileList.currentItem() and not self.playing:
            self.still_ms = int((start if side == "start" else max(start, end - 0.05)) * 1000)
            if not self.loading:
                self.show_still()
        self.refresh()

    def change_sound(self, key, points):
        """A clip's sound line was changed on the timeline. It is kept in seconds of the file, as its part of the file
        is, so it stays in its place when the clip is split or trimmed."""
        item = self.item_of(key)
        if item is None or self.worker is not None:
            return
        start = self.span_of(item)[0] or 0.0
        line = tuple((round(at, 3), level) for at, level in sound_line.moved(points, start))
        if len(line) <= 2 and all(level == sound_line.NORMAL for _at, level in line):
            line = None  # as it was before any change
        if line == item.data(SOUND_ROLE):
            return  # a fade that was there already, for example: nothing to undo
        self.remember_pieces()
        item.setData(SOUND_ROLE, line)
        if not self.playing:
            self.ui.fileList.setCurrentItem(item)  # so Play lets you hear it
        self.refresh()

    def copy_piece(self, key=None):
        """Ctrl+C: remember the selected piece (or the one named), to paste a copy of it."""
        if key is None and self.merging() and self.selected_audio:
            self.copy_audio(self.selected_audio)
            return
        item = self.item_of(key) if key else self.ui.fileList.currentItem()
        if not self.merging() or item is None:
            return
        self.copied_audio = None  # Ctrl+V pastes what was copied last
        self.copied_piece = (item.data(PATH_ROLE), item.data(SPAN_ROLE), item.data(SOUND_ROLE))
        name = item.text()
        self.ui.statusLabel.setText(f"Copied {name}. Ctrl+V puts it after the selected clip")

    def paste(self):
        """Ctrl+V: what was copied last, a clip or an audio block."""
        if self.copied_audio is not None:
            self.paste_audio()
        else:
            self.paste_piece()

    def paste_piece(self):
        """Ctrl+V: a copy of the copied piece right after the selected one (at the end when none is selected).
        Like Split, the cut that came after the selected piece now comes after the copy."""
        if not self.merging() or self.copied_piece is None or self.worker is not None:
            return
        path, span, sound = self.copied_piece
        files, item = self.ui.fileList, self.ui.fileList.currentItem()
        self.remember_pieces()
        self.piece_count += 1
        copy = self.new_row(path, f"{path}{PIECE}{self.piece_count}", sound)
        files.blockSignals(True)
        files.insertItem(files.row(item) + 1 if item is not None else files.count(), copy)
        if span:
            self.set_span(copy, *span)
        files.blockSignals(False)
        if item is not None:
            key = self.key_of(item)
            for (before, after), cut in list(self.merge_cuts.items()):
                if before == key:
                    self.merge_cuts[(self.key_of(copy), after)] = self.merge_cuts.pop((before, after))
        self.merge_selected = None
        files.setCurrentItem(copy)  # the preview shows the copy
        self.probe_clips()
        self.load_frames()
        self.refresh()

    def delete_piece(self, key=None):
        """Delete on the timeline: the selected piece (or the one named) off the list. Ctrl+Z brings it back."""
        if key is None and self.selected_audio:
            self.delete_audio(self.selected_audio)
            return
        item = self.item_of(key) if key else self.ui.fileList.currentItem()
        if self.merging() and item is not None:
            self.remove_video(self.ui.fileList.row(item), undoable=True)

    def remember_pieces(self):
        rows = [(item.data(PATH_ROLE), self.key_of(item), item.data(SPAN_ROLE), item.checkState(), item.data(SOUND_ROLE))
                for item in self.items()]
        self.piece_undo.append((rows, self.ui.fileList.currentRow(), dict(self.merge_cuts), self.audio_blocks))
        del self.piece_undo[:-50]

    def undo_pieces(self):
        """Ctrl+Z: the list as it was before the last Split, Trim, Paste, Delete or change of the sound."""
        if not self.piece_undo or self.worker is not None or not self.merging():
            return
        rows, current, self.merge_cuts, self.audio_blocks = self.piece_undo.pop()
        files = self.ui.fileList
        files.blockSignals(True)
        files.clear()
        for path, key, span, ticked, sound in rows:
            item = self.new_row(path, key, sound)
            files.addItem(item)
            if span:
                self.set_span(item, *span)
            item.setCheckState(ticked)
        files.setCurrentRow(current)
        files.blockSignals(False)
        self.merge_selected = None
        self.select_video(files.currentItem())
        self.refresh()

    # ----- your audio on the timeline (audio_track.py has what a block is)
    def choose_audio(self):
        start = str(Path(self.audio_blocks[-1].file).parent) if self.audio_blocks else ""
        paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add audio", start, MUSIC_FILTER)
        self.add_audio(paths)

    def video_seconds(self):
        """The finished video's length as the timeline shows it, 0 with no clips or an unknown length."""
        return self.timeline.strip.total if None not in (clip.seconds for clip in self.timeline.strip.clips) else 0.0

    def block_from_tab(self, path, settings):
        """A project saved by 0.8.0 or earlier has its audio as set on the Audio tab: the same as a block on the
        timeline, at the same time, as long, as loud and fading out at the end as it did."""
        def number(name, usual):
            return settings[name] if type(settings.get(name)) in (int, float) and settings[name] >= 0 else usual
        rows = [item for item in self.items() if item.checkState() == Qt.CheckState.Checked]
        try:
            lengths = []
            for item in rows:
                start, end = self.span_of(item)
                end = end if end is not None else video.probe(item.data(PATH_ROLE))["duration"]
                lengths.append(end - (start or 0.0))
            cuts = [merging.cut_for(self.merge_options(), *pair) for pair in self.pairs()]
            total = merging.total_length(lengths, cuts)
        except Exception:  # noqa: BLE001  a clip that can't be read: said when saving
            total = 0.0
        try:
            seconds = video.audio_length(path)
        except Exception:  # noqa: BLE001  the same
            seconds = total or 1.0
        at, wanted = number("music_start", 0) / 10, number("music_length", 0) / 10  # tenths of a second; 0: to the end
        length = min(wanted, seconds) if wanted > 0 else seconds
        if total > at:
            length = min(length, total - at)
        level = 0 if settings.get("music_on") is False else min(sound_line.LOUDEST, round(number("music_volume", 100)))
        fade = min(video.MUSIC_FADE, length / 2)
        line = ((0.0, level), (round(length - fade, 3), level), (round(length, 3), 0))
        self.block_count += 1
        return audio_track.Block(self.block_count, path, at, 0.0, length, line)

    def playhead_seconds(self):
        """Where the preview is, in seconds of the finished video."""
        strip = self.timeline.strip
        place = strip.playhead_x()
        return strip.t_of(place[1]) if place else 0.0

    def use_as_music(self, path):
        """Use as music on the Audio page: the sound goes into the video, where the Video page takes audio now. Without a
        clip there, the Audio page stays and says so."""
        ui = self.ui
        clips = self.page_files["video"][0] if self.mode == "image" else self.items()  # the Image page has its own list
        if not clips:
            self.audio_page.say("Add a clip on the Video page first, then click Use as music again")
            return
        self.go_to_page("video")
        if self.worker is not None:
            QMessageBox.information(ui, "Audio", "Wait until the saving is done, then click Use as music again.")
        elif not self.merging():  # Single / Batch: one file for all videos, on the Audio tab
            ui.settingsTabs.setCurrentWidget(ui.audioTab)
            self.set_music(path)
            ui.musicOnCheck.setChecked(True)
        else:
            self.add_audio([path])  # where the preview is

    def add_audio(self, paths, at=None):
        """New blocks: the first at `at` (else where the preview is), or the nearest free moment, the next after it."""
        if not paths or not self.merging() or self.worker is not None:
            return
        at = self.playhead_seconds() if at is None else at
        remembered = False
        for path in paths:
            try:
                seconds = video.audio_length(path)
            except Exception as exc:  # noqa: BLE001  not a sound file, or gone
                QMessageBox.warning(self.ui, "Add audio", f"This file can't be used as audio:\n\n{exc}")
                continue
            if not remembered:
                self.remember_pieces()
                remembered = True
            at = audio_track.spot_for(self.audio_blocks, at)
            length, total = seconds, self.video_seconds()
            if total - at >= 1:  # it ends with the video; drag its side to make it longer
                length = min(length, total - at)
            room = audio_track.room_at(self.audio_blocks, at)
            if room is not None:
                length = min(length, room)
            self.block_count += 1
            self.audio_blocks += (audio_track.Block(self.block_count, str(Path(path)), at, 0.0, length),)
            self.selected_audio = self.block_count
            at += length
        self.merge_selected = None
        self.refresh()

    def read_shape(self, file):
        """Read the shape of a file's sound in the background, once, for drawing it."""
        if file in self.sound_shapes or not Path(file).is_file():
            return
        try:
            seconds = video.audio_length(file)
        except Exception:  # noqa: BLE001  said when saving
            seconds = 0.0
        task = Task(lambda: audio_track.peaks(file), self)
        task.done.connect(self.shape_read)
        task.file = file
        self.sound_shapes[file] = seconds, task
        task.start()

    def shape_read(self, task):
        if not task.error:
            self.timeline.set_peaks(task.file, task.result)

    def block_of(self, number):
        return next((block for block in self.audio_blocks if block.number == number), None)

    def pick_audio(self, number):
        if self.playing:
            self.stop_playback()
        self.selected_audio, self.merge_selected = number, None
        self.refresh()

    def set_block(self, block, **changes):
        """Change a block, so that Ctrl+Z brings back how it was."""
        new = replace(block, **changes)
        if new == block or self.worker is not None:
            return
        self.remember_pieces()
        self.audio_blocks = tuple(new if other.number == block.number else other for other in self.audio_blocks)
        self.refresh()

    def move_audio(self, number, at):
        block = self.block_of(number)
        if block:
            others = [other for other in self.audio_blocks if other.number != number]
            self.set_block(block, at=audio_track.free_place(others, max(0.0, at), block.length))

    def trim_audio(self, number, side, moved):
        block = self.block_of(number)
        if block is None:
            return
        self.read_shape(block.file)
        seconds = self.sound_shapes.get(block.file, (0.0, None))[0] or block.start + block.length
        low, high = audio_track.trim_range(self.audio_blocks, block, side, seconds)
        moved = max(low, min(high, moved))
        if side == "start":
            self.set_block(block, at=block.at + moved, start=block.start + moved, length=block.length - moved)
        else:
            self.set_block(block, length=block.length + moved)

    def change_audio_sound(self, number, points):
        """A block's sound line was changed: points in seconds of the block, kept in seconds of its file."""
        block = self.block_of(number)
        if block is None:
            return
        line = tuple((round(at, 3), level) for at, level in sound_line.moved(points, block.start))
        if len(line) <= 2 and all(level == sound_line.NORMAL for _at, level in line):
            line = ()
        self.set_block(block, line=line)

    def delete_audio(self, number):
        if self.block_of(number) and self.worker is None:
            self.remember_pieces()
            self.audio_blocks = tuple(block for block in self.audio_blocks if block.number != number)
            self.selected_audio = 0
            self.refresh()

    def split_place(self, block):
        """The playhead's moment when the block can be split there, else None."""
        at = self.playhead_seconds()
        return at if block.at + audio_track.SHORTEST <= at <= block.end - audio_track.SHORTEST else None

    def split_audio(self, number=None):
        """Split the chosen block (or the one numbered) at the playhead. False when there is none there."""
        block = self.block_of(number or self.selected_audio)
        at = self.split_place(block) if block else None
        if at is None or self.worker is not None:
            return False
        self.remember_pieces()
        self.block_count += 1
        first = replace(block, length=at - block.at)
        second = replace(block, number=self.block_count, at=at, start=block.start + at - block.at, length=block.end - at)
        self.audio_blocks = tuple(part for other in self.audio_blocks
                                  for part in ((first, second) if other.number == block.number else (other,)))
        self.selected_audio = second.number
        self.refresh()
        return True

    def copy_audio(self, number):
        block = self.block_of(number)
        if block:
            self.copied_audio = block
            self.ui.statusLabel.setText(f"Copied {Path(block.file).name}. Ctrl+V puts it after the selected audio")

    def paste_audio(self):
        """A copy of the copied block after the chosen one (or at the playhead), where there is room."""
        copied, chosen = self.copied_audio, self.block_of(self.selected_audio)
        if not self.merging() or copied is None or self.worker is not None:
            return
        at = audio_track.free_place(self.audio_blocks, chosen.end if chosen else self.playhead_seconds(), copied.length)
        self.remember_pieces()
        self.block_count += 1
        self.audio_blocks += (replace(copied, number=self.block_count, at=at),)
        self.selected_audio, self.merge_selected = self.block_count, None
        self.refresh()

    def audio_menu(self, number, where=None):
        block = self.block_of(number)
        if block is None:
            return
        menu = QMenu(self.ui)
        menu.addAction("Show in folder").triggered.connect(lambda: self.show_in_folder(block.file))
        menu.addSeparator()
        split = menu.addAction("Split at the playhead\tS")
        split.setEnabled(self.worker is None and self.split_place(block) is not None)
        split.triggered.connect(lambda: self.split_audio(number))
        menu.addAction("Copy\tCtrl+C").triggered.connect(lambda: self.copy_audio(number))
        paste = menu.addAction("Paste after\tCtrl+V")
        paste.setEnabled(self.copied_audio is not None and self.worker is None)
        paste.triggered.connect(self.paste_audio)
        remove = menu.addAction("Delete\tDel")
        remove.setEnabled(self.worker is None)
        remove.triggered.connect(lambda: self.delete_audio(number))
        menu.addSeparator()
        line, seconds = sound_line.moved(block.line, -block.start), block.length
        for text, action in (("Fade in", lambda: self.change_audio_sound(number, sound_line.faded(line, seconds))),
                             ("Fade out", lambda: self.change_audio_sound(number, sound_line.faded(line, seconds, at_end=True))),
                             ("Set volume…", lambda: self.ask_audio_volume(number, line, seconds)),
                             ("Reset sound", lambda: self.change_audio_sound(number, ()))):
            entry = menu.addAction(text)
            entry.setEnabled(self.worker is None and (bool(line) or text != "Reset sound"))
            entry.triggered.connect(action)
        self.show_menu(menu, where)

    def ask_audio_volume(self, number, line, seconds):
        level, ok = QInputDialog.getInt(self.ui, "Set volume", "Volume of the whole audio, in percent (100 is normal):",
                                        round(sound_line.level_at(line, 0)), 0, sound_line.LOUDEST, 10)
        if ok:
            self.change_audio_sound(number, ((0.0, level), (seconds, level)))

    # ----- projects (project_bar.py has the buttons; projects.py has the files, and tells what "content" holds)
    def project_data(self):
        """The work in Merge / Edit: the list, the cuts and the settings."""
        rows, numbers = [], {}
        for number, item in enumerate(self.items()):
            key, (start, end) = self.key_of(item), self.span_of(item)
            numbers[key] = number
            rows.append({"file": item.data(PATH_ROLE), "piece": int(key.partition(PIECE)[2] or 0), "start": start, "end": end,
                         "ticked": item.checkState() == Qt.CheckState.Checked})
            if item.data(SOUND_ROLE):
                rows[-1]["sound"] = [list(point) for point in item.data(SOUND_ROLE)]
        files = {row["file"] for row in rows}
        settings = {name: value for name, value in self.page_state().items() if name not in NOT_IN_PROJECTS}
        audio = {"audio": [audio_track.to_data(block) for block in self.audio_blocks]} if self.audio_blocks else {}
        return audio | {"rows": rows,
                "cuts": [[numbers[a], numbers[b], cut.transition, cut.seconds, cut.frames]
                         for (a, b), cut in self.merge_cuts.items() if a in numbers and b in numbers],
                "fills": [[path, fill] for path, fill in self.clip_fill.items() if path in files],
                "logo": self.logo_slots[self.logo_slot], "music": "", "settings": settings}

    def use_project(self, content):
        """Put a project on the page: its list in place of the one there, and its settings in the tabs."""
        files, keys = self.ui.fileList, []
        self.stop_playback()
        self.piece_undo.clear()
        files.blockSignals(True)
        files.clear()
        for row in content["rows"]:
            key = f"{row['file']}{PIECE}{row['piece']}" if row["piece"] else row["file"]
            self.piece_count = max(self.piece_count, row["piece"])  # new pieces get names of their own
            item = self.new_row(row["file"], key, tuple(tuple(point) for point in row.get("sound", ())) or None)
            files.addItem(item)
            if row["start"] is not None or row["end"] is not None:
                self.set_span(item, row["start"], row["end"])
            item.setCheckState(Qt.CheckState.Checked if row["ticked"] else Qt.CheckState.Unchecked)
            keys.append(key)
        files.setCurrentRow(0)
        files.blockSignals(False)
        self.audio_blocks, self.selected_audio = (), 0
        for block in content.get("audio", ()):
            self.block_count += 1
            self.audio_blocks += (audio_track.Block(self.block_count, block["file"], block["at"], block["start"],
                                                    block["length"], sound_line.tidy(block.get("line"))),)
        for row in content["rows"]:
            self.clip_fill.pop(row["file"], None)
        self.clip_fill |= {path: fill for path, fill in content["fills"] if fill in merging.FILLS}
        cuts = [[keys[a], keys[b], *cut] for a, b, *cut in content["cuts"]]
        # the logo is found as a preset's is: in its slot, or else put in an empty one
        # the Audio tab's audio is for Single / Batch: a project leaves it as it is
        settings = {name: value for name, value in content["settings"].items() if not name.startswith("music")}
        self.set_from_preset({"settings": settings | {"merge_cuts": cuts, "logo_path": content["logo"]}})
        if content["music"] and not content.get("audio"):
            self.audio_blocks = (self.block_from_tab(content["music"], content["settings"]),)
        if not content["logo"]:
            self.ui.useLogoCheck.setChecked(False)  # it had none, or it is gone: never another logo in its place
        self.ui.captionEdit.setPlainText(str(content["settings"].get("caption") or ""))  # an empty one too
        self.preset_name = ""
        self.fill_presets()
        self.select_video(files.currentItem())
        self.probe_clips()
        self.load_frames()
        self.refresh()

    def merge_project(self):
        """Merge what is open now, with the Gallery chosen in Merge's window: Save to Gallery on the Projects page."""
        self.saving_project = True
        try:
            self.start()  # its window is closed again when this returns; the merging goes on in the background
        finally:
            self.saving_project = False

    LENGTHS = (0.3, 0.5, 1.0, 1.5, 2.0, 3.0)  # seconds of a transition
    FRAME_COUNTS = (2, 4, 6, 8, 12)  # frames made anew for a Seamless cut

    def cut_menu(self, index, where=None):
        """The dropdown between two clips: how they meet."""
        pairs = self.pairs()
        if self.worker is not None or not 0 <= index < len(pairs):
            return
        self.merge_selected = pairs[index]
        self.refresh()
        cut = self.edited_cut()
        menu = QMenu(self.ui)
        for name in merging.TRANSITIONS:
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == cut.transition)
            action.setEnabled(name != merging.SEAMLESS or bool(video.RIFE))
            if merging.HINTS.get(name):
                action.setToolTip(merging.HINTS[name])
            action.triggered.connect(lambda _=False, n=name: self.set_cut(index, transition=n))
        more = menu.addMenu("More")
        for name in merging.MORE:
            action = more.addAction(name)
            action.setCheckable(True)
            action.setChecked(name == cut.transition)
            action.triggered.connect(lambda _=False, n=name: self.set_cut(index, transition=n))
        menu.setToolTipsVisible(True)
        if cut.kind is not None:
            menu.addSeparator()
            self.add_lengths(menu.addMenu("Length"), index, cut)
        menu.addSeparator()
        menu.addAction("Use this for all cuts").triggered.connect(self.use_for_all)
        self.show_menu(menu, where)

    def length_menu(self, index, where=None):
        """The dropdown under a cut's transition: how long it lasts."""
        pairs = self.pairs()
        if self.worker is not None or not 0 <= index < len(pairs):
            return
        self.merge_selected = pairs[index]
        self.refresh()
        cut = self.edited_cut()
        if cut.kind is None:
            return
        menu = QMenu(self.ui)
        self.add_lengths(menu, index, cut)
        self.show_menu(menu, where)

    def add_lengths(self, menu, index, cut):
        """Seconds for a transition, or the frames made anew for a Seamless cut."""
        if cut.kind == merging.SEAMLESS:
            for frames in self.FRAME_COUNTS:
                action = menu.addAction(f"{frames} frames")
                action.setCheckable(True)
                action.setChecked(cut.frames == frames)
                action.triggered.connect(lambda _=False, v=frames: self.set_cut(index, frames=v))
            return
        for seconds in self.LENGTHS:
            action = menu.addAction(f"{seconds:g} s")
            action.setCheckable(True)
            action.setChecked(abs(cut.seconds - seconds) < 0.01)
            action.triggered.connect(lambda _=False, v=seconds: self.set_cut(index, seconds=v))

    def show_menu(self, menu, where=None):
        """Open a menu (a timeline one where the mouse is). The tests answer it in its place."""
        menus.open_menu(menu, where or QCursor.pos())

    def clip_menu(self, path, where=None):
        item = self.item_of(path)
        if item is None:
            return
        menu = QMenu(self.ui)
        menu.addAction("Show in folder").triggered.connect(lambda: self.show_in_folder(file_of(path)))
        menus.add_copy_path(menu, file_of(path))
        menu.addAction("Leave out of the merge").triggered.connect(lambda: item.setCheckState(Qt.CheckState.Unchecked))
        menu.addSeparator()
        menu.addAction("Copy\tCtrl+C").triggered.connect(lambda: self.copy_piece(path))
        paste = menu.addAction("Paste after\tCtrl+V")
        paste.setEnabled(self.copied_piece is not None and self.worker is None)
        paste.triggered.connect(lambda: (self.ui.fileList.setCurrentItem(item), self.paste_piece()))
        remove = menu.addAction("Delete\tDel")
        remove.setEnabled(self.worker is None)
        remove.triggered.connect(lambda: self.delete_piece(path))
        menu.addSeparator()
        seconds, start = self.piece_seconds(item), self.span_of(item)[0] or 0.0
        line = sound_line.moved(item.data(SOUND_ROLE) or (), -start)  # in seconds of the clip, as the timeline has it
        for text, action in (("Fade in", lambda: self.change_sound(path, sound_line.faded(line, seconds))),
                             ("Fade out", lambda: self.change_sound(path, sound_line.faded(line, seconds, at_end=True))),
                             ("Set volume…", lambda: self.ask_clip_volume(path, line, seconds)),
                             ("Reset sound", lambda: self.change_sound(path, ()))):
            entry = menu.addAction(text)
            entry.setEnabled(self.worker is None and bool(seconds) and (bool(line) or text != "Reset sound"))
            entry.triggered.connect(action)
        self.show_menu(menu, where)

    def ask_clip_volume(self, key, line, seconds):
        """Set volume…: one level for the whole clip."""
        now = round(sound_line.level_at(line, 0))
        level, ok = QInputDialog.getInt(self.ui, "Set volume", "Volume of the whole clip, in percent (100 is normal):",
                                        now, 0, sound_line.LOUDEST, 10)
        if ok:
            self.change_sound(key, ((0.0, level), (seconds, level)))

    def check_sizes(self, rows, facts):
        """Mark each ticked clip that isn't the first clip's size with an orange mark in the list. Returns how many there are."""
        first = facts[0] if facts else None
        odd = 0
        self.ui.fileList.blockSignals(True)  # the marks aren't a change of the list
        for item in self.items():
            wanted = None
            if first and item in rows:
                fact = facts[rows.index(item)]
                if fact and (fact["width"], fact["height"]) != (first["width"], first["height"]):
                    wanted = (fact["width"], fact["height"])
                    odd += 1
            if item.data(WARN_ROLE) != wanted:
                item.setData(WARN_ROLE, wanted)
        self.ui.fileList.blockSignals(False)
        self.ui.fileList.viewport().update()
        return odd

    def fill_menu(self, row, where=None):
        """The orange mark of a clip that isn't the first clip's size: how it is fitted into the merged video."""
        item = self.ui.fileList.item(row)
        size = item.data(WARN_ROLE) if item else None
        first = next((self.clip_facts.get(file_of(key)) for key in self.ticked()), None)
        if not size or not first:
            return
        path = file_of(self.key_of(item))
        menu = QMenu(self.ui)
        menu.setMinimumWidth(380)
        title = menu.addAction(f"{Path(path).name} is {size[0]} × {size[1]}, "
                               f"the merged video is {first['width']} × {first['height']}")
        title.setEnabled(False)
        menu.addSeparator()
        choices = {"Blurred": "Fit, blurred background  (default)", "Black": "Fit, black bars",
                   "Fill": "Fill, cut off the edges"}
        tips = {"Blurred": "The whole clip, with an enlarged, blurred copy of itself around it",
                "Black": "The whole clip, with black around it",
                "Fill": "Enlarged until there's no empty space; what sticks out is cut off"}
        group = QActionGroup(menu)
        now = self.clip_fill.get(path, "Blurred")
        for fill, text in choices.items():
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(fill == now)
            action.setToolTip(tips[fill])
            group.addAction(action)
            action.triggered.connect(lambda _on=False, f=fill: self.set_fill(path, f))
        menu.setToolTipsVisible(True)
        self.show_menu(menu, where)

    def set_fill(self, path, fill):
        if fill == "Blurred":
            self.clip_fill.pop(path, None)  # the default is not kept
        else:
            self.clip_fill[path] = fill
        self.refresh()

    def probe_clips(self):
        """Read each clip's length and size in the background, for the merged length and the size hint."""
        missing = list(dict.fromkeys(file_of(key) for key in self.ticked() if file_of(key) not in self.clip_facts))
        if not missing or self.facts_task is not None:
            return

        def work():
            found = {}
            for path in missing:
                try:
                    found[path] = video.probe(path)
                except Exception:  # noqa: BLE001  said when saving
                    found[path] = None
            return found
        self.facts_task = Task(work, self)
        self.facts_task.done.connect(self.clips_probed)
        self.facts_task.start()

    def clips_probed(self, task):
        self.facts_task = None
        self.clip_facts |= task.result or {}
        self.refresh()
        self.probe_clips()  # any added meanwhile

    def load_frames(self):
        """A few frames of each ticked clip, for its block on the timeline."""
        missing = list(dict.fromkeys(file_of(key) for key in self.ticked() if file_of(key) not in self.clip_frames))
        if not missing or self.frames_task is not None:
            return
        if not Path(self.temp.name).is_dir():  # Kexvyn is closing: its temporary folder is gone
            return
        self.clip_frames.update(missing)
        folder = Path(self.temp.name) / "frames"
        folder.mkdir(exist_ok=True)
        start = len(list(folder.iterdir()))

        def work():
            found = {}
            for number, path in enumerate(missing):
                times = default_times(seconds_of(path) or 0)
                files = [folder / f"{start + number}_{i}.jpg" for i in range(len(times))]
                found[path] = [file for file, at in zip(files, times) if grab_frame(path, file, at)]
            return found
        self.frames_task = Task(work, self)
        self.frames_task.done.connect(self.frames_made)
        self.frames_task.start()

    def frames_made(self, task):
        self.frames_task = None
        for path, files in (task.result or {}).items():
            pictures = [picture for picture in (QImage(str(file)) for file in files) if not picture.isNull()]
            self.timeline.set_frames(path, pictures)
        self.load_frames()  # any added meanwhile

    def show_merge(self, s):
        ui = self.ui
        if not self.merging():
            return
        options = self.merge_options()
        pairs = self.pairs()
        if self.merge_selected and self.merge_selected not in pairs:  # its clips are no longer side by side
            self.merge_selected = None
        chosen = self.ticked()
        crossfades = any(cut.kind not in (None, merging.SEAMLESS) for cut in (self.merge_default, *self.merge_cuts.values()))
        ui.mergeCrossfadeCheck.setVisible(crossfades)
        rows = [item for item in self.items() if item.checkState() == Qt.CheckState.Checked]
        files = [file_of(key) for key in chosen]
        facts = [self.clip_facts.get(path) for path in files]
        known = [fact for fact in facts if fact]
        lengths = [self.piece_seconds(item) for item in rows]
        cuts = [merging.cut_for(options, *pair) for pair in pairs]
        name = self.projects.short_name()  # of the open project
        name, hint = (f"{name} · ", "") if name else ("", " · drag them into order")
        ui.mergeSummaryLabel.setVisible(bool(self.items()))  # an empty list says what to do itself
        counted = f"{len(chosen)} clip{'' if len(chosen) == 1 else 's'}"
        if not chosen:
            ui.mergeSummaryLabel.setText("Tick at least one clip")
        elif None not in lengths:
            total = merging.total_length(lengths, cuts)
            ui.mergeSummaryLabel.setText(f"{name}{counted} · {clock(total)} in all{hint}")
        else:
            ui.mergeSummaryLabel.setText(f"{name}{counted}{hint}")
        odd = self.check_sizes(rows, facts)
        ui.mergeSizeWarning.setVisible(bool(odd))
        if odd:
            first = facts[0]
            ui.mergeSizeWarning.setStyleSheet(f"color: {theme.color(RemoveButtonDelegate.WARN).name()};")
            ui.mergeSizeWarning.setText(
                f"{odd} {'clip isn’t' if odd == 1 else 'clips aren’t'} the size of the first "
                f"({first['width']} × {first['height']}). Click the orange mark in the list to choose how "
                f"{'it fits' if odd == 1 else 'they fit'}.")
        ui.mergeNameEdit.setPlaceholderText(f"{Path(files[0]).stem}{s.suffix}" if chosen else "The first clip's name")
        ui.mergeNameExample.setText(f"Saved as  {merging.output_path(files, s, options).name}" if chosen else
                                    "Without a name, the first clip's name and the ending above are used.")
        self.fit_clip_list()
        self.show_timeline(rows, pairs, cuts)
        ui.undoPiecesButton.setEnabled(bool(self.piece_undo) and self.worker is None)
        ui.previewTransitionsButton.setEnabled(bool(chosen) and self.worker is None)

    def show_timeline(self, rows, pairs, cuts):
        clips = [Clip(self.key_of(item), Path(item.data(PATH_ROLE)).name, self.piece_seconds(item), item.data(PATH_ROLE),
                      span_text(*self.span_of(item)) if item.data(SPAN_ROLE) else "",
                      sound_line.moved(item.data(SOUND_ROLE) or (), -(self.span_of(item)[0] or 0.0)))
                 for item in rows]
        gaps = []
        for cut in cuts:
            detail = "" if cut.kind is None else f"{cut.frames} frames" if cut.kind == merging.SEAMLESS else f"{cut.seconds:.1f} s"
            hint = merging.HINTS.get(cut.transition) or "One of FFmpeg's transitions."
            gaps.append(Gap(SHORT_NAMES.get(cut.transition, cut.transition), detail,
                            f"{cut.transition}{', ' + detail if detail else ''}\n{hint}\n"
                            f"Click the name to choose another{', or the length to change it' if detail else ''}."))
        lengths = [clip.seconds or DEFAULT_SECONDS for clip in clips]
        overlaps = merging.overlaps(lengths, cuts)
        covers, total = finished_spans(lengths, overlaps)
        self.merged_length = total
        self.clip_starts = {clip.path: sum(lengths[:number]) - sum(overlaps[:number]) for number, clip in enumerate(clips)}
        clips = [replace(clip, covers=span) for clip, span in zip(clips, covers)]
        blocks = [Audio(block.number, Path(block.file).name, block.at, block.start, block.length,
                        sound_line.moved(block.line, -block.start), block.file) for block in self.audio_blocks]
        for block in self.audio_blocks:
            self.read_shape(block.file)
        self.timeline.set_clips(clips, gaps, blocks, total)
        if self.selected_audio not in [block.number for block in self.audio_blocks]:
            self.selected_audio = 0
        current = self.current_key()
        self.timeline.select(current if any(clip.path == current for clip in clips) and not self.selected_audio else "",
                             pairs.index(self.merge_selected) if self.merge_selected in pairs else -1,
                             self.selected_audio)
        self.show_time()  # a piece split or trimmed: its time and playhead

    def ask_where_to_save_versions(self, chosen):
        """Saving files that came from the Gallery: in each item's versions folder, or in a chosen folder
        outside the gallery. Returns "item", the folder, or None when cancelled."""
        dialog = load_ui("version_save.ui", self.ui)
        from_gallery = [path for path in chosen if self.gallery_item_of(path)]
        others = len(chosen) - len(from_gallery)
        dialog.filesLabel.setText(
            (f"{len(from_gallery)} files from the Gallery" if len(from_gallery) > 1 else f"{Path(from_gallery[0]).name} is from the Gallery")
            + (f". The {others} other {'file is' if others == 1 else 'files are'} saved next to the original as usual."
               if others else "."))
        buttons = {"item": dialog.itemButton, "custom": dialog.customButton}
        group = QButtonGroup(dialog)
        for button in buttons.values():
            group.addButton(button)

        def show_folder(folder):
            text = os.path.normpath(folder) if folder else "Opens a folder picker. Not inside the gallery folder"
            dialog.customFolder.setToolTip(text if folder else "")
            dialog.customFolder.setText(dialog.customFolder.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 410))
        show_folder(self.outside_gallery)
        choice = ["custom" if self.version_where == "custom" and self.outside_gallery else "item"]

        def pick(key):
            if key == "custom":
                folder = QFileDialog.getExistingDirectory(dialog, "Save the edited files to",
                                                          self.outside_gallery or str(Path.home()))
                if folder and inside_a_gallery(folder):
                    QMessageBox.information(dialog, "Kexvyn", "Choose a folder outside the gallery folder.")
                    folder = ""
                if folder:
                    self.outside_gallery = folder
                    show_folder(folder)
                elif not self.outside_gallery:  # nothing chosen: the earlier choice stays
                    key = choice[0]
            choice[0] = key
            buttons[key].setChecked(True)
        for key, button in buttons.items():
            button.clicked.connect(lambda _=False, k=key: pick(k))
        buttons[choice[0]].setChecked(True)
        save = []
        dialog.saveButton.clicked.connect(lambda: (save.append(True), dialog.accept()))
        dialog.cancelButton.clicked.connect(dialog.reject)
        dialog.adjustSize()
        dialog.exec()
        dialog.deleteLater()
        if not save:
            return None
        self.version_where = choice[0]
        return "item" if choice[0] == "item" else self.outside_gallery

    def ask_where_to_save_own(self, own):
        """Saving a storyboard's own copies: the folder the user chooses for them, or None when cancelled."""
        folder = QFileDialog.getExistingDirectory(
            self.ui, "Save the storyboard's file to" if len(own) == 1 else f"Save the storyboard's {len(own)} files to",
            self.outside_gallery or str(Path.home()))
        if not folder:
            return None
        if inside_a_gallery(folder) or in_a_storyboard(Path(folder, "file")):
            QMessageBox.information(self.ui, "Kexvyn", "Choose a folder outside the gallery and the storyboard's own folder.")
            return None
        self.outside_gallery = folder  # suggested the next time
        return folder

    def ask_where_to_merge(self, chosen, settings):
        """Before merging: into the Gallery, into a chosen folder, or into the first clip's folder.
        Returns the folder to save in, or None when cancelled. Sets self.merge_to_gallery: the gallery
        folder the merged video goes into once it is made, or "" for none."""
        dialog = load_ui("merge_save.ui", self.ui)
        first = Path(chosen[0]).parent
        galleries = list(self.gallery.folders)
        # a Gallery copy's folder is a gallery item's own, and that of a storyboard's own copy is the storyboard's: never
        # saved into, so that choice isn't offered
        from_gallery = any(self.gallery_item_of(path) for path in chosen)
        buttons = {"gallery": dialog.galleryButton, "custom": dialog.customButton, "original": dialog.originalButton}
        offered = [key for key in buttons if not (key == "gallery" and not galleries)
                   and not (key == "original" and (from_gallery or in_a_storyboard(chosen[0])))]
        group = QButtonGroup(dialog)
        for key, button in buttons.items():
            group.addButton(button)
            button.setVisible(key in offered)
        for widget in (dialog.galleryFolder, dialog.alsoGalleryCheck):
            widget.setVisible(bool(galleries))
        dialog.originalFolder.setVisible("original" in offered)

        def show_folder(label, folder, empty=""):
            """A long folder is shortened in the middle to fit one line; the whole of it shows on hover."""
            text = os.path.normpath(folder) if folder else empty
            label.setToolTip(text if folder else "")
            label.setText(label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 410))
        show_folder(dialog.originalFolder, str(first))
        show_folder(dialog.customFolder, self.merge_custom_folder, "Opens a folder picker")
        # which gallery folder: the one the Gallery page shows, with a dropdown when there are several
        combo = dialog.galleryCombo
        for folder in galleries:
            combo.addItem(Path(folder).name or folder, folder)
        shown = str(self.gallery.gallery.root) if self.gallery.gallery else ""
        combo.setCurrentIndex(next((i for i, folder in enumerate(galleries) if same_folder(folder, shown)), 0))
        combo.setVisible(len(galleries) > 1)
        combo.currentIndexChanged.connect(lambda _i: show_folder(dialog.galleryFolder, combo.currentData()))
        if galleries:
            show_folder(dialog.galleryFolder, combo.currentData())
        dialog.alsoGalleryCheck.setChecked(self.merge_also_gallery)
        why = self.why_not_lossless(settings)
        dialog.losslessCheck.setEnabled(not why)
        dialog.losslessCheck.setChecked(self.merge_lossless and not why)
        dialog.losslessHint.setText(f"Not possible for this merge. {why}" if why else
                                    "The picture is copied exactly, so Quality isn't used. The sound is saved at 320 kbit/s.")
        # the name can be changed here; it starts as the name the merged video would get
        suggested = merging.output_path(chosen, replace(settings, outdir=""), self.merge_options()).stem
        automatic = merging.output_path(chosen, replace(settings, outdir=""),
                                        replace(self.merge_options(), name="")).stem
        dialog.nameEdit.setText(suggested)
        dialog.nameEdit.setPlaceholderText(automatic)
        dialog.nameEdit.selectAll()
        if (from_gallery or self.saving_project) and "gallery" in offered:
            start = "gallery"  # clips from the Gallery: the merged one goes back into it
        elif self.merge_where in offered and not (self.merge_where == "custom" and not self.merge_custom_folder):
            start = self.merge_where
        else:
            start = next(key for key in offered if key != "custom" or self.merge_custom_folder) \
                if any(key != "custom" or self.merge_custom_folder for key in offered) else "custom"
        choice = [start]

        def show_choice():
            buttons[choice[0]].setChecked(True)
            dialog.alsoGalleryCheck.setEnabled(choice[0] == "custom")

        def pick(key):
            if key == "custom":
                folder = QFileDialog.getExistingDirectory(dialog, "Save the merged video to",
                                                          self.merge_custom_folder or str(first))
                if folder:
                    self.merge_custom_folder = folder
                    show_folder(dialog.customFolder, folder)
                elif not self.merge_custom_folder:  # nothing chosen: the earlier choice stays
                    key = choice[0]
            choice[0] = key
            show_choice()
        for key, button in buttons.items():
            button.clicked.connect(lambda _=False, k=key: pick(k))
        show_choice()
        merge = []

        def merge_now():
            name = dialog.nameEdit.text().strip()
            if name.lower().endswith(".mp4"):
                name = name[:-4].strip()
            if any(char in NOT_IN_NAMES for char in name):
                QMessageBox.information(dialog, "Kexvyn", f"The merged video's name can't contain any of these:  "
                                                          f"{' '.join(NOT_IN_NAMES)}")
                return
            if choice[0] == "custom" and not self.merge_custom_folder:
                pick("custom")  # Merge with no folder picked yet: pick one now
                if not self.merge_custom_folder:
                    return
            if name != suggested:  # changed: it goes into the Merge tab's name box too (empty: the suggested name)
                self.ui.mergeNameEdit.setText("" if name == automatic else name)
            merge.append(True)
            dialog.accept()
        dialog.mergeButton.clicked.connect(merge_now)
        dialog.cancelButton.clicked.connect(dialog.reject)
        dialog.adjustSize()
        dialog.exec()
        gallery_folder = combo.currentData() or ""
        also = dialog.alsoGalleryCheck.isChecked()
        lossless_now = dialog.losslessCheck.isChecked()
        dialog.deleteLater()
        if not merge:
            return None
        self.lossless_now = lossless_now
        if not why:  # when it isn't possible the usual choice stays
            self.merge_lossless = lossless_now
        self.merging_to = choice[0]
        if not self.saving_project:  # that is about this video: the usual place stays
            self.merge_where = choice[0]
            self.merge_also_gallery = also
        if choice[0] == "gallery":
            # made in a folder of its own first, then copied into the gallery, then that folder goes
            self.merge_to_gallery = gallery_folder
            return tempfile.mkdtemp(prefix="merged-", dir=self.temp.name)
        self.merge_to_gallery = gallery_folder if choice[0] == "custom" and also else ""
        return self.merge_custom_folder if choice[0] == "custom" else ""

    def why_not_lossless(self, settings):
        """Why the ticked clips can't be joined without compressing them again; "" when they can."""
        names, pieces = self.ticked(), self.pieces()
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)  # a moment, with many clips
        try:
            return lossless.problem([merging.part_of(name, pieces) for name in names],
                                    merging.cuts_of(names, self.merge_options()), settings)
        finally:
            QGuiApplication.restoreOverrideCursor()

    def ready_to_merge(self, chosen):
        name = self.ui.mergeNameEdit.text().strip()
        options = self.merge_options()
        if not chosen:
            QMessageBox.information(self.ui, "Kexvyn", "Tick at least one clip.")
        elif any(char in NOT_IN_NAMES for char in name):
            QMessageBox.information(self.ui, "Kexvyn", f"The merged video's name can't contain any of these:  "
                                                       f"{' '.join(NOT_IN_NAMES)}")
        elif not video.RIFE and any(cut.kind == merging.SEAMLESS for cut in merging.cuts_of(chosen, options)):
            QMessageBox.information(self.ui, "Kexvyn", "Seamless cut needs RIFE, which is not part of this copy of "
                                                       "Kexvyn. Choose another transition.")
        else:
            return True
        return False

    # ----- smooth motion sample
    SAMPLE_SECONDS = 3

    def make_sample(self):
        """Save 3 seconds from where the preview is, with everything applied, and play them."""
        if self.sample is not None or self.worker is not None or not self.current:
            return
        settings = self.checked_settings()
        if settings is None:
            return
        source, where = self.current, self.player.position() / 1000
        try:
            length = video.probe(source)["duration"]
        except Exception:  # noqa: BLE001  shown when saving instead
            length = 0
        start = max(0.0, min(where, length - self.SAMPLE_SECONDS)) if length else 0.0
        self.sample_count = getattr(self, "sample_count", 0) + 1
        target = Path(self.temp.name) / f"sample {self.sample_count} - {settings.smooth}.mp4"
        settings = replace(settings, blocks=())  # the timeline's audio has its place in the merged video, not in a clip
        exporter = video.Exporter()
        task = Task(lambda: exporter.export(source, target, settings, start=start, length=self.SAMPLE_SECONDS), self)
        task.target, task.exporter, task.settings = target, exporter, settings
        task.done.connect(self.sample_made)
        self.sample = task, exporter
        self.stop_playback()
        self.ui.smoothSampleStatus.setText(f"Making a {self.SAMPLE_SECONDS}-second sample from {start:.0f} s…")
        self.refresh()
        task.start()

    def show_gpus(self, task=None):
        """The cards RIFE found, after Auto; the remembered one chosen when it is still there."""
        combo = self.ui.smoothGpuCombo
        if task is not None:
            self.gpu_task = None
            combo.blockSignals(True)
            while combo.count() > 1:
                combo.removeItem(1)
            for number, name in task.result or ():
                combo.addItem(name, number)
            combo.blockSignals(False)
        if self.wanted_gpu and combo.findText(self.wanted_gpu) > 0:
            combo.setCurrentIndex(combo.findText(self.wanted_gpu))
        if task is not None:
            self.refresh()

    def sample_made(self, task):
        self.sample = None
        self.refresh()
        if task.error:
            self.ui.smoothSampleStatus.setText("The sample could not be made.")
            if not task.exporter._cancel.is_set():
                QMessageBox.warning(self.ui, "Kexvyn", f"The sample could not be made:\n\n{task.error}")
            return
        s, exporter = task.settings, task.exporter
        if exporter.engine == "RIFE":
            card = self.ui.smoothGpuCombo.currentText() if s.gpu is not None else "the graphics card"
            how = f"with RIFE {video.rife_model(s.smooth_model).name.removeprefix('rife-')}, on {card}"
        elif s.smooth_engine == "Auto" and exporter.rife_problem:
            how = f"with FFmpeg, as RIFE could not be used: {exporter.rife_problem}"
        else:
            how = "with FFmpeg"
        self.ui.smoothSampleStatus.setText(f"Playing in your video player. Smoothed {how.rstrip('.')}.")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.target)))

    def start(self):
        if self.worker is not None:
            return
        if not video.FFMPEG or not video.FFPROBE:
            QMessageBox.critical(self.ui, "Kexvyn", "FFmpeg was not found. Install it, then restart Kexvyn.")
            return
        sources = [item.data(PATH_ROLE) for item in self.items()]
        # each file once: with Single / Batch, a file split into pieces is saved whole
        chosen = list(dict.fromkeys(item.data(PATH_ROLE) for item in self.items()
                                    if item.checkState() == Qt.CheckState.Checked))
        if not chosen:
            QMessageBox.information(self.ui, "Kexvyn",
                                    f"Tick at least one {self.noun()}." if sources else
                                    f"Add {'an image' if self.mode == 'image' else 'a clip' if self.mode == 'merge' else 'a video'} first.")
            return
        if self.merging() and not self.ready_to_merge(self.ticked()):
            return
        settings = self.checked_settings()
        if settings is None or not self.go_on_with_changes():
            return
        if self.merging():
            self.lossless_now = False
            folder = self.ask_where_to_merge(chosen, settings)
            if folder is None:
                return
            settings = replace(settings, outdir=folder)
        folders = {}
        if not self.merging() and not settings.outdir and any(self.gallery_item_of(path) for path in chosen):
            # "next to the file" would put the result among the gallery item's own files: ask where instead
            where = self.ask_where_to_save_versions(chosen)
            if where is None:
                return
            if where == "item":
                folders = {path: str(Path(*self.gallery_item_of(path), VERSIONS))  # gallery / item / versions
                           for path in chosen if self.gallery_item_of(path)}
            else:
                settings = replace(settings, outdir=where)
        own = [path for path in chosen if in_a_storyboard(path)]
        if not self.merging() and not settings.outdir and own:  # nor among the storyboard's own files
            where = self.ask_where_to_save_own(own)
            if where is None:
                return
            folders |= {path: where for path in own}
        if settings.outdir:
            try:
                if not Path(settings.outdir).is_absolute():
                    raise OSError("Use Browse to choose a folder.")
                Path(settings.outdir).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self.ui, "Kexvyn", f"Can't save to this folder:\n{settings.outdir}\n\n{exc}")
                return
        self.set_edited(None)
        self.stop_playback()
        self.transitions.cancel()  # saving gets the computer to itself
        self.failures = []
        self.last_saved = ""
        self.clear_marks()
        self.marks_with = self.fingerprint()
        if self.merging():
            self.merged = ""
            self.merge_made_from = self.made_from(self.ticked())
            self.worker = MergeThread(self.ticked(), settings, replace(self.merge_options(), lossless=self.lossless_now),
                                      self, pieces=self.pieces())
        else:
            self.worker = ExportThread(chosen, sources, settings, self, pictures=self.mode == "image", folders=folders)
        self.worker.progress.connect(self.export_progress)
        self.worker.saved.connect(self.export_saved)
        self.worker.failed.connect(self.export_failed)
        self.worker.finished.connect(self.export_finished)
        self.progress.begin("Merging" if self.merging() else "Saving")
        self.ui.startButton.setEnabled(False)
        self.ui.cancelButton.setEnabled(True)
        self.ui.cancelButton.show()
        self.ui.previewButton.setEnabled(False)
        self.remove_buttons.set_enabled(False)
        self.ui.smoothSampleButton.setEnabled(False)
        self.worker.start()

    def cancel(self):
        if self.worker is not None:
            self.ui.cancelButton.setEnabled(False)
            self.worker.cancel()

    def export_progress(self, fraction):
        self.progress.set(fraction)

    def item_of(self, key):
        """The row of a piece, by its name; or the first row of a file."""
        return next((item for item in self.items() if self.key_of(item) == key), None) or \
            next((item for item in self.items() if item.data(PATH_ROLE) == key), None)

    def made_from(self, keys):
        """What a merged clip is made of, for the Gallery: each file once, in order, with its gallery item
        when it is a Gallery copy (see Gallery.add)."""
        found = []
        for file in dict.fromkeys(file_of(key) for key in keys):
            entry = {"file": Path(file).name, "path": str(file)}
            belongs = self.gallery_item_of(file)
            if belongs:
                entry |= {"gallery": belongs[0], "id": belongs[1]}
            found.append(entry)
        return found

    def add_merged_to_gallery(self):
        """After a merge with "Add to the Gallery" (or "Also add to the Gallery"): the usual Add to Gallery
        window, then the merged video becomes a Gallery item. Made in a folder of its own, that folder then goes."""
        path, root = self.merged, self.merge_to_gallery
        made_here = self.merging_to == "gallery"  # in the temporary folder, not one the user chose
        self.merge_to_gallery = ""

        def added(ids):
            if made_here:
                shutil.rmtree(Path(path).parent, ignore_errors=True)
            if not ids:
                return
            media = Path(root) / ids[-1] / Path(path).name
            for item in self.items():  # the rows now point at the Gallery's copy
                mark = item.data(MARK_ROLE)
                if made_here and mark and mark[0] == "saved" and mark[1] == path:
                    item.setData(MARK_ROLE, ("saved", str(media)))
                    item.setToolTip(f"Merged into the Gallery, item {ids[-1]}\n"
                                    "Double-click to open it. Right-click to show it in its folder.")
        if self.gallery.add([path], made_from=self.merge_made_from, root=root, then=added) or not made_here:
            return
        # the Add to Gallery window was cancelled: the merged video is only in the temporary folder
        answer = QMessageBox.question(self.ui, "Kexvyn", "The merged video was not added to the Gallery. "
                                                         "Save it in a folder instead? Otherwise it is deleted.")
        folder = QFileDialog.getExistingDirectory(self.ui, "Save the merged video to", self.merge_custom_folder) \
            if answer == QMessageBox.StandardButton.Yes else ""
        if folder:
            target = free_path(folder, Path(path).name)
            shutil.move(path, target)
            for item in self.items():
                mark = item.data(MARK_ROLE)
                if mark and mark[0] == "saved" and mark[1] == path:
                    item.setData(MARK_ROLE, ("saved", str(target)))
                    item.setToolTip(f"Merged into {target}\nDouble-click to open it. Right-click to show it in its folder.")
        else:
            for item in self.items():
                if item.data(MARK_ROLE) and item.data(MARK_ROLE)[0] == "saved" and item.data(MARK_ROLE)[1] == path:
                    item.setData(MARK_ROLE, None)
                    item.setToolTip("")
        shutil.rmtree(Path(path).parent, ignore_errors=True)

    def export_saved(self, src, dst):
        belongs = None if isinstance(self.worker, MergeThread) else self.gallery_item_of(src)
        if belongs:
            try:  # an edited version: the Gallery shows it with the item it came from
                if Gallery(belongs[0]).add_edit(belongs[1], dst):
                    self.edits_saved = True
            except (OSError, ValueError):
                pass  # the saved file is fine; only the note in the gallery is missing
        self.last_saved = dst
        if isinstance(self.worker, MergeThread):
            self.merged = dst
        item = self.item_of(src)
        if item is not None:
            item.setData(MARK_ROLE, ("saved", dst))
            how = "Merged into" if isinstance(self.worker, MergeThread) else "Saved as"
            item.setToolTip(f"{how} {dst}\nDouble-click to open it. Right-click to show it in its folder.")

    def export_failed(self, path, reason):
        if not isinstance(self.worker, MergeThread) or not self.failures:  # a merge fails once, for all its videos
            self.failures.append(reason if isinstance(self.worker, MergeThread) else f"{Path(path).name}: {reason}")
        item = self.item_of(path)
        if item is not None:
            item.setData(MARK_ROLE, ("failed", reason))
            item.setToolTip(f"Not saved: {reason}")

    def export_finished(self):
        if self.edits_saved:
            self.edits_saved = False
            self.gallery.refresh()  # the new versions' badges
        worker, self.worker = self.worker, None
        cancelled = worker.cancelled
        worker.deleteLater()
        self.remove_buttons.set_enabled(True)
        self.refresh()
        self.ui.startButton.setEnabled(True)
        self.ui.cancelButton.setEnabled(False)
        self.ui.cancelButton.hide()
        loaded = self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.NoMedia,
                                                   QMediaPlayer.MediaStatus.InvalidMedia)
        self.ui.previewButton.setEnabled(loaded)
        if not cancelled:  # before any message, which waits for a click
            # merged only into the Gallery: the file is in a temporary folder, not one to open
            only_gallery = isinstance(worker, MergeThread) and self.merging_to == "gallery"
            belongs = self.gallery_item_of(worker.files[0]) if len(worker.files) == 1 else None
            if belongs and self.last_saved and not self.failures and not isinstance(worker, MergeThread):
                self.set_edited((worker.files[0], *belongs))
            back = bool(self.edited) and self.back_to_gallery and self.ui.pages.currentWidget() is self.ui.videoPage
            self.job_done("" if only_gallery or back else self.last_saved)
            if back:
                self.show_in_gallery()
        if cancelled:
            self.progress.end("Cancelled")
        elif self.failures:
            self.progress.end("Finished with errors")
            QMessageBox.warning(self.ui, "Kexvyn", f"The merged video was not saved:\n\n{self.failures[0]}"
                                if isinstance(worker, MergeThread) else
                                f"Some {self.noun(True)} were not saved:\n\n" + "\n\n".join(self.failures))
        else:
            self.progress.end("Completed")
        if isinstance(worker, MergeThread):
            if self.merge_to_gallery and self.merged and not cancelled and not self.failures:
                self.add_merged_to_gallery()
            elif self.merging_to == "gallery" and self.merged:  # stopped or failed: its folder goes
                shutil.rmtree(Path(self.merged).parent, ignore_errors=True)
            self.merge_to_gallery = ""

    def set_edited(self, edited):
        """Remember the one Gallery file that was just saved, for Show in Gallery; None hides the button."""
        self.edited = edited
        self.ui.showInGalleryButton.setVisible(edited is not None)

    def show_in_gallery(self):
        if self.edited:
            _file, root, item_id = self.edited
            self.ui.galleryPageButton.click()
            self.gallery.show_item(root, item_id)

    def gallery_place(self, path):
        """(gallery folder, item) of a file that is in one of the galleries on the list, or None."""
        if not in_a_gallery(path):
            return None
        folder = Path(path).parent
        root = self.gallery.listed(folder.parent)
        if root is None:  # path can be the real place of a gallery that is on the list by way of a folder link
            root = next((known for known in self.gallery.folders if Path(known).resolve() == folder.parent.resolve()), None)
        return (root, folder.name) if root else None

    def show_gallery_item(self, root, item_id):
        """Asked for in a window of its own (a storyboard's): Kexvyn's window comes to the front with that item."""
        self.come_forward()
        self.ui.galleryPageButton.click()
        self.gallery.show_item(root, item_id)

    def open_saved(self, item):
        """Double-click or the menu: open what the row was saved as."""
        mark = item.data(MARK_ROLE)
        if not mark or mark[0] != "saved":
            return
        if not Path(mark[1]).is_file():
            QMessageBox.information(self.ui, "Kexvyn", "That saved file is no longer there.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(mark[1]))

    def show_in_folder(self, path):
        if not Path(path).is_file():
            QMessageBox.information(self.ui, "Kexvyn", "That saved file is no longer there.")
        else:
            show_in_folder(path)

    def come_forward(self):
        """Kexvyn was started again: show this window, also when it is minimized."""
        ui = self.ui
        ui.setWindowState((ui.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        ui.show()
        ui.raise_()
        ui.activateWindow()
        self.come_forward_question()

    def come_forward_question(self):
        top = QApplication.activeModalWidget()  # a question that is open stays in front
        if top is not None:
            top.raise_()
            top.activateWindow()

    def shut_down(self):
        self.save_state()
        self.gallery.shut_down()
        self.feed.shut_down()
        self.overlay.shut_down()
        self.share.shut_down()
        self.projects_page.save_notes()
        self.projects.shut_down()
        self.notes.shut_down()
        self.generator.shut_down()
        self.prompts.shut_down()
        self.audio_page.shut_down()
        self.storyboards.shut_down()
        self.updater.shut_down()
        civitai.names.shut_down()
        civitai.names.found.disconnect(self.names_found)
        civitai.names.settingsWanted.disconnect(self.show_names_setting)
        models.shut_down()
        models.found.disconnect(self.names_found)
        if self.gpu_task is not None:
            self.gpu_task.wait()
        self.transitions.shut_down()
        if self.sample is not None:
            self.sample[1].cancel()
            self.sample[0].wait()
        for task in (self.facts_task, self.frames_task):
            if task is not None:
                task.wait()
        self.film_shown = ""  # the ones being read stop
        for thread in self.prompt_threads + self.keep_tasks + self.film_tasks:
            thread.wait()
        if self.metadata_window is not None:
            self.metadata_window.shut_down()
        self.player.setSource(QUrl())
        self.stop_music()  # also lets go of the added audio file
        for _seconds, task in self.sound_shapes.values():
            task.wait()  # a sound's shape being read
        for worker in (self.worker, self.quick[0] if self.quick else None):
            if worker is not None:
                worker.cancel()
                worker.wait()
        self.temp.cleanup()


MAC_FILE_WAIT = 300  # ms: how long a Mac start without a file waits for Finder to send one

LOG_HINT = ("If something in Kexvyn goes wrong unexpectedly, it is written to a text file on your computer. "
            "It is never sent anywhere. You can add it when you report a problem.")


STARTED = 1000  # this long after the window opened, in ms, this version of Kexvyn counts as one that works


def main():
    app = KexvynApp(sys.argv)
    app.setApplicationName("Kexvyn")
    app.setStyle("Fusion")  # the same base look on Windows, Mac and Linux
    if sys.argv[1:2] == ["--self-test"]:
        from .selftest import run
        return run(sys.argv[2])
    # --settings FILE: use other settings than your own, to try things out (a new file is a first start)
    settings, file = read_arguments(sys.argv[1:], state.STATE_FILE)
    only = OnlyOne(settings, file)
    if not only.claim():
        if not only.answered:
            QMessageBox.information(None, "Kexvyn", "Kexvyn is already open, but it doesn't answer.\n"
                                    "Close it, then start it again.")
        return 0
    error_log.start(settings.with_suffix(".errors.txt"))
    try:
        first = not settings.exists()  # asked before the window is made, as that soon writes it
        window = MainWindow(settings)
        app.aboutToQuit.connect(only.stop_listening)  # before shut_down, which may take a while
        app.aboutToQuit.connect(window.shut_down)

        def begin():
            wanted = file or app.opened
            app.show_opened = window.open_outside  # a Mac's files are opened as they come, from now on
            if wanted:  # only the viewer; the folders are asked about when Kexvyn's window first opens
                window.folders_unasked = first or window.folders_unasked
                window.open_outside(wanted)
            else:
                window.ui.show()
                window.open_start_page()
                if window.settings_damaged:
                    QTimer.singleShot(0, lambda: QMessageBox.warning(window.ui, "Kexvyn", window.settings_damaged))
                if first or window.folders_unasked:
                    QTimer.singleShot(0, window.ask_folders)  # once the program runs and its window is there
            QTimer.singleShot(STARTED, window.started)
        if sys.platform == "darwin" and not file:
            QTimer.singleShot(MAC_FILE_WAIT, begin)  # a moment for Finder to say which file, so no window flashes by
        else:
            begin()
        only.listen(window.asked_again)
        ended = app.exec()
        error_log.stop()
        return ended
    except Exception:
        error_log.python_error(*sys.exc_info())  # an error at the start, which ends Kexvyn
        error_log.stop()
        raise
    finally:
        only.release()
