"""The sound line of a clip on the timeline (Merge / Edit): how loud it is, moment by moment.

A line is a row of points, each (seconds, percent), in the order of time. Between two points the sound glides from one
to the other; before the first and after the last it stays as it is there. No points: 100% all the way.
The drawing (timeline.py), the playing (app.py) and the merging (merge.py) all use this, so what you see is what you hear.
"""
NORMAL, LOUDEST = 100, 200  # percent
FADE = 1.0  # seconds: how long Fade in and Fade out are
SAME = 0.01  # seconds: a point this close to a clip's start or end is the one there


def level_at(points, seconds):
    """How loud it is at that moment, in percent."""
    if not points:
        return NORMAL
    if seconds < points[0][0]:
        return points[0][1]
    for (start, low), (end, high) in zip(points, points[1:]):
        if seconds < end:
            return low + (high - low) * (seconds - start) / (end - start)
    return points[-1][1]


def part(points, seconds):
    """The line of a clip that long, as (the points before it, its own, those after it). Its own always start with a
    point at 0 and end with one at its end. The others are from before the clip was split or trimmed: they are kept,
    so the line is still there when the clip is made longer again."""
    start = next((level for at, level in reversed(points) if abs(at) <= SAME), None)
    end = next((level for at, level in points if abs(at - seconds) <= SAME), None)
    own = ((0.0, round(level_at(points, 0)) if start is None else start),
           *(point for point in points if SAME < point[0] < seconds - SAME),
           (seconds, round(level_at(points, seconds)) if end is None else end))
    return tuple(p for p in points if p[0] < -SAME), own, tuple(p for p in points if p[0] > seconds + SAME)


def faded(points, seconds, at_end=False):
    """The line of a clip that long with a fade in, or at_end: a fade out. A second long, or half of a shorter clip.
    Only the faded part changes, and it glides to the level the line already had there."""
    before, own, after = part(points, seconds)
    length = min(FADE, seconds / 2)
    if at_end:
        at = seconds - length
        own = (*(p for p in own if p[0] < at - SAME), (at, round(level_at(own, at))), (seconds, 0))
    else:
        own = ((0.0, 0), (length, round(level_at(own, length))), *(p for p in own if p[0] > length + SAME))
    return (*before, *own, *after)


def moved(points, seconds):
    """The same line that many seconds later (or earlier, when negative)."""
    return tuple((at + seconds, level) for at, level in points)


def tidy(points):
    """Usable points from a saved project: anything else is left out."""
    def number(value):
        return type(value) in (int, float) and abs(value) < 1e9  # also keeps out "not a number"
    good = [(point[0], max(0, min(LOUDEST, point[1]))) for point in points if isinstance(point, (list, tuple))
            and len(point) == 2 and number(point[0]) and number(point[1])] if isinstance(points, (list, tuple)) else []
    return tuple(sorted(good, key=lambda point: point[0]))


def audio_filter(points):
    """FFmpeg's filters for this line, for sound that starts at 0 seconds.

    The formula starts at the first point's level and adds one part for each next point: a slide that is 0 before its
    start and whole after its end. Two points at the same moment make a jump. It is worked out for every 256 samples
    (about 5 milliseconds), so a glide has no audible steps."""
    formula = f"{points[0][1] / 100:.4f}"
    for (start, low), (end, high) in zip(points, points[1:]):
        change = (high - low) / 100
        if change:
            slide = f"clip((t-({start:.4f}))/{end - start:.4f},0,1)" if end - start > 0.001 else f"gte(t,{start:.4f})"
            formula += f"+({change:.4f})*{slide}"
    limiter = ",alimiter=limit=0.97:level=false" if any(level > NORMAL for _at, level in points) else ""  # no clipping
    return f"asetnsamples=n=256:p=0,volume='{formula}':eval=frame{limiter}"
