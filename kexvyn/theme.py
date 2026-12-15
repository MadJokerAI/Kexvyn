"""Dark and light mode.

The layouts in ui/ are styled dark in Qt Widgets Designer. Light mode swaps each
dark colour for its partner below, so a colour added in Designer only needs a
partner here to look right in light mode too.
"""
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QLabel, QTextBrowser

MODES = ("Dark", "Light", "System")

# dark colour -> light colour; anything not listed stays the same in both
LIGHT = {
    "#13151a": "#eef0f4",  # window
    "#1d2027": "#ffffff",  # cards
    "#0d0f12": "#e2e5eb",  # behind the preview
    "#2a2e37": "#e4e7ed",  # buttons, lists and boxes
    "#363b46": "#d3d8e0",  # hover, slider groove
    "#4b5263": "#b4bac6",  # scroll bars
    "#6b7280": "#9aa1ad",  # switched off
    "#8b93a3": "#5b6474",  # quiet text, outlines
    "#e8eaf0": "#1f2430",  # text
    "#f4f6f8": "#1f2430",  # text in boxes
    "#1e3a8a": "#2563eb",  # selected row
    "#93c5fd": "#2563eb",  # focus outline
    "#4ade80": "#15803d",  # Positive
    "#f87171": "#dc2626",  # Negative
    "#60a5fa": "#2563eb",  # links
}
_HEX = re.compile(r"#[0-9a-fA-F]{6}\b")
_mode = "Dark"


def light():
    """True when the window is drawn light."""
    if _mode == "System":
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light
    return _mode == "Light"


def color(dark):
    """The colour to paint with now, given its dark-mode value."""
    return QColor(LIGHT.get(dark.lower(), dark) if light() else dark)


def convert(css):
    """A style sheet with its dark colours swapped for the current mode."""
    return _HEX.sub(lambda m: LIGHT.get(m.group().lower(), m.group()), css) if light() else css


def set_mode(mode, *windows):
    """Use "Dark", "Light" or "System" and restyle the given windows."""
    global _mode
    _mode = mode if mode in MODES else "Dark"
    hints = QGuiApplication.styleHints()
    if hasattr(hints, "setColorScheme"):  # also turns the Windows title bar light or dark
        hints.setColorScheme({"Dark": Qt.ColorScheme.Dark, "Light": Qt.ColorScheme.Light}.get(_mode, Qt.ColorScheme.Unknown))
    for window in windows:
        restyle(window)


def mode():
    return _mode


def restyle(window):
    """Apply the current mode to a window loaded from a layout. Safe to call again."""
    original = window.property("darkStyleSheet")
    if original is None:
        original = window.styleSheet()
        window.setProperty("darkStyleSheet", original)
    window.setStyleSheet(convert(original))
    for label in window.findChildren(QLabel):  # colours written in a label's own text
        text = label.property("darkText")
        if text is None and "#" in label.text():
            text = label.text()
            label.setProperty("darkText", text)
        if text is not None:
            label.setText(convert(text))
    link = color("#60a5fa")
    for browser in window.findChildren(QTextBrowser):  # text from a layout keeps the colour it was loaded with
        color_links(browser.document(), link)


def color_links(document, link):
    block = document.begin()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            part = it.fragment()
            if part.charFormat().isAnchor():
                cursor = QTextCursor(document)
                cursor.setPosition(part.position())
                cursor.setPosition(part.position() + part.length(), QTextCursor.MoveMode.KeepAnchor)
                change = QTextCharFormat()
                change.setForeground(link)
                cursor.mergeCharFormat(change)
            it += 1
        block = block.next()
