"""Export and import of the settings, to take them to another computer.

An exported file is a zip file with another name:

    settings.json      the settings, as state.py keeps them, presets included
    about.json         {"kexvyn": the version, "logos": {"the logo's path on the old computer": "logos/1 name.png", ...}}
    logos/...          the logos used by the Logo tab and by the presets

The Gallery, notes, projects, storyboards, prompts and sounds are not in it: they are folders of the user, which can be copied.
Folders are often somewhere else on the other computer. fit() uses those that are there, and otherwise keeps the ones
chosen there already.
"""
import json
import os
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import __version__

ENDING = ".kexvyn"
LARGEST = 200 << 20  # bytes of one file in it. More is no settings file of ours
THIS_COMPUTER = ("window", "viewer_place", "storyboard_window", "gpu", "ask_folders")  # about its screen, graphics card and first start
# the settings that are a folder -> what the user knows it as
FOLDERS = {"gallery": "Gallery", "notes_folder": "Notes", "projects_folder": "Projects", "prompts_folder": "Prompts",
           "storyboards_folder": "Storyboards",
           "audio_folder": "Audio", "models_folder": "ComfyUI's models", "folder": "Save tab",
           "merge_custom_folder": "Merged clips", "version_custom_folder": "Edited versions",
           "gallery_export_folder": "Gallery export", "share_last_folder": "Share"}
FOLDER_LISTS = {"gallery_folders": "Gallery", "feed_folders": "Feed"}


class NotSettings(Exception):
    """The file is not one that Kexvyn exported, or it is damaged."""


def logos_in(data, key=""):
    """The paths of all logos in the settings, wherever they are."""
    if isinstance(data, dict):
        for name, value in data.items():
            yield from logos_in(value, name)
    elif isinstance(data, list):
        for value in data:
            yield from logos_in(value, key)
    elif isinstance(data, str) and data and key in ("logo", "logo_path", "logo_slots"):
        yield data


def replaced(data, paths, key=""):
    """The same settings with these logos' paths changed."""
    if isinstance(data, dict):
        return {name: replaced(value, paths, name) for name, value in data.items()}
    if isinstance(data, list):
        return [replaced(value, paths, key) for value in data]
    return paths.get(data, data) if isinstance(data, str) and key in ("logo", "logo_path", "logo_slots") else data


def export(data, path):
    """Write these settings to a file. Returns the logos that could not be put in it. Raises OSError."""
    part, logos, missing = Path(f"{path}.part"), {}, []
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as file:
            for logo in dict.fromkeys(logos_in(data)):
                name = f"logos/{len(logos) + 1} {Path(logo).name}"
                try:
                    content = Path(logo).read_bytes()
                except OSError:
                    missing.append(logo)
                    continue
                file.writestr(name, content)
                logos[logo] = name
            file.writestr("settings.json", json.dumps(data, indent=2, ensure_ascii=False))
            file.writestr("about.json", json.dumps({"kexvyn": __version__, "logos": logos}, ensure_ascii=False))
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return missing


def read(path):
    """(the settings, {a logo's old path: (its file name, its content)}) from an exported file. Raises NotSettings."""
    def content(file, name):
        if file.getinfo(name).file_size > LARGEST:
            raise NotSettings
        return file.read(name)
    try:
        with zipfile.ZipFile(path) as file:
            data, about = json.loads(content(file, "settings.json")), json.loads(content(file, "about.json"))
            if not isinstance(data, dict) or not data or not isinstance(about["logos"], dict):
                raise NotSettings
            return data, {old: (plain_name(name), content(file, name)) for old, name in about["logos"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, zipfile.BadZipFile,
            NotImplementedError) as exc:
        raise NotSettings from exc


def plain_name(name):
    """The logo's own file name, from "logos/1 name.png". Only the last part of a path, whatever system it is from, so
    nothing is ever written to another folder."""
    name = PureWindowsPath(PurePosixPath(name).name.partition(" ")[2]).name
    return name if name not in ("", ".", "..") else "logo"


def fit(data, here):
    """(the exported settings made to fit this computer, the folders that aren't here). here: its settings now."""
    data, missing = {key: value for key, value in data.items() if key not in THIS_COMPUTER}, []
    data |= {key: here[key] for key in THIS_COMPUTER if key in here}

    def there(folder, name):
        if is_folder(folder):
            return True
        if isinstance(folder, str) and folder:
            missing.append(f"{name}: {folder}")
        return False
    told = [list(had[key]) if isinstance(had.get(key), list) else []
            for had in (data, here) for key in ("feed_folders", "feed_without_subfolders")]
    data["feed_without_subfolders"] = told[1] + [folder for folder in told[3] if folder not in told[0]]  # as the exported one says
    for key, name in FOLDER_LISTS.items():
        told = data.get(key) if isinstance(data.get(key), list) else []
        data[key] = list(dict.fromkeys([folder for folder in told if there(folder, name)] + list(here.get(key) or [])))
    names = [had["feed_folder_names"] for had in (here, data) if isinstance(had.get("feed_folder_names"), dict)]
    data["feed_folder_names"] = {folder: name for had in names for folder, name in had.items()}  # the exported ones first
    for key, name in FOLDERS.items():
        if not there(data.get(key), name):
            data[key] = here.get(key) or ""
    if isinstance(data.get("images"), dict) and not is_folder(data["images"].get("folder")):  # the Image page's Save tab
        data["images"] = data["images"] | {"folder": (here.get("images") or {}).get("folder") or ""}
    if not (isinstance(data.get("music"), str) and os.path.isfile(data["music"])):
        data["music"] = ""
    return data, list(dict.fromkeys(missing))


def is_folder(folder):
    return isinstance(folder, str) and bool(folder) and os.path.isdir(folder)


def put_logos(data, logos, folder):
    """Save the logos in this folder and let the settings use them there. One that is at its old place too stays there."""
    paths = {}
    for old, (name, content) in logos.items():
        if same_content(old, content):
            continue
        place, number = Path(folder) / name, 1
        while place.exists() and not same_content(place, content):  # another logo with this name
            number += 1
            place = Path(folder) / f"{Path(name).stem} {number}{Path(name).suffix}"
        if not place.exists():
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_bytes(content)
        paths[old] = str(place)
    return replaced(data, paths)


def same_content(path, content):
    try:
        return Path(path).read_bytes() == content
    except (OSError, ValueError):
        return False
