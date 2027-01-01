"""The viewer's touch-up brushes, painted on a picture's pixels (a numpy array: height, width, 4 for blue, green,
red and alpha).

How a stroke works:
- The mouse gives points. Along the line between them, "dabs" are placed a quarter of the brush's radius apart:
  round spots with soft edges. Each dab changes only the small square of pixels around it, so a brush is just as
  quick on a big picture as on a small one.
- A Stroke remembers where it got to, so it can be given points while the mouse moves (to show it as you paint)
  or all at once (when saving, on the full-size picture). Both give the same dabs in the same places.
- Spot heal is different: it needs the whole painted area, so its dabs only mark the area, and end() heals it
  when the mouse is let go.
"""
import math

from .numbers import np

SPACING = {"soften": 0.25, "smudge": 0.06, "clone": 0.15, "heal": 0.25}  # dabs are this many radii apart; a smear needs them close
SOFT_EDGE = 0.5  # the outer half of a dab fades out
SOFTEN_BLUR = 0.35  # Soften blurs by this many radii
SOFTEN_PER_DAB = 0.4  # how much of the blur one dab gives at full strength; dabs overlap, so it builds up
HEAL_GRAIN = 0.15  # the grain copied in after healing: the detail finer than this many radii
SMUDGE_CARRY = 0.9  # at full strength, how much of the colour picked up is laid down at each dab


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
    def __init__(self, tool, radius, strength, offset=None):
        self.tool, self.radius, self.strength = tool, max(1.0, radius), strength
        self.offset = offset  # Clone: how far away (x, y) the pixels are copied from, in pixels
        self.spacing = max(1.0, self.radius * SPACING[tool])
        self.last = None  # the last point given
        self.gap = 0.0  # how far along the line the next dab goes
        self.carried = None  # Smudge: the colours picked up, a square as big as a dab
        self.places = []  # Spot heal: where the dabs went, healed all together at the end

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
        if self.tool == "heal":
            self.places.append((cx, cy))  # only marked now; end() heals
            return None
        return {"soften": self.soften, "smudge": self.smudge, "clone": self.clone}[self.tool](pixels, cx, cy)

    def end(self, pixels):
        """The mouse is let go. Spot heal heals the whole area now; returns the box that changed, or None."""
        if self.tool != "heal" or not self.places:
            return None
        return self.heal(pixels)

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

    def smudge(self, pixels, cx, cy):
        """Lay down the colours picked up so far, mixed with what is here, then carry that mix on:
        like dragging a finger through wet paint. The first dab only picks up."""
        h, w = pixels.shape[:2]
        reach = math.ceil(self.radius)
        left, top = int(cx) - reach, int(cy) - reach
        # a whole square, also past the picture's edge (the edge pixels are used there), so the colours
        # picked up always line up with where they are laid down
        ys = np.clip(np.arange(top, top + 2 * reach + 1), 0, h - 1)
        xs = np.clip(np.arange(left, left + 2 * reach + 1), 0, w - 1)
        here = pixels[ys[:, None], xs[None, :], :3].astype(np.float32)
        if self.carried is None:
            self.carried = here
            return None
        amount = dab_mask(self.radius, cx, cy, left, top, left + 2 * reach + 1, top + 2 * reach + 1)[..., None]
        mixed = here + (self.carried - here) * (amount * self.strength * SMUDGE_CARRY)
        self.carried = mixed
        x0, y0, x1, y1 = max(0, left), max(0, top), min(w, left + 2 * reach + 1), min(h, top + 2 * reach + 1)
        if x0 >= x1 or y0 >= y1:
            return None
        pixels[y0:y1, x0:x1, :3] = np.clip(mixed[y0 - top:y1 - top, x0 - left:x1 - left] + 0.5, 0, 255).astype(np.uint8)
        return x0, y0, x1, y1

    def clone(self, pixels, cx, cy):
        """Copy the pixels from offset away on to the dab. Where that is outside the picture, nothing is copied."""
        box = self.box(pixels, cx, cy)
        if box is None or self.offset is None:
            return None
        h, w = pixels.shape[:2]
        x0, y0, x1, y1 = box
        dx, dy = round(self.offset[0]), round(self.offset[1])
        from_y, from_x = np.arange(y0, y1) + dy, np.arange(x0, x1) + dx
        inside = ((from_y >= 0) & (from_y < h))[:, None] & ((from_x >= 0) & (from_x < w))[None, :]
        if not inside.any():
            return None
        ys, xs = np.clip(from_y, 0, h - 1), np.clip(from_x, 0, w - 1)
        source = pixels[ys[:, None], xs[None, :], :3].astype(np.float32)
        amount = (dab_mask(self.radius, cx, cy, x0, y0, x1, y1) * inside)[..., None] * self.strength
        old = pixels[y0:y1, x0:x1, :3].astype(np.float32)
        pixels[y0:y1, x0:x1, :3] = np.clip(old + (source - old) * amount + 0.5, 0, 255).astype(np.uint8)
        return box

    def heal(self, pixels):
        """Fill the painted area smoothly from the pixels around it, then add back a little grain copied from
        nearby, so it doesn't look flat."""
        h, w = pixels.shape[:2]
        reach = math.ceil(self.radius)
        xs, ys = [x for x, _y in self.places], [y for _x, y in self.places]
        margin = reach * 3 + 4  # pixels around the area: what it is filled from
        x0, y0 = max(0, int(min(xs)) - margin), max(0, int(min(ys)) - margin)
        x1, y1 = min(w, int(max(xs)) + margin + 1), min(h, int(max(ys)) + margin + 1)
        if x0 >= x1 or y0 >= y1:
            return None
        painted = np.zeros((y1 - y0, x1 - x0), np.float32)
        for cx, cy in self.places:  # the whole painted area, with soft edges
            box = self.box(pixels, cx, cy)
            if box is None:
                continue
            bx0, by0, bx1, by1 = box
            dab = dab_mask(self.radius, cx, cy, bx0, by0, bx1, by1)
            spot = painted[by0 - y0:by1 - y0, bx0 - x0:bx1 - x0]
            np.maximum(spot, dab, out=spot)
        if not painted.any():
            return None
        patch = pixels[y0:y1, x0:x1, :3].astype(np.float32)
        known = painted <= 0.001  # every pixel the brush touched is filled in again, also at its soft edge
        healed = smooth_fill(patch, known) + self.grain(pixels, (x0, y0, x1, y1), painted)
        amount = (np.clip(painted * 2, 0, 1) * self.strength)[..., None]  # the soft edge blends in
        pixels[y0:y1, x0:x1, :3] = np.clip(patch + (healed - patch) * amount + 0.5, 0, 255).astype(np.uint8)
        return x0, y0, x1, y1

    def grain(self, pixels, box, painted):
        """The fine detail (grain, skin texture) of a piece of picture beside the painted area, as big as it.
        Zero when there is no room beside it."""
        h, w = pixels.shape[:2]
        x0, y0, x1, y1 = box
        bw, bh = x1 - x0, y1 - y0
        ys, xs = np.nonzero(painted)
        span_x, span_y = xs.max() - xs.min() + 1, ys.max() - ys.min() + 1  # the painted part only
        for dx, dy in ((span_x, 0), (-span_x, 0), (0, span_y), (0, -span_y),
                       (span_x, span_y), (-span_x, -span_y), (span_x, -span_y), (-span_x, span_y)):
            fx, fy = x0 + dx, y0 + dy
            if 0 <= fx and 0 <= fy and fx + bw <= w and fy + bh <= h:
                piece = pixels[fy:fy + bh, fx:fx + bw, :3].astype(np.float32)
                return piece - box_blur(piece, max(1, round(self.radius * HEAL_GRAIN)))
        return 0.0


