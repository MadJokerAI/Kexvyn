"""The position, movement and rotation controls. The Logo and Text tabs each have a set."""
from PySide6.QtCore import QObject, Signal

from .video import MOVES, Motion, clamp_area

POSITIONS = ("tl", "tc", "tr", "ml", "c", "mr", "bl", "bc", "br")
PLACES = ("start", "end", "appear", "finish")
PLACES_USED = {"Slide": PLACES[:2], "Slide2": PLACES}  # the other movements only have a start
MOVE_HINTS = {
    "Still": "Stays where you place it.",
    "Slide": "Moves from Start to End across the video.",
    "Slide2": "Slides from Start to End and fades out. Another fades in at Appear and slides to Finish.",
    "Drift": "Slowly circles the place you chose. The dashed box shows how far it goes.",
    "Bounce": "Bounces inside the dashed box. Drag the box or its corners in the preview.",
}


class MotionControls(QObject):
    """Finds its widgets by name: moveCombo on the Logo tab, textMoveCombo on the Text tab.
    The dropdown's words are the movements ("Slide 2" is Slide2); a tab may leave some out."""

    changed = Signal()

    def __init__(self, ui, prefix, position, parent=None):
        super().__init__(parent)
        self.ui, self.prefix = ui, prefix
        self.places = {"start": position, "end": "tl", "appear": "bl", "finish": "tr"}  # a code, or a dragged (x, y)
        self.place = "start"  # the one the position buttons change
        self.area = (0.0, 0.0, 1.0, 1.0)  # where Bounce stays
        self.positions = {code: self.widget(f"pos_{code}") for code in POSITIONS}
        self.place_buttons = {name: self.widget(f"place{name.capitalize()}Button") for name in PLACES}
        self.place_buttons = {k: b for k, b in self.place_buttons.items() if b is not None}
        self.move_combo = self.widget("moveCombo")
        self.moves = [self.move_combo.itemText(i).replace(" ", "") for i in range(self.move_combo.count())]
        assert set(self.moves) <= set(MOVES)
        self.angle = self.widget("angleSlider")
        self.picker = self.widget("placePicker")

        for code, button in self.positions.items():
            button.clicked.connect(lambda _=False, c=code: self.set_place(self.place, c))
        for name, button in self.place_buttons.items():
            button.clicked.connect(lambda _=False, n=name: self.pick_place(n))
        self.move_combo.currentIndexChanged.connect(self.changed)
        self.angle.valueChanged.connect(self.changed)
        self.widget("resetAngleButton").clicked.connect(lambda: self.angle.setValue(0))
        policy = self.picker.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # or everything below it jumps when the movement changes
        self.picker.setSizePolicy(policy)

    def widget(self, name):
        full = self.prefix + name[0].upper() + name[1:] if self.prefix else name
        return getattr(self.ui, full, None)

    def motion(self):
        return Motion(position=self.places["start"], end=self.places["end"], appear=self.places["appear"],
                      finish=self.places["finish"], area=self.area, angle=self.angle.value(), middle=True,
                      move=self.moves[self.move_combo.currentIndex()] if self.moves else "Still")

    def set_move(self, move):
        """Picks a movement in the dropdown, if this tab has it."""
        if move in self.moves:
            self.move_combo.setCurrentIndex(self.moves.index(move))

    def pick_place(self, name):
        self.place = name
        self.changed.emit()

    def set_place(self, name, where):
        self.places[name] = where
        self.pick_place(name)

    def set_area(self, area):
        self.area = area
        self.changed.emit()

    def show_state(self, enabled):
        """Make the buttons match the settings."""
        move = self.motion().move
        used = PLACES_USED.get(move, PLACES[:1])
        if self.place not in used:
            self.place = "start"
        self.place_buttons[self.place].setChecked(True)
        self.picker.setVisible(len(used) > 1)
        for name, button in self.place_buttons.items():
            button.setVisible(name in used)
        for code, button in self.positions.items():
            button.setAutoExclusive(False)  # something dragged is on none of the nine
            button.setChecked(self.places[self.place] == code)
            button.setAutoExclusive(True)
        for widget in (self.angle, self.widget("resetAngleButton"), self.picker, self.widget("movePicker")):
            widget.setEnabled(enabled)
        self.widget("positionPicker").setEnabled(enabled and move != "Bounce")
        self.widget("moveHint").setText(MOVE_HINTS[move])
        self.widget("angleValue").setText(f"{self.angle.value()}°")

    # ----- remembered settings
    def key(self, name):
        name = "position" if name == "start" else name
        return f"{self.prefix}_{name}" if self.prefix else name

    def save(self):
        motion = self.motion()
        return {**{self.key(name): where for name, where in self.places.items()},
                self.key("move"): motion.move, self.key("area"): self.area, self.key("angle"): motion.angle}

    def restore(self, data):
        def fractions(name, count):
            value = data.get(self.key(name))
            # text may hang a little outside the video, so places can be below 0
            if isinstance(value, list) and len(value) == count and all(
                    type(v) in (int, float) and -1 <= v <= 1 for v in value):
                return tuple(value)
            return None

        for name in PLACES:
            if data.get(self.key(name)) in POSITIONS:
                self.places[name] = data[self.key(name)]
            elif fractions(name, 2):
                self.places[name] = fractions(name, 2)
        if fractions("area", 4):
            self.area = clamp_area(fractions("area", 4))
        self.set_move(data.get(self.key("move")))
        angle = data.get(self.key("angle"))
        if type(angle) is int:
            self.angle.setValue(max(self.angle.minimum(), min(self.angle.maximum(), angle)))
