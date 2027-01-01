"""The short sounds the viewer can play at the first and the last file, and the ones for new files in the Feed. They are in
assets/ and were made by packaging/make_sounds.py. For new files the user can add own ones too."""
import subprocess
import time
from pathlib import Path

from PySide6.QtCore import QObject, QUrl
from PySide6.QtMultimedia import QAudio, QSoundEffect

from . import video
from .gallery import free_path

ASSETS = Path(__file__).resolve().parent / "assets"
OFF = "off"
SOUNDS = ("tap", "drop", "chime", "bump")  # each is assets/end_<name>.wav
NOTICES = ("chime", "done", "drop", "bump", "tap")  # for new files. done is the sound after a save, assets/done.wav
LONGEST = 10  # seconds of an own sound that are kept


def file_of(name):
    return ASSETS / f"end_{name}.wav"


def loudness(percent):
    """What a sound's volume is set to. Ears hear 50% of full strength as much louder than half, so the slider's steps are
    evened out."""
    return QAudio.convertVolume(percent / 100, QAudio.VolumeScale.LogarithmicVolumeScale, QAudio.VolumeScale.LinearVolumeScale)


# ----- the user's own sounds for new files: short WAV copies in a folder beside the settings
def own_sounds(folder):
    """The file names of the added sounds, in alphabetical order."""
    return sorted((file.name for file in Path(folder).glob("*.wav") if file.is_file()), key=str.lower) if folder else []


def name_of(sound):
    """What a sound for new files is called in the list."""
    return sound.capitalize() if sound in NOTICES else Path(sound).stem


def add_own(folder, source):
    """Keep a copy of the first seconds of this audio file, and return its name. As WAV, whatever it was: that plays at once.
    Raises ValueError when there is no sound in it that can be read."""
    source, folder = Path(source), Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    file = free_path(folder, source.stem + ".wav")
    part = file.with_suffix(".part")
    fade = f"afade=t=out:st={LONGEST - 0.5}:d=0.5"  # a longer one doesn't stop with a click
    try:
        done = subprocess.run([video.FFMPEG, "-y", "-v", "error", "-i", str(source), "-map", "0:a:0", "-t", str(LONGEST), "-af", fade,
                               "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", "-f", "wav", str(part)], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=60, creationflags=video.NO_WINDOW)
        if done.returncode or not part.is_file() or part.stat().st_size < 1000:
            raise ValueError("No sound could be read from it.")
        part.replace(file)
    except subprocess.TimeoutExpired:
        raise ValueError("It took too long to read.") from None
    finally:
        part.unlink(missing_ok=True)
    return file.name


def remove_own(folder, name):
    """Delete Kexvyn's copy of an added sound."""
    for tries_left in reversed(range(20) if name in own_sounds(folder) else ()):
        try:
            return (Path(folder) / name).unlink()
        except PermissionError:  # it was just played: Windows lets go of it in a moment
            if not tries_left:
                raise
            time.sleep(0.05)


class Notice(QObject):
    """Plays the sound for new files."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.effect = None

    def play(self, sound, volume, folder):
        """sound: one of NOTICES, an own sound's file name, or OFF. folder: where the own sounds are."""
        self.stop()
        if sound == OFF:
            return
        file = Path(folder) / sound if sound in own_sounds(folder) else ASSETS / "done.wav" if sound == "done" else \
            file_of(sound if sound in NOTICES else "chime")  # an own one that is gone: the usual one
        self.effect = QSoundEffect(self)  # a new one each time, so it plays on the headphones or speakers used now
        self.effect.setSource(QUrl.fromLocalFile(str(file)))
        self.effect.setVolume(loudness(volume))
        self.effect.play()

    def stop(self):
        if self.effect is not None:
            self.effect.stop()
            self.effect.setSource(QUrl())  # let go of the file
            self.effect.deleteLater()
            self.effect = None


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
        self.effect.setVolume(loudness(self.volume))
        self.effect.play()
