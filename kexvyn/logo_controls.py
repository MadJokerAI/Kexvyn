"""The logo settings of the thumbnail window: the same ones as on the Logo tab, without movement.

The five logos are the same as on the Logo tab. The window works on a copy of them, so Cancel leaves them alone; Continue
gives them back to the tab.
"""
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QFileDialog, QMessageBox

from .images import IMAGE_EXTS
from .motion_controls import POSITIONS
from .text_controls import kept_position, show_edge, show_position
from .video import Motion


class LogoControls(QObject):
    """Finds its widgets by name in the window."""

    changed = Signal()

    def __init__(self, ui, slots, parent=None):
        """slots: the five logo files, "" for an empty slot."""
        super().__init__(parent)
        self.ui = ui
        self.slots = list(slots)
        self.slot = 0  # the chosen one
        self.undo_steps = []  # earlier (slots, chosen slot)
        self.logo = QImage()  # the logo in the chosen slot
        self.pictures = {}  # the logos that were read, by file
        self.position = "br"  # one of POSITIONS, or a dragged (x, y)
        self.sliders = {"size": ui.logoSizeSlider, "opacity": ui.logoOpacitySlider, "margin": ui.logoMarginSlider,
                        "angle": ui.logoAngleSlider}
        self.positions = {code: getattr(ui, f"logoPos_{code}") for code in POSITIONS}
        self.slot_buttons = [getattr(ui, f"logoSlot{n}Button") for n in range(1, 6)]

        ui.useLogoCheck.toggled.connect(self.refresh)
        for index, button in enumerate(self.slot_buttons):
            button.clicked.connect(lambda _=False, i=index: self.pick_slot(i))
        ui.loadLogoButton.clicked.connect(self.load)
        ui.deleteLogoButton.clicked.connect(lambda: self.set_logo(""))
        ui.undoLogoButton.clicked.connect(self.undo)
        for slider in self.sliders.values():
            slider.valueChanged.connect(self.refresh)
        for code, button in self.positions.items():
            button.clicked.connect(lambda _=False, c=code: self.set_position(c))
        ui.logoResetAngleButton.clicked.connect(lambda: ui.logoAngleSlider.setValue(0))

    # ----- the five slots
    def read(self, path):
        """The logo, or a null QImage when there is none or it can't be opened."""
        if path and path not in self.pictures:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            self.pictures[path] = reader.read()
        return self.pictures[path] if path else QImage()

    def load(self):
        path, _ = QFileDialog.getOpenFileName(self.ui, "Choose a logo", "",
                                              f"Images ({' '.join(f'*{ending}' for ending in IMAGE_EXTS)})")
        if path and not self.set_logo(path):
            QMessageBox.warning(self.ui, "Kexvyn", f"Could not open this image:\n{path}")

    def set_logo(self, path):
        """Put a logo in the chosen slot. An empty path clears the slot."""
        self.pictures.pop(path, None)  # it may have been changed since it was read
        if path and self.read(path).isNull():
            return False
        if path != self.slots[self.slot]:
            self.undo_steps.append((list(self.slots), self.slot))
            self.slots[self.slot] = path
        self.show_slots()
        return True

    def pick_slot(self, index):
        self.slot = index
        self.show_slots()

    def undo(self):
        if self.undo_steps:
            self.slots, self.slot = self.undo_steps.pop()
            self.show_slots()

    def set_position(self, where):
        """One of POSITIONS, or the (x, y) it was dragged to."""
        self.position = where
        self.refresh()

    # ----- the settings
    def settings(self):
        """As the parts of video.Settings that are about the logo."""
        ui = self.ui
        return {"use_logo": ui.useLogoCheck.isChecked() and not self.logo.isNull(),
                "logo_dims": (self.logo.width(), self.logo.height()), "size_pct": ui.logoSizeSlider.value(),
                "margin_pct": ui.logoMarginSlider.value() / 10, "opacity": ui.logoOpacitySlider.value(),
                "motion": Motion(position=self.position, angle=ui.logoAngleSlider.value(), middle=True)}

    def show_slots(self):
        """Use the logo in the chosen slot, and draw the slots."""
        for index, (button, path) in enumerate(zip(self.slot_buttons, self.slots)):
            picture = self.read(path)
            found = not picture.isNull()
            icon = QIcon()
            if found:
                icon = QIcon(QPixmap.fromImage(picture.scaled(button.iconSize() * button.devicePixelRatioF(),
                                                              Qt.AspectRatioMode.KeepAspectRatio,
                                                              Qt.TransformationMode.SmoothTransformation)))
            button.setIcon(icon)
            button.setText("" if found else "?" if path else str(index + 1))
            button.setToolTip(path if found else f"Logo not found: {path}" if path else "Empty")
            button.setChecked(index == self.slot)
        path = self.slots[self.slot]
        self.logo = self.read(path)
        name = Path(path).name
        self.ui.logoLabel.setText("No logo in this slot" if not path else f"Logo not found: {name}" if self.logo.isNull() else name)
        self.refresh()

    def refresh(self):
        """Make the window match the settings."""
        ui, on, settings = self.ui, self.ui.useLogoCheck.isChecked(), self.settings()
        for widget in (*self.slot_buttons, ui.loadLogoButton, ui.logoPositionPicker, ui.logoResetAngleButton,
                       *self.sliders.values()):
            widget.setEnabled(on)
        ui.deleteLogoButton.setEnabled(on and bool(self.slots[self.slot]))
        ui.undoLogoButton.setEnabled(on and bool(self.undo_steps))
        show_edge((ui.logoMarginSlider, ui.logoMarginLabel, ui.logoMarginValue), on, settings["motion"])
        show_position(self.positions, self.position)
        ui.logoSizeValue.setText(f"{settings['size_pct']}%")
        ui.logoOpacityValue.setText(f"{settings['opacity']}%")
        ui.logoMarginValue.setText(f"{settings['margin_pct']:.1f}%")
        ui.logoAngleValue.setText(f"{settings['motion'].angle}°")
        self.changed.emit()

    # ----- remembered settings
    def save(self):
        return {"use_logo": self.ui.useLogoCheck.isChecked(), "slot": self.slot, "position": self.position,
                **{name: slider.value() for name, slider in self.sliders.items()}}

    def restore(self, data):
        """Anything that can't be used is left as it is."""
        for name, slider in self.sliders.items():
            if type(data.get(name)) is int:
                slider.setValue(max(slider.minimum(), min(slider.maximum(), data[name])))
        if type(data.get("slot")) is int and 0 <= data["slot"] < len(self.slots):
            self.slot = data["slot"]
        self.position = kept_position(data.get("position"), self.position)
        self.ui.useLogoCheck.setChecked(data.get("use_logo") is True)
        self.show_slots()
