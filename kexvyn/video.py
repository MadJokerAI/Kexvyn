"""Reading and exporting videos with FFmpeg. No interface code in here."""
import functools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from . import moving_logo, sound_line
from .color import Grade, filters, luma_weights
from .metadata import Metadata, arguments, visible
from .text import TextStyle, render

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm", ".wmv", ".mpg", ".mpeg", ".flv", ".ts")
MOVES = ("Still", "Slide", "Slide2", "Drift", "Bounce")
QUALITY = {"Maximum": 12, "High": 18, "Balanced": 22, "Small file": 26}  # x264 CRF: lower is better and larger


def nearly_lossless(crf):
    """FFmpeg's settings for a temporary file on the way to a video of this quality. For Maximum it is better still,
    or what is lost here would take away much of what Maximum gains."""
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "4" if crf < QUALITY["High"] else "8"]


def sound_rate(crf):
    """For sound that has to be saved anew."""
    return "320k" if crf < QUALITY["High"] else "192k"
SMOOTH = ("Off", "2x", "4x", "60 fps")  # smooth motion: frames added in between
ENGINES = ("Auto", "RIFE", "FFmpeg")  # what makes them: Auto is RIFE, and FFmpeg where RIFE can't run
RIFE_MODELS = {"v4.6": "rife-v4.6", "v4.26": "rife-v4.26"}  # the models' folders, beside the program; first is the default
RIFE_MODEL_NAMES = {"v4.6": "v4.6, tried and tested", "v4.26": "v4.26, the newest"}

# how the text comes in (and goes), whatever movement it has: the names in the settings file, and in the dropdown
EFFECTS = {"none": "None", "fade_in": "Fade in", "fade_in_out": "Fade in and out", "slide_in": "Slide in"}


@dataclass(frozen=True)
class Motion:
    """Where something on the video is, and how it moves. A place is one of
    tl tc tr ml c mr bl bc br, or the (x, y) of its top left corner as fractions of the video."""
    position: str | tuple = "br"
    move: str = "Still"  # one of MOVES
    end: str | tuple = "tl"  # where Slide ends
    appear: str | tuple = "bl"  # where the second copy in Slide2 starts and ends
    finish: str | tuple = "tr"
    area: tuple = (0.0, 0.0, 1.0, 1.0)  # x, y, width, height that Bounce stays in, as fractions
    angle: int = 0  # degrees, clockwise
    middle: bool = False  # True: it turns around its middle, and the place is where it is before it is turned. So it can
    # hang outside the edge. False: the place is for the turned picture, which moves to keep its distance from the edge

    def uses_edge_distance(self):
        """True when the distance from the edge moves something: only a place on one of the
        position buttons (not the centre, not a dragged spot) keeps that distance. Bounce has no places."""
        places = {"Still": [self.position], "Drift": [self.position], "Slide": [self.position, self.end],
                  "Slide2": [self.position, self.end, self.appear, self.finish]}.get(self.move, [])
        return any(isinstance(place, str) and place not in ("c", "mc") for place in places)


@dataclass(frozen=True)
class Settings:
    use_logo: bool = True
    logo: str = ""
    logo_film: str = ""  # the animated file when the logo moves; logo is its first picture
    logo_dims: tuple = (0, 0)
    size_pct: float = 18.0  # logo width, % of video width
    margin_pct: float = 3.0  # distance from the edge, % of video width
    opacity: float = 100.0
    motion: Motion = Motion()
    use_color: bool = False
    grade: Grade = Grade()  # the picture only; the logo and text keep their colors
    use_text: bool = False
    text: TextStyle = TextStyle()
    text_margin_pct: float = 3.0
    text_motion: Motion = Motion(position="bc")
    text_effect: str = "none"  # one of EFFECTS
    text_effect_seconds: float = 1.0  # how long it takes
    metadata: Metadata = Metadata()
    volume: float = 100.0  # percent
    mute: bool = False
    music: str = ""  # an audio file mixed in on top of the clip's own sound; "" for none
    music_volume: float = 100.0  # percent
    music_start: float = 0.0  # seconds into the clip where the added audio begins
    music_length: float = 0.0  # seconds it plays; 0 plays it to the end of the clip
    blocks: tuple = ()  # your audio on the timeline of a merged video (audio_track.Block)
    crf: int = QUALITY["High"]
    smooth: str = "Off"  # one of SMOOTH
    smooth_engine: str = "Auto"  # one of ENGINES
    smooth_model: str = "v4.6"  # a key of RIFE_MODELS; another one is used when it is missing
    gpu: int | None = None  # the graphics card RIFE runs on, by its number in rife_gpus(); None lets RIFE pick
    image: object = None  # images.ImageOptions, for pictures saved on the Image page
    suffix: str = "_logo"
    outdir: str = ""


