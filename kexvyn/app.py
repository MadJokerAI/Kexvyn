"""Loads the Designer layout and connects it to behaviour.

Positions, sizes, text and colours live in ui/main_window.ui. This file finds
widgets by their objectName, so keep those names when editing the layout.
"""
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QObject, QRegularExpression, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QKeySequence, QShortcut, QFont, QFontDatabase, QIcon, QImage, QImageReader, QPixmap, QRegularExpressionValidator
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QApplication, QButtonGroup, QColorDialog, QFileDialog, QListWidgetItem, QMenu, QMessageBox

from . import __version__, comfy, exiftool, images, state, theme, video
from .color import Grade
from .gallery import IMAGE_EXTS
from .find import FindBar, TextFinder
from .gallery_page import GalleryPage, Task
from .update_window import Updater
from .metadata import MODES, Metadata, describe, parse_date, parse_extra
from .metadata_window import SIZES, MetadataWindow, set_text_size
from .motion_controls import POSITIONS, MotionControls
from .text import TextStyle
from .widgets import MARK_ROLE, RemoveButtonDelegate, copy_setting, copy_text, load_ui, redraw_settings, settings_text, show_settings, shown_settings

HERE = Path(__file__).resolve().parent
ICON_FILE = HERE / "assets" / "app.ico"
VIDEO_TYPES, IMAGE_TYPES = (" ".join("*" + ext for ext in exts) for exts in (video.VIDEO_EXTS, IMAGE_EXTS))
VIDEO_FILTER = f"Videos ({VIDEO_TYPES})"
IMAGE_FILTER = f"Images ({IMAGE_TYPES})"
VIDEO_HINT = "Drop videos or logos here"
IMAGE_HINT = "Drop images here"
PICTURE_FILTER = f"Images ({' '.join('*' + ext for ext in images.IMAGE_EXTS)})"  # the Images page reads TIFF too

# texts that differ on the Images page: widget, property, text there
IMAGE_TEXTS = (
    ("fileMetadataButton", "toolTip", "Every metadata tag of the selected image"),
    ("addVideoButton", "text", "+  Add images"),
    ("useLogoCheck", "text", "Add logo to images"),
    ("metadataKeepHint", "text", "The original metadata is kept. This is what the selected image has:"),
    ("metadataRemoveHint", "text", "Everything is removed: location, title, author, dates, camera and software "
                                   "details, and AI prompts. The colour profile stays, so the colours look the same."),
    ("metaOwnDateCheck", "text", "Keep each image's own date"),
    ("outputFolderLabel", "text", "Save finished images to"),
    ("outputFolderEdit", "placeholderText", "Same folder as each image"),
)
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
VOLUME_PRESETS = (0, 50, 100, 150, 200)


def volume_text(percent):
    return "Silent" if percent == 0 else f"{percent}%  ({20 * math.log10(percent / 100):+.1f} dB)"


def warmth_text(value):
    return "Neutral" if value == 0 else f"{'Warm' if value > 0 else 'Cool'} {abs(value)}"


class ExportThread(QThread):
    progress = Signal(float)  # whole batch, 0..1
    saved = Signal(str, str)  # file, what it was saved as
    failed = Signal(str, str)  # file, reason

    def __init__(self, files, sources, settings, parent=None, pictures=False):
        super().__init__(parent)
        self.files, self.sources, self.settings = files, sources, settings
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


