"""Makes the viewer's short sounds, kexvyn/assets/end_*.wav. Only needed to change them: py packaging/make_sounds.py"""
import math
import struct
import wave
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "kexvyn" / "assets"
RATE = 44100

# name: (seconds, how fast it fades, its tones as (pitch at the start, pitch at the end, strength))
SOUNDS = {"tap": (0.09, 55, ((880, 700, 1.0), (1760, 1400, 0.3))),
          "drop": (0.20, 20, ((420, 1150, 1.0),)),
          "chime": (0.70, 7, ((1046.5, 1046.5, 1.0), (1568, 1568, 0.5), (2093, 2093, 0.25))),
          "bump": (0.20, 24, ((190, 110, 1.0), (380, 220, 0.5)))}


def make(seconds, fade, tones):
    count, turns, samples = int(seconds * RATE), [0.0] * len(tones), []
    for number in range(count):
        at = number / RATE
        # a soft start and a fade to nothing, so it doesn't click
        loud = min(1, at / 0.004) * math.exp(-fade * at) * min(1, (count - number) / (0.01 * RATE))
        value = 0
        for index, (first, last, strength) in enumerate(tones):
            turns[index] += (first + (last - first) * number / count) / RATE
            value += strength * math.sin(2 * math.pi * turns[index])
        samples.append(loud * value)
    loudest = max(map(abs, samples))
    return [round(sample / loudest * 0.6 * 32767) for sample in samples]


if __name__ == "__main__":
    for name, sound in SOUNDS.items():
        samples = make(*sound)
        with wave.open(str(ASSETS / f"end_{name}.wav"), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(RATE)
            file.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        print(f"end_{name}.wav")
