"""Preview with transitions (Merge / Edit): the ticked clips merged into a small temporary video, then played.

How it works:
- FFmpeg makes the transitions, so they can only be shown by merging first. Preview does that in the background,
  at a small size and without smooth motion, so it is quicker than the real merge. Your files are only read.
- The window shows how far it is, then plays the video with sound. Closing it while it is being made cancels.
- The video is kept until something that changes it is changed, so playing it again starts at once.
"""
import os
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout

from . import merge as merging
from . import theme, video
from .gallery_page import Task
from .viewer import Canvas

LONGEST_SIDE = 854  # pixels: the preview's size (854 x 480 for a widescreen clip)


def clock(ms):
    seconds = max(0, ms) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


class PreviewWindow(QDialog):
    """Shows the progress, then plays the video. Used again for every preview."""
    closed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Preview with transitions")
        self.setWindowFlag(Qt.WindowType.Window)
        self.resize(960, 620)
        self.canvas = Canvas(self)
        self.canvas.fullScreenWanted.connect(self.toggle_full_screen)
        self.play_button = QPushButton(self)
        self.play_button.setToolTip("Play or stop (Space)")
        self.play_button.setFixedSize(32, 32)
        self.play_button.setAutoDefault(False)
        self.play_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.play_button.clicked.connect(self.toggle_play)
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.time = QLabel(self)
        self.time.setProperty("muted", True)
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(8)
        bar.addWidget(self.play_button)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas, 1)
        layout.addLayout(bar)

        self.audio = QAudioOutput(self)
        self.sink = QVideoSink(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self.show_frame)
        self.player.durationChanged.connect(lambda ms: self.slider.setRange(0, ms))
        self.player.positionChanged.connect(self.show_position)
        self.player.playbackStateChanged.connect(lambda _state: self.show_playing())
        self.slider.sliderMoved.connect(self.player.setPosition)
        self.say("")

    def say(self, message):
        """A message instead of a video."""
        self.player.stop()
        self.player.setSource(QUrl())
        self.canvas.set_image(QImage(), message)
        self.time.setText("")
        self.play_button.setEnabled(False)
        self.slider.setEnabled(False)
        self.show_playing()

    def play(self, path):
        self.say("Loading…")
        self.play_button.setEnabled(True)
        self.slider.setEnabled(True)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def show_frame(self, frame):
        image = frame.toImage()
        if not image.isNull():
            self.canvas.set_image(image, keep_view=True)

    def show_position(self, ms):
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self.time.setText(f"{clock(ms)} / {clock(self.player.duration())}")

    def is_playing(self):
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def show_playing(self):
        theme.set_icon(self.play_button, "stop" if self.is_playing() else "play")

    def toggle_play(self):
        if self.is_playing():
            self.player.pause()
        elif not self.player.source().isEmpty():
            self.player.play()  # from the start again when it has ended

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space:
            self.toggle_play()
        elif event.key() == Qt.Key.Key_F:
            self.toggle_full_screen()
        elif event.key() == Qt.Key.Key_Escape:
            if self.isFullScreen():
                self.showNormal()
            else:
                self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.say("")  # lets go of the file
        self.closed.emit()
        super().closeEvent(event)


class Preview(QObject):
    """Makes the temporary video and hands it to the window."""
    progress = Signal(int, float)  # which preview, and how far (0..1); sent from the background

    def __init__(self, parent_window, folder):
        super().__init__(parent_window)
        self.parent_window, self.folder = parent_window, Path(folder)
        self.window = None
        self.number = 0  # of the newest preview
        self.task = None  # the one being made
        self.tasks = []  # that one, and cancelled ones that haven't stopped yet
        self.ready = None  # (what it was made from, its file)
        self.old = []  # files of earlier previews, still to be removed
        self.progress.connect(self.show_progress)

    @staticmethod
    def made_from(clips, settings, options, pieces):
        """Everything that changes how the preview looks or sounds, to see whether the last one still fits."""
        files = dict.fromkeys([merging.part_of(clip, pieces)[0] for clip in clips]
                              + ([settings.music] if settings.music else [])
                              + ([settings.logo] if settings.use_logo else []))
        times = tuple((file, os.stat(file).st_mtime_ns) for file in files if os.path.isfile(file))
        return tuple(clips), settings, options, tuple(sorted(pieces.items())), times

    def show(self, clips, settings, options, pieces, muted=False):
        settings = replace(settings, smooth="Off", crf=video.QUALITY["Small file"], outdir="", suffix="")
        options = replace(options, name="")  # the name of the merged file doesn't matter here
        made_from = self.made_from(clips, settings, options, pieces)
        if self.window is None:
            self.window = PreviewWindow(self.parent_window)
            self.window.closed.connect(self.cancel)
        self.cancel()
        self.window.audio.setMuted(muted)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        if self.ready is not None and self.ready[0] == made_from and self.ready[1].is_file():
            self.window.play(self.ready[1])
            return
        self.window.say("Making the preview…")  # also lets go of the last one, so it can be removed
        self.forget()
        self.number += 1
        number, target = self.number, self.folder / f"transitions {self.number}.mp4"
        merger = merging.Merger()
        merger.longest_side = LONGEST_SIDE
        task = Task(lambda: merger.merge(clips, target, settings, options,
                                         lambda f: self.progress.emit(number, f), pieces), self)
        task.merger, task.target, task.made_from = merger, target, made_from
        task.done.connect(self.made)
        self.task = task
        self.tasks.append(task)
        task.start()

    def forget(self):
        """The last preview no longer fits: its temporary file can go."""
        if self.ready is not None:
            self.old.append(self.ready[1])
            self.ready = None
        self.remove_old()

    def remove_old(self):
        """Windows can hold a file for a moment after it stops playing: what can't be removed now is tried again
        after the next preview, and goes with the temporary folder when Kexvyn closes."""
        for path in list(self.old):
            try:
                path.unlink(missing_ok=True)
                self.old.remove(path)
            except OSError:
                pass

    def show_progress(self, number, fraction):
        if self.task is not None and number == self.number:
            self.window.canvas.set_image(QImage(), f"Making the preview… {round(fraction * 100)}%\n"
                                                   "Close this window to cancel.")

    def made(self, task):
        self.tasks = [other for other in self.tasks if other is not task]
        task.wait()
        if task is not self.task:
            return  # cancelled, or a newer one has taken its place
        self.task = None
        if task.error:
            self.window.say(f"The preview could not be made:\n\n{task.error}")
            return
        self.ready = task.made_from, task.target
        self.remove_old()
        self.window.play(task.target)

    def cancel(self):
        if self.task is not None:
            self.task.merger.cancel()
            self.task = None

    def shut_down(self):
        self.cancel()
        for task in self.tasks:
            task.wait()
        if self.window is not None:
            self.window.close()
