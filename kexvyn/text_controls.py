"""The text settings of the thumbnail window: the same ones as on the Text tab, without movement and effects.

The value labels ("5.0% of height", "Arch 40%") and the color buttons are shown by show_values() and show_color(),
which the Text tab uses too.
"""
import re

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QColorDialog

from . import theme
from .motion_controls import POSITIONS
from .text import SHAPES, TextStyle
from .video import Motion, Settings


def show_values(ui, text, margin_pct):
    """Write what the sliders are set to beside them. text: a TextStyle."""
    ui.textSizeValue.setText(f"{text.size_pct:.1f}% of height")
    ui.textBoxSizeValue.setText(f"{text.box_pct}% of width")
    ui.textPaddingValue.setText(f"{text.padding_pct:.0f}% of text size")
    bend = text.bend
    if text.shape == "3d":
        ui.textBendValue.setText("Flat" if not bend else f"Depth {bend}% right" if bend > 0 else f"Depth {-bend}% left")
        ui.textBendSlider.setToolTip("0 is flat. Further from the middle gives the letters more depth; "
                                     "right puts it toward the bottom right, left toward the bottom left.")
    elif text.shape == "wave":
        ui.textBendValue.setText("Straight" if not bend else f"Up first {bend}%" if bend > 0 else f"Down first {-bend}%")
        ui.textBendSlider.setToolTip("0 is straight. Further from the middle makes higher waves; "
                                     "right starts them going up, left going down.")
    else:
        ui.textBendValue.setText("Straight" if not bend else f"Arch {bend}%" if bend > 0 else f"Smile {-bend}%")
        ui.textBendSlider.setToolTip("0 is straight. Right arches the text up, left curves it down like a smile.")
    ui.textMarginValue.setText(f"{margin_pct:.1f}%")
    ui.textOpacityValue.setText(f"{text.opacity}%")
    ui.boxOpacityValue.setText(f"{text.box_opacity}%")


def show_color(button, color):
    """The button in its color, with the color's code on it."""
    ink = "#000000" if QColor(color).lightnessF() > 0.55 else "#ffffff"
    button.setText(color)
    button.setStyleSheet(f"background: {color}; color: {ink}; border: 1px solid {theme.color('#8b93a3').name()};")


def show_position(buttons, position):
    """Press the button of this position. Something dragged is on none of the nine."""
    for code, button in buttons.items():
        button.setAutoExclusive(False)
        button.setChecked(position == code)
        button.setAutoExclusive(True)


def show_edge(widgets, on, motion):
    """The distance from the edge only matters on the position buttons, so it is greyed out otherwise."""
    usable = on and motion.uses_edge_distance()
    for widget in widgets:
        widget.setEnabled(usable)
        widget.setToolTip("Distance from edge" if usable or not on else
                          "Works when the position buttons are used (not the centre or a dragged spot).")


def kept_position(where, now):
    """A remembered position, or now when it can't be used."""
    if isinstance(where, str) and where in POSITIONS:
        return where
    if isinstance(where, (list, tuple)) and len(where) == 2 and all(type(v) in (int, float) and -1 <= v <= 1 for v in where):
        return tuple(where)
    return now


SHAPE_CHOICES = ("none", *SHAPES)  # in the order of the dropdown. "none" is Disabled: straight text


