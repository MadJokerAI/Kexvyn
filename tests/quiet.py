"""No sound from the tests. Importing this is enough: every player the app makes afterwards starts muted, and the
short sounds (job done, end of the list) are not played. The tests also wait as the app does (wait, below).
The app itself is not changed."""
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtMultimedia import QAudioOutput, QSoundEffect
from PySide6.QtTest import QTest

from kexvyn import app, audio_page, civitai, comfy_server, merge_preview, viewer


class Silent(QAudioOutput):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMuted(True)


def wait(ms):
    """Let the app run for ms milliseconds. Qt's own qWait lets no other thread run Python meanwhile. Now and then the
    thread that plays sound needs that when a video ends, while the app waits for that thread: both waited forever."""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


QTest.qWait = wait
for module in (app, audio_page, merge_preview, viewer):
    module.QAudioOutput = Silent
# nothing answers at this address, so a ComfyUI that is running here is left alone by the tests
comfy_server.DEFAULT[0]["address"] = "http://127.0.0.1:9/"
civitai.ADDRESS = "http://127.0.0.1:9/"  # and the real Civitai is never asked
QSoundEffect.play = lambda _sound: None  # a test that counts the sounds puts its own here for a while
