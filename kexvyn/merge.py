"""Merging videos into one, with a transition at each cut.

The clips are first made alike (size, frame rate, sound), each into a nearly lossless file. Those are
merged into one more such file, the "master", which is then saved like any single video, so the logo,
text, colour, smooth motion and metadata all work as they do for one clip.

Seamless cut hides a jump inside one shot: a few frames on each side of the cut are replaced by frames
RIFE makes in between the last frame kept before the cut and the first one kept after it.
"""
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from . import lossless, sound_line, video

SEAMLESS = "Seamless cut"
# the buttons: name -> FFmpeg's xfade transition (None: a plain cut)
TRANSITIONS = {"Cut": None, "Fade": "fade", "Fade to black": "fadeblack", "Fade to white": "fadewhite",
               "Slide": "slideleft", "Wipe": "wipeleft", SEAMLESS: SEAMLESS}
MORE = {"Dissolve": "dissolve", "Circle": "circleopen", "Radial": "radial", "Zoom in": "zoomin",
        "Pixelize": "pixelize", "Blur": "hblur", "Smooth slide": "smoothleft", "Slide up": "slideup",
        "Wipe up": "wipeup", "Squeeze": "squeezev", "Diagonal": "diagtl", "Distance": "distance"}
HINTS = {
    "Cut": "One clip straight after the other.",
    "Fade": "The next clip fades in over the last one: a cross dissolve.",
    "Fade to black": "Fades out to black, then in from black.",
    "Fade to white": "Fades out to white, then in from white.",
    "Slide": "The next clip slides in and pushes the last one out.",
    "Wipe": "The next clip is wiped in across the picture.",
    SEAMLESS: "Hides a jump where a piece of the same shot was cut out, for example a pause in a talk. "
              "A few frames around each cut are made anew by RIFE on the graphics card. "
              "Between different shots it smears: use Fade there.",
}
# How a clip that isn't the first clip's size is fitted in: whole with a blurred copy of itself around it,
# whole with black around it, or enlarged until it fills the picture (its edges are cut off)
NOT_IN_NAMES = '\\/:*?"<>|'  # what a file's name can't hold
FILLS = ("Blurred", "Black", "Fill")


@dataclass(frozen=True)
class Cut:
    """How two clips meet."""
    transition: str = "Fade"  # a key of TRANSITIONS or MORE
    seconds: float = 1.0  # how long a transition takes
    frames: int = 4  # Seamless cut: frames made anew around the cut

    @property
    def kind(self):
        return xfade_of(self.transition)


@dataclass(frozen=True)
class MergeOptions:
    transition: str = "Fade"  # for every cut that has no choice of its own: a key of TRANSITIONS or MORE
    seconds: float = 1.0
    frames: int = 4
    crossfade: bool = True  # the sound fades across with the picture
    # a clip's own fitting when it isn't the first clip's size: (its file, a FILLS name). The rest are Blurred.
    fills: tuple = ()
    name: str = ""  # the merged file's name without .mp4; empty: the first clip's name and the ending
    # a cut's own choice: (the clip before, the clip after, transition, seconds, frames). Keyed by the two clips,
    # so a cut keeps its transition when the clips around it are moved.
    cuts: tuple = ()
    lossless: bool = False  # join the clips without compressing the picture again: see lossless.py
    sounds: tuple = ()  # (a clip's name, its sound line in seconds of its file): see sound_line.py


def xfade_of(transition):
    return TRANSITIONS.get(transition) or MORE.get(transition)


def cut_for(options, first, second):
    for before, after, transition, seconds, frames in options.cuts:
        if before == first and after == second:
            return Cut(transition, seconds, frames)
    return Cut(options.transition, options.seconds, options.frames)


def part_of(name, pieces=None):
    """(file, start, length) of a clip in the merge: a whole file, or a piece of one (see merge)."""
    if pieces and name in pieces:
        path, start, end = pieces[name]
        return path, start or None, (end - (start or 0)) if end is not None else None
    return name, None, None


def cuts_of(clips, options):
    return [cut_for(options, a, b) for a, b in zip(clips, clips[1:])]


def runs_of(lengths, cuts):
    """Clips are grouped where a Seamless cut or a plain cut joins them: those keep their total length.
    Returns the groups' [first, end) positions."""
    runs, start = [], 0
    for i, cut in enumerate(cuts):
        if cut.kind not in (None, SEAMLESS):
            runs.append((start, i + 1))
            start = i + 1
    return runs + [(start, len(lengths))]


