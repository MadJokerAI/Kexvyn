"""Draws the text box. The preview and the export both use this picture."""
import functools
import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPolygonF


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
    bend: int = 0  # -100 to 100: how strong the shape is. 0 is straight
    shape: str = "bend"  # "bend": above 0 arches the text up, below 0 curves it down like a smile.
    # "wave": the text rides one and a half waves; above 0 it starts going up, below 0 going down.
    # "3d": the letters stand out with depth, toward the bottom right above 0 and the bottom left below 0


SHAPES = ("bend", "wave", "3d")
WAVES = 1.5  # how many waves fit across the box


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
    if style.bend and style.shape == "3d":
        return render_3d(style, lines, font, metrics, inner, pad_x, pad_y, font_px)
    if style.bend and style.shape == "wave":
        return render_wave(style, lines, font, metrics, inner, pad_x, pad_y, font_px)
    if style.bend:
        return render_arc(style, lines, font, metrics, inner, pad_x, pad_y, font_px)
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


def render_arc(style, lines, font, metrics, inner, pad_x, pad_y, font_px):
    """The text box bent into an arc: the lines follow circles around one centre, and the box is a curved
    ribbon around them. Each letter is drawn on its own, moved to its spot on the circle and turned to match.

    The maths: a letter that is x pixels from the middle of its line, on a circle of radius r, sits at the
    angle x / r (in radians) from the top (or bottom) of that circle."""
    up = 1 if style.bend > 0 else -1  # 1: the centre is below the text (an arch), -1: above it (a smile)
    line_height = metrics.height()
    count = len(lines)
    turn = abs(style.bend) / 100 * math.pi  # how far round the circle the box width goes: at 100, half a circle
    # radius of the middle of the text; never so small that the inside of the ribbon would pass the centre
    middle = max(inner / turn, count * line_height / 2 + pad_y + font_px)
    inside, outside = middle - count * line_height / 2 - pad_y, middle + count * line_height / 2 + pad_y
    half = min((inner / 2 + pad_x) / middle, math.pi - 0.01)  # half the ribbon's length, as an angle

    def spot(radius, angle):
        return QPointF(radius * math.sin(angle), -up * radius * math.cos(angle))

    steps = max(8, round(half * 40))  # points along each edge of the ribbon: enough to look smooth
    angles = [-half + 2 * half * k / steps for k in range(steps + 1)]
    ribbon = QPolygonF([spot(outside, a) for a in angles] + [spot(inside, a) for a in reversed(angles)])
    bounds = ribbon.boundingRect().adjusted(-2, -2, 2, 2)
    image = QImage(math.ceil(bounds.width()), math.ceil(bounds.height()), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.translate(-bounds.left(), -bounds.top())  # the circle's centre is at 0, 0
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(translucent(style.box_color, style.box_opacity))
    painter.drawPolygon(ribbon)
    painter.setPen(translucent(style.color, style.opacity))
    painter.setFont(font)
    lift = (metrics.ascent() - metrics.descent()) / 2  # puts a letter's middle, not its baseline, on the circle
    for i, line in enumerate(lines):
        # the first line is the outer one on an arch and the inner one on a smile
        radius = middle - up * (i - (count - 1) / 2) * line_height
        width = metrics.horizontalAdvance(line)
        for k, letter in enumerate(line):
            advance = metrics.horizontalAdvance(letter)
            x = metrics.horizontalAdvance(line[:k]) + advance / 2 - width / 2
            angle = x / radius
            painter.save()
            painter.translate(spot(radius, angle))
            painter.rotate(up * math.degrees(angle))
            painter.drawText(QPointF(-advance / 2, lift), letter)
            painter.restore()
    painter.end()
    return image


def render_wave(style, lines, font, metrics, inner, pad_x, pad_y, font_px):
    """The text box as a wavy ribbon: every line rides the same wave, and each letter is drawn on its own,
    lifted to the wave's height at its middle and turned to follow the wave's slope there.

    The maths: across the box (x from 0 to its width w) the wave's height is h * sin(2 * pi * WAVES * x / w),
    and its slope there is that line's derivative, h * 2 * pi * WAVES / w * cos(the same angle)."""
    total = inner + pad_x * 2  # the box's width
    height = style.bend / 100 * font_px * 1.2  # how far the wave goes up and down
    line_height = metrics.height()
    count = len(lines)
    half = count * line_height / 2 + pad_y  # from the wave's middle to the ribbon's top and bottom edges
    turn = 2 * math.pi * WAVES / total

    def lift_at(x):  # up is minus in a picture
        return -height * math.sin(turn * x)

    def angle_at(x):
        return math.degrees(math.atan(-height * turn * math.cos(turn * x)))

    steps = max(16, round(WAVES * 40))  # points along each edge of the ribbon: enough to look smooth
    xs = [total * k / steps for k in range(steps + 1)]
    ribbon = QPolygonF([QPointF(x, lift_at(x) - half) for x in xs] +
                       [QPointF(x, lift_at(x) + half) for x in reversed(xs)])
    bounds = ribbon.boundingRect().adjusted(-2, -2, 2, 2)
    image = QImage(math.ceil(bounds.width()), math.ceil(bounds.height()), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.translate(-bounds.left(), -bounds.top())  # the wave's middle line is at y = 0
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(translucent(style.box_color, style.box_opacity))
    painter.drawPolygon(ribbon)
    painter.setPen(translucent(style.color, style.opacity))
    painter.setFont(font)
    lift = (metrics.ascent() - metrics.descent()) / 2  # puts a letter's middle, not its baseline, on its line
    for i, line in enumerate(lines):
        offset = (i - (count - 1) / 2) * line_height  # this line's distance below the wave's middle
        width = metrics.horizontalAdvance(line)
        for k, letter in enumerate(line):
            advance = metrics.horizontalAdvance(letter)
            x = total / 2 - width / 2 + metrics.horizontalAdvance(line[:k]) + advance / 2  # lines are centred
            painter.save()
            painter.translate(x, lift_at(x) + offset)
            painter.rotate(angle_at(x))
            painter.drawText(QPointF(-advance / 2, lift), letter)
            painter.restore()
    painter.end()
    return image


def render_3d(style, lines, font, metrics, inner, pad_x, pad_y, font_px):
    """Straight text whose letters stand out: behind each letter, copies in a darker shade of the text
    colour are drawn one pixel apart, from the back to the front, so they look like the letter's sides.
    The box grows by the depth, so the sides fit inside it."""
    depth = round(abs(style.bend) / 100 * font_px * 0.25)  # at 100, a quarter of the letter height
    side = 1 if style.bend > 0 else -1  # toward the right or the left; always downward
    line_height = metrics.height()
    image = QImage(round(inner + pad_x * 2) + depth, round(line_height * len(lines) + pad_y * 2) + depth,
                   QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(translucent(style.box_color, style.box_opacity))
    radius = max(4, font_px // 3)
    painter.drawRoundedRect(QRectF(image.rect()), radius, radius)
    painter.setFont(font)
    front = translucent(style.color, style.opacity)

    def shade(step):  # the sides: a darker text colour, darkest at the back
        strength = 0.6 - 0.3 * step / max(1, depth)
        return QColor(round(front.red() * strength), round(front.green() * strength), round(front.blue() * strength),
                      front.alpha())
    left = 0 if side > 0 else depth  # the front letters sit where their sides have room
    flags = Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip | Qt.TextFlag.TextSingleLine
    for step in range(depth, -1, -1):  # the back first, the front (step 0) last
        painter.setPen(front if step == 0 else shade(step))
        for i, line in enumerate(lines):
            painter.drawText(QRectF(left + side * step, pad_y + i * line_height + step, inner + pad_x * 2, line_height),
                             flags, line)
    painter.end()
    return image