class MainWindow(QObject):
    def __init__(self, state_file=state.STATE_FILE):
        super().__init__()
        self.ui = ui = load_ui("main_window.ui")
        self.state_file = state_file
        self.save_timer = QTimer(self, singleShot=True, interval=500)  # one write after a slider drag, not hundreds
        self.save_timer.timeout.connect(self.save_state)
        ui.versionLabel.setText(f"Kexvyn {__version__}")
        ui.setWindowIcon(QIcon(str(ICON_FILE)))
        self.temp = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
        self.logo = QImage()
        self.logo_file = ""  # the PNG copy of it that FFmpeg reads
        self.logo_cache = {}  # (path, time changed) -> (picture, PNG copy)
        self.logo_slots = [""] * 5  # the files that were chosen
        self.logo_slot = 0
        self.logo_undo = []  # earlier (slots, chosen slot)
        self.worker = None
        self.failures = []
        self.current = ""  # the video or picture in the preview
        self.marks_with = None  # the settings the marks in the list were saved with
        self.mode = "video"  # the Video or the Images page; both use the same controls
        self.page_data = {}  # the other page's settings, as saved in the settings file
        # each page's list: (path, ticked, mark, tooltip), the current row, and what the marks were saved with
        self.page_files = {"video": ([], -1, None), "image": ([], -1, None)}
        self.picture = QImage()  # the selected picture, upright
        self.picture_shown = None  # the options its canvas in the preview was made with
        self.video_texts = {}  # the Video page's texts, put back when leaving the Images page
        self.playing = False
        self.loading = False
        self.still_ms = 0
        self.show_tags("Select a video to see its metadata.")
        self.prompt_path = ""
        self.prompt_threads = []  # the last one is for the file being shown
        self.gallery = GalleryPage(ui, self)
        self.gallery.changed.connect(self.save_timer.start)
        self.gallery.metadataWanted.connect(self.show_metadata)
        self.metadata_window = None
        self.meta_points = 10  # text size of the metadata lists
        self.keep_tasks = []  # ExifTool reading the selected video, the last one for the video shown
        self.sample = None  # the smooth motion sample being made: (Task, Exporter)
        self.smooth_buttons = {"Off": ui.smoothOffButton, "2x": ui.smooth2xButton, "4x": ui.smooth4xButton,
                               "60 fps": ui.smooth60Button}
        self.quality_buttons = {"High": ui.qualityHighButton, "Balanced": ui.qualityBalancedButton,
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
        for buttons in self.image_buttons.values():
            group = QButtonGroup(self)
            for button in buttons.values():
                group.addButton(button)
                button.toggled.connect(self.refresh)
        for combo in (ui.imageSizeCombo, ui.imageCanvasCombo):
            combo.currentIndexChanged.connect(self.refresh)
        ui.dropLocationCheck.toggled.connect(self.refresh)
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

        for button, page in ((ui.videoPageButton, ui.videoPage), (ui.imagesPageButton, ui.videoPage),
                             (ui.metadataPageButton, ui.metadataPage),
                             (ui.galleryPageButton, ui.galleryPage)):
            button.clicked.connect(lambda _=False, b=button, p=page: self.show_page(p, b))
        ui.pages.setCurrentWidget(ui.videoPage)
        ui.videoPageButton.setChecked(True)
        ui.settingsTabs.setCurrentWidget(ui.logoTab)

        ui.setAcceptDrops(True)
        ui.installEventFilter(self)
        self.theme_mode = "Dark"
        self.settings_dialog = self.about_dialog = None
        self.updater = Updater(ui, lambda: self.worker is not None, self)
        self.updater.status.connect(self.update_status)
        self.check_updates_at_start = False  # off unless chosen in Settings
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
        self.prompt_find = FindBar(ui, "prompt", ui.promptSearchButton, self)
        self.prompt_finder = TextFinder([ui.positiveView, ui.negativeView, ui.promptSettingsView])
        self.prompt_find.changed.connect(self.find_prompts)
        self.prompt_find.stepped.connect(self.step_prompts)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), ui, self.open_find)
        ui.saveToGalleryButton.clicked.connect(self.save_to_gallery)
        ui.saveToGalleryButton.setEnabled(False)
        ui.promptMetadataButton.setEnabled(False)
        ui.promptMetadataButton.clicked.connect(lambda: self.show_metadata(self.prompt_path))
        ui.fileMetadataButton.setEnabled(False)
        ui.fileMetadataButton.clicked.connect(lambda: self.show_metadata(self.current))
        ui.fileList.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        ui.fileList.customContextMenuRequested.connect(self.file_menu)
        ui.fileList.itemDoubleClicked.connect(self.open_saved)

        ui.addVideoButton.clicked.connect(self.add_videos)
        ui.clearButton.clicked.connect(self.clear_videos)
        self.remove_buttons = RemoveButtonDelegate(ui.fileList, VIDEO_HINT)
        ui.fileList.setItemDelegate(self.remove_buttons)
        self.remove_buttons.removeClicked.connect(self.remove_video)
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
        for slider in (ui.textSizeSlider, ui.textBoxSizeSlider, ui.textMarginSlider,
                       ui.textOpacitySlider, ui.boxOpacitySlider):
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
        ui.cancelButton.clicked.connect(self.cancel)
        ui.startButton.setEnabled(True)
        ui.cancelButton.setEnabled(False)
        ui.progressBar.setRange(0, 1000)
        ui.progressBar.setValue(0)
        self.restore_state()
        self.refresh()
        if self.check_updates_at_start:
            QTimer.singleShot(3000, lambda: self.updater.check(quiet=True))

    # ----- remembered settings
    def remembered(self):
        """Widgets whose value each page keeps between sessions, by the name used in the file."""
        ui = self.ui
        sliders = {"size": ui.sizeSlider, "margin": ui.marginSlider, "opacity": ui.opacitySlider,
                   "text_size": ui.textSizeSlider, "text_box_size": ui.textBoxSizeSlider,
                   "text_margin": ui.textMarginSlider, "text_opacity": ui.textOpacitySlider,
                   "box_opacity": ui.boxOpacitySlider, **self.color_sliders,
                   "volume": ui.volumeSlider}
        checks = {"use_logo": ui.useLogoCheck, "mute": ui.muteCheck, "use_text": ui.useTextCheck,
                  "use_color": ui.useColorCheck, "meta_own_date": ui.metaOwnDateCheck,
                  "drop_location": ui.dropLocationCheck}
        choices = {"metadata": self.metadata_buttons, "smooth": self.smooth_buttons, "quality": self.quality_buttons,
                   **self.image_buttons}
        return sliders, checks, choices

    def shared(self):
        """Widgets both pages share: they are not part of the Video or Images page."""
        ui = self.ui
        return ({"gallery_thumb": ui.gallerySizeSlider},
                {"gallery_images": ui.galleryImagesCheck, "gallery_videos": ui.galleryVideosCheck})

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
        data |= {"caption": ui.captionEdit.toPlainText(), "text_font": ui.textFontCombo.currentFont().family()}
        data |= {"smooth_engine": video.ENGINES[ui.smoothEngineCombo.currentIndex()],
                 "smooth_model": ui.smoothModelCombo.currentData() or "",
                 "gpu": ui.smoothGpuCombo.currentText() if ui.smoothGpuCombo.currentIndex() > 0 else
                 self.wanted_gpu if self.gpu_task is not None else ""}
        data |= {"image_size": images.SIZES[ui.imageSizeCombo.currentIndex()],
                 "image_canvas": list(images.CANVASES)[ui.imageCanvasCombo.currentIndex()]}
        return data | {"logo_slot": self.logo_slot, "suffix": ui.suffixEdit.text(), "folder": ui.outputFolderEdit.text()}

    def save_state(self):
        self.save_timer.stop()
        here = self.page_state()
        data = dict(here if self.mode == "video" else self.page_data.get("video", {}))
        pictures = here if self.mode == "image" else self.page_data.get("image")
        if pictures:
            data["images"] = pictures
        sliders, checks = self.shared()
        data |= {name: slider.value() for name, slider in sliders.items()}
        data |= {name: check.isChecked() for name, check in checks.items()}
        data |= {name: not widget.isHidden() for name, widget in self.parts().items()}
        data |= {"meta_text_size": self.meta_points, "logo_slots": self.logo_slots, "theme": self.theme_mode,
                 "check_updates_at_start": self.check_updates_at_start,
                 "window": self.ui.saveGeometry().toBase64().toStdString()}
        state.save(self.state_file, data | self.gallery.save())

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
                if data.get(name) == key:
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
        if data.get("image_size") in images.SIZES:
            ui.imageSizeCombo.setCurrentIndex(images.SIZES.index(data["image_size"]))
        if text("image_canvas") in images.CANVASES:
            ui.imageCanvasCombo.setCurrentIndex(list(images.CANVASES).index(text("image_canvas")))
        if type(data.get("logo_slot")) is int and 0 <= data["logo_slot"] < 5:
            self.logo_slot = data["logo_slot"]

    def restore_state(self):
        """The Video page's settings are at the top of the file, the Images page's under "images"."""
        data = state.load(self.state_file)
        sliders, checks = self.shared()
        for name, slider in sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        for name, check in checks.items():
            if isinstance(data.get(name), bool):
                check.setChecked(data[name])
        for name in self.parts():
            if isinstance(data.get(name), bool):
                self.show_part(name, data[name])
        self.apply_page_state(data)
        if isinstance(data.get("images"), dict):
            self.page_data["image"] = data["images"]
        slots = data.get("logo_slots")
        if isinstance(slots, list) and len(slots) == 5 and all(isinstance(path, str) for path in slots):
            self.logo_slots = slots
        elif isinstance(data.get("logo"), str):  # saved before there were slots
            self.logo_slots[0] = data["logo"]
        self.show_logo()
        self.gallery.restore(data)
        if type(data.get("meta_text_size")) is int:
            self.meta_points = max(SIZES[0], min(SIZES[1], data["meta_text_size"]))
        set_text_size(self.ui.metadataView, self.meta_points)
        if data.get("theme") in theme.MODES:
            self.theme_mode = data["theme"]
        self.apply_theme()
        if isinstance(data.get("check_updates_at_start"), bool):
            self.check_updates_at_start = data["check_updates_at_start"]
        if isinstance(data.get("window"), str) and data["window"]:
            self.ui.restoreGeometry(QByteArray.fromBase64(data["window"].encode("utf-8")))

    # ----- app settings, light mode and About
    def parts(self):
        """Parts of the window that can be hidden in Settings, by the name used in the settings file."""
        return {"show_prompt_settings": self.ui.promptSettingsCard, "show_gallery_settings": self.ui.gallerySettingsView}

    def show_part(self, name, on):
        """Show or hide the ComfyUI settings on the Metadata or Gallery page."""
        if name == "show_prompt_settings":
            self.ui.promptSettingsCard.setVisible(on)
        else:
            self.ui.gallerySettingsLabel.setVisible(on)
            self.ui.galleryCopySettingsButton.setVisible(on)
            self.ui.gallerySettingsView.setVisible(on)
        self.save_timer.start()

    def apply_theme(self):
        theme.set_mode(self.theme_mode, self.ui, *filter(None, (self.settings_dialog, self.about_dialog)))
        self.ui.preview.update()
        redraw_settings()
        self.find_prompts()
        self.gallery.search_selected()
        self.gallery.fill_list()
        self.refresh()

    def system_theme_changed(self, *_):
        if self.theme_mode == "System":
            self.apply_theme()

    def pick_theme(self, mode):
        if mode != self.theme_mode:
            self.theme_mode = mode
            self.apply_theme()
            self.save_timer.start()

    def show_app_settings(self):
        if self.settings_dialog is None:
            self.settings_dialog = dialog = load_ui("app_settings.ui", self.ui)
            for mode in theme.MODES:
                getattr(dialog, f"theme{mode}Button").clicked.connect(lambda _=False, m=mode: self.pick_theme(m))
            dialog.showPromptSettingsCheck.toggled.connect(lambda on: self.show_part("show_prompt_settings", on))
            dialog.showGallerySettingsCheck.toggled.connect(lambda on: self.show_part("show_gallery_settings", on))
            dialog.checkUpdatesButton.clicked.connect(lambda: self.updater.check())
            dialog.checkUpdatesAtStartCheck.toggled.connect(self.pick_update_check)
            dialog.closeButton.clicked.connect(dialog.accept)
        dialog = self.settings_dialog
        dialog.checkUpdatesAtStartCheck.setChecked(self.check_updates_at_start)
        getattr(dialog, f"theme{self.theme_mode}Button").setChecked(True)
        dialog.showPromptSettingsCheck.setChecked(not self.ui.promptSettingsCard.isHidden())
        dialog.showGallerySettingsCheck.setChecked(not self.ui.gallerySettingsView.isHidden())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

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
            menu.addAction("Show the saved file's metadata", lambda: self.show_metadata(mark[1]))
            menu.addSeparator()
        elif mark:
            menu.addAction("Why it wasn't saved", lambda: QMessageBox.warning(
                self.ui, "Kexvyn", f"{item.text()} was not saved:\n\n{mark[1]}"))
            menu.addSeparator()
        menu.addAction("Show the original's metadata" if mark and mark[0] == "saved" else "Show all metadata",
                       lambda: self.show_metadata(item.data(PATH_ROLE)))
        menu.exec(files.viewport().mapToGlobal(where))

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
        for widget in (*self.slot_buttons, ui.loadLogoButton, ui.sizeSlider, ui.marginSlider, ui.opacitySlider):
            widget.setEnabled(s.use_logo)
        for widget in (ui.captionEdit, ui.textFontCombo, ui.textSizeSlider, ui.textBoxSizeSlider, ui.textMarginSlider,
                       ui.textColorButton, ui.boxColorButton, ui.textOpacitySlider, ui.boxOpacitySlider):
            widget.setEnabled(s.use_text)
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
        ui.textSizeValue.setText(f"{s.text.size_pct:.1f}% of height")
        ui.textBoxSizeValue.setText(f"{s.text.box_pct}% of width")
        ui.textMarginValue.setText(f"{s.text_margin_pct:.1f}%")
        ui.textOpacityValue.setText(f"{s.text.opacity}%")
        ui.boxOpacityValue.setText(f"{s.text.box_opacity}%")
        for key, button in self.color_buttons.items():
            ink = "#000000" if QColor(self.colors[key]).lightnessF() > 0.55 else "#ffffff"
            button.setText(self.colors[key])
            button.setStyleSheet(f"background: {self.colors[key]}; color: {ink}; "
                                 f"border: 1px solid {theme.color('#8b93a3').name()};")

    def settings(self):
        ui = self.ui
        return video.Settings(
            use_logo=ui.useLogoCheck.isChecked(), logo=self.logo_file,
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
                opacity=ui.textOpacitySlider.value(), box_opacity=ui.boxOpacitySlider.value()),
            text_margin_pct=ui.textMarginSlider.value() / 10, text_motion=self.motions["text"].motion(),
            volume=ui.volumeSlider.value(), mute=ui.muteCheck.isChecked(),
            crf=video.QUALITY["Small file" if ui.qualitySmallButton.isChecked() else
                              "Balanced" if ui.qualityBalancedButton.isChecked() else "High"],
            smooth=next((key for key, button in self.smooth_buttons.items() if button.isChecked()), "Off"),
            smooth_engine=video.ENGINES[ui.smoothEngineCombo.currentIndex()],
            smooth_model=ui.smoothModelCombo.currentData() or "", gpu=ui.smoothGpuCombo.currentData(),
            image=self.image_options(),
            suffix=ui.suffixEdit.text().strip(), outdir=ui.outputFolderEdit.text().strip())

    def fingerprint(self):
        """Everything a saved file depends on, to tell when the marks in the list stop being true."""
        return repr((self.mode, self.page_state(), self.logo_slots))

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
        self.ui.preview.set_settings(s, self.logo)
        self.ui.volumeValue.setText("Removed" if s.mute else volume_text(s.volume))
        self.ui.smoothSampleButton.setEnabled(s.smooth != "Off" and bool(self.current) and self.sample is None
                                              and self.worker is None)
        rife = bool(video.RIFE) and s.smooth_engine != "FFmpeg"
        self.ui.smoothModelCombo.setEnabled(rife and self.ui.smoothModelCombo.count() > 1)
        self.ui.smoothGpuCombo.setEnabled(rife and self.ui.smoothGpuCombo.count() > 1)
        self.ui.volumeHint.setText(
            "The preview can't play louder than 100%. You'll hear the boost in the finished video."
            if s.volume > 100 and not s.mute else "You can change this while the preview plays.")
        self.audio.setVolume(0 if s.mute else min(1.0, s.volume / 100))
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
            self.set_mode("image" if button is self.ui.imagesPageButton else "video")
        self.ui.pages.setCurrentWidget(page)
        if page is self.ui.galleryPage:
            self.gallery.shown()

    def set_mode(self, mode):
        """Video or Images: one page with the same controls, each with its own settings and list."""
        ui = self.ui
        if mode == self.mode:
            return
        if self.worker is not None or self.sample is not None:  # the list must not change while saving
            (ui.videoPageButton if self.mode == "video" else ui.imagesPageButton).setChecked(True)
            return
        self.stop_playback()
        self.page_data[self.mode] = self.page_state()
        self.page_files[self.mode] = ([(item.data(PATH_ROLE), item.checkState(), item.data(MARK_ROLE),
                                        item.toolTip()) for item in self.items()],
                                      ui.fileList.currentRow(), self.marks_with)
        self.mode = mode
        if self.page_data.get(mode):
            self.apply_page_state(self.page_data[mode])
        # the first time, the Images page starts from the Video page's settings
        self.show_mode()
        ui.fileList.blockSignals(True)
        ui.fileList.clear()
        files, row, marks_with = self.page_files[mode]
        for path, ticked, mark, tip in files:
            self.add_paths([path], select=False)
            item = ui.fileList.item(ui.fileList.count() - 1)
            item.setCheckState(ticked)
            if mark:
                item.setData(MARK_ROLE, mark)
                item.setToolTip(tip)
        self.marks_with = marks_with
        ui.fileList.setCurrentRow(row)
        ui.fileList.blockSignals(False)
        self.select_video(ui.fileList.currentItem())
        ui.progressBar.setValue(0)
        ui.progressBar.setFormat("%p%")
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
            ui.moveStillButton.setChecked(True)
            ui.textMoveStillButton.setChecked(True)
        for name in ("moveLabel", "movePicker", "moveHint", "textMoveLabel", "textMovePicker", "textMoveHint",
                     "previewButton"):
            getattr(ui, name).setVisible(not pictures)
        ui.dropLocationCheck.setVisible(pictures)
        for name, prop, text in IMAGE_TEXTS:
            widget = getattr(ui, name)
            if name not in self.video_texts:
                self.video_texts[name] = widget.property(prop)
            widget.setProperty(prop, text if pictures else self.video_texts[name])
        ui.imagesPageButton.setChecked(pictures)
        ui.videoPageButton.setChecked(not pictures)
        self.remove_buttons.set_hint(IMAGE_HINT if pictures else VIDEO_HINT)

    def noun(self, plural=False):
        word = "image" if self.mode == "image" else "video"
        return word + "s" if plural else word

    def eventFilter(self, watched, event):
        if watched is self.ui.fileList and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.ui.fileList.currentRow() >= 0:
                self.remove_video(self.ui.fileList.currentRow())
                return True
            return False
        if event.type() in (QEvent.Type.DragEnter, QEvent.Type.Drop):
            paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
            if paths:
                event.setDropAction(Qt.DropAction.CopyAction)  # the files stay where they are
                event.accept()
                if event.type() == QEvent.Type.Drop:
                    self.drop(paths)
                return True
        return False

    def drop(self, paths):
        ui = self.ui
        if ui.pages.currentWidget() is ui.metadataPage:
            self.read_prompts(paths[0])
        elif ui.pages.currentWidget() is ui.galleryPage:
            # not inside the drop itself: the dialog would freeze the program the files came from
            QTimer.singleShot(0, lambda: self.gallery.add(paths))
        elif ui.pages.currentWidget() is ui.videoPage and self.mode == "image":
            self.add_paths([path for path in self.with_folders(paths) if images.is_image(path)])
        elif ui.pages.currentWidget() is ui.videoPage:
            found = self.with_folders(paths)
            self.add_paths([path for path in found if path.lower().endswith(video.VIDEO_EXTS)])
            pictures = [path for path in found if images.is_image(path)]
            if pictures:  # not inside the drop itself: the window would freeze the program the files came from
                QTimer.singleShot(0, ui, lambda: self.ask_about_pictures(pictures))  # not after the window closed

    def ask_about_pictures(self, pictures):
        """Pictures dropped on the Video page: a logo (in which slot), or pictures for the Images page?"""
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
            if rows:
                show_settings(self.ui.promptSettingsView, rows)
            else:
                show_settings(self.ui.promptSettingsView, [])
                self.ui.promptSettingsView.setPlainText(problem or "No ComfyUI settings were found in this file.")
            self.enable_prompt_copies()
            self.find_prompts()

    # ----- find
    def open_find(self):
        if self.ui.pages.currentWidget() is self.ui.metadataPage:
            self.prompt_find.open()
        elif self.ui.pages.currentWidget() is self.ui.galleryPage:
            self.gallery.find.open()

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

    def add_videos(self):
        if self.mode == "image":
            paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add images", "", PICTURE_FILTER)
        else:
            paths, _ = QFileDialog.getOpenFileNames(self.ui, "Add video", "", VIDEO_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths, select=True):
        listed = {item.data(PATH_ROLE) for item in self.items()}
        added = None
        for path in paths:
            if path in listed:
                continue
            item = QListWidgetItem(Path(path).name)
            item.setData(PATH_ROLE, path)
            item.setToolTip(path)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.ui.fileList.addItem(item)
            added = added or item
        if added and select:
            self.ui.fileList.setCurrentItem(added)

    def remove_video(self, row):
        """Take one video off the list. The file itself stays."""
        if self.worker is not None:  # the list must not change while saving
            return
        files = self.ui.fileList
        was_current = row == files.currentRow()
        files.takeItem(row)
        if was_current:
            files.setCurrentRow(min(row, files.count() - 1))
            if files.count() == 0:
                self.select_video(None)

    def clear_videos(self):
        self.ui.fileList.clear()
        self.select_video(None)

    def select_video(self, item, _previous=None):
        self.playing = False
        self.style_play_button()
        self.current = item.data(PATH_ROLE) if item else ""
        self.loading = False
        self.player.setSource(QUrl())
        self.ui.previewButton.setEnabled(False)
        self.show_tags(f"Select {'an image' if self.mode == 'image' else 'a video'} to see its metadata.")
        self.ui.fileMetadataButton.setEnabled(bool(self.current))
        self.picture, self.picture_shown = QImage(), None
        if self.mode == "image":
            self.select_picture()
            return
        self.ui.smoothSampleButton.setEnabled(bool(self.current) and self.settings().smooth != "Off"
                                              and self.sample is None and self.worker is None)
        if not self.current:
            self.ui.preview.set_video((1920, 1080), "Add a video to see it here")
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
        self.still_ms = int(min(1.0, info["duration"] * 0.1) * 1000)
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
        if self.current and self.mode == "video" and frame.isValid():
            image = frame.toImage()
            if not image.isNull():
                # startTime is in microseconds, and negative when the video doesn't say
                time = frame.startTime() / 1e6 if frame.startTime() >= 0 else self.player.position() / 1000
                self.ui.preview.set_frame(image, time if self.playing else None)

    def show_still(self):
        self.player.pause()
        self.player.setPosition(self.still_ms)

    def media_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.loading:
            self.loading = False  # seeking reports LoadedMedia again
            self.ui.previewButton.setEnabled(self.worker is None)
            self.show_still()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop_playback()

    def media_error(self, _error, _text):
        self.playing = False
        self.style_play_button()
        self.ui.previewButton.setEnabled(False)
        self.ui.preview.set_video(self.ui.preview.video_size, "This video can't be previewed, but it may still export")

    def toggle_playback(self):
        if self.playing:
            self.stop_playback()
            return
        self.playing = True
        self.style_play_button()
        self.player.setPosition(0)
        self.player.play()

    def stop_playback(self):
        if self.playing:
            self.playing = False
            self.style_play_button()
            self.ui.preview.set_frame(self.ui.preview.frame)  # back to the editing view
            self.show_still()

    def style_play_button(self):
        self.ui.previewButton.setText("Stop" if self.playing else "Preview")

    # ----- logo
    def read_logo(self, path):
        """The picture and the PNG copy of it for FFmpeg, or None if it can't be opened."""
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
            self.logo_cache[key] = image, str(copy)
        return self.logo_cache[key]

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
        self.logo, self.logo_file = (self.read_logo(path) if path else None) or (QImage(), "")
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
        chosen = [item.data(PATH_ROLE) for item in self.items() if item.checkState() == Qt.CheckState.Checked]
        if not chosen:
            QMessageBox.information(self.ui, "Kexvyn",
                                    f"Tick at least one {self.noun()}." if sources else
                                    f"Add {'an image' if self.mode == 'image' else 'a video'} first.")
            return
        settings = self.checked_settings()
        if settings is None:
            return
        if settings.outdir:
            try:
                if not Path(settings.outdir).is_absolute():
                    raise OSError("Use Browse to choose a folder.")
                Path(settings.outdir).mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                QMessageBox.warning(self.ui, "Kexvyn", f"Can't save to this folder:\n{settings.outdir}\n\n{exc}")
                return
        self.stop_playback()
        self.failures = []
        self.clear_marks()
        self.marks_with = self.fingerprint()
        self.ui.progressBar.setFormat("%p%")
        self.ui.progressBar.setValue(0)
        self.worker = ExportThread(chosen, sources, settings, self, pictures=self.mode == "image")
        self.worker.progress.connect(self.export_progress)
        self.worker.saved.connect(self.export_saved)
        self.worker.failed.connect(self.export_failed)
        self.worker.finished.connect(self.export_finished)
        self.ui.startButton.setEnabled(False)
        self.ui.cancelButton.setEnabled(True)
        self.ui.previewButton.setEnabled(False)
        self.remove_buttons.set_enabled(False)
        self.ui.smoothSampleButton.setEnabled(False)
        self.worker.start()

    def cancel(self):
        if self.worker is not None:
            self.ui.cancelButton.setEnabled(False)
            self.worker.cancel()

    def export_progress(self, fraction):
        self.ui.progressBar.setValue(round(fraction * 1000))

    def item_of(self, path):
        return next((item for item in self.items() if item.data(PATH_ROLE) == path), None)

    def export_saved(self, src, dst):
        item = self.item_of(src)
        if item is not None:
            item.setData(MARK_ROLE, ("saved", dst))
            item.setToolTip(f"Saved as {dst}\nDouble-click to open it. Right-click to show it in its folder.")

    def export_failed(self, path, reason):
        self.failures.append(f"{Path(path).name}: {reason}")
        item = self.item_of(path)
        if item is not None:
            item.setData(MARK_ROLE, ("failed", reason))
            item.setToolTip(f"Not saved: {reason}")

    def export_finished(self):
        worker, self.worker = self.worker, None
        cancelled = worker.cancelled
        worker.deleteLater()
        self.remove_buttons.set_enabled(True)
        self.refresh()
        self.ui.startButton.setEnabled(True)
        self.ui.cancelButton.setEnabled(False)
        loaded = self.player.mediaStatus() not in (QMediaPlayer.MediaStatus.NoMedia,
                                                   QMediaPlayer.MediaStatus.InvalidMedia)
        self.ui.previewButton.setEnabled(loaded)
        if cancelled:
            self.ui.progressBar.setValue(0)
            self.ui.progressBar.setFormat("Cancelled")
        elif self.failures:
            self.ui.progressBar.setFormat("Finished with errors")
            QMessageBox.warning(self.ui, "Kexvyn", f"Some {self.noun(True)} were not saved:\n\n" + "\n\n".join(self.failures))
        else:
            self.ui.progressBar.setFormat("Completed")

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
        elif sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(Path(path))])  # noqa: S603,S607
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])  # noqa: S603,S607
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    def shut_down(self):
        self.save_state()
        self.gallery.shut_down()
        self.updater.shut_down()
        if self.gpu_task is not None:
            self.gpu_task.wait()
        if self.sample is not None:
            self.sample[1].cancel()
            self.sample[0].wait()
        for thread in self.prompt_threads + self.keep_tasks:
            thread.wait()
        if self.metadata_window is not None:
            self.metadata_window.shut_down()
        self.player.setSource(QUrl())
        if self.worker is not None:
            self.worker.cancel()
            self.worker.wait()
        self.temp.cleanup()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Kexvyn")
    app.setStyle("Fusion")  # the same base look on Windows, Mac and Linux
    if sys.argv[1:2] == ["--self-test"]:
        from .selftest import run
        return run(sys.argv[2])
    window = MainWindow()
    app.aboutToQuit.connect(window.shut_down)
    window.ui.show()
    return app.exec()
