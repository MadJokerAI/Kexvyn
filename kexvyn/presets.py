"""Presets: named sets of the Video page's settings (Single / Batch and Merge / Edit share them), kept in the
settings file under "presets".

    "presets": [{"name": "Instagram + logo", "settings": {...the Video page's settings...}, "gallery": false}, ...]

"settings" holds what the page saves in the settings file (sliders, ticks, text, colours, Save tab...), plus
"logo_path": the logo it uses. Picking a preset sets the page from it; anything it doesn't hold stays as it is,
so a preset from an older version keeps working when new settings are added. "gallery": Quick-Clip also adds
the saved clips to the Gallery.

The Image page has its own presets, kept the same way under "image_presets". Quick-Clip doesn't use those.
"""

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
