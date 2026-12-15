"""Saving pictures with the same logo, text and colours as videos.

Qt opens each picture (it turns and mirrors photos by their orientation tag, as viewers do) and hands
FFmpeg an upright PNG copy, so the preview and the saved file start from the same pixels. FFmpeg then
resizes, sharpens, fits the picture on a canvas, grades it and adds the logo and text with the same
filters as for videos. ExifTool writes the metadata afterwards; PNG text, where AI pictures keep their
prompts and workflow, is copied here, as ExifTool only knows some of its names."""
import os
import re
import struct
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from . import video
from .color import LUMA, filters
from .video import NO_WINDOW, Cancelled, has_text, logo_layer, stamp, text_layer

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
FORMATS = ("Same", "JPEG", "PNG", "WebP", "AVIF")  # Same: as the original, where Kexvyn can write it
EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WebP": ".webp", "AVIF": ".avif"}
QUALITIES = ("High", "Balanced", "Small file")
SIZES = (0, 3840, 2560, 2048, 1600, 1080)  # the longest side; 0 keeps the size. Pictures are never enlarged
CANVASES = {"Original": None, "1:1": (1, 1), "4:5": (4, 5), "9:16": (9, 16), "16:9": (16, 9), "3:2": (3, 2)}
FILLS = ("Blurred", "Black", "White")
SHARPEN = {"Off": 0.0, "Light": 0.5, "Strong": 1.0}  # unsharp mask strength, after resizing
LUMA_RGB = LUMA["smpte170m"]  # FFmpeg turns RGB into YUV this way, for the colour sums


@dataclass(frozen=True)
class ImageOptions:
    format: str = "Same"  # one of FORMATS
    quality: str = "High"  # one of QUALITIES
    long_side: int = 0  # one of SIZES
    canvas: str = "Original"  # a key of CANVASES
    fill: str = "Blurred"  # one of FILLS
    sharpen: str = "Off"  # a key of SHARPEN
    drop_location: bool = False  # Keep metadata, but not where the picture was taken


def is_image(path):
    return str(path).lower().endswith(IMAGE_EXTS)


def options_of(s):
    return s.image if isinstance(s.image, ImageOptions) else ImageOptions()


def format_of(src, options):
    if options.format != "Same":
        return options.format
    ext = Path(src).suffix.lower()
    return {".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WebP", ".avif": "AVIF"}.get(ext, "PNG")


def output_path(src, s, taken=()):
    """Where the finished picture goes. Never a path in taken (sources and files saved this run)."""
    src = Path(src)
    folder = Path(s.outdir) if s.outdir else src.parent
    ext = EXTENSIONS[format_of(src, options_of(s))]
    blocked = {os.path.normcase(os.path.abspath(p)) for p in (src, *taken)}
    number = 1
    while True:
        dst = folder / f"{src.stem}{s.suffix}{'' if number == 1 else f'_{number}'}{ext}"
        if os.path.normcase(os.path.abspath(dst)) not in blocked:
            return dst
        number += 1