def find_tool(name):
    exe = f"{name}.exe" if sys.platform == "win32" else name
    folders = []
    if getattr(sys, "frozen", False):
        # FFmpeg keeps its own DLLs in a folder of its own, apart from the ones Qt brings
        here = Path(getattr(sys, "_MEIPASS", ""))
        folders += [here / "ffmpeg", here, Path(sys.executable).resolve().parent]
    folders += [Path(__file__).resolve().parent.parent / "tools" / "ffmpeg", Path(__file__).resolve().parent.parent]
    for folder in folders:
        if (folder / exe).is_file():
            return str(folder / exe)
    found = shutil.which(name)
    if found:
        return found
    # apps started from the desktop do not always get the terminal's PATH
    if sys.platform == "win32":
        extra = [Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links"]
    else:
        extra = [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    for folder in extra:
        if (folder / exe).is_file():
            return str(folder / exe)
    return None


FFMPEG = find_tool("ffmpeg")
FFPROBE = find_tool("ffprobe")


def find_rife():
    """RIFE (rife-ncnn-vulkan), which makes the in-between frames on the graphics card. None if missing."""
    exe = "rife-ncnn-vulkan.exe" if sys.platform == "win32" else "rife-ncnn-vulkan"
    folders = [Path(os.environ["KEXVYN_RIFE"])] if os.environ.get("KEXVYN_RIFE") else []
    if getattr(sys, "frozen", False):
        folders.append(Path(getattr(sys, "_MEIPASS", "")) / "rife")
    folders.append(Path(__file__).resolve().parent.parent / "tools" / "rife")
    for folder in folders:
        if (folder / exe).is_file() and any((folder / model).is_dir() for model in RIFE_MODELS.values()):
            return str(folder / exe)
    return None


RIFE = find_rife()


def rife_models():
    """The models that came with RIFE, the default first."""
    return [name for name, folder in RIFE_MODELS.items() if RIFE and (Path(RIFE).parent / folder).is_dir()]


def rife_model(choice):
    """The folder of the chosen model, or of another one when it is missing."""
    have = rife_models() or list(RIFE_MODELS)
    return Path(RIFE).parent / RIFE_MODELS[choice if choice in have else have[0]]


def _tiny_png(path):
    """A plain 64 x 64 picture, for asking RIFE which graphics cards it can use."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\0" + b"\x40\x60\x80" * 64 for _ in range(64))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


@functools.cache
def rife_gpus():
    """The graphics cards RIFE can use, as (number, name). Empty without RIFE, or when it finds none.
    RIFE says which ones it sees as it starts, so it is run once on two small pictures."""
    if not RIFE:
        return ()
    with tempfile.TemporaryDirectory(prefix="kexvyn-") as temp:
        first, second = Path(temp) / "0.png", Path(temp) / "1.png"
        _tiny_png(first)
        _tiny_png(second)
        try:
            done = subprocess.run([RIFE, "-0", str(first), "-1", str(second), "-o", str(Path(temp) / "out.png"),
                                   "-m", str(rife_model(""))], cwd=str(Path(RIFE).parent), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=60, creationflags=NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return ()
    found = {}
    for line in done.stderr.splitlines():
        match = re.match(r"\[(\d+) (.+?)\]\s+queueC", line)
        if match:
            found[int(match.group(1))] = match.group(2).strip()
    return tuple(sorted(found.items()))


def ffprobe(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "ffprobe could not read the file")
    return json.loads(r.stdout)


def key_times(path):
    """When the video's key frames (the complete pictures) are, in seconds from the first one.
    Windows makes a clip's thumbnail from one of them, so a saved copy gets them at the same moments.
    Only the list of packets is read, nothing is decoded, so it is quick. Empty when it can't be read."""
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    times = []
    for line in r.stdout.splitlines():
        time, _, flags = line.partition(",")
        if "K" in flags:
            try:
                times.append(float(time))
            except ValueError:  # "N/A": this one has no time
                pass
    if not times:
        return []
    times.sort()
    # Some formats have only key frames. Those closer than about half a second are left out: all of them
    # would make the file several times larger, and the list too long to hand to FFmpeg.
    gap = max(0.45, (times[-1] - times[0]) / 800)
    kept = [0.0]
    for time in times:
        if time - times[0] - kept[-1] >= gap:
            kept.append(time - times[0])
    return kept


def read_tags(path):
    return visible(ffprobe(path))


def probe(path):
    """Size as displayed (after rotation and pixel shape), duration, audio codec and tags."""
    data = ffprobe(path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise RuntimeError("no video stream found")
    w, h = int(video["width"]), int(video["height"])
    try:
        num, den = (float(v) for v in (video.get("sample_aspect_ratio") or "1:1").split(":"))
        if num > 0 and den > 0:
            w = round(w * num / den)
    except ValueError:
        pass
    rotation = 0
    for side in video.get("side_data_list", []):
        if "rotation" in side:
            rotation = int(float(side["rotation"]))
    if abs(rotation) % 180 == 90:
        w, h = h, w
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps = 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        try:
            num, den = (float(v) for v in str(video.get(key) or "0/0").split("/"))
            if num > 0 and den > 0:
                fps = num / den
                break
        except ValueError:
            pass
    try:
        duration = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    # H.264 needs even sizes
    return {"width": max(2, w // 2 * 2), "height": max(2, h // 2 * 2), "duration": duration,
            "tags": visible(data), "fps": fps,
            "luma": luma_weights(video.get("color_space"), h),
            "audio_codec": audio.get("codec_name") if audio else None,
            "audio_channels": int(audio.get("channels") or 2) if audio else 0}


def audio_facts(path):
    """(seconds, channels) of an audio file (music, voice). Raises RuntimeError when it has no sound."""
    data = ffprobe(path)
    sound = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not sound:
        raise RuntimeError(f"{Path(path).name} has no sound in it.")
    try:
        seconds = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        seconds = 0.0
    return seconds, int(sound.get("channels") or 2)


def audio_length(path):
    return audio_facts(path)[0]


def to_stereo(channels):
    """Filters that make sound stereo at the same loudness. FFmpeg's own way turns a mono
    sound 3 dB quieter, so mono is copied to both sides instead."""
    return ("pan=stereo|c0=c0|c1=c0" if channels == 1 else "aformat=channel_layouts=stereo") + \
        ",aresample=48000"


MUSIC_FADE = 0.5  # seconds the added audio fades out at the end, so it doesn't stop with a click


def music_window(s, duration, music_seconds=0.0):
    """(start, length) in seconds of the added audio inside a clip of this duration.
    Length is cut short by the end of the clip and by the end of the audio file itself."""
    start = max(0.0, min(s.music_start, duration))
    room = duration - start
    length = room if s.music_length <= 0 else min(s.music_length, room)
    if music_seconds > 0:
        length = min(length, music_seconds)
    return start, max(0.0, length)


def music_filters(s, index, info, clip_sound, clip_gain):
    """The sound part of the filter graph when an audio file is added: input number index is the
    audio file. It is cut to its length, faded at both ends, moved to its start, and mixed with the
    clip's own sound (when kept) at full length of the clip. Ends in [a]."""
    duration = info["duration"]
    start, length = music_window(s, duration, info["music_seconds"])
    fade = min(MUSIC_FADE, length / 2)
    chain = (f"[{index}:a:0]atrim=0:{length:.3f},asetpts=PTS-STARTPTS,{to_stereo(info['music_channels'])},"
             f"volume={s.music_volume / 100:.3f},afade=t=in:d=0.05,"
             f"afade=t=out:st={max(0.0, length - fade):.3f}:d={fade:.3f}")
    if start > 0:
        chain += f",adelay=delays={round(start * 1000)}:all=1"
    if clip_sound:
        steps = [f"{chain}[music]",
                 f"[0:a:0]{to_stereo(info.get('audio_channels', 2))},volume={clip_gain:.3f}[own]",
                 # the clip's own sound sets the length; the added audio is padded with silence to fit
                 "[music]apad[musicpad]",
                 "[own][musicpad]amix=inputs=2:duration=first:dropout_transition=0:normalize=0"]
    else:
        steps = [f"{chain},apad"]
    # silence to the end of the clip, never longer; the limiter stops clipping where the two add up
    steps[-1] += f",atrim=0:{duration:.3f},alimiter=limit=0.97:level=false[a]"
    return ";".join(steps)


def block_filters(blocks, first_input, info, clip_sound, clip_gain):
    """The sound part of the filter graph for the audio on the timeline: the blocks' files are the inputs from
    number first_input on. Each block is its part of the file, with its sound line, moved to its moment; they are
    mixed with the video's own sound (or silence), which sets the length. Ends in [a]."""
    duration = info["duration"]
    own = (f"[0:a:0]{to_stereo(info.get('audio_channels', 2))},volume={clip_gain:.3f},apad" if clip_sound
           else "anullsrc=r=48000:cl=stereo")
    steps, labels = [f"{own},atrim=0:{duration:.3f}[own]"], "[own]"
    for number, block in enumerate(blocks):
        chain = (f"[{first_input + number}:a:0]atrim={block.start:.3f}:{block.start + block.length:.3f},"
                 f"asetpts=PTS-STARTPTS,{to_stereo(info['block_channels'][block.file])}")
        if block.line:
            chain += "," + sound_line.audio_filter(sound_line.moved(block.line, -block.start))
        fade = min(0.02, block.length / 2)  # so a block doesn't click where it begins or ends
        chain += f",afade=t=in:d={fade:.3f},afade=t=out:st={block.length - fade:.3f}:d={fade:.3f}"
        if block.at > 0:
            chain += f",adelay=delays={round(block.at * 1000)}:all=1"
        steps.append(f"{chain}[block{number}]")
        labels += f"[block{number}]"
    steps.append(f"{labels}amix=inputs={len(blocks) + 1}:duration=first:dropout_transition=0:normalize=0,"
                 "alimiter=limit=0.97:level=false[a]")
    return ";".join(steps)


def rotated_size(w, h, angle):
    """The space a w*h box needs once it is turned."""
    turn = math.radians(angle)
    wide = abs(w * math.cos(turn)) + abs(h * math.sin(turn))
    tall = abs(w * math.sin(turn)) + abs(h * math.cos(turn))
    return round(wide), round(tall)


def clamp_area(area):
    """Keep the bounce area inside the video, and large enough to grab."""
    x, y, w, h = area
    w, h = max(0.12, min(w, 1)), max(0.12, min(h, 1))
    return max(0, min(x, 1 - w)), max(0, min(y, 1 - h)), w, h


_FUNCTIONS = {"__builtins__": {}, "min": min, "max": max, "abs": abs, "sin": math.sin, "cos": math.cos,
              "mod": math.fmod}


@functools.lru_cache(maxsize=64)
def _compiled(expression):
    return compile(expression, "<motion>", "eval")


@dataclass(frozen=True)
class Track:
    """One picture moving over time. x and y are formulas of t (seconds), written so that
    FFmpeg and Python both understand them: the preview and the export can't disagree."""
    x: str
    y: str
    fade_in: tuple = ()  # start, length
    fade_out: tuple = ()

    def at(self, t):
        x, y = (eval(_compiled(f), _FUNCTIONS, {"t": t}) for f in (self.x, self.y))
        visible = 1.0
        if self.fade_in:
            visible *= max(0.0, min(1.0, (t - self.fade_in[0]) / self.fade_in[1]))
        if self.fade_out:
            visible *= 1 - max(0.0, min(1.0, (t - self.fade_out[0]) / self.fade_out[1]))
        return x, y, visible


def _slide(a, b, start, length):
    progress = f"min(max(t-{start:.3f},0)/{length:.3f},1)"
    return [f"{p}+({q - p})*{progress}" for p, q in zip(a[:2], b[:2])]


@dataclass(frozen=True)
class Layer:
    """A picture placed on a video of one particular size: the logo or the text box."""
    vw: int
    vh: int
    w: int  # before it is turned
    h: int
    motion: Motion
    margin: int
    overhang: float = 0.0  # how much of the video's size it may hang outside the edges
    effect: str = "none"  # one of EFFECTS
    effect_seconds: float = 1.0

    def box(self, place=None):
        """x, y, width, height of the turned picture in video pixels."""
        vw, vh = self.vw, self.vh
        place = self.motion.position if place is None else place
        turned_w, turned_h = rotated_size(self.w, self.h, self.motion.angle)
        w, h = (self.w, self.h) if self.motion.middle else (turned_w, turned_h)
        if isinstance(place, str):
            m = self.margin
            code = "mc" if place == "c" else place
            x = {"l": m, "c": (vw - w) // 2, "r": vw - w - m}[code[1]]
            y = {"t": m, "m": (vh - h) // 2, "b": vh - h - m}[code[0]]
        else:
            x, y = round(place[0] * vw), round(place[1] * vh)
        x, y, w, h = x + round((w - turned_w) / 2), y + round((h - turned_h) / 2), turned_w, turned_h  # the same middle
        out_x, out_y = int(vw * self.overhang), int(vh * self.overhang)
        if self.motion.middle:  # what turning adds may hang outside too, or the edge would push the middle away
            out_x += max(0, round((turned_w - self.w) / 2))
            out_y += max(0, round((turned_h - self.h) / 2))
        return max(-out_x, min(x, vw - w + out_x)), max(-out_y, min(y, vh - h + out_y)), w, h

    def place_of(self, x, y):
        """The place that puts the turned picture's top left corner here. All are fractions of the video."""
        if not self.motion.middle:
            return x, y
        w, h = rotated_size(self.w, self.h, self.motion.angle)
        return x + (w - self.w) / 2 / self.vw, y + (h - self.h) / 2 / self.vh

    def drift_reach(self):
        """How far Drift goes from its place, in pixels: sideways and up/down."""
        return max(2, int(self.vw * 0.06)), max(2, int(self.vh * 0.04))

    def drift_area(self):
        """Everything Drift covers while it circles its place, inside the video: (x, y, width, height)."""
        x, y, w, h = self.box()
        dx, dy = self.drift_reach()
        left, top = max(0, x - dx), max(0, y - dy)
        return left, top, min(self.vw, x + w + dx) - left, min(self.vh, y + h + dy) - top

    def tracks(self, duration):
        """How it moves, with its effect. Without a duration (a picture) there is no effect."""
        tracks = self.moves(duration)
        if self.effect == "none" or duration < 0.05:
            return tracks
        # never longer than the video; fading in and out share it
        length = max(0.02, min(self.effect_seconds, duration / 2 if self.effect == "fade_in_out" else duration))
        if self.effect == "slide_in":
            return [self.slide_in(tracks[0], length), *tracks[1:]]
        tracks[0] = replace(tracks[0], fade_in=(0.0, length))
        if self.effect == "fade_in_out":
            tracks[-1] = replace(tracks[-1], fade_out=(duration - length, length))
        return tracks

    def slide_in(self, track, length):
        """The track, but coming from outside the nearest edge of the video, slower toward the end."""
        x, y, _visible = track.at(0)
        _x, _y, w, h = self.box()
        # how far to the side and down it begins, for each edge
        ways = [(0, self.vh - y), (0, -(y + h)), (-(x + w), 0), (self.vw - x, 0)]
        dx, dy = min(ways, key=lambda way: abs(way[0]) + abs(way[1]))
        left = f"max(0,1-t/{length:.3f})"  # 1 at the start, 0 when it is in place
        return replace(track, x=f"{track.x}+({dx:.2f})*{left}*{left}", y=f"{track.y}+({dy:.2f})*{left}*{left}")

    def moves(self, duration):
        """The movement alone. Slide2 is two copies that cross-fade; everything else is one."""
        vw, vh, m = self.vw, self.vh, self.motion
        start = self.box()
        x, y, w, h = start
        if m.move == "Still" or duration < 0.05:
            return [Track(str(x), str(y))]
        right, bottom = max(0, vw - w), max(0, vh - h)
        if m.move == "Drift":
            dx, dy = self.drift_reach()
            return [Track(f"max(0,min({right},{x}+{dx}*sin(t*1.0472)))",
                          f"max(0,min({bottom},{y}+{dy}*cos(t*1.0472)))")]
        if m.move == "Bounce":
            ax, ay, aw, ah = clamp_area(m.area)

            def axis(low, length, size, limit, period):
                high = max(0, min(low + length - size, limit))
                low = min(low, high)
                return f"{low:.2f}+{high - low:.2f}*abs(mod(t/{period:.3f},2)-1)"
            return [Track(axis(ax * vw, aw * vw, w, right, max(duration / 2, 0.05)),
                          axis(ay * vh, ah * vh, h, bottom, max(duration / 2.7, 0.05)))]
        end = self.box(m.end)
        if m.move == "Slide" or duration < 0.35:
            return [Track(*_slide(start, end, 0, duration))]
        fade = min(max(0.45, duration * 0.16), duration * 0.24)
        first = (duration - fade) / 2  # when the cross-fade begins
        return [Track(*_slide(start, end, 0, first + fade), fade_out=(first, fade)),
                Track(*_slide(self.box(m.appear), self.box(m.finish), first, first + fade), fade_in=(first, fade))]


def logo_layer(s, vw, vh):
    w = max(4, round(vw * s.size_pct / 100))
    h = max(2, round(s.logo_dims[1] * w / s.logo_dims[0]))
    return Layer(vw, vh, w, h, s.motion, round(vw * s.margin_pct / 100))


def text_layer(s, vw, vh):
    image = render(s.text, vw, vh)
    return Layer(vw, vh, image.width(), image.height(), s.text_motion, round(vw * s.text_margin_pct / 100),
                 overhang=0.22, effect=s.text_effect, effect_seconds=s.text_effect_seconds)


def has_text(s):
    return s.use_text and bool(s.text.caption.strip())


def output_path(src, s, taken=()):
    """Where the finished video goes. Never a path in taken (sources and files saved this run)."""
    src = Path(src)
    folder = Path(s.outdir) if s.outdir else src.parent
    blocked = {os.path.normcase(os.path.abspath(p)) for p in (src, *taken)}
    number = 1
    while True:
        extra = "" if number == 1 else f"_{number}"
        dst = folder / f"{src.stem}{s.suffix}{extra}.mp4"
        if os.path.normcase(os.path.abspath(dst)) not in blocked:
            return dst
        number += 1


def stamp(current, index, name, layer, opacity, duration, moving=False):
    """Filters that put picture number index on top of [current]. Returns them and the new label.
    moving: it is a film, not a single picture."""
    # premultiplied while resizing and turning, or see-through edges pick up dark fringes
    chain = f"[{index}:v]format=gbrap,premultiply=inplace=1,scale={layer.w}:{layer.h}"
    angle = layer.motion.angle
    if angle:
        bw, bh = rotated_size(layer.w, layer.h, angle)
        chain += f",rotate={math.radians(angle):.6f}:ow={bw}:oh={bh}:c=none"
    chain += ",unpremultiply=inplace=1,format=rgba"
    if opacity < 99.5:
        chain += f",colorchannelmixer=aa={opacity / 100:.3f}"
    tracks = layer.tracks(duration)
    fades = any(track.fade_in or track.fade_out for track in tracks)
    if fades and not moving:  # a fade needs a running stream, not a single picture
        chain += f",fps=25,tpad=stop_mode=clone:stop_duration={duration + 1:.3f}"
    copies = [f"{name}{i}" for i in range(len(tracks))]
    steps = [f"{chain},split={len(tracks)}" + "".join(f"[{copy}]" for copy in copies)]
    for copy, track in zip(copies, tracks):
        for kind, fade in (("in", track.fade_in), ("out", track.fade_out)):
            if fade:
                steps.append(f"[{copy}]fade=t={kind}:st={fade[0]:.3f}:d={fade[1]:.3f}:alpha=1[{copy}f]")
                copy += "f"
        end = ":shortest=1" if moving or fades else ""  # a running stream would go on after the video
        steps.append(f"[{current}][{copy}]overlay=x='{track.x}':y='{track.y}':format=auto{end}[{copy}v]")
        current = f"{copy}v"
    return steps, current


def smooth_rate(smooth, fps):
    """Frames a second after smoothing, or 0 when there is nothing to do."""
    if smooth not in SMOOTH or smooth == "Off" or fps <= 0:
        return 0
    rate = 60.0 if smooth == "60 fps" else fps * (2 if smooth == "2x" else 4)
    return rate if rate > fps * 1.01 else 0


def smooth_filter(rate):
    """FFmpeg's own smoothing, used where RIFE can't be: slower, and less clean around fast movement."""
    return f"minterpolate=fps={rate:.6g}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"


def build_command(src, dst, s, info, text_file="", frames=None, film=None, copy_picture=False):
    """frames: (file pattern, rate) of pictures already smoothed by RIFE, used in place of the video's own.
    film: the same for a logo that moves, one round of it.
    copy_picture: the video's pictures go into the file as they are, so nothing may be drawn on them.
    The video is still the first input, for its sound and its metadata."""
    vw, vh = info["width"], info["height"]
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", str(src)]
    if frames:
        cmd += ["-framerate", f"{frames[1]:.6g}", "-i", str(frames[0])]
        base = f"[1:v:0]scale={vw}:{vh}"
    else:
        rate = smooth_rate(s.smooth, info.get("fps", 0))
        base = f"[0:v:0]{smooth_filter(rate) if rate else ''}scale={vw}:{vh}"
    if s.use_color and not s.grade.neutral:
        base += f":out_range=tv,format=yuv420p,{filters(s.grade, info['luma'])}"
    steps, current = [f"{base},setsar=1[base]"], "base"
    pictures = []
    if s.use_logo:
        pictures.append((s.logo, "logo", logo_layer(s, vw, vh), s.opacity))
    if text_file:
        pictures.append((text_file, "text", text_layer(s, vw, vh), 100))
    for index, (file, name, layer, opacity) in enumerate(pictures, start=2 if frames else 1):
        moving = name == "logo" and film is not None
        if moving:  # over and over, a little longer than the video
            cmd += ["-stream_loop", "-1", "-t", f"{info['duration'] + 1:.3f}", "-i", str(film)]
        else:
            cmd += ["-i", str(file)]
        added, current = stamp(current, index, name, layer, opacity, info["duration"], moving)
        steps += added
    graph = "" if copy_picture else ";".join([*steps, f"[{current}]format=yuv420p[v]"])
    gain = s.volume / 100
    keep_audio = info["audio_codec"] and not s.mute and gain > 0
    change_volume = keep_audio and gain != 1
    music = info.get("music_seconds", 0) > 0 and s.music_volume > 0  # export() checks the file
    blocks = [block for block in s.blocks if block.at < info["duration"]]  # what starts after the end isn't heard
    if blocks:
        first = len(pictures) + (2 if frames else 1)
        for block in blocks:
            cmd += ["-i", block.file]
        graph += ";" + block_filters(blocks, first, info, keep_audio, gain)
        change_volume = True
    elif music:
        cmd += ["-i", s.music]
        index = len(pictures) + (2 if frames else 1)
        graph += ";" + music_filters(s, index, info, keep_audio, gain)
        change_volume = True  # the sound is made anew, so it is mapped from [a] below
    elif change_volume:
        graph += f";[0:a:0]volume={gain:.3f}"
        if gain > 1:
            graph += ",alimiter=limit=0.97:level=false"  # stops clipping when boosting
        graph += "[a]"
    keep_from = None
    if s.metadata.mode == "Keep" and info.get("tags_file"):  # a merged video: the first clip's, read from its own file
        keep_from = cmd.count("-i")  # the next input's number
        cmd += ["-i", str(info["tags_file"])]
    if graph:
        cmd += ["-filter_complex", graph.lstrip(";")]
    if copy_picture:
        cmd += ["-map", "0:v:0", "-c:v", "copy"]
    else:
        cmd += ["-map", "[v]", "-c:v", "libx264", "-preset", "medium", "-crf", str(s.crf), "-pix_fmt", "yuv420p"]
    # key frames where Windows will look for a thumbnail (FFmpeg still adds its own where the picture changes)
    if copy_picture:
        pass  # it keeps the clips' own
    elif info.get("tags_file"):  # a merged video has no single original: one every 2 seconds
        cmd += ["-force_key_frames", "expr:gte(t,n_forced*2)"]
    elif info.get("key_times"):  # the original's, a millisecond early so rounding can't push one a frame later
        cmd += ["-force_key_frames", ",".join(f"{max(0.0, t - 0.001):.3f}" for t in info["key_times"])]
    if change_volume:
        cmd += ["-map", "[a]", "-c:a", "aac", "-b:a", sound_rate(s.crf)]
    elif keep_audio and info["audio_codec"] in ("aac", "mp3"):
        cmd += ["-map", "0:a:0", "-c:a", "copy"]
    elif keep_audio:
        cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", sound_rate(s.crf)]
    args, movflags = arguments(s.metadata, info["tags"], keep_from)
    return cmd + args + ["-movflags", "+faststart" + movflags, str(dst)]


class Cancelled(Exception):
    pass


# FFmpeg's lines that only say "it stopped": they come last and hide the line that names the cause
KNOCK_ON = ("Terminating thread with error", "Task finished with error", "Could not open encoder before EOF",
            "Nothing was written into output file", "Error while filtering", "Conversion failed",
            "Error sending frames to consumers", "Error marking filters as finished")


def error_text(lines):
    """The lines of FFmpeg's error output worth showing: the ones naming the cause first, then the rest."""
    causes = [line for line in lines if not any(text in line for text in KNOCK_ON)]
    if not causes:
        return "\n".join(lines[-8:])
    rest = [line for line in lines if line not in causes]
    return "\n".join(causes[:6] + (["", "Then:"] + rest[:2] if rest else []))


class Exporter:
    """Exports one video at a time. cancel() may be called from another thread."""

    def __init__(self):
        self._cancel = threading.Event()
        self._proc = None
        self.engine = ""
        self.rife_problem = ""  # why RIFE was not used, when it wasn't

    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()

    def export(self, src, dst, s, on_progress=lambda fraction: None, start=None, length=None, metadata_from=None,
               copy_picture=False):
        """Encode to a temporary file, then move it in place, so a failed or
        cancelled export never damages a video that was already there.
        start and length (seconds) save only a part, as for the smooth motion sample.
        metadata_from: the file whose metadata Keep keeps, when src is a joined video made from it.
        copy_picture: only the sound is saved anew (see lossless.py)."""
        if self._cancel.is_set():
            raise Cancelled
        info = probe(src)
        if s.music:
            if not Path(s.music).is_file():
                raise RuntimeError(f"The added audio file was not found:\n{s.music}")
            info["music_seconds"], info["music_channels"] = audio_facts(s.music)
        info["block_channels"] = {}
        for block in s.blocks:
            if not Path(block.file).is_file():
                raise RuntimeError(f"An audio file on the timeline was not found:\n{block.file}")
            if block.file not in info["block_channels"]:
                info["block_channels"][block.file] = audio_facts(block.file)[1]
        if metadata_from:
            info["tags"], info["tags_file"] = read_tags(metadata_from), metadata_from
        self.engine = ""  # which smoothing was used: "RIFE", "FFmpeg" or ""
        if length:
            # the part is cut out first, nearly losslessly, and then handled like a whole video
            temp_part = tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True)
            cut = Path(temp_part.name) / "part.mkv"
            self._run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
                       "-ss", f"{start or 0:.3f}", "-i", str(src), "-t", f"{length:.3f}", "-map", "0:v:0", "-map", "0:a:0?",
                       *nearly_lossless(s.crf), "-c:a", "flac", str(cut)],
                      length, lambda f: on_progress(f * 0.1))
            try:
                outer = on_progress
                return self.export(cut, dst, s, lambda f: outer(0.1 + f * 0.9))
            finally:
                temp_part.cleanup()
        if not metadata_from:
            info["key_times"] = key_times(src)
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(f"{dst.stem}.kexvyn-part.mp4")
        try:
            with tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True) as temp:
                text_file = ""
                if has_text(s):
                    text_file = os.path.join(temp, "text.png")
                    if not render(s.text, info["width"], info["height"]).save(text_file):
                        raise RuntimeError("The text box could not be drawn")
                frames, rate = None, smooth_rate(s.smooth, info["fps"])
                encode = on_progress
                self.rife_problem = ""
                if rate and s.smooth_engine != "FFmpeg":
                    if RIFE:
                        frames = self._rife(src, info, rate, temp, on_progress, s)
                    else:
                        self.rife_problem = "RIFE is not part of this copy of Kexvyn."
                    if frames:
                        encode = lambda f: on_progress(0.6 + f * 0.4)  # noqa: E731
                    elif s.smooth_engine == "RIFE":  # chosen on its own: say why, rather than use FFmpeg
                        raise RuntimeError(f"RIFE could not smooth this video. {self.rife_problem}\n\n"
                                           "Choose Auto or FFmpeg under Smooth motion to save it without RIFE.")
                self.engine = "RIFE" if frames else "FFmpeg" if rate else ""
                film = self._logo_film(s, info["duration"], temp) if s.use_logo and s.logo_film else None
                self._run(build_command(src, part, s, info, text_file, frames, film, copy_picture),
                          info["duration"], encode)
            os.replace(part, dst)
        finally:
            part.unlink(missing_ok=True)

    def _logo_film(self, s, duration, temp):
        """One round of an animated logo as a film file without any loss, which keeps what is see-through."""
        film, rate = Path(temp) / "logo.mov", moving_logo.rate_of(s.logo_film)
        width, height = s.logo_dims
        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
               "-s", f"{width}x{height}", "-framerate", f"{rate:.6f}", "-i", "pipe:0", "-c:v", "qtrle", "-pix_fmt", "argb", str(film)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=NO_WINDOW) as proc:
            try:
                for data in moving_logo.frames(s.logo_film, rate, duration + 1):
                    if self._cancel.is_set():
                        proc.terminate()
                        break
                    proc.stdin.write(data)
                proc.stdin.close()
            except OSError:  # FFmpeg stopped: said below
                pass
        if self._cancel.is_set():
            raise Cancelled
        if proc.returncode != 0:
            raise RuntimeError("The animated logo could not be prepared for the video.")
        return film

    def _rife(self, src, info, rate, temp, on_progress, s):
        """Make the in-between frames with RIFE. (pattern, rate), or None to let FFmpeg smooth instead
        (no graphics card RIFE can use, or not enough room for the pictures)."""
        duration, fps = info["duration"], info["fps"]
        count = max(1, round(duration * fps))
        target = max(2, round(count * rate / fps))
        need = info["width"] * info["height"] * 3 * 0.6 * (count + target)  # PNG pictures, roughly
        if shutil.disk_usage(temp).free < need * 1.2 + 500e6:
            self.rife_problem = f"Its pictures need about {need * 1.2 / 1e9 + 0.5:.0f} GB free on the drive with the temporary folder."
            return None
        before, after = Path(temp) / "frames", Path(temp) / "smooth"
        before.mkdir()
        after.mkdir()
        self._run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
                   "-i", str(src), "-map", "0:v:0", "-fps_mode", "cfr", "-r", f"{fps:.6g}",
                   "-pix_fmt", "rgb24", str(before / "%08d.png")], duration, lambda f: on_progress(f * 0.1))
        count = len(os.listdir(before))
        if count < 2:
            self.rife_problem = "The video is too short."
            return None
        target = max(2, round(count * rate / fps))
        folder = Path(RIFE).parent
        cmd = [RIFE, "-i", str(before), "-o", str(after), "-m", str(rife_model(s.smooth_model)), "-n", str(target),
               "-f", "%08d.png"]
        if s.gpu is not None:
            cmd += ["-g", str(s.gpu)]
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              cwd=str(folder), creationflags=NO_WINDOW) as proc:
            self._proc = proc
            if self._cancel.is_set():
                proc.terminate()
            errors = []
            reader = threading.Thread(target=lambda: errors.extend(proc.stderr), daemon=True)
            reader.start()
            while proc.poll() is None:
                try:
                    proc.wait(0.3)
                except subprocess.TimeoutExpired:
                    on_progress(0.1 + 0.5 * min(len(os.listdir(after)) / target, 1.0))
            reader.join(1)
        if self._cancel.is_set():
            raise Cancelled
        made = len(os.listdir(after))
        if proc.returncode != 0 or made < target * 0.98:  # e.g. no graphics card it can use
            said = [line.decode("utf-8", "replace").strip() for line in errors]
            said = [line for line in said if line and not re.match(r"\[\d+ ", line)]  # not the card details
            self.rife_problem = (said[-1] if said else f"It stopped with code {proc.returncode}.")[:300]
            return None
        shutil.rmtree(before, ignore_errors=True)
        return after / "%08d.png", made * fps / count  # the same length as the original

    def _run(self, cmd, duration, on_progress):
        errors = []
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW) as proc:
            self._proc = proc
            if self._cancel.is_set():  # cancelled while FFmpeg was starting
                proc.terminate()
            for line in proc.stdout:
                line = line.strip()
                if re.match(r"^[a-z_0-9]+=", line):
                    key, value = line.split("=", 1)
                    if key == "out_time_us" and duration > 0 and value.isdigit():
                        on_progress(min(int(value) / 1_000_000 / duration, 1.0))
                elif line:
                    errors.append(line)
        if self._cancel.is_set():
            raise Cancelled
        if proc.returncode != 0:
            raise RuntimeError(error_text(errors) or f"FFmpeg stopped with code {proc.returncode}")
        on_progress(1.0)
