"""The window Notifications…, from the right-click menu of a folder in the Feed: what Kexvyn does when new files come there.

It only asks. new_files.py notices the files and tells about them.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSlider, QVBoxLayout)

from . import sounds, theme
from .new_files import Choice

AUDIO_FILTER = "Audio (*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus *.wma);;All files (*)"


class NotifyWindow(QDialog):
    def __init__(self, parent, name, choice, sounds_folder):
        """name: what the folder is called in the Feed. choice: its Choice now. sounds_folder: where own sounds are kept."""
        super().__init__(parent)
        self.sounds_folder = sounds_folder
        self.player = sounds.Notice(self)
        self.setWindowTitle(f"Notifications for {name[:60]}")
        self.setMinimumWidth(470)
        self.on_check = QCheckBox("Notify about new files in this folder", self)
        self.on_check.setChecked(choice.on)
        self.sound_label, self.volume_label = QLabel("Sound", self), QLabel("Volume", self)
        self.sound_combo = QComboBox(self)
        self.sound_combo.setMinimumSize(170, 34)
        self.play_button = QPushButton("Play", self)
        self.play_button.clicked.connect(self.play)
        self.add_button = QPushButton("Add your own…", self)
        self.add_button.setToolTip("Kexvyn keeps its own copy of the first 10 seconds. Your file isn't changed")
        self.add_button.clicked.connect(self.add_own)
        self.remove_button = QPushButton("Remove", self)
        self.remove_button.setToolTip("Take a sound you added out of the list. Your own file isn't deleted")
        self.remove_button.clicked.connect(self.remove_own)
        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.volume_slider.setRange(1, 100)
        self.volume_slider.setValue(choice.volume)
        self.volume_value = QLabel(self)
        self.volume_value.setMinimumWidth(44)
        self.volume_slider.valueChanged.connect(lambda value: self.volume_value.setText(f"{value}%"))
        self.volume_slider.sliderReleased.connect(self.play)  # how loud it is now
        self.volume_value.setText(f"{choice.volume}%")
        self.message_check = QCheckBox("Show a message with the files' names", self)
        self.message_check.setToolTip("Click the message to open the folder in the Feed. A small K is shown beside the clock while a\n"
                                      "folder uses messages. Your computer's Do not disturb can hide them")
        self.message_check.setChecked(choice.message)
        self.cancel_button, self.save_button = QPushButton("Cancel", self), QPushButton("Save", self)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button.setProperty("primary", True)
        self.save_button.clicked.connect(self.accept)
        for button in (self.play_button, self.add_button, self.remove_button, self.cancel_button, self.save_button):
            button.setMinimumHeight(34)
            button.setAutoDefault(False)
        self.save_button.setDefault(True)  # Enter

        rows = QGridLayout()
        rows.setHorizontalSpacing(10)
        rows.setVerticalSpacing(10)
        sound_row, own_row, volume_row, bottom = QHBoxLayout(), QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        sound_row.addWidget(self.sound_combo, 1)
        sound_row.addWidget(self.play_button)
        for button in (self.add_button, self.remove_button):
            own_row.addWidget(button)
        own_row.addStretch(1)
        volume_row.addWidget(self.volume_slider, 1)
        volume_row.addWidget(self.volume_value)
        for number, (label, row) in enumerate(((self.sound_label, sound_row), (None, own_row), (self.volume_label, volume_row))):
            if label is not None:
                rows.addWidget(label, number, 0)
            rows.addLayout(row, number, 1)
        rows.setColumnStretch(1, 1)
        bottom.addStretch(1)
        for button in (self.cancel_button, self.save_button):
            button.setMinimumWidth(100)
            bottom.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)
        layout.addWidget(self.on_check)
        layout.addLayout(rows)
        layout.addWidget(self.message_check)
        layout.addLayout(bottom)
        theme.restyle(self)
        self.fill_sounds(choice.sound)
        for changed in (self.on_check.toggled, self.message_check.toggled, self.sound_combo.currentIndexChanged):
            changed.connect(self.show_state)
        self.show_state()

    def fill_sounds(self, chosen):
        """The dropdown: no sound, Kexvyn's own, then the ones the user added."""
        self.sound_combo.clear()
        self.sound_combo.addItem("No sound", sounds.OFF)
        for name in (*sounds.NOTICES, *sounds.own_sounds(self.sounds_folder)):
            self.sound_combo.addItem(sounds.name_of(name), name)
        at = self.sound_combo.findData(chosen)  # not there when its file is gone: then it would play the usual one
        self.sound_combo.setCurrentIndex(at if at >= 0 else self.sound_combo.findData(Choice.sound))

    def sound(self):
        return self.sound_combo.currentData()

    def show_state(self, *_):
        on, heard = self.on_check.isChecked(), self.sound() != sounds.OFF
        for widget in (self.sound_label, self.sound_combo, self.add_button, self.message_check):
            widget.setEnabled(on)
        for widget in (self.play_button, self.volume_label, self.volume_slider, self.volume_value):
            widget.setEnabled(on and heard)
        self.remove_button.setEnabled(on and heard and self.sound() not in sounds.NOTICES)
        nothing = on and not heard and not self.message_check.isChecked()
        self.save_button.setEnabled(not nothing)
        self.save_button.setToolTip("Choose a sound or a message, or turn the notifications off" if nothing else "")

    def play(self):
        self.player.play(self.sound(), self.volume_slider.value(), self.sounds_folder)

    def add_own(self):
        path = QFileDialog.getOpenFileName(self, "Add a sound", "", AUDIO_FILTER)[0]
        if not path:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            name, problem = sounds.add_own(self.sounds_folder, path), ""
        except (OSError, ValueError) as error:
            name, problem = "", str(error)
        finally:
            QApplication.restoreOverrideCursor()
        if problem:
            QMessageBox.warning(self, "Add a sound", f"This sound could not be added.\n\n{problem}")
            return
        self.fill_sounds(name)
        self.play()

    def remove_own(self):
        name = self.sound()
        answer = QMessageBox.question(self, "Remove sound", f"Remove “{sounds.name_of(name)}” from the list?\n\nFolders that use it get "
                                      "the sound Chime instead. Your own file isn't deleted.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.player.stop()  # it lets go of the file
        try:
            sounds.remove_own(self.sounds_folder, name)
        except OSError as error:
            QMessageBox.warning(self, "Remove sound", f"It could not be removed.\n\n{error}")
        self.fill_sounds(name)

    def choice(self):
        return Choice(self.on_check.isChecked(), self.sound(), self.volume_slider.value(), self.message_check.isChecked())