def read(path):
    """The picture upright, or a null QImage."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    return reader.read()


def sizes(w, h, options):
    """(picture width, height) after resizing, and (canvas width, height)."""
    longest = max(w, h)
    if options.long_side and longest > options.long_side:
        scale = options.long_side / longest
        w, h = max(1, round(w * scale)), max(1, round(h * scale))
    ratio = CANVASES.get(options.canvas)
    cw, ch = w, h
    if ratio:
        if w * ratio[1] > h * ratio[0]:  # wider than the canvas: room above and below
            ch = round(w * ratio[1] / ratio[0])
        else:
            cw = round(h * ratio[0] / ratio[1])
    return (w, h), (max(2, cw // 2 * 2), max(2, ch // 2 * 2))


def blur_amount(cw, ch):
    return max(4.0, max(cw, ch) / 40)


def preview(image, options, longest=1600):
    """What the canvas looks like, at most longest pixels, for the preview. Sharpening is left out:
    at this size it barely shows. The colours are graded by the preview itself."""
    (w, h), (cw, ch) = sizes(image.width(), image.height(), options)
    scale = min(1.0, longest / max(cw, ch))
    pw, ph, sw, sh = (max(1, round(v * scale)) for v in (w, h, cw, ch))
    canvas = QImage(sw, sh, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(QColor("#ffffff") if options.fill == "White" else QColor("#000000"))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    if (sw, sh) != (pw, ph) and options.fill == "Blurred":
        # shrinking a lot and growing again blurs about as much as FFmpeg's gblur
        cover = image.scaled(QSize(sw, sh), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                             Qt.TransformationMode.SmoothTransformation)
        small = max(2, round(max(sw, sh) / (blur_amount(cw, ch) * scale * 1.5)))
        tiny = cover.scaled(small, small, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        painter.drawImage(QRectF((sw - cover.width()) / 2, (sh - cover.height()) / 2, cover.width(), cover.height()),
                          tiny)
    painter.drawImage(QRectF((sw - pw) / 2, (sh - ph) / 2, pw, ph), image)
    painter.end()
    return canvas


def has_alpha(fmt):
    return fmt in ("PNG", "WebP", "AVIF")


ENCODERS = {"WebP": "libwebp", "AVIF": "libaom-av1"}  # FFmpeg's encoders that some FFmpeg builds leave out
_encoders = None  # FFmpeg's list of encoders, read once


def can_save(fmt):
    """False when this FFmpeg can't make the format (for example an FFmpeg without WebP)."""
    global _encoders
    if fmt not in ENCODERS:
        return True
    if _encoders is None:
        try:
            _encoders = subprocess.run([video.FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                       stdin=subprocess.DEVNULL, timeout=20, creationflags=NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError, TypeError):  # no FFmpeg at all
            _encoders = ""
    return f" {ENCODERS[fmt]} " in _encoders


def encoder(fmt, quality):
    level = QUALITIES.index(quality) if quality in QUALITIES else 0
    if fmt == "JPEG":
        return ["-c:v", "mjpeg", "-q:v", str((2, 4, 7)[level]), "-pix_fmt", "yuvj444p"]
    if fmt == "WebP":
        return ["-c:v", "libwebp", "-quality", str((95, 85, 72)[level]), "-preset", "photo"]
    if fmt == "AVIF":
        return ["-c:v", "libaom-av1", "-still-picture", "1", "-crf", str((18, 26, 34)[level]), "-cpu-used", "6",
                "-row-mt", "1", "-pix_fmt", "yuv444p" if level == 0 else "yuv420p"]
    return ["-c:v", "png", "-pred", "mixed"]


def build_command(upright, dst, s, size, fmt, text_file=""):
    """FFmpeg's command for one picture; upright is the PNG copy Qt made, of size (width, height)."""
    o = options_of(s)
    (w, h), (cw, ch) = sizes(*size, o)
    chain = f"[0:v]format=rgba,scale={w}:{h}:flags=lanczos"
    if SHARPEN.get(o.sharpen):
        chain += f",unsharp=5:5:{SHARPEN[o.sharpen]}:5:5:0"
    steps = []
    if (cw, ch) != (w, h):
        if o.fill == "Blurred":
            steps.append(f"{chain},split[fg][bgsource]")
            steps.append(f"[bgsource]scale={cw}:{ch}:force_original_aspect_ratio=increase,crop={cw}:{ch},"
                         f"gblur=sigma={blur_amount(cw, ch):.1f},format=rgba[bg]")
            steps.append("[bg][fg]overlay=(W-w)/2:(H-h)/2:format=auto,format=rgba[canvas]")
        else:
            color = "white" if o.fill == "White" else "black"
            steps.append(f"{chain},pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2:color={color}[canvas]")
    else:
        steps.append(f"{chain}[canvas]")
    current = "canvas"
    if s.use_color and not s.grade.neutral:
        steps.append(f"[canvas]scale=out_range=tv:out_color_matrix=bt601,format=yuva444p,"
                     f"{filters(s.grade, LUMA_RGB)},scale=in_range=tv:in_color_matrix=bt601,format=rgba[graded]")
        current = "graded"
    cmd = [video.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-i", str(upright)]
    pictures = []
    if s.use_logo:
        pictures.append((s.logo, "logo", logo_layer(s, cw, ch), s.opacity))
    if text_file:
        pictures.append((text_file, "text", text_layer(s, cw, ch), 100))
    for index, (file, name, layer, opacity) in enumerate(pictures, start=1):
        cmd += ["-i", str(file)]
        added, current = stamp(current, index, name, layer, opacity, 0.0)
        steps += added
    if has_alpha(fmt):
        steps.append(f"[{current}]format=rgba[v]")
    else:  # see-through parts go white, as most viewers show them
        steps.append(f"color=white:s={cw}x{ch}[paper];[paper][{current}]overlay=format=auto:shortest=1,format=rgb24[v]")
    return cmd + ["-filter_complex", ";".join(steps), "-map", "[v]", "-frames:v", "1",
                  "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:v", "+bitexact",
                  *encoder(fmt, o.quality), "-f", {"JPEG": "image2", "PNG": "image2", "WebP": "webp", "AVIF": "avif"}[fmt],
                  str(dst)]


# ----- metadata
PNG_TEXT = (b"tEXt", b"iTXt", b"zTXt")


def png_chunks(data):
    """(type, body) of each chunk of a PNG file."""
    chunks, at = [], 8
    while at + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        chunks.append((kind, data[at + 8:at + 8 + length]))
        at += 12 + length
    return chunks


def copy_png_text(src, dst):
    """Put the source PNG's text (prompts, workflow, parameters) into the saved PNG, before its pictures."""
    source = Path(src).read_bytes()
    if not source.startswith(b"\x89PNG"):
        return
    texts = [(kind, body) for kind, body in png_chunks(source) if kind in PNG_TEXT]
    data = Path(dst).read_bytes()
    if not texts or not data.startswith(b"\x89PNG"):
        return
    at = data.index(b"IDAT") - 4
    extra = b"".join(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
                     for kind, body in texts)
    Path(dst).write_bytes(data[:at] + extra + data[at:])


# Replace: the Metadata tab's fields, written where Windows, phones and photo programs look for them
TAG_NAMES = {"title": ("XMP-dc:Title", "XPTitle"), "artist": ("Artist", "XMP-dc:Creator", "XPAuthor"),
             "comment": ("UserComment", "XPComment"), "copyright": ("Copyright", "XMP-dc:Rights"),
             "description": ("ImageDescription", "XMP-dc:Description", "XPSubject")}
DATE_TAGS = ("DateTimeOriginal", "CreateDate", "XMP-xmp:CreateDate")


def exif_date(iso):
    """2026-12-31T18:30:00Z (as the Metadata tab gives it) the way EXIF writes dates."""
    return iso.rstrip("Z").replace("-", ":", 2).replace("T", " ")


def metadata_arguments(src, metadata, options, fmt):
    """ExifTool's arguments for the saved picture, or [] when it has nothing to do."""
    keep_icc = ["-tagsFromFile", str(src), "-icc_profile"]  # the colours, not a detail about the picture
    if metadata.mode == "Keep":
        args = ["-tagsFromFile", str(src), "-all:all", "--PNG:all", "-unsafe", "-icc_profile", "-Orientation#=1"]
        if options.drop_location:
            args += ["-gps:all=", "-XMP:LocationShown*=", "-XMP-iptcExt:LocationCreated*=", "-XMP-photoshop:City=",
                     "-XMP-photoshop:State=", "-XMP-photoshop:Country="]
        return args
    if metadata.mode == "Remove":
        return keep_icc
    args = list(keep_icc)
    for name, value in metadata.tags:
        for tag in TAG_NAMES.get(name, (name,)):  # extra lines name ExifTool's tags themselves
            if tag.startswith("XP") and fmt not in ("JPEG",):
                continue  # Windows' own tags only exist in JPEG and TIFF
            args.append(f"-{tag}={value}")
    if metadata.own_date:
        args += ["-tagsFromFile", str(src), *(f"-{tag}" for tag in DATE_TAGS)]
    elif metadata.date:
        args += [f"-{tag}={exif_date(metadata.date)}" for tag in DATE_TAGS]
    return args


class Exporter:
    """Saves one picture at a time. cancel() may be called from another thread."""

    def __init__(self):
        self.cancelled = False
        self._proc = None

    def cancel(self):
        self.cancelled = True
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()

    def _run(self, cmd, what):
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW) as proc:
            self._proc = proc
            if self.cancelled:
                proc.terminate()
            said = proc.stdout.read()
        if self.cancelled:
            raise Cancelled
        if proc.returncode != 0:
            raise RuntimeError("\n".join(said.strip().splitlines()[-8:]) or f"{what} stopped with code {proc.returncode}")
        return said

    def export(self, src, dst, s, on_progress=lambda fraction: None):
        """Write to a temporary file, then move it in place, so a failed or cancelled save never
        damages a picture that was already there."""
        if self.cancelled:
            raise Cancelled
        image = read(src)
        if image.isNull():
            raise RuntimeError("This picture could not be opened.")
        fmt = format_of(src, options_of(s))
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        part = dst.with_name(f"{dst.stem}.kexvyn-part{dst.suffix}")
        try:
            with tempfile.TemporaryDirectory(prefix="kexvyn-", ignore_cleanup_errors=True) as temp:
                upright = Path(temp) / "picture.png"
                if not image.save(str(upright)):
                    raise RuntimeError("This picture could not be copied for saving.")
                on_progress(0.2)
                text_file = ""
                if has_text(s):
                    (_w, _h), (cw, ch) = sizes(image.width(), image.height(), options_of(s))
                    text_file = os.path.join(temp, "text.png")
                    if not video.render(s.text, cw, ch).save(text_file):
                        raise RuntimeError("The text box could not be drawn")
                self._run(build_command(upright, part, s, (image.width(), image.height()), fmt, text_file), "FFmpeg")
                on_progress(0.7)
                self.write_metadata(src, part, s, fmt)
            os.replace(part, dst)
            on_progress(1.0)
        finally:
            part.unlink(missing_ok=True)

    def write_metadata(self, src, dst, s, fmt):
        from .exiftool import EXIFTOOL  # read when saving: tests may point it elsewhere

        if s.metadata.mode == "Keep" and fmt == "PNG":
            copy_png_text(src, dst)
        args = metadata_arguments(src, s.metadata, options_of(s), fmt)
        if not args:
            return
        if not EXIFTOOL:
            if s.metadata.mode == "Remove":
                return  # nothing was copied in the first place
            raise RuntimeError("Keeping or writing a picture's metadata needs ExifTool, which was not found.")
        # the arguments go in a UTF-8 file, so names and values in any language survive
        with tempfile.NamedTemporaryFile("w", suffix=".args", delete=False, encoding="utf-8") as listing:
            listing.write("\n".join([*args, "-overwrite_original", "-m", str(dst)]) + "\n")
        try:
            said = self._run([EXIFTOOL, "-charset", "UTF8", "-charset", "filename=UTF8", "-@", listing.name], "ExifTool")
        finally:
            os.unlink(listing.name)
        if re.search(r"\b0 image files updated", said) and "unchanged" not in said:
            raise RuntimeError(f"ExifTool could not write the metadata:\n{said.strip()}")
