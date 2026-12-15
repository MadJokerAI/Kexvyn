# Kexvyn (Qt)

Rebuild of Kexvyn for Windows, Mac and Linux.

- Install: `py -m pip install -r requirements.txt` (on Mac and Linux use `python3` instead of `py`)
- Run the app: `py main.py`
- Edit the layout: `py design.py`, save in Designer, then restart the app
- Run the tests: `py -m unittest discover tests`. Their windows are drawn off-screen, so they never take the
  focus from another window; set `KEXVYN_TEST_VISIBLE=1` to see them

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
- `kexvyn/merge.py`: the Merge Clips page's saving: makes the clips alike, joins them with each cut's transition
  (FFmpeg's xfade, or Seamless cut with RIFE), then saves the result like a single video.
  The page uses the Video page's controls with its own settings and list, kept under `merge_page` in the settings file
- `kexvyn/timeline.py`: the strip on the Merge Clips page: the clips as blocks, and the cuts between them
- `kexvyn/images.py`: saving pictures on the Images page (format, size, sharpening, canvas, metadata).
  The Images page uses the Video page's controls with its own settings, kept under `images` in the settings file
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

- `tools/ffmpeg`: `ffmpeg.exe`, `ffprobe.exe`, their DLLs and `LICENSE`, from FFmpeg's shared build
  (`ffmpeg-<version>-full_build-shared.zip` from github.com/GyanD/codexffmpeg; leave out `ffplay.exe`).
  The program runs from source with it too. Without it, an FFmpeg on PATH is used.
- `tools/rife`: `rife-ncnn-vulkan.exe`, `vcomp140.dll`, `LICENSE` and the `rife-v4.6` and `rife-v4.26`
  folders, from `windows.zip` of release 20250112 at github.com/TNTwise/rife-ncnn-vulkan (a build of
  nihui's rife-ncnn-vulkan that also runs the newer models; every `rife-v*` folder there is bundled). Without it, smooth motion
  uses FFmpeg's slower `minterpolate`.

The build also writes `Kexvyn-Setup.exe.sha256` and `release-notes-<version>.md`. A GitHub release needs both
files attached and the notes pasted in, for the update check in Settings.

## Export and tests

- FFmpeg and FFprobe must be in `tools/ffmpeg`, installed (found on PATH), or placed next to `main.py`
- `kexvyn/video.py`: reads and exports videos, no interface code
- Run the tests: `py -m unittest discover tests`
