"""The viewer's bar for clips: pause, a slider to jump around with, the time, the sound on or off, and the volume.

It lies over the bottom of the clip, so nothing moves when going from a picture to a clip. It shows when the
mouse moves over the clip and hides again after a moment, but not while the clip is paused.
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSlider, QStyle, QWidget

from . import theme

SHOWN_FOR = 2500  # ms after the mouse last moved
WIDEST = 640
LOOK = """
QWidget#clipBar { background: rgba(13, 15, 18, 210); border-radius: 10px; }
QWidget#clipBar QPushButton { background: transparent; border: none; padding: 0px; }
QWidget#clipBar QPushButton:hover { background: rgba(255, 255, 255, 40); border-radius: 6px; }
QWidget#clipBar QLabel { color: #e8eaf0; background: transparent; }
QWidget#clipBar QSlider::groove:horizontal { background: rgba(255, 255, 255, 60); height: 6px; border-radius: 3px; }
"""  # dark in light mode too: it lies on the clip


def clock(ms):
    seconds = max(0, ms) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


class JumpSlider(QSlider):
    """A click anywhere goes there. The mouse wheel is left to the viewer: it goes to the next file."""
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.style().pixelMetric(QStyle.PixelMetric.PM_SliderLength, None, self)
            value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(),
                                                   round(event.position().x() - handle / 2), self.width() - handle)
            self.setValue(value)
            self.sliderMoved.emit(value)
        super().mousePressEvent(event)  # the handle is under the mouse now, so it can be dragged on

    def wheelEvent(self, event):
        event.ignore()


class ClipBar(QWidget):
    pauseWanted = Signal()
    soundWanted = Signal()
    jumpWanted = Signal(int)  # ms
    volumeMoved = Signal(int)  # percent, while the slider is dragged
    volumeChosen = Signal(int)  # percent, when it is let go

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setObjectName("clipBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(LOOK)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.paused = False
        self.pause_button = self.button(self.pauseWanted)
        self.slider = JumpSlider(Qt.Orientation.Horizontal, self)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.sliderMoved.connect(self.jumpWanted)
        self.time = QLabel(self)
        self.sound_button = self.button(self.soundWanted)
        self.volume = JumpSlider(Qt.Orientation.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(90)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.volume.sliderMoved.connect(self.volumeMoved)
        self.volume.sliderReleased.connect(lambda: self.volumeChosen.emit(self.volume.value()))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)
        for widget in (self.pause_button, self.slider, self.time, self.sound_button, self.volume):
            layout.addWidget(widget, widget is self.slider)
        self.timer = QTimer(self, singleShot=True, interval=SHOWN_FOR)
        self.timer.timeout.connect(self.hide_if_idle)
        self.show_paused(False)
        self.show_sound(False, True, 0)
        self.hide()

    def button(self, signal):
        button = QPushButton(self)
        button.setFixedSize(30, 28)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the arrow keys stay with the viewer
        button.setAutoDefault(False)
        button.clicked.connect(lambda: signal.emit())
        return button

    def mousePressEvent(self, event):
        event.accept()  # a press beside the buttons doesn't drag the file out

    def mouseDoubleClickEvent(self, event):
        event.accept()  # nor go to full screen

    # ----- showing it
    def wake(self):
        """Show it, and hide it again after a moment."""
        self.place()
        self.show()
        self.raise_()
        self.timer.start()

    def hide_if_idle(self):
        if self.paused or self.underMouse() or self.slider.isSliderDown() or self.volume.isSliderDown():
            self.timer.start()
        else:
            self.hide()

    def put_away(self):
        self.timer.stop()
        self.hide()

    def place(self):
        """In the middle, just above the bottom of the clip."""
        area = self.parentWidget()
        width, height = max(200, min(WIDEST, area.width() - 32)), self.sizeHint().height()
        self.setGeometry((area.width() - width) // 2, area.height() - height - 14, width, height)

    # ----- what it shows
    def show_length(self, ms):
        self.slider.setRange(0, ms)
        self.show_time(self.slider.value())

    def show_time(self, ms):
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{clock(ms)} / {clock(self.slider.maximum())}")

    def show_paused(self, paused):
        self.paused = paused
        theme.set_icon(self.pause_button, "play" if paused else "pause", "#ffffff")
        self.pause_button.setToolTip("Play (Space)" if paused else "Pause (Space)")

    def show_sound(self, on, has_sound, volume):
        """volume: percent. The slider is at 0 while the sound is off."""
        theme.set_icon(self.sound_button, "sound" if on and has_sound else "sound-off", "#ffffff")
        self.sound_button.setEnabled(has_sound)
        self.sound_button.setToolTip("This clip has no sound" if not has_sound else
                                     "Sound off (M)" if on else "Sound on (M)")
        self.volume.setEnabled(has_sound)
        if not self.volume.isSliderDown():
            self.volume.setValue(volume if on else 0)
        self.volume.setToolTip(f"Volume: {volume if on else 0}%")
