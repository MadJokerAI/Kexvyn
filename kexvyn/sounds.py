"""The short sounds the viewer can play at the first and the last file. They are in assets/ and were made by
packaging/make_sounds.py."""
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QAudio, QSoundEffect

ASSETS = Path(__file__).resolve().parent / "assets"
OFF = "off"
SOUNDS = ("tap", "drop", "chime", "bump")  # each is assets/end_<name>.wav


def file_of(name):
    return ASSETS / f"end_{name}.wav"


class EndSound(QObject):
    """Which sound is chosen, and how loud. name: one of SOUNDS, or OFF."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.name, self.volume = OFF, 60  # percent
        self.effect = None  # made when it is first played

    def play(self):
        if self.name == OFF:
            return
        if self.effect is None:
            self.effect = QSoundEffect(self)
        source = QUrl.fromLocalFile(str(file_of(self.name)))
        if self.effect.source() != source:
            self.effect.setSource(source)
        # ears hear 50% of full strength as much louder than half, so the slider's steps are evened out
        self.effect.setVolume(QAudio.convertVolume(self.volume / 100, QAudio.VolumeScale.LogarithmicVolumeScale,
                                                   QAudio.VolumeScale.LinearVolumeScale))
        self.effect.play()
