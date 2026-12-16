"""Draws the text box. The preview and the export both use this picture."""
import functools
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter


@dataclass(frozen=True)
class TextStyle:
    caption: str = ""
    font: str = ""
    size_pct: float = 5.0  # letter height, % of video height
    box_pct: float = 40.0  # box width, % of video width; never narrower than the longest word
    color: str = "#ffffff"
    box_color: str = "#111827"
    opacity: float = 100.0
    box_opacity: float = 100.0
    padding_pct: float = 65.0  # space between the text and the box's sides, % of the letter height


def wrap(text, width_of, limit):
    """Lines no wider than limit. Only a word that can't fit on a line of its own is split."""
    lines = []
    for paragraph in text.splitlines():
        line = ""
        for word in paragraph.split():
            trial = f"{line} {word}" if line else word
            if width_of(trial) <= limit:
                line = trial
                continue
            if line:
                lines.append(line)
            while width_of(word) > limit and len(word) > 1:
                fits = next((n for n in range(len(word) - 1, 1, -1) if width_of(word[:n]) <= limit), 1)
                lines.append(word[:fits])
                word = word[fits:]
            line = word
        lines.append(line)
    return lines


def translucent(color, percent):
    color = QColor(color)
    color.setAlphaF(percent / 100)
    return color


@functools.lru_cache(maxsize=8)
def render(style, vw, vh):
    """The text box for a video of this size. Treat the result as read-only: it is shared."""
    text = style.caption.strip()
    font_px = max(12, round(vh * style.size_pct / 100))
    font = QFont(style.font) if style.font else QFont()
    font.setPixelSize(font_px)
    metrics = QFontMetricsF(font)
    # above and below gets about two thirds of the space at the sides, as it always had (0.42 to 0.65)
    pad_x = round(font_px * style.padding_pct / 100)
    pad_y = round(font_px * style.padding_pct / 100 * 0.65)
    longest = max((metrics.horizontalAdvance(word) for word in text.split()), default=0)
    wanted = max(longest, vw * style.box_pct / 100 - pad_x * 2)
    inner = max(font_px, min(wanted + 1, vw - pad_x * 2))
    lines = wrap(text, metrics.horizontalAdvance, inner)
    line_height = metrics.height()
    image = QImage(round(inner + pad_x * 2), round(line_height * len(lines) + pad_y * 2),
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(translucent(style.box_color, style.box_opacity))
    radius = max(4, font_px // 3)
    painter.drawRoundedRect(QRectF(image.rect()), radius, radius)
    painter.setPen(translucent(style.color, style.opacity))
    painter.setFont(font)
    for i, line in enumerate(lines):
        painter.drawText(QRectF(0, pad_y + i * line_height, image.width(), line_height),
                         Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip | Qt.TextFlag.TextSingleLine, line)
    painter.end()
    return image
