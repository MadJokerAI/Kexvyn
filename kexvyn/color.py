"""Brightness, contrast, saturation and warmth.

filters() does it in FFmpeg for the export, apply() does the same sums on a preview
picture. Both work on brightness (Y) and colour separately, the way video is stored.
Change them together: the tests compare the two."""
from dataclasses import dataclass

from PySide6.QtGui import QImage

from .numbers import np

# how much red and blue count towards brightness, by FFprobe's name for the colour space
LUMA = {"bt709": (0.2126, 0.0722), "bt2020nc": (0.2627, 0.0593), "bt2020c": (0.2627, 0.0593),
        "smpte170m": (0.299, 0.114), "bt470bg": (0.299, 0.114), "gbr": (0.299, 0.114)}


def luma_weights(color_space, height):
    """Videos that don't say are taken as HD or SD by their size, as players do."""
    return LUMA.get(color_space) or LUMA["bt709" if height > 576 else "smpte170m"]


@dataclass(frozen=True)
class Grade:
    brightness: float = 0.0  # -100..100
    contrast: float = 100.0  # percent
    saturation: float = 100.0  # percent
    warmth: float = 0.0  # -100 cool .. 100 warm

    @property
    def neutral(self):
        return self == Grade()

    def numbers(self, luma):
        """Contrast and offset for Y, saturation, and how far warmth moves red (up) and blue (down)."""
        contrast = self.contrast / 100
        shift = self.warmth / 100 * 48 / 255
        # 0.509 is mid grey within the 16..235 range that video uses for Y
        offset = 0.509 * (1 - contrast) + self.brightness / 200 * 255 / 219 + shift * (luma[0] - luma[1])
        return contrast, offset, self.saturation / 100, shift


def filters(grade, luma):
    """FFmpeg filters, for 8-bit video in the normal (tv) range."""
    contrast, offset, saturation, shift = grade.numbers(luma)
    red, blue = luma
    bright = shift * (red - blue)  # warmth changes brightness a little too
    u = (-shift - bright) / (2 * (1 - blue))
    v = (shift - bright) / (2 * (1 - red))
    span = "(maxval-minval)"
    y_rule = f"minval+{span}*clip({contrast:.5f}*(val-minval)/{span}+({offset:.5f}),0,1)"
    u_rule, v_rule = (f"minval+{span}*clip({saturation:.5f}*((val-minval)/{span}-0.5)+0.5+({move:.5f}),0,1)"
                      for move in (u, v))
    return f"lutyuv=y='{y_rule}':u='{u_rule}':v='{v_rule}'"


def apply(image, grade, luma):
    """A graded copy of a preview picture."""
    contrast, offset, saturation, shift = grade.numbers(luma)
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    w, h = image.width(), image.height()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(h, image.bytesPerLine() // 4, 4)[:, :w, :3]
    bgr = pixels.astype(np.float32) / 255
    red, blue = luma
    y = bgr @ np.array([blue, 1 - red - blue, red], np.float32)
    bright = shift * (red - blue)
    new_y = np.clip(contrast * y + offset, 0, 1)
    bgr = (bgr - y[..., None]) * np.float32(saturation) + new_y[..., None]
    bgr += np.array([-shift - bright, -bright, shift - bright], np.float32)
    out = np.full((h, w, 4), 255, np.uint8)
    out[..., :3] = np.clip(bgr * 255 + 0.5, 0, 255)
    return QImage(out.data, w, h, w * 4, QImage.Format.Format_RGB32).copy()