def smooth_fill(patch, known):
    """The unknown pixels filled smoothly from the known ones around them, as a soap film stretched over a hole.
    Quick, even for big holes: it is worked out on a half-size copy first (and that on a half-size copy of
    itself, and so on), then only touched up at each size."""
    h, w = known.shape
    if known.all():
        return patch
    if min(h, w) > 8:
        # half size: each pixel the average of the known ones among its 2 x 2
        h2, w2 = (h + 1) // 2, (w + 1) // 2
        padded = np.zeros((h2 * 2, w2 * 2, 3), np.float32)
        weight = np.zeros((h2 * 2, w2 * 2), np.float32)
        padded[:h, :w] = patch * known[..., None]
        weight[:h, :w] = known
        sums = padded.reshape(h2, 2, w2, 2, 3).sum(axis=(1, 3))
        counts = weight.reshape(h2, 2, w2, 2).sum(axis=(1, 3))
        small_known = counts > 0
        small = sums / np.maximum(counts, 1)[..., None]
        guess = smooth_fill(small, small_known).repeat(2, axis=0).repeat(2, axis=1)[:h, :w]
    else:
        guess = np.broadcast_to(patch[known].mean(axis=0), patch.shape).copy() if known.any() else patch.copy()
    result = np.where(known[..., None], patch, guess)
    for _ in range(20):  # touched up: each unknown pixel becomes the average of its four neighbours
        edged = np.pad(result, ((1, 1), (1, 1), (0, 0)), mode="edge")
        average = (edged[:-2, 1:-1] + edged[2:, 1:-1] + edged[1:-1, :-2] + edged[1:-1, 2:]) / 4
        result = np.where(known[..., None], patch, average)
    return result
