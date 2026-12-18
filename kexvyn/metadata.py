"""The hidden details in a video file: title, author, date, location and so on."""
import re
from dataclasses import dataclass
from datetime import datetime

MODES = ("Keep", "Remove", "Replace")

# in every MP4, and says nothing about the video or who made it
STRUCTURAL = {"major_brand", "minor_version", "compatible_brands", "handler_name", "vendor_id"}

# what FFmpeg can store in the ordinary MP4 tags, which is also what File Explorer reads
STANDARD = {"title", "artist", "album_artist", "composer", "album", "date", "comment", "genre", "copyright",
            "grouping", "lyrics", "description", "synopsis", "keywords", "show", "episode_id", "network", "track",
            "disc", "location", "location-eng", "creation_time", "encoder"}


@dataclass(frozen=True)
class Metadata:
    mode: str = "Keep"
    tags: tuple = ()  # (name, value) pairs for Replace
    own_date: bool = True  # Replace keeps each video's own creation date
    date: str = ""  # or uses this one


def visible(data):
    """Tags from FFprobe's answer, without the structural ones. Stream tags get a prefix."""
    found = {}

    def collect(tags, prefix=""):
        for name, value in tags.items():
            if name.lower() not in STRUCTURAL and not (name == "language" and value == "und"):
                found[prefix + name] = value
    collect(data.get("format", {}).get("tags", {}))
    for stream in data.get("streams", []):
        collect(stream.get("tags", {}), f"{stream.get('codec_type', 'stream')}: ")
    return found


def describe(tags, longest=2000):
    """For showing to the user. AI videos can carry a whole workflow in one tag."""
    lines = [f"{name}: {value[:longest]}{' …' if len(value) > longest else ''}" for name, value in tags.items()]
    return "\n".join(lines) or "This video has no metadata."


def parse_extra(text):
    """Pairs from "name=value" lines. Raises ValueError with the first line that isn't one."""
    pairs = []
    for line in text.splitlines():
        if not line.strip():
            continue
        name, equals, value = (part.strip() for part in line.partition("="))
        if not (name and equals and value):
            raise ValueError(line.strip())
        pairs.append((name, value))
    return tuple(pairs)


def parse_date(text):
    """The date as FFmpeg wants it. Raises ValueError if it isn't one."""
    text = text.strip()
    if not re.fullmatch(r"\d{4}-\d\d-\d\d([T ]\d\d:\d\d(:\d\d)?)?", text):
        raise ValueError(text)
    return datetime.fromisoformat(text).isoformat() + "Z"  # Z: store what was typed, not shifted by time zone


def arguments(metadata, tags, keep_from=None):
    """FFmpeg arguments, and any extra movflags. tags are the source video's own.
    keep_from: the number of FFmpeg's input to copy Keep's tags from, when it isn't the video being read.
    They are copied file to file: a ComfyUI workflow can be longer than a command may be on Windows."""
    own_date = tags.get("creation_time", "").split(";")[0]  # can be listed twice, separated by a semicolon
    if metadata.mode == "Keep":
        written = [name for name in tags if ": " not in name]
        args = ["-metadata", f"creation_time={own_date}"] if own_date else []  # the one tag FFmpeg doesn't copy
        if keep_from is not None:
            args = ["-map_metadata", str(keep_from), "-map_chapters", "-1", *args]
    else:
        # bitexact leaves out the notes FFmpeg and its encoders make about themselves
        args = ["-map_metadata", "-1", "-map_metadata:s:v", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1",
                "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
                "-metadata:s:v", "encoder=",
                "-bsf:v", "filter_units=remove_types=6"]  # x264 writes its name and settings into the stream
        pairs = []
        if metadata.mode == "Replace":
            date = own_date if metadata.own_date else metadata.date
            pairs = [*metadata.tags, *([("creation_time", date)] if date else [])]
            for name, value in pairs:
                args += ["-metadata", f"{name}={value}"]
        written = [name for name, _value in pairs]
    # Other names need a second kind of tag, which File Explorer can't read. Only use it when it's needed.
    custom = any(name.lower() not in STANDARD for name in written)
    return args, "+use_metadata_tags" if custom else ""
