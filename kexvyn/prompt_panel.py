"""The viewer's Prompt panel: the positive and the negative prompt of the file shown, each with a Copy button.

At the bottom is Settings (model, LoRA, seed and so on), which the Metadata, Gallery and Feed pages can have too. Its up arrow opens it over the negative prompt, and over the
positive one too when the list needs the room; the down arrow hides it again.
"""
from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QTextBrowser,
                               QVBoxLayout, QWidget)

from . import theme
from .widgets import PromptDivider, copy_setting, copy_text, settings_text, show_settings, shown_settings

WIDTH = 320
EDGE = 12  # pixels between the panel's edge and what is in it, above and below
HEADER = 42  # the height of the arrow with Settings under it
GREEN, RED = "#4ade80", "#f87171"  # as on the Feed
# said above the prompts when a version has none of its own
BORROWED_NOTE = "⚠ This version has no prompt saved in it. Shown below: the original's."


def show_borrowed(label, views, borrowed):
    """The amber note, and the prompts under it dimmed, so they aren't taken for the version's own."""
    label.setText(BORROWED_NOTE)
    label.setStyleSheet("color: %s;" % ("#b45309" if theme.light() else "#fbbf24"))  # readable in both modes
    label.setVisible(borrowed)
    for view in views:
        view.setStyleSheet("QPlainTextEdit { color: #8b93a3; }" if borrowed else "")


class PromptText(QPlainTextEdit):
    """Text to read and copy from. Only Ctrl+C and Ctrl+A are its own: the other keys go to the viewer."""
    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.SelectAll):
            super().keyPressEvent(event)
        else:
            event.ignore()


class SettingsText(QTextBrowser):
    """The settings, with a copy icon at the model, LoRA and seed. Keys: as PromptText."""
    keyPressEvent = PromptText.keyPressEvent


class SettingsSheet(QWidget):
    """The arrow with Settings under it, and the list they open. It lies over the bottom of the Prompt panel, or
    of the card on the Metadata, Gallery or Feed page. name: another name than the viewer's, when the page's own style sheet has its colours."""
    toggled = Signal(bool)  # clicked: open it, or close it

    def __init__(self, panel, name="settingsSheet"):
        super().__init__(panel)
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)  # solid, as it covers the prompts
        in_viewer = name == "settingsSheet"
        if in_viewer:
            self.setStyleSheet("QWidget#settingsSheet { background: %s; }" % theme.color("#13151a").name())
        self.opened = False
        self.wanted = False  # as the user left it; a search can open or close it for a while
        self.spot = (0, 0, 0)  # what place() was told last
        self.header = QPushButton(self)
        self.header.setStyleSheet("QPushButton { background: transparent; border: none; }")
        self.header.setFixedHeight(HEADER)
        self.header.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
        self.header.setAutoDefault(False)
        self.header.clicked.connect(lambda: self.toggled.emit(not self.opened))
        self.arrow, word = QLabel(self.header), QLabel("Settings", self.header)
        self.arrow.setProperty("iconSize", 18)
        inside = QVBoxLayout(self.header)
        inside.setContentsMargins(0, 2, 0, 4)
        inside.setSpacing(0)
        for label in (self.arrow, word):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # a click on them is on the button
            inside.addWidget(label)
        self.view = SettingsText(self)
        self.view.setOpenLinks(False)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        if in_viewer:
            self.view.setStyleSheet("QTextBrowser { background: %s; border-radius: 8px; padding: 2px 4px; }"
                                    % theme.color("#2a2e37").name())
        self.view.anchorClicked.connect(lambda url: copy_setting(self.view, url))
        self.copy = copy_button(self, "Copy all the settings")
        self.copy.clicked.connect(lambda: copy_text(settings_text(shown_settings(self.view)), self.copy))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 0, 14, EDGE)
        layout.setSpacing(4)
        top = QGridLayout()  # the copy button lies over the header's right end
        top.addWidget(self.header, 0, 0)
        top.addWidget(self.copy, 0, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)
        layout.addWidget(self.view, 1)
        self.set_open(False)

    def set_open(self, on):
        self.opened = on
        theme.set_icon(self.arrow, "chevron-down" if on else "chevron-up")
        self.header.setToolTip("Hide the settings" if on else "Show the settings: model, LoRA, seed and so on")
        self.view.setVisible(on)
        self.copy.setVisible(on)

    def choose(self, on):
        """Opened or closed by the user."""
        self.wanted = on
        self.set_open(on)
        self.place(*self.spot)

    def show_match(self, view):
        """A search is at a match in this text box (None: no search). Open for a match in here, and out of the way of one
        under it. After the search it is as the user left it."""
        if view is None:
            on = self.wanted
        elif view is self.view:
            on = True
        else:
            at = view.mapTo(self.parentWidget(), QPoint(0, 0))
            on = self.opened and not self.geometry().intersects(QRect(at, view.size()))
        if on != self.opened and not self.isHidden():
            self.set_open(on)
            self.place(*self.spot)

    def show_rows(self, rows, nothing="No settings found in this file"):
        show_settings(self.view, rows)
        self.view.setPlaceholderText(nothing)  # only shown, never copied or found
        self.copy.setEnabled(bool(rows))

    def place(self, top, highest=0, below=0):
        """Over the panel's bottom. top: where the negative prompt starts; a longer list goes higher up, to highest.
        below: pixels under it that are for something else."""
        self.spot = (top, highest, below)
        panel = self.parentWidget()
        bottom = panel.height() - below
        height = HEADER + EDGE
        if self.opened:
            text = self.view.document().clone()  # measured at its own width, without moving the one shown
            text.setTextWidth(panel.width() - 28 - 8 - 12)  # less the margins, the padding and a scroll bar
            needed = height + 4 + round(text.size().height()) + 16  # 16: the space above and below the text
            height = max(bottom - top, needed)
            if bottom - height < highest + 60:  # no thin strip of the positive prompt left: cover it all
                height = bottom - highest
        self.setGeometry(0, bottom - height, panel.width(), height)
        self.raise_()


