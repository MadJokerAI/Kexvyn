"""The dropdowns in Settings: for each, its choices as (the value kept in the settings file, the text, an explanation
shown when the mouse is over it). The window itself is ui/app_settings.ui; what a choice does is in app.py."""
import textwrap

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from .feed_page import SAVE_NEW, SAVE_ORIGINAL, VIEWER, WINDOWS
from .sounds import OFF
from .viewer import (AGAIN_ANOTHER, AGAIN_ASK, AGAIN_SAME, FOLLOW_EACH, FOLLOW_STAY, HEARD_ALL, HEARD_FRONT, SIDE_CENTER, SIDE_KEXVYN, SIDE_LEFT, SIDE_RIGHT, SIZE_LAST, SIZE_MAXIMIZED, SIZE_PICTURE,
                     SIZE_WINDOW)

BADGE_CHOICES = tuple((size, name, f"{size} pixels across. Smaller on a small thumbnail, so the picture still shows")
                      for size, name in zip((22, 33, 44), ("Small", "Medium", "Large")))  # gallery_page.BADGE_SIZES
UNDER_PROMPTS = (("show", "Show", "In a box under the prompts"),  # the ComfyUI settings
                 ("hide", "Hide", "Not on this page"),
                 ("expand", "Expand", "A Settings bar under the prompts. Its arrow opens them, as in the viewer"))

CHOICES = {
    "themeCombo": (
        ("Dark", "Dark", ""),
        ("Light", "Light", ""),
        ("System", "Same as system", "Follows the light or dark choice in your computer's settings")),
    "whenDoneCombo": (
        ("nothing", "Do nothing", "Only the Start button and the list show that it is done"),
        ("sound", "Play a sound", "A short, soft sound. Choose it to hear it"),
        ("folder", "Open the folder", "Opens the folder with the saved file selected. For several files, the last one's folder")),
    "messageTimeCombo": tuple((seconds, f"{seconds} seconds", "") for seconds in (5, 10, 20, 30, 60)),
    "metadataStartCombo": (
        ("last", "Same as last time", "As you left it when Kexvyn was closed"),
        ("Keep", "Always Keep", "Starts on Keep: the original metadata stays in the saved files"),
        ("Remove", "Always Remove all", "Starts on Remove all: no prompts, location or other metadata in the saved files")),
    "civitaiSiteCombo": (
        ("civitai.com", "civitai.com", "Civitai's normal website"),
        ("civitai.red", "civitai.red (adult)", "Civitai's website that also shows adult content (NSFW)")),
    "openWithCombo": (
        (VIEWER, "Kexvyn's viewer", "Large, inside Kexvyn: the mouse wheel and arrow keys go through the Feed's files"),
        (WINDOWS, "The Windows program", "The program Windows uses for this kind of file")),
    "viewerSizeCombo": (
        (SIZE_WINDOW, "Kexvyn's size", "As large as Kexvyn's own window"),
        (SIZE_MAXIMIZED, "Maximized", "Fills the screen, with the title bar still there"),
        (SIZE_PICTURE, "Picture's size",
         "Fitted around the picture or clip at its real size, or as large as the screen has room for"),
        (SIZE_LAST, "Last used", "The size and place it had when you closed it")),
    "viewerSideCombo": (
        (SIDE_LEFT, "Left", "At the left edge of the screen Kexvyn is on"),
        (SIDE_CENTER, "Centered", "In the middle of the screen Kexvyn is on"),
        (SIDE_RIGHT, "Right", "At the right edge of the screen Kexvyn is on"),
        (SIDE_KEXVYN, "Over Kexvyn", "Over the middle of Kexvyn's own window, wherever that is")),
    "viewerAgainCombo": (
        (AGAIN_SAME, "Use the same window", "One viewer at a time: it shows the new file"),
        (AGAIN_ANOTHER, "Open another window", "Each time a new viewer, a little to the side of the one before"),
        (AGAIN_ASK, "Ask each time", "A question: another window, or the same one")),
    "viewerFollowCombo": (
        (FOLLOW_EACH, "Select each file", "The page behind the viewer selects the file you go to, and shows its details"),
        (FOLLOW_STAY, "Stay on the selected item", "The page keeps what you had selected, however far you go in the viewer")),
    "viewerHeardCombo": (
        (HEARD_FRONT, "Only the one in front", "The others play without sound until you click them"),
        (HEARD_ALL, "All of them", "Every open viewer plays its sound; M or the sound button turns off one of them")),
    "volumeStartCombo": (
        ("last", "Last used", "The volume you last set in the viewer"),
        ("fixed", "Always the same", "The volume you pick below, whatever it was the last time")),
    "endSoundCombo": (
        (OFF, "No sound", "The viewer only stays on that file"),
        ("tap", "Tap", "A light tap"),
        ("drop", "Drop", "Like a drop of water"),
        ("chime", "Chime", "A small bell, the longest of them"),
        ("bump", "Bump", "A low, soft bump")),
    "saveModeCombo": (
        (SAVE_NEW, "As a new file (_edit)", "Beside the original, which is kept as it is"),
        (SAVE_ORIGINAL, "Over the original", "The original file is replaced by the edited picture")),
    "promptSettingsCombo": (
        ("show", "Show", "In a box beside the prompts"),
        *UNDER_PROMPTS[1:]),
    "gallerySettingsCombo": UNDER_PROMPTS,
    "markedPlaceCombo": (
        ("bottom", "Bottom", "Below all the categories"),
        ("top", "Top", "Above All and the categories")),
    "feedSettingsCombo": UNDER_PROMPTS,
    "badgeSizeCombo": BADGE_CHOICES,
    "editBadgeSizeCombo": BADGE_CHOICES,
    "frameSizeCombo": ((0, "Off", "No frame"),
                       *((size, f"{size} px", f"A frame {size} pixels wide") for size in (1, 2, 3, 4))),
    "overlaySizeCombo": ((10, "Small", "10 pixels"), (12, "Medium", "12 pixels"), (15, "Large", "15 pixels")),
    "mergeWhereCombo": (
        ("original", "First clip's folder", "Beside the first of the clips you merge"),
        ("custom", "A folder I choose", "Always the same folder: the one below"),
        ("gallery", "The Gallery", "The merged clip becomes a Gallery item")),
}


