"""Joining videos into one, with a transition at each cut.

The clips are first made alike (size, frame rate, sound), each into a nearly lossless file. Those are
joined into one more such file, the "master", which is then saved like any single video, so the logo,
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
from dataclasses import dataclass
from pathlib import Path

from . import video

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
SIZES = {"First": None, "1920x1080": (1920, 1080), "3840x2160": (3840, 2160), "1080x1920": (1080, 1920),
         "1080x1080": (1080, 1080)}
FILLS = ("Blurred", "Black")
NEARLY_LOSSLESS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "8", "-pix_fmt", "yuv420p"]


@dataclass(frozen=True)
class JoinOptions:
    transition: str = "Fade"  # a key of TRANSITIONS or MORE
    seconds: float = 1.0  # how long a transition takes
    frames: int = 4  # Seamless cut: frames made anew around each cut
    crossfade: bool = True  # the sound fades across with the picture
    size: str = "First"  # a key of SIZES
    fill: str = "Blurred"  # around a clip of another shape
    name: str = ""  # the joined file's name without .mp4; empty: the first clip's name and the ending


def xfade_of(transition):
    return TRANSITIONS.get(transition) or MORE.get(transition)


def output_path(clips, s, options, taken=()):
    """Where the joined video goes. Never one of the clips, nor a path in taken."""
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


def target_size(options, first):
    size = SIZES.get(options.size)
    return size or (first["width"], first["height"])


def fit(width, height, fill):
    """Filters that fit any picture into width x height, without cutting anything off."""
    upright = "scale=trunc(iw*sar/2)*2:ih,setsar=1"  # pixels that aren't square made square first
    inside = f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
    if fill == "Black":
        return f"{upright},{inside},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black"
    return (f"{upright},split[back][front];[back]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},gblur=sigma=40[back];[front]{inside}[front];"
            f"[back][front]overlay=(W-w)/2:(H-h)/2")


class Joiner(video.Exporter):
    """Joins clips, then saves the result as video.Exporter saves one clip. cancel() works throughout."""

    def __init__(self):
        super().__init__()
        self.model, self.gpu = "v4.6", None  # for Seamless cut: as chosen under Smooth motion

    def join(self, clips, dst, s, options, on_progress=lambda fraction: None):
        self.model, self.gpu = s.smooth_model, s.gpu
        with tempfile.TemporaryDirectory(prefix="kexvyn-join-", ignore_cleanup_errors=True) as temp:
            master = self.master([(clip, None, None) for clip in clips], options, Path(temp),
                                 lambda f: on_progress(f * 0.5))
            self.export(master, dst, s, lambda f: on_progress(0.5 + f * 0.5), metadata_from=clips[0])

    def sample(self, first, second, dst, s, options, around=2.0, on_progress=lambda fraction: None):
        """The cut between two clips, with a little of each: to try a transition before saving it all."""
        self.model, self.gpu = s.smooth_model, s.gpu
        a, b = video.probe(first)["duration"], video.probe(second)["duration"]
        extra = options.seconds if xfade_of(options.transition) not in (None, SEAMLESS) else 0
        keep = around + extra
        parts = [(first, max(0.0, a - keep), None), (second, 0.0, min(b, keep))]
        with tempfile.TemporaryDirectory(prefix="kexvyn-join-", ignore_cleanup_errors=True) as temp:
            master = self.master(parts, options, Path(temp), lambda f: on_progress(f * 0.6))
            self.export(master, dst, s, lambda f: on_progress(0.6 + f * 0.4), metadata_from=first)

    # ----- the joined master file
    def master(self, parts, options, temp, on_progress):
        """parts: (file, start or None, length or None). Returns the joined, nearly lossless file."""
        if self._cancel.is_set():
            raise video.Cancelled
        if len(parts) < 2:
            raise RuntimeError("Tick at least two videos to join them.")
        infos = [video.probe(path) for path, _start, _length in parts]
        width, height = target_size(options, infos[0])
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
            self._make_alike(path, start, count, fps, width, height, options.fill, info, sound, out,
                             lambda f, d=done, w=share: on_progress(d + f * w))
            done += share
            alike.append(out)
        master = temp / "joined.mkv"
        kind = xfade_of(options.transition)
        if kind == SEAMLESS:
            self._seamless(alike, frames, fps, options.frames, sound, temp, master,
                           lambda f: on_progress(0.85 + f * 0.15))
        else:
            self._transitions(alike, frames, fps, kind, options, sound, master,
                              lambda f: on_progress(0.85 + f * 0.15))
        return master

    def _make_alike(self, path, start, count, fps, width, height, fill, info, sound, out, on_progress):
        """One clip at the joined video's size and frame rate, exactly count frames long, with stereo sound
        (silence when it has none, so every clip has the same streams)."""
        seconds = count / fps
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        if start:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", str(path)]
        graph = (f"[0:v:0]{fit(width, height, fill)},fps={fps:.6g},format=yuv420p,"
                 f"tpad=stop_mode=clone:stop_duration=2,trim=end_frame={count},setpts=PTS-STARTPTS[v]")
        maps = ["-map", "[v]"]
        if sound:
            if info["audio_codec"]:
                graph += (f";[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                          f"apad,atrim=duration={seconds:.6f},asetpts=PTS-STARTPTS[a]")
            else:
                graph += f";anullsrc=r=48000:cl=stereo,atrim=duration={seconds:.6f}[a]"
            maps += ["-map", "[a]", "-c:a", "flac"]
        self._run(cmd + ["-filter_complex", graph, *maps, *NEARLY_LOSSLESS, "-map_metadata", "-1", str(out)],
                  seconds, on_progress)

    def _transitions(self, alike, frames, fps, kind, options, sound, out, on_progress):
        lengths = [count / fps for count in frames]
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        for path in alike:
            cmd += ["-i", str(path)]
        count = len(alike)
        steps = []
        if kind is None:  # plain cuts
            joined = sum(lengths)
            inputs = "".join(f"[{i}:v]" + (f"[{i}:a]" if sound else "") for i in range(count))
            steps.append(f"{inputs}concat=n={count}:v=1:a={int(sound)}[v]" + ("[a]" if sound else ""))
        else:
            # never longer than half the shortest clip, or a clip would be all transition
            seconds = max(0.04, min(options.seconds, min(lengths) / 2))
            current, joined = "0:v", lengths[0]
            for i in range(1, count):
                offset = joined - seconds
                steps.append(f"[{current}][{i}:v]xfade=transition={kind}:duration={seconds:.4f}:offset={offset:.4f}[x{i}]")
                current, joined = f"x{i}", joined + lengths[i] - seconds
            steps.append(f"[{current}]null[v]")
            if sound and options.crossfade:
                current = "0:a"
                for i in range(1, count):
                    steps.append(f"[{current}][{i}:a]acrossfade=d={seconds:.4f}:c1=tri:c2=tri[ax{i}]")
                    current = f"ax{i}"
                steps.append(f"[{current}]anull[a]")
            elif sound:  # a straight cut in the middle of each transition
                half = seconds / 2
                for i in range(count):
                    keep = f"start={half if i else 0:.4f}" + (f":end={lengths[i] - half:.4f}" if i < count - 1 else "")
                    steps.append(f"[{i}:a]atrim={keep},asetpts=PTS-STARTPTS[s{i}]")
                steps.append("".join(f"[s{i}]" for i in range(count)) + f"concat=n={count}:v=0:a=1[a]")
        maps = ["-map", "[v]"] + (["-map", "[a]", "-c:a", "flac"] if sound else [])
        self._run(cmd + ["-filter_complex", ";".join(steps), *maps, *NEARLY_LOSSLESS, str(out)], joined, on_progress)

    def _seamless(self, alike, frames, fps, made, sound, temp, out, on_progress):
        """Replace made frames around each cut: made // 2 before it and the rest after it."""
        before, after = made // 2, made - made // 2
        count = len(alike)
        for i, number in enumerate(frames):
            cut_off = (after if i else 0) + (before if i < count - 1 else 0)
            if number - cut_off < 1:
                raise RuntimeError(f"Clip {i + 1} is too short for Seamless cut with {made} frames. "
                                   "Choose fewer frames, or another transition.")
        keep = [((after if i else 0), number - (before if i < count - 1 else 0)) for i, number in enumerate(frames)]
        cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
        for path in alike:
            cmd += ["-i", str(path)]
        pieces = []
        for i in range(count - 1):
            middle = self._between(alike[i], keep[i][1] - 1, alike[i + 1], keep[i + 1][0], made, temp / f"cut{i}",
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
        self._run(cmd + ["-filter_complex", ";".join(steps), *maps, *NEARLY_LOSSLESS, str(out)],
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
