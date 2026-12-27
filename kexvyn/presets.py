"""Presets: named sets of the Video page's settings (Single / Batch and Merge / Edit share them), kept in the
settings file under "presets".

    "presets": [{"name": "Instagram + logo", "settings": {...the Video page's settings...}, "gallery": false}, ...]

"settings" holds what the page saves in the settings file (sliders, ticks, text, colours, Save tab...), plus
"logo_path": the logo it uses. Picking a preset sets the page from it; anything it doesn't hold stays as it is,
so a preset from an older version keeps working when new settings are added. "gallery": Quick-Clip also adds
the saved clips to the Gallery.

The Image page has its own presets, kept the same way under "image_presets". Quick-Clip doesn't use those.

changes() finds what is set differently on the page than in its preset, for the question at Start and Merge.
"""
import os
from pathlib import Path

# Settings of Merge / Edit and the Image page, not of a single clip
LEFT_OUT = ("merge_transition", "merge_seconds", "merge_frames", "merge_cuts", "merge_name", "timeline_height",
            "image_size", "image_canvas", "image_format")
# Settings a picture has no use for: a preset of the Image page leaves these out
VIDEO_ONLY = ("merge_transition", "merge_seconds", "merge_frames", "merge_cuts", "merge_name", "merge_crossfade",
              "timeline_height", "volume", "mute", "music", "music_on", "music_volume", "music_start", "music_length",
              "smooth", "smooth_engine", "smooth_model", "gpu", "quality")


def from_page(page_settings, logo_path, pictures=False):
    """What a preset keeps of the page's settings. pictures: it is the Image page, not the Video page."""
    left_out = VIDEO_ONLY if pictures else LEFT_OUT
    kept = {key: value for key, value in page_settings.items() if key not in left_out}
    return kept | {"logo_path": logo_path or ""}


def tidy(saved):
    """The presets from the settings file. Anything unusable is left out; nothing else is changed."""
    presets, names = [], set()
    for preset in saved if isinstance(saved, list) else []:
        if not isinstance(preset, dict):
            continue
        name = preset.get("name")
        if not isinstance(name, str) or not name.strip() or name.strip().casefold() in names:
            continue
        settings = preset.get("settings") if isinstance(preset.get("settings"), dict) else {}
        presets.append(preset | {"name": name.strip(), "settings": settings, "gallery": preset.get("gallery") is True})
        names.add(name.strip().casefold())
    return presets


def find(presets, name):
    return next((preset for preset in presets if preset["name"].casefold() == (name or "").casefold()), None)


def check_name(presets, name, keep=None):
    """An error to show for a new name, or "" when it can be used. keep: the preset being renamed."""
    name = name.strip()
    if not name:
        return "Type a name."
    if len(name) > 60:
        return "Use a shorter name (60 letters at most)."
    other = find(presets, name)
    if other is not None and other is not keep:
        return f"There is already a preset called “{other['name']}”."
    return ""


# ----- what is set differently than in the preset, in words
def as_is(value):
    return str(value) or "(empty)"


def on_off(value):
    return "On" if value else "Off"


def percent(value):
    return f"{value}%"


def tenths_percent(value):
    return f"{value / 10:.1f}%"


def tenths_seconds(value):
    return f"{value / 10:.1f} s"


def degrees(value):
    return f"{value}°"


def file_name(value):
    return Path(value).name or "None"


def named(names):
    """Words for a setting that is kept as a code. An unknown code is shown as it is."""
    return lambda value: names.get(value, as_is(value))


def place(value):
    """One of the nine positions, or a place it was dragged to: (across, down), as parts of the picture."""
    corners = {"tl": "Top left", "tc": "Top center", "tr": "Top right", "ml": "Middle left", "c": "Center",
               "mr": "Middle right", "bl": "Bottom left", "bc": "Bottom center", "br": "Bottom right"}
    if isinstance(value, str):
        return corners.get(value, value)
    return "Dragged to " + ", ".join(f"{part:.0%}" for part in value)


def motion_settings(tab, prefix):
    """The movement settings, which the Logo and Text tabs both have."""
    return {prefix + "move": (tab, "Movement", named({"Slide2": "Slide 2"})),
            prefix + "position": (tab, "Position", place), prefix + "end": (tab, "End position", place),
            prefix + "appear": (tab, "Appear position", place), prefix + "finish": (tab, "Finish position", place),
            prefix + "area": (tab, "Bounce area", place), prefix + "angle": (tab, "Rotation", degrees)}


