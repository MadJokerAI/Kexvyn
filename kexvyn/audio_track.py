"""Your own audio on the timeline with Merge / Edit: blocks in one row under the clips.

A block plays a part of an audio file from a moment in the finished video. It stays at that moment when the clips are
moved or trimmed, and blocks never overlap. Here is what a block is and how it is moved and trimmed; timeline.py draws
the row, video.py mixes it into the saved video, and app.py does what the clicks ask for.
"""
import subprocess
from array import array
from dataclasses import dataclass

from . import sound_line, video

SHORTEST = 0.2  # seconds: a block is never trimmed shorter
PEAKS = 20  # points a second in the drawing of the sound's shape
RATE = 4000  # samples a second the sound is read at for that drawing: enough to see its shape


@dataclass(frozen=True)
class Block:
    number: int  # tells the blocks apart while Kexvyn runs
    file: str
    at: float  # seconds into the finished video where it begins
    start: float  # seconds into the audio file where the block begins
    length: float  # seconds it plays
    line: tuple = ()  # its sound line (sound_line.py) in seconds of the file; empty: 100% all the way

    @property
    def end(self):
        return self.at + self.length


def to_data(block):
    """As it is kept in a project."""
    data = {"file": block.file, "at": round(block.at, 3), "start": round(block.start, 3),
            "length": round(block.length, 3)}
    return data | {"line": [list(point) for point in block.line]} if block.line else data


def tidy(items):
    """Usable blocks from a project.json, as to_data() writes them. Anything else is left out."""
    def number(value):
        return type(value) in (int, float) and 0 <= value < 1e9
    good = []
    for item in items if isinstance(items, list) else ():
        if not (isinstance(item, dict) and isinstance(item.get("file"), str) and item["file"]
                and number(item.get("at")) and number(item.get("start")) and number(item.get("length"))):
            continue
        block = {name: item[name] for name in ("file", "at", "start", "length")}
        line = sound_line.tidy(item.get("line"))
        good.append(block | {"line": [list(point) for point in line]} if line else block)
    return good


def free_place(blocks, at, length):
    """The moment nearest to `at` where a block that long fits between the others."""
    places, before = [], 0.0
    for other in sorted(blocks, key=lambda block: block.at):
        if other.at - before >= length - 0.001:
            places.append(max(before, min(at, other.at - length)))
        before = max(before, other.end)
    places.append(max(before, at))  # after the last one there is always room
    return min(places, key=lambda place: abs(place - at))


def room_at(blocks, at):
    """Seconds free from `at` to the next block; None when no block comes after."""
    later = [block.at - at for block in blocks if block.at >= at - 0.001]
    return max(0.0, min(later)) if later else None


def spot_for(blocks, at):
    """`at`, or when a block is there (or starts just after it) the end of that one, and so on."""
    for block in sorted(blocks, key=lambda block: block.at):
        if block.end > at and block.at < at + SHORTEST:
            at = block.end
    return max(0.0, at)


def trim_range(blocks, block, side, file_seconds):
    """(lowest, highest) seconds that side of the block can move."""
    others = [other for other in blocks if other.number != block.number]
    if side == "start":
        before = max((other.end for other in others if other.end <= block.at + 0.001), default=0.0)
        return max(-block.start, before - block.at), max(0.0, block.length - SHORTEST)
    longest = file_seconds - block.start
    room = room_at(others, block.at)
    longest = longest if room is None else min(longest, room)
    return min(0.0, SHORTEST - block.length), max(0.0, longest - block.length)


def peaks(file):
    """How loud the file is, moment by moment (0 to 1), PEAKS a second: for drawing its shape."""
    done = subprocess.run([video.FFMPEG, "-v", "error", "-i", str(file), "-map", "0:a:0", "-ac", "1", "-ar", str(RATE),
                           "-f", "s16le", "-"], capture_output=True, stdin=subprocess.DEVNULL,
                          creationflags=video.NO_WINDOW)
    samples = array("h", done.stdout[:len(done.stdout) // 2 * 2])
    step = RATE // PEAKS
    return [max(map(abs, samples[i:i + step])) / 32768 for i in range(0, len(samples), step)]
