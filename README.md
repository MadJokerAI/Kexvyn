# Kexvyn (Qt)

Rebuild of Kexvyn for Windows, Mac and Linux.

- Install: `py -m pip install -r requirements.txt` (on Mac and Linux use `python3` instead of `py`)
- Run the app: `py main.py`
- Edit the layout: `py design.py`, save in Designer, then restart the app

## Files

- `kexvyn/ui/main_window.ui`: layout, text and colours, edited in Designer
- `kexvyn/app.py`: what the buttons do
- `kexvyn/widgets.py`: custom widgets, such as the preview
- `kexvyn/color.py`: brightness, contrast, saturation and warmth
- `kexvyn/comfy.py`: reads ComfyUI prompts and settings from pictures and videos
- `kexvyn/gallery.py`: the gallery folder on disk
- `kexvyn/gallery_page.py`: the Gallery page (its dialog is `kexvyn/ui/gallery_add.ui`)
- `kexvyn/ui/app_settings.ui` and `kexvyn/ui/about.ui`: the Settings and About windows
- `kexvyn/theme.py`: dark and light mode
- `kexvyn/exiftool.py` and `kexvyn/metadata_window.py`: the full metadata list (window: `kexvyn/ui/metadata_window.ui`)
- `kexvyn/metadata.py`: the hidden details in video files
- `kexvyn/text.py`: draws the text box
- `kexvyn/motion_controls.py`: position, movement and rotation controls, shared by the Logo and Text tabs
- `kexvyn/state.py`: remembers settings in `.kexvyn-qt.json` in your home folder

The code finds widgets by `objectName`. Move and restyle them freely, but keep those names.
Colours are in the `styleSheet` property of `MainWindow`, written for dark mode.
Light mode swaps each dark colour for its partner in `kexvyn/theme.py`, so give a new colour a partner there
(a test lists any colour that has none). Blue and white are left alone.

## Build the Windows program

`py packaging/build.py` makes `dist/Kexvyn` (the program), tests it, and makes `dist/Kexvyn-Setup.exe`.
It needs PyInstaller, FFmpeg and Inno Setup.
ExifTool is included when `tools/exiftool` holds `exiftool.exe` with its `exiftool_files` folder beside it
(both from the ExifTool zip; `tools/` is not in Git). Without it, the program shows FFmpeg's shorter list. The version number is in `kexvyn/__init__.py`.

## Export and tests

- FFmpeg and FFprobe must be installed (found on PATH, or placed next to `main.py`)
- `kexvyn/video.py`: reads and exports videos, no interface code
- Run the tests: `py -m unittest discover tests`