def overlaps(lengths, cuts):
    """The seconds each transition takes (a transition is never longer than half the shorter side), one for
    each cut; 0 for a plain or a Seamless cut."""
    runs = runs_of(lengths, cuts)
    totals = [sum(lengths[a:b]) for a, b in runs]
    result = [0.0] * len(cuts)
    for k in range(len(runs) - 1):
        cut = cuts[runs[k][1] - 1]
        result[runs[k][1] - 1] = max(0.04, min(cut.seconds, totals[k] / 2, totals[k + 1] / 2))
    return result


def total_length(lengths, cuts):
    return sum(lengths) - sum(overlaps(lengths, cuts))


def output_path(clips, s, options, taken=()):
    """Where the merged video goes. Never one of the clips, nor a path in taken."""
    first = Path(clips[0])
    folder = Path(s.outdir) if s.outdir else first.parent
    stem = options.name.strip() or f"{first.stem}{s.suffix}"
    blocked = {os.path.normcase(os.path.abspath(p)) for p in (*clips, *taken)}
    number = 1
    while True:
        dst = folder / f"{stem}{'' if number == 1 else f'_{number}'}.mp4"
        if os.path.normcase(os.path.abspath(dst)) not in blocked:
            return dst
        number += 1


def fill_of(options, path):
    return next((fill for file, fill in options.fills if file == path), "Blurred")


def fit(width, height, fill):
    """Filters that fit any picture into width x height, without cutting anything off."""
    upright = "scale=trunc(iw*sar/2)*2:ih,setsar=1"  # pixels that aren't square made square first
    inside = f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    # Resizing rounds the size to whole, even pixels, and FFmpeg then marks the pixels as a tiny bit
    # non-square to make up for it. setsar=1 at the end makes them square again, so every clip matches
    # and the clips can be joined.
    if fill == "Fill":
        return (f"{upright},scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1")
    if fill == "Black":
        return f"{upright},{inside},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
    return (f"{upright},split[back][front];[back]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},gblur=sigma=40[back];[front]{inside}[front];"
            f"[back][front]overlay=(W-w)/2:(H-h)/2,setsar=1")


def sound_filters(stream, info, seconds, line=()):
    """A clip's sound as stereo, exactly this long; silence when it has none. line: its sound line."""
    if not info["audio_codec"]:
        return f"anullsrc=r=48000:cl=stereo,atrim=duration={seconds:.6f}"
    return (f"[{stream}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS"
            f"{',' + sound_line.audio_filter(line) if line else ''}")


