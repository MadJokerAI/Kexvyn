"""One look for every menu a button or a right click opens, so it is easy to see that its rows can be clicked.

Each row gets an icon when its text is in ICONS below, and otherwise a small blue dot. In a menu where one row is the
choice in use now, that row has a check in place of the dot. The row under the mouse changes colour a little.
A row that can't be used now is grey, without a dot.
"""
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu

from . import icons, theme
from .gallery import NO_CATEGORY
from .widgets import copy_text

# what a row says (without its key, as in "Delete  Del") -> its icon in icons.py
ICONS = {
    "Save a copy…": "folder", "Copy": "copy", "Copy path": "copy", "E-mail…": "mail", "Add a website…": "globe",
    "Open saved file": "eye", "View": "eye", "Show in folder": "folder", "Open folder": "folder", "Choose where projects are saved…": "folder",
    "Show all metadata": "info", "Show the original's metadata": "info", "Show the saved file's metadata": "info",
    "Why it wasn't saved": "alert", "Delete": "bin", "Remove…": "bin", "Set volume…": "sound",
    "Compare": "compare", "Compare with…": "compare",
}
BLUE = "#60a5fa"
STYLE = """
QMenu { background: #1d2027; color: #e8eaf0; border: 1px solid #363b46; padding: 5px; }
QMenu::item { background: transparent; padding: 7px 26px 7px 8px; border-radius: 6px; }
QMenu::item:selected { background: #363b46; }
QMenu::item:disabled { background: transparent; color: #6b7280; }
QMenu::icon { padding-left: 8px; }
QMenu::separator { height: 1px; background: #363b46; margin: 5px 8px; }
QMenu QCheckBox { background: transparent; border-radius: 6px; padding: 7px 14px 7px 8px; }
QMenu QCheckBox:hover { background: #363b46; }
"""


def dress(menu):
    """Give the menu, and the menus inside it, this look. Call it when all the rows are there."""
    menu.setStyleSheet(theme.convert(STYLE))
    add_icons(menu)


def add_icons(menu):
    off = theme.color(theme.OFF).name()
    for action in menu.actions():
        if action.isSeparator() or not action.text() or action.property("own_icon"):
            continue
        name, colour = action.property("icon_name") or ICONS.get(action.text().split("\t")[0]), theme.TEXT
        if action.property("plain"):
            name = None
        if name is None:
            if not action.isEnabled():
                continue  # nothing to click: no dot
            name, colour = "check" if action.isCheckable() and action.isChecked() else "dot", BLUE
        action.setIcon(QIcon(icons.icon(name, theme.color(colour).name(), 16, off)))
        action.setIconVisibleInMenu(True)  # Macs leave them out otherwise
        inside = action.menu()
        if isinstance(inside, QMenu):
            add_icons(inside)


def fill_places(menu, places, here, choose, new):
    """Move to category: a row for each place (category, subcategory, sub-subcategory), further in for each level. The one
    the item is in now (here) is grey. choose(place) is called with the one clicked, and new() for New category…"""
    for place in places:
        names = [name for name in place if name] or [NO_CATEGORY]
        row = menu.addAction("      " * (len(names) - 1) + names[-1].replace("&", "&&"),  # a single & would underline a letter
                             lambda place=place: choose(place))
        row.setEnabled(place != here)
        row.setProperty("plain", True)  # a category named Copy or View doesn't get that icon
    menu.addSeparator()
    menu.addAction("New category…", new)


def add_copy_path(menu, *paths, text="Copy path"):
    """A row that copies where the file is, whole and in quotation marks: "D:\\ComfyUI\\output\\fox.mp4", as Windows' own
    Copy as path does. Several files: a line for each."""
    row = menu.addAction(text if len(paths) == 1 else f"Copy {len(paths)} paths",
                         lambda: copy_text("\n".join(f'"{Path(path)}"' for path in paths)))
    row.setProperty("icon_name", "copy")


def open_menu(menu, where):
    """Show the menu there, and wait until something is chosen or it is closed."""
    dress(menu)
    menu.exec(where)