# Every setting a preset holds: its tab, its name there, and how its value is written. They are listed in this order
SETTINGS = {
    "use_logo": ("Logo", "Add logo", on_off), "logo_path": ("Logo", "Logo", file_name), "size": ("Logo", "Size", percent),
    "margin": ("Logo", "Distance from edge", tenths_percent), "opacity": ("Logo", "Opacity", percent),
    **motion_settings("Logo", ""),
    "use_text": ("Text", "Add a text box", on_off), "caption": ("Text", "Text", as_is), "text_font": ("Text", "Font", as_is),
    "text_size": ("Text", "Text size", tenths_percent), "text_box_size": ("Text", "Box size", percent),
    "text_padding": ("Text", "Space inside the box", percent), "text_margin": ("Text", "Distance from edge", tenths_percent),
    "text_color": ("Text", "Text color", as_is), "text_opacity": ("Text", "Text opacity", percent),
    "box_color": ("Text", "Box color", as_is), "box_opacity": ("Text", "Box opacity", percent),
    **motion_settings("Text", "text_"),
    "text_effect": ("Text", "Effect", named({"none": "None", "fade_in": "Fade in", "fade_in_out": "Fade in and out",
                                              "slide_in": "Slide in"})),
    "text_effect_length": ("Text", "Effect length", tenths_seconds),
    "text_shape": ("Text", "Shape", named({"bend": "Bend", "wave": "Wave", "3d": "3D"})),
    "text_bend": ("Text", "Shape amount", as_is),
    "mute": ("Audio", "Remove the clip's own sound", on_off), "volume": ("Audio", "Volume", percent),
    "music": ("Audio", "Added audio", file_name), "music_on": ("Audio", "Added audio on", on_off),
    "music_volume": ("Audio", "Volume of the added audio", percent), "music_start": ("Audio", "Starts at", tenths_seconds),
    "music_length": ("Audio", "Plays for", lambda value: tenths_seconds(value) if value else "To the end"),
    "merge_crossfade": ("Audio", "Crossfade", on_off),
    "use_color": ("Color", "Adjust colors", on_off), "brightness": ("Color", "Brightness", as_is),
    "contrast": ("Color", "Contrast", percent), "saturation": ("Color", "Saturation", percent),
    "warmth": ("Color", "Warmth", as_is),
    "metadata": ("Metadata", "Metadata", named({"Remove": "Remove all"})), "meta_title": ("Metadata", "Title", as_is),
    "meta_artist": ("Metadata", "Author", as_is), "meta_comment": ("Metadata", "Comment", as_is),
    "meta_copyright": ("Metadata", "Copyright", as_is), "meta_description": ("Metadata", "Description", as_is),
    "meta_own_date": ("Metadata", "Keep each file's own date", on_off), "meta_date": ("Metadata", "Creation date", as_is),
    "meta_extra": ("Metadata", "Extra tags", as_is), "drop_location": ("Metadata", "Remove the location (GPS)", on_off),
    "quality": ("Quality & Motion", "Quality", as_is), "smooth": ("Quality & Motion", "Smooth motion", as_is),
    "smooth_engine": ("Quality & Motion", "Engine", as_is), "smooth_model": ("Quality & Motion", "Model", as_is),
    "image_format": ("Format & Size", "Format", named({"Same": "Same as original"})),
    "image_quality": ("Format & Size", "Quality", as_is),
    "image_size": ("Format & Size", "Size", lambda value: f"{value} px" if value else "Keep the size"),
    "image_sharpen": ("Format & Size", "Sharpen", as_is),
    "image_canvas": ("Format & Size", "Canvas", named({"Original": "Keep the shape"})),
    "image_fill": ("Format & Size", "Canvas color", as_is),
    "folder": ("Save", "Save to", lambda value: value or "Next to the original"),
    "suffix": ("Save", "File name ending", as_is),
}
# Not compared: which logo button is used (logo_path is), and the graphics card, which doesn't change the result
NOT_COMPARED = ("logo_slot", "gpu")
# Presets from before these settings existed: picking one sets them to this
FROM_BEFORE = {"text_shape": "bend", "text_effect": "none"}


def without_effect(now):
    """The settings that do nothing with the page set as it is now, such as the logo's size with the logo switched off."""
    unused = set()

    def leave_out(tab, but):
        unused.update(key for key, (where, _name, _how) in SETTINGS.items() if where == tab and key not in but)
    for tab, switch in (("Logo", "use_logo"), ("Text", "use_text"), ("Color", "use_color")):
        if not now.get(switch):
            leave_out(tab, (switch,))
    if now.get("metadata") != "Replace":
        leave_out("Metadata", ("metadata", "drop_location"))
    elif now.get("meta_own_date"):
        unused.add("meta_date")
    for prefix, margin in (("", "margin"), ("text_", "text_margin")):
        move = now.get(prefix + "move")
        used = {"Slide": ("position", "end"), "Slide2": ("position", "end", "appear", "finish"),
                "Bounce": ("area",)}.get(move, ("position",))
        unused.update(prefix + name for name in ("position", "end", "appear", "finish", "area") if name not in used)
        if not any(isinstance(now.get(prefix + name), str) for name in used):
            unused.add(margin)  # it only matters on the nine position buttons
    if now.get("text_effect") == "none":
        unused.add("text_effect_length")
    if now.get("mute"):
        unused.add("volume")
    if not now.get("music") or not now.get("music_on"):
        unused.update(("music_volume", "music_start", "music_length"))
    if not now.get("music"):
        unused.add("music_on")
    if now.get("smooth") == "Off":
        unused.update(("smooth_engine", "smooth_model"))
    elif now.get("smooth_engine") == "FFmpeg":
        unused.add("smooth_model")
    if now.get("image_canvas") == "Original":
        unused.add("image_fill")
    return unused


def changes(preset, now, unused=()):
    """What is set differently now than in the preset: [(tab, name, the preset's value, the value now), ...], in words.
    preset, now: settings as from_page() gives them. unused: more settings to leave out. A setting the preset doesn't hold,
    or holds in a way that can't be used, isn't compared: picking the preset doesn't set it either."""
    preset, unused, found = FROM_BEFORE | preset, {*unused, *without_effect(now)}, []
    for key, (tab, name, how) in SETTINGS.items():
        if key in unused or key not in preset or key not in now:
            continue
        old, new = preset[key], now[key]
        if how is place:  # dragged places are lists in the settings file
            old, new = (tuple(value) if isinstance(value, (list, tuple)) else value for value in (old, new))
            usable = isinstance(old, str) or isinstance(old, tuple) and all(type(part) in (int, float) for part in old)
        else:
            usable = type(old) is type(new)
        if not usable or old == new:
            continue
        if how is file_name and os.path.normcase(old) == os.path.normcase(new):
            continue
        words = how(old), how(new)
        if words[0] == words[1]:  # two files with the same name, or a place moved very little
            words = as_is(old), as_is(new)
        found.append((tab, name, *words))
    return found