def values(name):
    """What this dropdown can be set to, to check what the settings file says."""
    return [value for value, _text, _tip in CHOICES[name]]


def break_tips(dialog):
    """Long explanations on several lines: Qt shows a text on one line, however long it is."""
    for widget in dialog.findChildren(QWidget):
        if widget.toolTip():
            widget.setToolTip(textwrap.fill(widget.toolTip(), 70))


def fill(dialog):
    for name in CHOICES:
        combo = getattr(dialog, name)
        for value, text, tip in CHOICES[name]:
            combo.addItem(text, value)
            combo.setItemData(combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)


def fill_pages(combo, order, texts):
    """The Start page dropdown: every page, in the order of the buttons at the top, and the one used last.
    texts: page name -> what its button says."""
    combo.clear()
    for page in order:
        combo.addItem(texts[page], page)
        combo.setItemData(combo.count() - 1, f"Always start on {texts[page]}", Qt.ItemDataRole.ToolTipRole)
    combo.addItem("Last used", "last")
    combo.setItemData(combo.count() - 1, "Start on the page that was open when Kexvyn was closed",
                      Qt.ItemDataRole.ToolTipRole)


def show(combo, value):
    """Show this choice, without it counting as picked by the user."""
    combo.setCurrentIndex(combo.findData(value))


def allow(combo, value, on):
    """Make one of the choices grey, or not."""
    combo.model().item(combo.findData(value)).setEnabled(on)
