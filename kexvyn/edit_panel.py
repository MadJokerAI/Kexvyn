"""The viewer's Edit panel: the controls for correcting a picture. It only holds the controls and says
what was asked for (signals); the viewer does the work with photo_edit.PhotoEdit."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)

from . import theme
from .color import Grade

# the sliders: name, label, lowest, highest, neutral, and how the value is shown
SLIDERS = (("brightness", "Brightness", -100, 100, 0, "{:+d}"),
           ("contrast", "Contrast", 0, 200, 100, "{}%"),
           ("saturation", "Saturation", 0, 200, 100, "{}%"),
           ("warmth", "Warmth", -100, 100, 0, "{:+d}"))
# the brushes: name, button text, icon, tooltip
BRUSHES = (("soften", "Soften", "droplet", "Paint to blur a small area, such as rough skin or a harsh edge"),
           ("smudge", "Smudge", "smudge", "Drag to push the colours along, like a finger in wet paint"),
           ("clone", "Clone", "stamp", "Alt-click a good area to copy from, then paint over a bad one"),
           ("heal", "Spot heal", "bandage", "Paint over a spot or blemish: when you let go, it is filled in "
            "from the skin or background around it"))
SHAPES = {"Free": None, "1:1": 1.0, "9:16": 9 / 16, "16:9": 16 / 9, "4:5": 4 / 5, "3:2": 3 / 2}


class EditPanel(QWidget):
    gradeChanged = Signal(object, str)  # the new Grade, and which slider moved
    autoWanted = Signal()
    turnWanted = Signal(int)  # +1 right, -1 left
    flipWanted = Signal(str)  # "h" sideways, "v" upside down
    cropStarted = Signal(object)  # the shape: width / height, or None for any
    cropApplied = Signal()
    cropCancelled = Signal()
    undoWanted = Signal()
    redoWanted = Signal()
    resetWanted = Signal()
    saveWanted = Signal()
    saveAsWanted = Signal()
    saveToGalleryWanted = Signal()
    brushChanged = Signal()  # a brush was picked or put away, or its size changed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(270)
        self.setObjectName("editPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        layout.addWidget(self.heading("Colour"))
        self.sliders, self.values = {}, {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        for row, (name, label, low, high, neutral, _shown) in enumerate(SLIDERS):
            slider = QSlider(Qt.Orientation.Horizontal, self)
            slider.setRange(low, high)
            slider.setValue(neutral)
            slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
            slider.valueChanged.connect(lambda _v, name=name: self.slider_moved(name))
            value = QLabel(self)
            value.setProperty("muted", True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(QLabel(label, self), row * 2, 0)
            grid.addWidget(value, row * 2, 1)
            grid.addWidget(slider, row * 2 + 1, 0, 1, 2)
            self.sliders[name], self.values[name] = slider, value
        layout.addLayout(grid)
        self.auto_button = self.button("Auto fix", "Stretch the colours and contrast so the darkest parts are "
                                       "black and the brightest white", self.autoWanted.emit)
        layout.addWidget(self.auto_button)

        layout.addSpacing(6)
        layout.addWidget(self.heading("Turn"))
        turns = QHBoxLayout()
        turns.setSpacing(6)
        self.left_button = self.button("", "Turn 90° to the left", lambda: self.turnWanted.emit(-1))
        self.right_button = self.button("", "Turn 90° to the right", lambda: self.turnWanted.emit(1))
        self.flip_h_button = self.button("", "Flip sideways (mirror)", lambda: self.flipWanted.emit("h"))
        self.flip_v_button = self.button("", "Flip upside down", lambda: self.flipWanted.emit("v"))
        for button, icon in ((self.left_button, "turn-left"), (self.right_button, "turn-right"),
                             (self.flip_h_button, "flip-h"), (self.flip_v_button, "flip-v")):
            theme.set_icon(button, icon)
            turns.addWidget(button)
        layout.addLayout(turns)

        layout.addSpacing(6)
        layout.addWidget(self.heading("Crop"))
        crop_row = QHBoxLayout()
        crop_row.setSpacing(6)
        self.shape_combo = QComboBox(self)
        self.shape_combo.addItems(list(SHAPES))
        self.shape_combo.setToolTip("The shape of the crop box")
        self.shape_combo.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.shape_combo.currentTextChanged.connect(lambda _t: self.cropping and self.start_crop())
        self.crop_button = self.button("Crop…", "Drag a box on the picture: its middle moves it, its corners "
                                       "resize it", self.start_crop)
        crop_row.addWidget(self.shape_combo, 1)
        crop_row.addWidget(self.crop_button, 1)
        layout.addLayout(crop_row)
        apply_row = QHBoxLayout()
        apply_row.setSpacing(6)
        self.apply_button = self.button("Crop", "Keep only what is in the box (Enter)", self.cropApplied.emit)
        self.cancel_button = self.button("Cancel", "No crop (Esc)", self.cropCancelled.emit)
        apply_row.addWidget(self.apply_button)
        apply_row.addWidget(self.cancel_button)
        layout.addLayout(apply_row)

        layout.addSpacing(6)
        layout.addWidget(self.heading("Touch up"))
        tools = QGridLayout()
        tools.setSpacing(6)
        self.brush_buttons = {}
        for at, (name, text, icon, tip) in enumerate(BRUSHES):
            button = self.button(text, tip + ". Click again to stop painting.", None)
            button.setCheckable(True)
            theme.set_icon(button, icon)
            button.toggled.connect(lambda on, name=name: self.brush_toggled(name, on))
            tools.addWidget(button, at // 2, at % 2)
            self.brush_buttons[name] = button
        layout.addLayout(tools)
        brush_grid = QGridLayout()
        brush_grid.setHorizontalSpacing(8)
        brush_grid.setVerticalSpacing(2)
        self.size_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.size_slider.setRange(4, 300)
        self.size_slider.setValue(40)
        self.size_slider.setToolTip("How big the brush is on the screen ( [ and ] change it too)")
        self.strength_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.strength_slider.setRange(5, 100)
        self.strength_slider.setValue(50)
        self.strength_slider.setToolTip("How much each stroke changes")
        self.size_value, self.strength_value = QLabel(self), QLabel(self)
        for row, (label, slider, value) in enumerate((("Size", self.size_slider, self.size_value),
                                                      ("Strength", self.strength_slider, self.strength_value))):
            slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            slider.valueChanged.connect(self.brush_slider_moved)
            value.setProperty("muted", True)
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            brush_grid.addWidget(QLabel(label, self), row * 2, 0)
            brush_grid.addWidget(value, row * 2, 1)
            brush_grid.addWidget(slider, row * 2 + 1, 0, 1, 2)
        layout.addLayout(brush_grid)
        self.brush_slider_moved()

        layout.addStretch(1)
        history = QHBoxLayout()
        history.setSpacing(6)
        self.undo_button = self.button("", "Undo (Ctrl+Z)", self.undoWanted.emit)
        theme.set_icon(self.undo_button, "undo")
        self.redo_button = self.button("", "Redo (Ctrl+Y)", self.redoWanted.emit)
        theme.set_icon(self.redo_button, "redo")
        self.reset_button = self.button("Reset", "Back to the original picture (can be undone)", self.resetWanted.emit)
        for button in (self.undo_button, self.redo_button, self.reset_button):
            history.addWidget(button)
        layout.addLayout(history)
        self.save_button = self.button("Save", "Save the edited picture over the original, or as a new file (…_edit) "
                                       "beside it (Ctrl+S). Settings decides whether it asks.", self.saveWanted.emit)
        self.save_button.setProperty("primary", True)  # blue, like Start
        self.save_as_button = self.button("Save as…", "Choose the folder, name and kind of file (Ctrl+Shift+S)",
                                          self.saveAsWanted.emit)
        saving = QHBoxLayout()
        saving.setSpacing(6)
        saving.addWidget(self.save_button)
        saving.addWidget(self.save_as_button)
        layout.addLayout(saving)
        self.gallery_button = self.button("Save to Gallery", "Save a copy beside the original (…_edit), then add "
                                          "it to the gallery folder chosen on the Feed", self.saveToGalleryWanted.emit)
        layout.addWidget(self.gallery_button)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setProperty("muted", True)
        layout.addWidget(self.status)
        self.cropping = False
        self.show_values()

    def heading(self, text):
        label = QLabel(text, self)
        label.setProperty("heading", True)
        return label

    def button(self, text, tip, action):
        button = QPushButton(text, self)
        button.setToolTip(tip)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setMinimumHeight(30)
        button.setAutoDefault(False)  # Enter never presses a button by itself
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        if action is not None:
            button.clicked.connect(action)
        return button

    # ----- the sliders
    def grade(self):
        return Grade(**{name: float(slider.value()) for name, slider in self.sliders.items()})

    def slider_moved(self, name):
        self.show_values()
        self.gradeChanged.emit(self.grade(), name)

    def show_values(self):
        for name, _label, _low, _high, _neutral, shown in SLIDERS:
            self.values[name].setText(shown.format(self.sliders[name].value()))

    def start_crop(self):
        self.set_brush(None)  # one thing at a time
        self.cropStarted.emit(SHAPES[self.shape_combo.currentText()])

    # ----- the brushes
    def brush(self):
        """The brush picked, or None."""
        return next((name for name, button in self.brush_buttons.items() if button.isChecked()), None)

    def set_brush(self, name):
        for other, button in self.brush_buttons.items():
            button.setChecked(other == name)

    def brush_toggled(self, name, on):
        if on:  # only one brush at a time
            for other, button in self.brush_buttons.items():
                if other != name and button.isChecked():
                    button.blockSignals(True)
                    button.setChecked(False)
                    button.blockSignals(False)
        self.brushChanged.emit()

    def brush_slider_moved(self):
        self.size_value.setText(f"{self.size_slider.value()} px")
        self.strength_value.setText(f"{self.strength_slider.value()}%")
        self.brushChanged.emit()

    def resize_brush(self, factor):
        self.size_slider.setValue(round(self.size_slider.value() * factor))

    # ----- showing where things stand
    def show_state(self, state, can_undo, can_redo, unsaved, cropping):
        """Sliders and buttons as the picture's corrections are now (after Undo, too)."""
        self.cropping = cropping
        for name, slider in self.sliders.items():
            slider.blockSignals(True)
            slider.setValue(round(getattr(state.grade, name)))
            slider.blockSignals(False)
        self.show_values()
        for widget in (*self.sliders.values(), self.auto_button, self.left_button, self.right_button,
                       self.flip_h_button, self.flip_v_button, self.crop_button, *self.brush_buttons.values()):
            widget.setEnabled(not cropping)
        self.apply_button.setVisible(cropping)
        self.cancel_button.setVisible(cropping)
        self.undo_button.setEnabled(can_undo and not cropping)
        self.redo_button.setEnabled(can_redo and not cropping)
        self.reset_button.setEnabled(not state.plain and not cropping)
        self.save_button.setEnabled(unsaved and not cropping)
        self.save_as_button.setEnabled(not cropping)  # also to save a copy in another kind or place
        self.gallery_button.setEnabled(not state.plain and not cropping)  # something changed, saved or not