def copy_button(parent, tip):
    button = QPushButton(parent)
    button.setProperty("copyButton", True)  # looks like the ones on the Gallery page
    button.setMinimumWidth(26)
    button.setFixedHeight(22)
    button.setToolTip(tip)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
    button.setAutoDefault(False)
    theme.set_icon(button, "copy", "#8b93a3")
    return button


class PromptPanel(QWidget):
    settingsToggled = Signal(bool)  # Settings was opened or hidden

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, EDGE, 14, EDGE + HEADER)  # room for the hidden Settings
        layout.setSpacing(8)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)
        self.positive, self.copy_positive = self.part(layout, "Positive", GREEN, 2)
        self.negative, self.copy_negative = self.part(layout, "Negative", RED, 1)
        self.positive.setPlaceholderText("No prompt found in this file")
        self.negative.setPlaceholderText("No negative prompt found in this file")
        self.settings = SettingsSheet(self)
        self.settings.toggled.connect(self.open_settings)
        self.divider = PromptDivider(layout, self.positive, self.negative, sheet=self.settings)
        self.copy_negative.installEventFilter(self)

    def part(self, layout, title, colour, share):
        """A title with its Copy button, and the text under it. share: how much of the height it gets."""
        label = QLabel(title, self)
        label.setStyleSheet(f"color: {theme.color(colour).name()};")
        text = PromptText(self)
        text.setReadOnly(True)
        text.setMinimumHeight(50)  # two lines
        text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # no blue frame until it is clicked
        copy = copy_button(self, f"Copy the {title.lower()} prompt")
        copy.clicked.connect(lambda: copy_text(text.toPlainText(), copy))
        row = QHBoxLayout()
        row.addWidget(label, 1)
        row.addWidget(copy)
        layout.addLayout(row)
        layout.addWidget(text, share)
        return text, copy

    def open_settings(self, on):
        self.settings.set_open(on)
        self.place_settings()
        self.settingsToggled.emit(on)

    def place_settings(self):
        self.settings.place(self.copy_negative.y() - 4)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.layout().activate()  # so Negative is in its new place
        self.place_settings()

    def eventFilter(self, _watched, event):
        if event.type() == QEvent.Type.Move:  # Negative was moved by dragging the line above it
            self.place_settings()
        return False

    def show_prompt(self, positive, negative, rows=(), borrowed=False):
        """borrowed: these are not the file's own, but the original's."""
        show_borrowed(self.note, (self.positive, self.negative), borrowed)
        self.layout().activate()  # so Negative is in its new place before Settings is put there
        self.settings.show_rows(rows)
        self.place_settings()
        for view, button, text in ((self.positive, self.copy_positive, positive),
                                   (self.negative, self.copy_negative, negative)):
            if view.toPlainText() != text:
                view.setPlainText(text)
            button.setEnabled(bool(text))
