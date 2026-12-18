# Kexvyn

Said "KECKS-vin". A Windows, Mac and Linux app for finishing videos and pictures before you share them: add a logo or text,
adjust colour and sound, clean or set metadata, merge clips with transitions, and keep a gallery of your clips
with the AI prompts that made them.

**Made for AI-created content.** For now, Kexvyn is built for people who make pictures and clips with AI,
especially **ComfyUI** users. The Gallery reads the prompts saved inside ComfyUI files, and the Feed page watches
your ComfyUI output folders. It works on any video or picture, but that's who it's made for first.

> **Early version:** Kexvyn works, but it's still young and you may run into bugs. The Mac and Linux versions are
> the newest and least tested. If something goes wrong, please tell me in
> [Issues](https://github.com/MadJokerAI/Kexvyn/issues). It helps a lot.

![Kexvyn's Video page: the caption "Demo textbox" in a wave shape over a clip of a parrot, with a logo in the corner](docs/screenshots/video-text.png)

## Features

**Video**
- **Logo**: place a logo on your videos, with size, distance from the edge, opacity, rotation and position. Choose when it
  appears and leaves, and let it stay still, slide, drift or bounce. Several logo slots to switch between
- **Text**: a text box with its own font, size, space inside, position, timing, movement and rotation.
  Give it a shape: bend it into an arch or a smile, let it ride waves, or give the letters 3D depth
- **Audio**: change the volume up to 200% (a limiter keeps loud sound clean), mute it, or remove the sound track.
  Add music or a voice on top, with its own volume, and choose when it starts and how long it plays.
  Turn it off for a while without removing it
- **Colour**: brightness, contrast, saturation and warmth
- **Metadata**: keep it, remove all of it, or replace it with your own title, author, comment, copyright,
  description and creation date. Remove the location (GPS), and add extra tags of your own
- **Quality & Motion**: High, Balanced or Small file. Smooth motion (2×, 4× or 60 fps) makes in-between frames
  with RIFE on the graphics card, or FFmpeg on the processor. "Try 3 seconds" shows the result before you save
- **Save**: choose the name ending and the folder; many videos are saved in one go
- A live preview shows the logo, text and colours while you set them up
- **Presets** keep all these settings under a name, to pick again from a dropdown

**Merge / Edit** (on the Video page)
- The switch above the list chooses **Single / Batch** (a finished file for every video) or **Merge / Edit**
  (edit the clips on a timeline and join them into one video)
- Put clips on a timeline, drag them into order, and choose a transition for each cut: Cut, Fade, Fade to black,
  Fade to white, Slide, Wipe, Seamless cut and many more
- **Seamless cut** hides a jump where a piece of the same shot was cut out, by making new frames with RIFE
- **Preview with transitions** makes a small, quick version of the merged video and plays it in a window
- **Play all** plays the ticked clips at once, one after another with plain cuts; drag the ▶ handle on the line across the clips, click it to play
- **Split** turns the handle into scissors: click it to split a clip there; drag a clip's side to trim it; Undo takes it back
- The merged video is the first clip's size; a clip of another size is marked, and fits blurred, with black bars or filled
- The sound can crossfade with the picture
- Save the merged video straight into the Gallery, where it shows the clips it was made from
- Logo, text, colour, sound and metadata work here too, with the same settings and list as Single / Batch

![Merge / Edit: four clips on the timeline, with a Fade at each cut](docs/screenshots/merge-edit.png)

**Images**
- The same logo, text, colour and metadata tools for pictures
- Choose the format, size and sharpening, and place the picture on a canvas

**Metadata**
- See every metadata tag of a video or picture (with ExifTool)

**Gallery**
- Keep your videos and pictures in categories, with thumbnails
- Keep several gallery folders and switch between them from the dropdown at the top. Search one folder or all of them
- Reads the prompts, negative prompts and settings that ComfyUI stores in its files, and searches them
- Edited versions and merged clips are kept with the gallery, each with its own mark and filter

![The Gallery: pictures and clips in categories, and the ComfyUI prompt and settings of the chosen one](docs/screenshots/gallery-prompt.png)

**Feed**
- Watch your ComfyUI output folders: new pictures and clips show up as thumbnails by themselves, newest first
- See a file's prompt, and add one or several to the Gallery; files already added get a tick
- **Quick-Clip** saves the selected clips with a preset in one click, without changing the Video page
- **Viewer**: double-click a file to see it large. Step through the others, zoom, go full screen, add it to the
  Gallery, or drag it out to ComfyUI or a folder. Settings can open your Windows program instead
- **Edit pictures in the viewer**: colour, Auto fix, turn, flip and crop, and touch up with the Soften, Smudge,
  Clone and Spot heal brushes. Undo every step, then save over the original, as a new file or into the Gallery.
  A PNG keeps its ComfyUI prompt and workflow

![The Feed: new pictures and clips from the ComfyUI output folder, with the prompt of the chosen clip](docs/screenshots/feed.png)

![The viewer with its Edit panel: colour, turn, crop and the touch-up brushes](docs/screenshots/viewer-edit.png)

**Notes & Ideas**
- Write down ideas and prompts to try; everything is saved as you type
- Keep clips and pictures with a note, added from File Explorer, the Gallery or the Feed

**And also**
- Dark and light mode
- Drag and drop files onto the window; hold a file over a page button to open that page
- Checks for new versions in Settings (Windows)

## Download

Get Kexvyn from [Releases](https://github.com/MadJokerAI/Kexvyn/releases). Everything it needs is included.

- **Windows:** download `Kexvyn-Setup.exe` and run it. If Windows says "Windows protected your PC", click
  **More info**, then **Run anyway**. It says this because the installer isn't signed.
- **Mac** (Apple chip: M1 or newer): download `Kexvyn.dmg`, open it, and drag Kexvyn to Applications. The first
  time you open Kexvyn, macOS says it can't check the app. Open **System Settings → Privacy & Security**, scroll
  down, and click **Open Anyway**. You only do this once.
- **Linux** (64-bit): download `Kexvyn-x86_64.AppImage`. Right-click it, choose **Properties → Permissions**, and
  tick **Allow executing file as program**. Then double-click it.

Smooth motion with RIFE runs on your graphics card. On a computer without one, Kexvyn uses FFmpeg's slower way
instead. To update on Mac or Linux, download the new file from Releases.

### Updates keep your Gallery and Notes safe

An update never changes or removes your Gallery or Notes folders. New versions only add things, and before
each release Kexvyn is checked against folders made by the version before it. You can also go back to an
older version and keep using the same folders.

If a file gets lost or damaged anyway:

- **Gallery:** every change keeps a spare copy of the list (`gallery.json.bak`). When the list is deleted,
  the Gallery puts it back by itself the next time it opens, with your categories, prompts and edited
  versions. When it is damaged, pick **Rebuild** in the Gallery's folder list. Nothing is deleted: the old
  list is kept as `gallery.json.before-rebuild`.
- **Notes:** each note keeps a spare copy too (`note.json.bak`). A deleted or damaged note comes back by
  itself when you open Notes & Ideas, with its text and files. A damaged file is kept as `note-damaged.json`.

## About

Kexvyn is made by MadJokerAI.

- GitHub: https://github.com/MadJokerAI/Kexvyn
- Support this project: https://buymeacoffee.com/madjokerai
- Kexvyn uses FFmpeg, ExifTool and RIFE (rife-ncnn-vulkan). Their licenses are included with the program,
  and can be opened from the About window.

## Privacy

Kexvyn works on your own computer: no account, no tracking, no usage statistics. Your files, prompts and
settings are never sent anywhere. The only network use is the update check, which asks GitHub for the newest
version, and only when you click Check for updates (or at start, if you turn that on in Settings). More in the
[Privacy page](https://github.com/MadJokerAI/Kexvyn/wiki/Privacy) of the guide.

## License

Kexvyn is free software under the GNU General Public License version 3 (GPL-3.0): you may use, share and
change it, and a changed version you share must stay under the same license. See [LICENSE](LICENSE).

Copyright (C) 2026 MadJokerAI

## For developers

Kexvyn is written in Python with PySide6 (Qt).

- Install: `py -m pip install -r requirements.txt` 
- Run the app: `py main.py`
- Edit the layout: `py design.py`, save in Designer, then restart the app
- Run the tests: `py tests/run_all.py` runs them all in groups side by side, in about 3 minutes
  (`py tests/run_all.py feed` runs only those with "feed" in their name). `py -m unittest discover tests`
  runs them one after another, in about 10 minutes. Their windows are drawn off-screen, so they never take
  the focus from another window; set `KEXVYN_TEST_VISIBLE=1` to see them

## Files

- `kexvyn/ui/main_window.ui`: layout, text and colours, edited in Designer
- `kexvyn/app.py`: what the buttons do
- `kexvyn/widgets.py`: custom widgets, such as the preview
- `kexvyn/color.py`: brightness, contrast, saturation and warmth
- `kexvyn/comfy.py`: reads ComfyUI prompts and settings from pictures and videos
- `kexvyn/gallery.py`: the gallery folder on disk
- `kexvyn/gallery_page.py`: the Gallery page (its dialogs are `kexvyn/ui/gallery_add.ui` and `kexvyn/ui/gallery_export.ui`)
- `kexvyn/feed_page.py`: the Feed page, with its own layout `kexvyn/ui/feed_page.ui` and tests `tests/test_feed.py`
- `kexvyn/viewer.py`: the window a double-click on the Feed opens; `kexvyn/edit_panel.py` holds its Edit controls,
  `kexvyn/photo_edit.py` does the corrections, undo and saving, and `kexvyn/brushes.py` the touch-up brushes
- `kexvyn/notes_page.py`: the Notes & Ideas page, with its own layout `kexvyn/ui/notes_page.ui` and tests `tests/test_notes.py`; `kexvyn/notes.py` reads and writes the notes (each note is a folder with note.json and copies of its clips and pictures)
- `kexvyn/win_thumbs.py`: on Windows, takes the Feed's thumbnails from Windows' own thumbnail cache when it has them
- `kexvyn/ui/app_settings.ui` and `kexvyn/ui/about.ui`: the Settings and About windows
- `kexvyn/theme.py`: dark and light mode
- `kexvyn/exiftool.py` and `kexvyn/metadata_window.py`: the full metadata list (window: `kexvyn/ui/metadata_window.ui`)
- `kexvyn/metadata.py`: the hidden details in video files
- `kexvyn/merge.py`: Merge / Edit's saving: makes the clips alike, joins them with each cut's transition
  (FFmpeg's xfade, or Seamless cut with RIFE), then saves the result like a single video.
  The page uses the Video page's controls with its own settings and list, kept under `merge_page` in the settings file
- `kexvyn/merge_preview.py`: Preview with transitions: a small temporary merge, and the window that plays it
- `kexvyn/timeline.py`: the strip on the Merge / Edit timeline: the clips as blocks, and the cuts between them
- `kexvyn/images.py`: saving pictures on the Images page (format, size, sharpening, canvas, metadata).
  The Images page uses the Video page's controls with its own settings, kept under `images` in the settings file
- `kexvyn/text.py`: draws the text box
- `kexvyn/motion_controls.py`: position, movement and rotation controls, shared by the Logo and Text tabs
- `kexvyn/state.py`: remembers settings in `.kexvyn-qt.json` in your home folder
- `packaging/check_user_data.py`: makes a Gallery and Notes folder with the last release and checks that this
  version opens them without changing anything (`build.py` runs it first)

The code finds widgets by `objectName`. Move and restyle them freely, but keep those names.
Colours are in the `styleSheet` property of `MainWindow`, written for dark mode.
Light mode swaps each dark colour for its partner in `kexvyn/theme.py`, so give a new colour a partner there
(a test lists any colour that has none). Blue and white are left alone.

## Build the Windows program

`py packaging/build.py` first checks that this version can't harm the Gallery and Notes folders made by the
last release (`packaging/check_user_data.py`), then makes `dist/Kexvyn` (the program), tests it, and makes
`dist/Kexvyn-Setup.exe`.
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
- Run the tests: `py tests/run_all.py` (or `py -m unittest discover tests`, one at a time)
