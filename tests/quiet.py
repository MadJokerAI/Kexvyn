"""No sound from the tests. Importing this is enough: every player the app makes afterwards starts muted, and the
short sounds (job done, end of the list) are not played. The app itself is not changed."""
from PySide6.QtMultimedia import QAudioOutput, QSoundEffect

from kexvyn import app, audio_page, merge_preview, viewer


class Silent(QAudioOutput):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMuted(True)


for module in (app, audio_page, merge_preview, viewer):
    module.QAudioOutput = Silent
QSoundEffect.play = lambda _sound: None  # a test that counts the sounds puts its own here for a while
