"""The viewer's touch-up brushes, painted on a picture's pixels (a numpy array: height, width, 4 for blue, green,
red and alpha).

How a stroke works:
- The mouse gives points. Along the line between them, "dabs" are placed a quarter of the brush's radius apart:
  round spots with soft edges. Each dab changes only the small square of pixels around it, so a brush is just as
  quick on a big picture as on a small one.
- A Stroke remembers where it got to, so it can be given points while the mouse moves (to show it as you paint)
  or all at once (when saving, on the full-size picture). Both give the same dabs in the same places.
"""
import math

import numpy as np

SPACING = 0.25  # dabs are this many radii apart
SOFT_EDGE = 0.5  # the outer half of a dab fades out
SOFTEN_BLUR = 0.35  # Soften blurs by this many radii
SOFTEN_PER_DAB = 0.4  # how much of the blur one dab gives at full strength; dabs overlap, so it builds up


def dab_mask(radius, cx, cy, x0, y0, x1, y1):
    """How much a dab at (cx, cy) touches each pixel of the box x0..x1, y0..y1: 1 in the middle, 0 outside."""
    ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    distance = np.hypot(xs + 0.5 - cx, ys + 0.5 - cy)
    m = np.clip((radius - distance) / (radius * SOFT_EDGE), 0, 1)
    return m * m * (3 - 2 * m)  # a smooth curve instead of a straight fade


def box_blur(patch, r):
    """Each pixel becomes the average of the pixels up to r away, across and then down.
    Done with running sums, so it costs the same whatever r is. Twice gives a soft, round-looking blur."""
    for _ in range(2):
        for axis in (0, 1):
            pad = [(0, 0)] * patch.ndim
            pad[axis] = (r + 1, r)
            sums = np.cumsum(np.pad(patch, pad, mode="edge"), axis=axis)
            n = patch.shape[axis]
            ahead = np.take(sums, range(2 * r + 1, 2 * r + 1 + n), axis=axis)
            behind = np.take(sums, range(0, n), axis=axis)
            patch = (ahead - behind) / (2 * r + 1)
    return patch


class Stroke:
    def __init__(self, tool, radius, strength):
        self.tool, self.radius, self.strength = tool, max(1.0, radius), strength
        self.spacing = max(1.0, self.radius * SPACING)
        self.last = None  # the last point given
        self.gap = 0.0  # how far along the line the next dab goes

    def add(self, pixels, points):
        """Paint the line on to these points. Returns the box that changed (x0, y0, x1, y1), or None."""
        changed = None
        for point in points:
            for cx, cy in self.dabs_to(point):
                box = self.dab(pixels, cx, cy)
                if box is not None:
                    changed = box if changed is None else (min(changed[0], box[0]), min(changed[1], box[1]),
                                                           max(changed[2], box[2]), max(changed[3], box[3]))
        return changed

    def dabs_to(self, point):
        """Where the dabs go between the last point and this one."""
        x, y = point
        if self.last is None:
            self.last, self.gap = (x, y), self.spacing
            return [(x, y)]
        lx, ly = self.last
        length = math.hypot(x - lx, y - ly)
        places, along = [], 0.0
        while along + self.gap <= length:
            along += self.gap
            places.append((lx + (x - lx) * along / length, ly + (y - ly) * along / length))
            self.gap = self.spacing
        self.gap -= length - along
        self.last = (x, y)
        return places

    def dab(self, pixels, cx, cy):
        return {"soften": self.soften}[self.tool](pixels, cx, cy)

    def box(self, pixels, cx, cy, pad=0):
        """The square around a dab (and pad more), inside the picture; None when it is all outside."""
        h, w = pixels.shape[:2]
        reach = math.ceil(self.radius) + pad
        x0, y0 = max(0, int(cx) - reach), max(0, int(cy) - reach)
        x1, y1 = min(w, int(cx) + reach + 1), min(h, int(cy) + reach + 1)
        return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None

    # ----- the brushes
    def soften(self, pixels, cx, cy):
        """Blur under the dab, more in its middle than at its edge."""
        blur = max(1, round(self.radius * SOFTEN_BLUR))
        outer = self.box(pixels, cx, cy, pad=blur * 2)  # the blur needs pixels from around the dab too
        inner = self.box(pixels, cx, cy)
        if outer is None or inner is None:
            return None
        ox0, oy0, ox1, oy1 = outer
        x0, y0, x1, y1 = inner
        blurred = box_blur(pixels[oy0:oy1, ox0:ox1, :3].astype(np.float32), blur)
        blurred = blurred[y0 - oy0:y1 - oy0, x0 - ox0:x1 - ox0]
        amount = dab_mask(self.radius, cx, cy, x0, y0, x1, y1)[..., None] * (self.strength * SOFTEN_PER_DAB)
        old = pixels[y0:y1, x0:x1, :3].astype(np.float32)
        pixels[y0:y1, x0:x1, :3] = np.clip(old + (blurred - old) * amount + 0.5, 0, 255).astype(np.uint8)
        return inner