class Merger(video.Exporter):
    """Merges clips, then saves the result as video.Exporter saves one clip. cancel() works throughout."""

    def __init__(self):
        super().__init__()
        self.model, self.gpu = "v4.6", None  # for Seamless cut: as chosen under Smooth motion
        self.use_quality(video.QUALITY["High"])
        self.longest_side = None  # pixels: a smaller video, for a quick preview; None: the first clip's size

    def use_quality(self, crf):
        """For the temporary files, given the finished video's quality."""
        self.nearly = [*video.nearly_lossless(crf), "-pix_fmt", "yuv420p"]

    def merge(self, clips, dst, s, options, on_progress=lambda fraction: None, pieces=None):
        """clips: the pieces in order, by name. pieces: name -> (file, start, end) for a piece that is part of
        a file; any other name is a whole file."""
        self.model, self.gpu = s.smooth_model, s.gpu
        self.use_quality(s.crf)
        parts = [part_of(clip, pieces) for clip in clips]
        with tempfile.TemporaryDirectory(prefix="kexvyn-merge-", ignore_cleanup_errors=True) as temp:
            if options.lossless:
                self._join(clips, parts, dst, s, options, Path(temp), on_progress)
                return
            master = self.master(parts, options, Path(temp), lambda f: on_progress(f * 0.5), names=clips)
            self.export(master, dst, s, lambda f: on_progress(0.5 + f * 0.5), metadata_from=parts[0][0])

    def _join(self, clips, parts, dst, s, options, temp, on_progress):
        """Merge without loss: every clip's pictures are copied as they are."""
        why = lossless.problem(parts, cuts_of(clips, options), s)
        if why:
            raise RuntimeError(f"These clips can't be joined without quality loss. {why}")
        files, joined = [file for file, _start, _length in parts], temp / "joined.mov"
        lines = dict(options.sounds)

        def sound(number, info, seconds):
            return sound_filters(f"{number}:a:0", info, seconds, lines.get(clips[number - 1], ()))
        alone = {}
        for file, (cmd, picture) in lossless.picture_commands(files, temp).items():
            self._run(cmd, 1, lambda _f: None)
            alone[file] = picture
        cmd, seconds, frames = lossless.join_command(files, alone, joined, temp, sound)
        self._run(cmd, seconds, lambda f: on_progress(f * 0.5))
        made = lossless.facts(joined)
        if made["frames"] != frames or not made["even"]:  # never seen: rather nothing than a video with a fault
            raise RuntimeError("These clips could not be joined without quality loss. Merge them without that choice.")
        self.export(joined, dst, replace(s, crf=video.QUALITY["Maximum"]), lambda f: on_progress(0.5 + f * 0.5),
                    metadata_from=files[0], copy_picture=True)

    def sample(self, first, second, dst, s, options, around=2.0, on_progress=lambda fraction: None, pieces=None):
        """The cut between two clips, with a little of each: to try a transition before saving it all."""
        self.model, self.gpu = s.smooth_model, s.gpu
        self.use_quality(s.crf)
        s = replace(s, blocks=())  # the audio on the timeline has its place in the whole video, not in this sample
        (file_a, start_a, length_a), (file_b, start_b, length_b) = part_of(first, pieces), part_of(second, pieces)
        a = length_a or video.probe(file_a)["duration"] - (start_a or 0)
        b = length_b or video.probe(file_b)["duration"] - (start_b or 0)
        cut = cut_for(options, first, second)
        extra = cut.seconds if cut.kind not in (None, SEAMLESS) else 0
        keep = around + extra
        parts = [(file_a, (start_a or 0) + max(0.0, a - keep), min(a, keep)), (file_b, start_b or 0.0, min(b, keep))]
        with tempfile.TemporaryDirectory(prefix="kexvyn-merge-", ignore_cleanup_errors=True) as temp:
            master = self.master(parts, options, Path(temp), lambda f: on_progress(f * 0.6), names=[first, second])
            self.export(master, dst, s, lambda f: on_progress(0.6 + f * 0.4), metadata_from=file_a)

    # ----- the merged master file
    def master(self, parts, options, temp, on_progress, names=None):
        """parts: (file, start or None, length or None). names: what the cuts know each part by (its file,
        when not given). Returns the merged, nearly lossless file."""
        if self._cancel.is_set():
            raise video.Cancelled
        if not parts:
            raise RuntimeError("Tick at least one clip.")
        infos = [video.probe(path) for path, _start, _length in parts]
        width, height = infos[0]["width"], infos[0]["height"]  # the merged video is the first clip's size
        if self.longest_side and max(width, height) > self.longest_side:
            smaller = self.longest_side / max(width, height)
            width, height = (max(2, round(side * smaller / 2) * 2) for side in (width, height))  # even numbers
        fps = infos[0]["fps"] or 30.0
        sound = any(info["audio_codec"] for info in infos)
        lengths = [length if length else max(0.0, info["duration"] - (start or 0))
                   for (_path, start, length), info in zip(parts, infos)]
        frames = [max(1, round(length * fps)) for length in lengths]
        total = sum(lengths) or 1.0
        done = 0.0
        alike = []
        for index, ((path, start, _length), info, count) in enumerate(zip(parts, infos, frames)):
            out = temp / f"clip{index}.mkv"
            share = lengths[index] / total * 0.85
            line = sound_line.moved(dict(options.sounds).get((names or [path] * len(parts))[index], ()), -(start or 0))
            self._make_alike(path, start, count, fps, width, height, fill_of(options, path), info, sound, out,
                             lambda f, d=done, w=share: on_progress(d + f * w), line)
            done += share
            alike.append(out)
        cuts = cuts_of(names or [path for path, _start, _length in parts], options)
        # Seamless cuts first, inside their groups of clips; then the transitions between the groups
        seconds = [count / fps for count in frames]
        groups, start = [], 0
        for i, cut in enumerate(cuts):
            if cut.kind != SEAMLESS:
                groups.append((start, i + 1))
                start = i + 1
        groups.append((start, len(alike)))
        master = temp / "merged.mkv"
        if len(groups) == 1:
            self._seamless(alike, frames, fps, [cut.frames for cut in cuts], sound, temp, master,
                           lambda f: on_progress(0.85 + f * 0.15))
            return master
        files, group_frames, between = [], [], [cuts[b - 1] for _a, b in groups[:-1]]
        for number, (first, end) in enumerate(groups):
            if end - first == 1:
                files.append(alike[first])
            else:
                folder = temp / f"group{number}"
                folder.mkdir()
                out = temp / f"group{number}.mkv"
                self._seamless(alike[first:end], frames[first:end], fps, [cut.frames for cut in cuts[first:end - 1]],
                               sound, folder, out, lambda f: on_progress(0.85 + f * 0.1))
                files.append(out)
            group_frames.append(sum(frames[first:end]))
        self._transitions(files, group_frames, fps, between, options, sound, master,
                          lambda f: on_progress(0.95 + f * 0.05))
        return master

    def _make_alike(self, path, start, count, fps, width, height, fill, info, sound, out, on_progress, line=()):
        """One clip at the merged video's size and frame rate, exactly count frames long, with stereo sound
        (silence when it has none, so every clip has the same streams). line: its sound line."""
        seconds = count / fps
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        if start:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", str(path)]
        graph = (f"[0:v:0]{fit(width, height, fill)},fps={fps:.6g},format=yuv420p,"
                 f"tpad=stop_mode=clone:stop_duration=2,trim=end_frame={count},setpts=PTS-STARTPTS[v]")
        maps = ["-map", "[v]"]
        if sound:
            graph += f";{sound_filters('0:a:0', info, seconds, line)}[a]"
            maps += ["-map", "[a]", "-c:a", "flac"]
        self._run(cmd + ["-filter_complex", graph, *maps, *self.nearly, "-map_metadata", "-1", str(out)],
                  seconds, on_progress)

    def _transitions(self, alike, frames, fps, cuts, options, sound, out, on_progress):
        """alike: one file for each group of clips; cuts: how each group meets the next (never Seamless)."""
        lengths = [count / fps for count in frames]
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        for path in alike:
            cmd += ["-i", str(path)]
        count = len(alike)
        # clips that meet with a plain cut stay together: one run
        runs, start = [], 0
        for i, cut in enumerate(cuts):
            if cut.kind is not None:
                runs.append((start, i + 1))
                start = i + 1
        runs.append((start, count))
        steps, names = [], []
        for number, (first, end) in enumerate(runs):
            if end - first == 1:
                names.append((f"{first}:v", f"{first}:a"))
            else:
                inputs = "".join(f"[{i}:v]" + (f"[{i}:a]" if sound else "") for i in range(first, end))
                steps.append(f"{inputs}concat=n={end - first}:v=1:a={int(sound)}[rv{number}]" + (f"[ra{number}]" if sound else ""))
                names.append((f"rv{number}", f"ra{number}"))
        for k, (video_name, audio_name) in enumerate(names):  # the same time base on both sides of a transition
            steps.append(f"[{video_name}]settb=AVTB,fps={fps:.6g}[nv{k}]")
            names[k] = (f"nv{k}", audio_name)
        run_lengths = [sum(lengths[a:b]) for a, b in runs]
        seconds = [max(0.04, min(cuts[b - 1].seconds, run_lengths[k] / 2, run_lengths[k + 1] / 2))
                   for k, (_a, b) in enumerate(runs[:-1])]
        kinds = [cuts[b - 1].kind for _a, b in runs[:-1]]
        current, joined = names[0][0], run_lengths[0]
        for k in range(1, len(runs)):
            offset = joined - seconds[k - 1]
            steps.append(f"[{current}][{names[k][0]}]xfade=transition={kinds[k - 1]}:duration={seconds[k - 1]:.4f}"
                         f":offset={offset:.4f}[x{k}]")
            current, joined = f"x{k}", joined + run_lengths[k] - seconds[k - 1]
        steps.append(f"[{current}]null[v]")
        if sound and options.crossfade:
            current = names[0][1]
            for k in range(1, len(runs)):
                steps.append(f"[{current}][{names[k][1]}]acrossfade=d={seconds[k - 1]:.4f}:c1=tri:c2=tri[ax{k}]")
                current = f"ax{k}"
            steps.append(f"[{current}]anull[a]")
        elif sound:  # a straight cut in the middle of each transition
            for k in range(len(runs)):
                head = seconds[k - 1] / 2 if k else 0
                tail = seconds[k] / 2 if k < len(runs) - 1 else 0
                steps.append(f"[{names[k][1]}]atrim=start={head:.4f}:end={run_lengths[k] - tail:.4f},"
                             f"asetpts=PTS-STARTPTS[s{k}]")
            steps.append("".join(f"[s{k}]" for k in range(len(runs))) + f"concat=n={len(runs)}:v=0:a=1[a]")
        maps = ["-map", "[v]"] + (["-map", "[a]", "-c:a", "flac"] if sound else [])
        self._run(cmd + ["-filter_complex", ";".join(steps), *maps, *self.nearly, str(out)], joined, on_progress)

    def _seamless(self, alike, frames, fps, mades, sound, temp, out, on_progress):
        """Replace made frames around each cut: made // 2 before it and the rest after it.
        mades: how many for each cut."""
        count = len(alike)
        before = [made // 2 for made in mades] + [0]
        after = [0] + [made - made // 2 for made in mades]
        for i, number in enumerate(frames):
            if number - before[i] - after[i] < 1:
                raise RuntimeError(f"Clip {i + 1} is too short for Seamless cut with that many frames. "
                                   "Choose fewer frames, or another transition.")
        keep = [(after[i], number - before[i]) for i, number in enumerate(frames)]
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        for path in alike:
            cmd += ["-i", str(path)]
        pieces = []
        for i in range(count - 1):
            middle = self._between(alike[i], keep[i][1] - 1, alike[i + 1], keep[i + 1][0], mades[i], temp / f"cut{i}",
                                   lambda f, i=i: on_progress((i + f) / (count - 1) * 0.6))
            cmd += ["-framerate", f"{fps:.6g}", "-i", str(middle / "%08d.png")]
            pieces.append(count + i)
        steps, order = [], []
        for i, (first, end) in enumerate(keep):
            steps.append(f"[{i}:v]trim=start_frame={first}:end_frame={end},setpts=PTS-STARTPTS,settb=AVTB[v{i}]")
            order.append(f"[v{i}]")
            if i < count - 1:
                steps.append(f"[{pieces[i]}:v]format=yuv420p,setsar=1,fps={fps:.6g},settb=AVTB[m{i}]")
                order.append(f"[m{i}]")
        steps.append("".join(order) + f"concat=n={len(order)}:v=1:a=0[v]")
        maps = ["-map", "[v]"]
        if sound:  # whole, one after the other, with a very short fade at each cut so it doesn't click
            for i, number in enumerate(frames):
                length = number / fps
                fades = []
                if i:
                    fades.append("afade=t=in:d=0.01")
                if i < count - 1:
                    fades.append(f"afade=t=out:st={max(0.0, length - 0.01):.4f}:d=0.01")
                steps.append(f"[{i}:a]{','.join(fades) or 'anull'}[s{i}]")
            steps.append("".join(f"[s{i}]" for i in range(count)) + f"concat=n={count}:v=0:a=1[a]")
            maps += ["-map", "[a]", "-c:a", "flac"]
        self._run(cmd + ["-filter_complex", ";".join(steps), *maps, *self.nearly, str(out)],
                  sum(frames) / fps, lambda f: on_progress(0.6 + f * 0.4))

    def _between(self, first, first_frame, second, second_frame, made, folder, on_progress):
        """Frames RIFE makes between one frame of first and one of second. Returns their folder."""
        if not video.RIFE:
            raise RuntimeError("Seamless cut needs RIFE, which is not part of this copy of Kexvyn. "
                               "Choose another transition.")
        pictures, result, middle = folder / "in", folder / "out", folder / "middle"
        for place in (pictures, result, middle):
            place.mkdir(parents=True)
        for number, (path, frame) in enumerate(((first, first_frame), (second, second_frame)), start=1):
            self._run([video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
                       "-i", str(path), "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1", "-fps_mode", "passthrough",
                       "-pix_fmt", "rgb24", str(pictures / f"{number:08d}.png")], 0, lambda f: None)
        # from two pictures, 2 * (made + 1) frames are evenly spaced from the first to the second and on:
        # numbers 2 to made + 1 are the ones in between
        cmd = [video.RIFE, "-i", str(pictures), "-o", str(result), "-n", str(2 * (made + 1)),
               "-m", str(video.rife_model(self.model)), "-f", "%08d.png"]
        if self.gpu is not None:
            cmd += ["-g", str(self.gpu)]
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              cwd=str(Path(video.RIFE).parent), creationflags=video.NO_WINDOW) as proc:
            self._proc = proc
            if self._cancel.is_set():
                proc.terminate()
            errors = []
            reader = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
            reader.start()
            proc.wait()
            reader.join(1)
        if self._cancel.is_set():
            raise video.Cancelled
        for number in range(made):
            source = result / f"{number + 2:08d}.png"
            if proc.returncode != 0 or not source.is_file():
                said = [line.decode("utf-8", "replace").strip() for line in errors]
                said = [line for line in said if line and not re.match(r"\[\d+ ", line)]
                problem = (said[-1] if said else f"It stopped with code {proc.returncode}.")[:300]
                raise RuntimeError(f"RIFE could not make the Seamless cut. {problem}\n\n"
                                   "Choose another transition, or check the graphics card under Smooth motion.")
            shutil.move(source, middle / f"{number + 1:08d}.png")
        on_progress(1.0)
        return middle