class TextControls(QObject):
    """Finds its widgets by name in the window: they are called the same as on the Text tab."""

    changed = Signal()

    def __init__(self, ui, parent=None):
        super().__init__(parent)
        self.ui = ui
        self.position = "bc"  # one of POSITIONS, or a dragged (x, y)
        self.colors = {"text_color": "#ffffff", "box_color": "#111827"}
        self.color_buttons = {"text_color": ui.textColorButton, "box_color": ui.boxColorButton}
        self.sliders = {"text_size": ui.textSizeSlider, "text_box_size": ui.textBoxSizeSlider,
                        "text_padding": ui.textPaddingSlider, "text_margin": ui.textMarginSlider,
                        "text_opacity": ui.textOpacitySlider, "box_opacity": ui.boxOpacitySlider,
                        "text_angle": ui.textAngleSlider, "text_bend": ui.textBendSlider}
        self.positions = {code: getattr(ui, f"textPos_{code}") for code in POSITIONS}

        ui.useTextCheck.toggled.connect(self.refresh)
        ui.useTextCheck.clicked.connect(lambda on: ui.captionEdit.setFocus() if on else None)
        ui.captionEdit.textChanged.connect(self.refresh)
        ui.textFontCombo.currentFontChanged.connect(self.refresh)
        ui.textShapeCombo.currentIndexChanged.connect(self.refresh)
        for slider in self.sliders.values():
            slider.valueChanged.connect(self.refresh)
        for key, button in self.color_buttons.items():
            button.clicked.connect(lambda _=False, k=key: self.pick_color(k))
        for code, button in self.positions.items():
            button.clicked.connect(lambda _=False, c=code: self.set_position(c))
        ui.textResetAngleButton.clicked.connect(lambda: ui.textAngleSlider.setValue(0))

    def set_position(self, where):
        """One of POSITIONS, or the (x, y) it was dragged to."""
        self.position = where
        self.refresh()

    def pick_color(self, key):
        title = "Text color" if key == "text_color" else "Box color"
        color = QColorDialog.getColor(QColor(self.colors[key]), self.ui, title)
        if color.isValid():
            self.colors[key] = color.name()
            self.refresh()

    def shape(self):
        return SHAPE_CHOICES[max(0, self.ui.textShapeCombo.currentIndex())]

    def settings(self):
        """As the video settings, which the preview and the drawing understand."""
        ui, shape = self.ui, self.shape()
        return Settings(
            use_logo=False, use_text=ui.useTextCheck.isChecked(),
            text=TextStyle(
                caption=ui.captionEdit.toPlainText(), font=ui.textFontCombo.currentFont().family(),
                size_pct=ui.textSizeSlider.value() / 10, box_pct=ui.textBoxSizeSlider.value(),
                color=self.colors["text_color"], box_color=self.colors["box_color"],
                opacity=ui.textOpacitySlider.value(), box_opacity=ui.boxOpacitySlider.value(),
                padding_pct=ui.textPaddingSlider.value(), bend=0 if shape == "none" else ui.textBendSlider.value(),
                shape="bend" if shape == "none" else shape),
            text_margin_pct=ui.textMarginSlider.value() / 10,
            text_motion=Motion(position=self.position, angle=ui.textAngleSlider.value(), middle=True))

    def refresh(self):
        """Make the window match the settings."""
        ui, s = self.ui, self.settings()
        for widget in (ui.captionEdit, ui.textFontCombo, ui.textShapeCombo, ui.textPositionPicker, ui.textResetAngleButton,
                       *self.color_buttons.values(), *self.sliders.values()):
            widget.setEnabled(s.use_text)
        show_edge((ui.textMarginSlider, ui.textMarginLabel, ui.textMarginValue), s.use_text, s.text_motion)
        show_position(self.positions, self.position)
        for key, button in self.color_buttons.items():
            show_color(button, self.colors[key])
        show_values(ui, s.text, s.text_margin_pct)
        for label in (ui.textSizeValue, ui.textBoxSizeValue, ui.textPaddingValue):  # two sliders share a row here, so there
            label.setText(label.text().split(" of ")[0])  # is no room for "of height": the sliders' hints say it
        if self.shape() == "none":  # its strength is kept for when a shape is chosen again
            ui.textBendSlider.setEnabled(False)
            ui.textBendValue.setText("Off")
        ui.textAngleValue.setText(f"{s.text_motion.angle}°")
        self.changed.emit()

    # ----- remembered settings
    def save(self):
        ui = self.ui
        return {"use_text": ui.useTextCheck.isChecked(), "caption": ui.captionEdit.toPlainText(),
                "text_font": ui.textFontCombo.currentFont().family(),
                "text_shape": self.shape(), "text_position": self.position,
                **self.colors, **{name: slider.value() for name, slider in self.sliders.items()}}

    def restore(self, data):
        """Anything that can't be used is left as it is."""
        ui = self.ui

        def text(name):
            return data[name] if isinstance(data.get(name), str) else ""

        ui.captionEdit.setPlainText(text("caption"))
        if text("text_font") and QFontDatabase.hasFamily(text("text_font")):
            ui.textFontCombo.setCurrentFont(QFont(text("text_font")))
        if text("text_shape") in SHAPE_CHOICES:
            ui.textShapeCombo.setCurrentIndex(SHAPE_CHOICES.index(text("text_shape")))
        for key in self.colors:
            if re.fullmatch("#[0-9a-f]{6}", text(key)):
                self.colors[key] = text(key)
        for name, slider in self.sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        self.position = kept_position(data.get("text_position"), self.position)
        ui.useTextCheck.setChecked(data.get("use_text") is True)
        self.refresh()
