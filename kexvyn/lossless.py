"""Joining clips without compressing the picture again: a merge with plain cuts, and nothing drawn on it.

A video file is a row of small packets, each with a compressed picture. When the clips were all saved the same
way, their packets can be put one after another in a new file, exactly as they are. Nothing is lost, and it is
quick. Anything that changes the picture (a transition, a logo, another size) makes new pictures, which have to
be compressed, so then it can't be done; problem() says why.

The sound is saved again, at the best rate: each clip's sound begins with a little padding and seldom ends exactly
with the picture, so copied sound would slip out of time and could click at the cuts.
"""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from . import video

# what must be the same in every clip. extradata_hash stands for the encoder's settings that a player needs.
ALIKE = ("extradata_hash", "pix_fmt", "sample_aspect_ratio", "field_order", "rotation", "color_range", "color_space",
         "color_transfer", "color_primaries")


def facts(path):
    """What is needed to know whether a clip can be joined as it is. Only reads the list of packets: quick."""
    r = subprocess.run([video.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_data_hash", "MD5", "-show_streams",
                        "-show_entries", "packet=pts_time,flags", "-print_format", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=video.NO_WINDOW)
    data = json.loads(r.stdout or "{}")
    if r.returncode != 0 or not data.get("streams"):
        raise RuntimeError(f"{Path(path).name} could not be read.")
    found = data["streams"][0]
    found["rotation"] = next((side["rotation"] for side in found.get("side_data_list", []) if "rotation" in side), 0)
    packets = data.get("packets", [])
    found["frames"] = len(packets)
    try:
        found["fps"] = Fraction(found["r_frame_rate"])
        times = sorted(float(packet["pts_time"]) for packet in packets)
        step = float(1 / found["fps"])
        # from the very start, a whole picture first, nothing hidden, and the same time between all frames
        found["even"] = (abs(times[0]) < 0.002 and all(abs(b - a - step) < 0.002 for a, b in zip(times, times[1:])))
        found["whole"] = "K" in packets[0]["flags"] and not any("D" in packet["flags"] for packet in packets)
    except (KeyError, ValueError, ZeroDivisionError, IndexError):  # no frame rate, or packets without a time
        found["fps"], found["even"], found["whole"] = Fraction(0), False, False
    return found


def problem(parts, cuts, s):
    """Why these clips can't be joined without loss, as a sentence, or "" when they can.
    parts: (file, start, length) as from merge.part_of. cuts: merge.Cut for each cut. s: video.Settings."""
    if any(cut.kind is not None for cut in cuts):
        return "Set every transition to Cut."
    if any(start or length for _file, start, length in parts):
        return "A clip is split or trimmed. Only whole clips can be joined this way."
    on = [name for name, used in (("Logo", s.use_logo), ("Text", video.has_text(s)),
                                  ("Color", s.use_color and not s.grade.neutral), ("Smooth motion", s.smooth != "Off"))
          if used]
    if on:
        return f"Turn off {' and '.join([', '.join(on[:-1]), on[-1]] if len(on) > 1 else on)}."
    files = list(dict.fromkeys(file for file, _start, _length in parts))
    try:
        with ThreadPoolExecutor(4) as pool:
            clips = list(pool.map(facts, files))
    except (RuntimeError, OSError, ValueError) as exc:
        return str(exc)
    first = clips[0]
    for file, clip in zip(files, clips):
        name = Path(file).name
        if clip.get("codec_name") != "h264":
            return f"{name} is not an H.264 video."
        if not clip["whole"] or not clip["even"]:
            return f"{name} has an uneven frame rate, or was cut in a way that hides some frames."
        if (clip["width"], clip["height"]) != (first["width"], first["height"]):
            return f"The clips have different sizes: {name} is {clip['width']} × {clip['height']}, and the first clip " \
                   f"{first['width']} × {first['height']}."
        if clip["fps"] != first["fps"]:
            return f"The clips have different frame rates: {name} has {float(clip['fps']):.4g} a second, and the first " \
                   f"clip {float(first['fps']):.4g}."
        if any(clip.get(key) != first.get(key) for key in ALIKE):
            return f"{name} was not saved with the same video settings as the first clip."
    return ""


START = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]


def picture_commands(files, temp):
    """{file: (the command that copies its pictures into a file without sound, that file)}. Joined together with their
    sound, FFmpeg would move the pictures by the padding the sound begins with."""
    return {file: ([*START, "-i", str(file), "-map", "0:v:0", "-c", "copy", "-map_metadata", "-1", str(alone)], alone)
            for file, alone in ((file, Path(temp) / f"picture{number}.mov")
                                for number, file in enumerate(dict.fromkeys(files)))}


def join_command(files, alone, out, temp, sound_of):
    """(FFmpeg's command, the length in seconds, the number of frames) for one file with every clip's pictures, copied,
    and their sound, uncompressed. alone: file -> its pictures without sound.
    sound_of(number, info, seconds): the filters for a clip's sound."""
    clips = {file: facts(file) for file in dict.fromkeys(files)}
    infos = {file: video.probe(file) for file in clips}
    lengths = [float(clips[file]["frames"] / clips[file]["fps"]) for file in files]
    rows = []
    for file, length in zip(files, lengths):
        rows.append(f"file '{alone[file].name}'\nduration {length:.6f}\n")  # they are in the same folder as the list
    listed = Path(temp) / "clips.txt"
    listed.write_text("".join(rows), encoding="utf-8", newline="\n")
    cmd = [*START, "-f", "concat", "-safe", "0", "-i", str(listed)]
    maps = ["-map", "0:v:0", "-c:v", "copy"]
    if any(info["audio_codec"] for info in infos.values()):
        steps = []
        for number, (file, length) in enumerate(zip(files, lengths), start=1):
            cmd += ["-i", str(file)]
            steps.append(f"{sound_of(number, infos[file], length)}[a{number}]")
        steps.append("".join(f"[a{n}]" for n in range(1, len(files) + 1)) + f"concat=n={len(files)}:v=0:a=1[a]")
        cmd += ["-filter_complex", ";".join(steps)]
        maps += ["-map", "[a]", "-c:a", "pcm_s24le"]
    return [*cmd, *maps, "-map_metadata", "-1", str(out)], sum(lengths), sum(clips[file]["frames"] for file in files)
