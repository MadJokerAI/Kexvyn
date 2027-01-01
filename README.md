# Kexvyn

**Pick, save, finish and share your AI clips and pictures.**

Said "KECKS-vin". A Windows, Mac and Linux app for finishing videos and pictures before you share them: add a logo or text,
adjust color and sound, clean or set metadata, merge clips with transitions, and keep a gallery of your clips
with the AI prompts that made them.

**Made for AI-created content.** For now, Kexvyn is built for people who make pictures and clips with AI,
especially **ComfyUI** users. The Gallery reads the prompts saved inside ComfyUI files, and the Feed page watches
your ComfyUI output folders. Prompts from Automatic1111, Forge and Civitai's generator are read too. It works on any video or picture, but that's who it's made for first.

> **Early version:** Kexvyn works, but it's still young and you may run into bugs. The Mac and Linux versions are
> the newest and least tested. If something goes wrong, please tell me in
> [Issues](https://github.com/MadJokerAI/Kexvyn/issues). It helps a lot.

![Kexvyn's Video page: the caption "Demo textbox" in a wave shape over a clip of a parrot, with a logo in the corner](docs/screenshots/video-text.png)

## Features

**Video**
- **Logo**: place a logo on your videos, with size, distance from the edge, opacity, rotation and position. Choose when it
  appears and leaves, and let it stay still, slide, drift or bounce. Several logo slots to switch between.
  Animated logos (WebP or GIF) move in the preview and in the saved video
- **Text**: a text box with its own font, size, space inside, position, timing, movement and rotation.
  The logo and the text turn around their middle. Give the text a shape: bend it into an arch or a smile, let it ride waves, or give the letters 3D depth.
  Effects: Fade in, Fade in and out, or Slide in, as long as you like
- **Audio**: change the volume up to 200% (a limiter keeps loud sound clean), mute it, or remove the sound track.
  Add music or a voice on top, with its own volume, and choose when it starts and how long it plays.
  Turn it off for a while without removing it
- **Color**: brightness, contrast, saturation and warmth
- **Metadata**: keep it, remove all of it, or replace it with your own title, author, comment, copyright,
  description and creation date. Remove the location (GPS), and add extra tags of your own
- **Quality & Motion**: Maximum, High, Balanced or Small file. Smooth motion (2×, 4× or 60 fps) makes in-between frames
  with RIFE on the graphics card, or FFmpeg on the processor. "Try 3 seconds" shows the result before you save
- **Save**: choose the name ending and the folder; many videos are saved in one go. A saved clip keeps the original's
  thumbnail
- A live preview shows the logo, text and colors while you set them up
- **Presets** keep all these settings under a name, to pick again from a dropdown. If you changed something since, Start
  first shows what differs, and you choose to continue or cancel

**Merge / Edit** (on the Video page)
- The switch above the list chooses **Single / Batch** (a finished file for every video) or **Merge / Edit**
  (edit the clips on a timeline and join them into one video)
- Put clips on a timeline, drag them into order, and choose a transition for each cut: Cut, Fade, Fade to black,
  Fade to white, Slide, Wipe, Seamless cut and many more
- **Lossless picture** joins clips with plain cuts without compressing the picture again, when the clips allow it
- **Seamless cut** hides a jump where a piece of the same shot was cut out, by making new frames with RIFE
- **Preview with transitions** makes a small, quick version of the merged video and plays it in a window
- **Play all** plays the ticked clips at once, from where the line is, one after another with plain cuts; drag the ▶ handle on the line across the clips, click it to play
- **Your own audio on the timeline**: add music or voices as blocks under the clips. Move, trim, split, copy and fade
  them, and hear them with Play. One clip is enough, to cut and edit the sound of a single video
- **Sound line**: change how loud a clip is along the timeline, by dragging points on a line. Fade in, Fade out and
  Set volume are in a clip's right-click menu
- **Split** turns the handle into scissors: click it to split a clip there; drag a clip's side to trim it; Undo takes it back
- **Save project** keeps your work, to open again later from the Projects page. Beside the project's name you see
  whether it has its own copies of the files or uses yours
- The merged video is the first clip's size; a clip of another size is marked, and fits blurred, with black bars or filled
- The sound can crossfade with the picture
- Save the merged video straight into the Gallery, where it shows the clips it was made from
- Logo, text, color, sound and metadata work here too, with the same settings and list as Single / Batch

![Merge / Edit: four clips on the timeline, with a Fade at each cut](docs/screenshots/merge-edit.png)

**Image**
- The same logo, text, color and metadata tools for pictures
- Choose the format, size and sharpening, and place the picture on a canvas
- **Presets** of its own keep all the page's settings under a name, and Start shows what differs from the chosen one

**Metadata**
- See every metadata tag of a video or picture (with ExifTool), and search in them
- On Windows, drag a picture straight from your browser onto the page to read its prompt, when the website left it in

**Gallery**
- Keep your videos and pictures in categories, up to three levels deep, and drag items from one to another. A new subcategory can
  be made in several categories at once. Thumbnails come in the size and with the space between them you like.
  Sort them: Newest (at every start), Oldest, by name or by file size
- Give an item a title and comments, and add more clips or pictures to it, also by dropping them on it
- Choose which of an item's pictures or clips is its thumbnail
- Keep several gallery folders and switch between them from the dropdown at the top, which also adds more.
  Search one gallery or all of them
- **Add** takes files, or copies a whole folder's pictures and clips in
- Each thumbnail shows its resolution, and the lines under Versions show resolution and length
- Reads the prompts, negative prompts and settings that ComfyUI, Automatic1111, Forge and Civitai's generator store in
  their files, and searches them
- Files from Civitai can have only a number for a model or LoRA. Kexvyn can look up the names, if you turn that on in
  Settings. A click on the name then opens the model's page in your browser, on civitai.com or
  civitai.red. Models in Automatic1111 and Forge files get such a link too, when Civitai knows them,
  and those in ComfyUI files when you choose your models folder (also on a network drive), or when the save node
  wrote the models' fingerprints into the file
- Edited versions and merged clips are kept with the gallery, each with its own mark and filter. A version shows its own
  prompt
- **Mark** items with a color, one of ten, from the right-click menu. **Marked** in the category list shows the marked items,
  all of them or one color. Settings puts it at the bottom or the top of the list
- Open a file in the viewer, where pictures can be edited too
- **Share with a thumbnail**: save or copy a thumbnail picture together with a file, in the same size. Use one frame of a
  clip, or two: half and half, or cut from corner to corner, with a line between them. Add your logo and a text

![The thumbnail window: two moments of a clip cut from corner to corner, with a logo and the text "Demo textbox"](docs/screenshots/share-thumbnail.png)

![The Gallery: pictures and clips in categories, and the ComfyUI prompt and settings of the chosen one](docs/screenshots/gallery-prompt.png)

**Feed**
- Watch your ComfyUI output folders, with or without their subfolders, each with a name of your own if you like: new pictures and clips show up as thumbnails by
  themselves, with their resolution and length. Sort them: Newest (at every start), Oldest, by name or by file size
- **Search** the prompts, settings and file names of one file or all of them, in one watched folder or all. Turn on
  "Remember what has been read" in Settings to read each file only once (off at first: nothing is written to disk)
- See a file's prompt, copy it with a button, and add one or several to the Gallery; files already added get a tick
- **Quick-Clip** saves the selected clips with a preset in one click, without changing the Video page. It is also in the
  Gallery's right-click menus, where the new clip becomes a version of the item
- **Share** makes a copy without the prompt, the workflow and other hidden data: save it, copy it to paste somewhere,
  or go to your e-mail or your own websites with it. The picture or clip itself stays exactly the same, and so does your
  own file. Kexvyn uploads nothing itself
- **+ Gallery**, **+ Note** and **+ Prompt** put a copy of a file where you want to keep it. The button turns green when
  it is saved
- **Compare** two pictures: side by side, or on top of each other with a line you drag across them, and see what differs in their prompts and settings
- **+ Gallery**, here and in the viewer, starts with the category you used last (can be turned off in Settings)
- **+ To item** adds files to an item that is already in the Gallery. You can also drag them from the Feed onto the item
- Files dragged from the Feed or a folder: hold them over a category to open it and see its items, then let go on an item, or on the category itself to add them there
- Drag files from the Feed to another program or a folder; they are copied there
- Choose how large the thumbnails are and the space between them, and hide the file names
- Delete files, with Undo
- **Notifications** for new files, for the folders you choose: a sound (Kexvyn's or your own), a message, or both. Right-click a
  folder and choose **Notifications…**
- **Viewer**: double-click a file to see it large. A Gallery card opens the file its thumbnail shows. It isn't a normal picture viewer: it's made for AI pictures and clips.
  - See the prompt, the negative prompt and the settings (model, LoRA, seed), each prompt with a Copy button
  - Play clips, with a bar to jump with, pause and volume
  - Step through the files, zoom, see a picture in its real size, and go full screen. The **?** button lists all the keys
  - The arrow beside it hides the row of buttons; move the mouse to get it back
  - Add the file to the Gallery, a note or your prompts, save a copy to share, or drag it out to ComfyUI or a folder
  - Open several viewers at once, each with its own taskbar button, and choose whether only the one in front plays
    sound. Or set Settings to open your Windows program instead
  - Choose whether the page behind it selects each file you go to, or stays on the item you had selected
  - Open a picture or clip with Kexvyn from File Explorer, and only the viewer opens
- **Edit pictures in the viewer**: color, Auto fix, turn, flip and crop, and touch up with the Soften, Smudge,
  Clone and Spot heal brushes. Undo every step, then save over the original, as a new file or into the Gallery.
  A PNG keeps its ComfyUI prompt and workflow

![The Feed: new pictures and clips from the ComfyUI output folder, with the prompt of the chosen clip](docs/screenshots/feed.png)

![The viewer with its Edit panel: color, turn, crop and the touch-up brushes](docs/screenshots/viewer-edit.png)

**Projects**
- Sort projects into categories and subcategories, and search them: one project or all categories. Choose their order, the
  size of the thumbnails and the space between them. Categories can be three levels deep
- Click a project to see its files and notes in the details panel
- Save the work in Merge / Edit as a project: the clips and their cuts, the transitions, the sound, the logo and the text.
  It remembers where your clips are, or keeps copies of them: you choose
- Open, rename, duplicate and delete projects, and write notes for each
- If clips were moved, Kexvyn helps you find them again

**Storyboard**
- Plan a video before you make its clips: each storyboard is a row of scenes, each with images to choose from, a description,
  its prompts, a planned length and notes
- Plan the scenes in a large window of its own: drag them into order, and **Play** shows each scene's image for its planned length
- Each scene has an **image prompt** and a **clip prompt**: one to make its image with, and one to turn that image into a clip
- Copy a scene's prompts or image to the program that makes the clip, or **drag** its images and clip there
- Give each scene a **status**: Planned, Generated or Done, shown with a colored dot on its card. A scene with several images has their number there
- Keep the **finished clip** with its scene: add it in the storyboard, or right-click it on the Feed or in the Gallery and choose **Add to storyboard**
- **Send to Merge / Edit**: all the finished clips on the list, in the order of the scenes
- Each storyboard links to your images where they are, or keeps copies of them: you choose
- **Add to storyboard** in the right-click menus of the Gallery and the Feed, and **+ Story** in the viewer, put images straight into a scene
- Categories, search, sorting and sizes as on the other pages; duplicate a storyboard, and Delete with Undo

![A storyboard: scenes with their images, and the description, prompts and length of the chosen one](docs/screenshots/storyboard.png)

**Prompts**
- Save prompts to use again: a positive and a negative one, with a title and copies of pictures and clips made with them
- Sort them into categories, up to three levels deep, and search them, with the matches marked. Show only those with pictures or
  clips, and choose their order, the size of the thumbnails and the space between them
- Keep the settings with a prompt too: model, LoRA, sampler, steps, seed and so on
- **+ Prompt** on the Feed, in the viewer and in the Gallery makes one from the prompt stored in a ComfyUI file
- The file's ComfyUI **workflow** is kept with the prompt, also when the picture or clip is gone. Save it as a file to
  open it in ComfyUI again

**Generate again with ComfyUI** (experimental, off at first: turn it on in Settings, under ComfyUI)
- **Generate again** on the Feed, in the Gallery and in the viewer: change a file's prompts or seed, and send its
  workflow back to ComfyUI for a new version. Your own file is not changed
- **Send to ComfyUI** on the Prompts page does the same with a saved prompt and the workflow kept with it
- See how far a job is, and ComfyUI's own error if it fails. The **Queue** lists every job Kexvyn sent, with Cancel for each
- Keep several ComfyUI addresses by name, on this computer or your home network, and see whether the chosen one is online
- It may not work with every workflow

**Audio**
- Keep your music, voices and sound effects in categories, up to three levels deep: Kexvyn keeps a copy, or links to your own file
- Each card shows the sound's shape; play it, jump in it and set the volume
- **Use as music** puts a sound into your video
- Sort them, search them, give them a name and notes, and Delete with Undo

![The Audio page: saved sounds as cards with their shapes, a player and notes](docs/screenshots/audio.png)

**Notes & Ideas**
- Write down ideas and prompts to try; everything is saved as you type. Sort and search your notes
- Keep clips and pictures with a note, added from File Explorer, the Gallery or the Feed

**And also**
- **Right-click menus** on the Gallery, Feed, Projects, Storyboard, Prompts, Audio and Notes & Ideas pages, with what you can do
  with the item, such as **Move to category**
- Dark and light mode
- Every setting says what it is for when you hold the mouse over it
- The first time, choose one folder for everything or a folder for each page. You can change it later in Settings
- Choose which page Kexvyn starts on, the order of the pages, and what happens when a job is done
- Drag and drop files onto the window; hold a file over a page button to open that page
- One kind of search row on the Gallery, Feed, Projects, Storyboard and Prompts pages (the magnifier button or Ctrl+F), and what you
  search for is highlighted in the texts
- The resolution on the thumbnails can be turned off, or given another color and size, in Settings
- Dividers with the subcategories' names, in the Gallery, Projects, Storyboard, Prompts and Audio, can be turned on in Settings, with
  the color you like and the name on the left, centered or on the right, and a shaded or colored background behind each one
- Starting Kexvyn again brings the open window to the front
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
instead.

On Windows, Kexvyn can update itself: **Check for updates** in Settings. Most updates are small, about 1 MB. To update on Mac or
Linux, download the new file from Releases.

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
settings are never sent anywhere, unless you turn on **Connect to ComfyUI** (off at first): then Kexvyn talks to the
ComfyUI whose address you chose, and sends it a workflow with its prompts when you click Generate.

There are two other uses of the network:
- The update check asks GitHub for the newest version, and only when you click Check for updates (or at start, if you
  turn that on in Settings). On Windows it then downloads only a small update when just Kexvyn's own files are new, or else
  the whole installer.
- **Look up model names on Civitai** (off at first): some files have only a number for a model or LoRA. With this on,
  Kexvyn asks civitai.com for its name and remembers it. Files from Automatic1111 and Forge often have a fingerprint
  (hash) of the model, which Kexvyn asks about too, to link to it. So do files from some of ComfyUI's save nodes. For
  other files from ComfyUI, choose your models folder: Kexvyn calculates the fingerprint from the model's own file there. Only the number or fingerprint is sent. Like any website, Civitai sees your IP
  address, and here also which models you look up.

If something goes wrong unexpectedly, Kexvyn writes the error to a text file on your computer (Settings, General, **Show
error log**). It is never sent; you decide whether to add it to a problem you report.

More in the [Privacy page](https://github.com/MadJokerAI/Kexvyn/wiki/Privacy) of the guide.

## License

Kexvyn is free software under the GNU General Public License version 3 (GPL-3.0): you may use, share and
change it, and a changed version you share must stay under the same license. See [LICENSE](LICENSE).

Copyright (C) 2026 MadJokerAI

## For developers

Kexvyn is written in Python with PySide6 (Qt).

- Install: `py -m pip install -r requirements.txt` 
- Run the app: `py main.py`
- Run it with other settings than your own, for testing: `py main.py --settings FILE`
- Edit the layout: `py design.py`, save in Designer, then restart the app
- Run the tests: `py tests/run_all.py` runs them all in groups side by side, in about 5 minutes
  (`py tests/run_all.py feed` runs only those with "feed" in their name). `py -m unittest discover tests`
  runs them one after another, in about 10 minutes. Their windows are drawn off-screen, so they never take
  the focus from another window; set `KEXVYN_TEST_VISIBLE=1` to see them

## Files

- `kexvyn/ui/main_window.ui`: layout, text and colors, edited in Designer
- `kexvyn/app.py`: what the buttons do
- `kexvyn/widgets.py`: custom widgets, such as the preview
- `kexvyn/color.py`: brightness, contrast, saturation and warmth
- `kexvyn/numbers.py`: loads numpy, which calculates with pictures' pixels, so it takes little memory
- `kexvyn/comfy.py`: reads ComfyUI prompts and settings from pictures and videos. `kexvyn/parameters.py` reads those of
  Automatic1111, Forge and Civitai (tests in `tests/test_parameters.py`), and `kexvyn/civitai.py` looks up the names of
  Civitai's models (tests in `tests/test_civitai.py`). `kexvyn/model_files.py` calculates the fingerprints of the
  models in your models folder (tests in `tests/test_model_files.py`)
- `kexvyn/gallery.py`: the gallery folder on disk
- `kexvyn/gallery_page.py`: the Gallery page (its dialogs are `kexvyn/ui/gallery_add.ui` and `kexvyn/ui/gallery_export.ui`)
- `kexvyn/feed_page.py`: the Feed page, with its own layout `kexvyn/ui/feed_page.ui` and tests `tests/test_feed.py`
- `kexvyn/shapes.py`: the shapes of pictures and clips, so the Feed can lay them out before their thumbnails are made
- `kexvyn/overlay.py`: the resolution and length on the thumbnails of the Feed and the Gallery
- `kexvyn/search_texts.py`: what the Feed's search has read, kept in a file only when you ask for that
- `starter.py`: starts the newest version, the installed one or a small update of it, and goes back when an update can't start
- `kexvyn/viewer.py`: the window a double-click on the Feed, the Gallery and the other pages opens; `kexvyn/edit_panel.py`
  holds its Edit controls, `kexvyn/photo_edit.py` does the corrections, undo and saving, and `kexvyn/brushes.py` the
  touch-up brushes. `kexvyn/prompt_panel.py` is its Prompt panel, `kexvyn/clip_bar.py` the bar for playing clips, and
  `kexvyn/viewer_keys.py` the list of keys
- `kexvyn/compare.py`: the window that compares two pictures (tests: `tests/test_compare.py`)
- `kexvyn/new_files.py`: the Feed's notifications: notices new files in the folders that have them on. `kexvyn/notify_window.py` is
  their window, and `kexvyn/win_message.py` shows the message on Windows. Tests: `tests/test_new_files.py`
- `kexvyn/sounds.py`: the viewer's short sounds at the first and last file (made by `packaging/make_sounds.py`), and the sounds for new
  files, also the user's own
- `kexvyn/menus.py`: the look of every menu: an icon or a dot on each row that can be clicked
- `kexvyn/share.py`: the Share menu: a copy without the prompt, the workflow or other hidden data. `kexvyn/websites.py`
  is the user's own websites in it (window: `kexvyn/ui/website.ui`)
- `kexvyn/thumbnail.py`: the thumbnail that is saved with a shared file, and its window (`kexvyn/ui/thumbnail.ui`).
  `kexvyn/logo_controls.py` and `kexvyn/text_controls.py` are the window's Logo and Text settings
- `kexvyn/audio_page.py`: the Audio page, with its own layout `kexvyn/ui/audio_page.ui`; `kexvyn/audio_library.py` reads
  and writes the saved sounds
- `kexvyn/audio_track.py`: your own audio on the timeline with Merge / Edit
- `kexvyn/dividers.py`: the named dividers between subcategories, in the Gallery, Projects, Storyboard, Prompts and Audio
- `kexvyn/subcategory_window.py`: the window for a new subcategory, where the other categories can get the same one
- `kexvyn/category_list.py`: the categories, three levels deep, for the Projects, Storyboard, Prompts and Audio pages
- `kexvyn/card_row.py`: Sort, the thumbnail sizes and the spacing above the cards on the Projects, Storyboard and Prompts pages
- `kexvyn/marks.py`: the colors an item in the Gallery can be marked with
- `kexvyn/browser_drag.py`: takes a picture dragged from a browser (tests in `tests/test_browser_drag.py`)
- `kexvyn/drag_label.py`: the small label with the name at the mouse while an item is dragged
- `kexvyn/find.py` and `kexvyn/highlight.py`: the search fields, and marking what is searched for
- `kexvyn/presets.py`: the presets of the Video page and the Image page (the question when settings differ from one is `kexvyn/ui/preset_changed.ui`)
- `kexvyn/single.py`: only one Kexvyn at a time; `kexvyn/outside.py` handles files opened from outside it
- `kexvyn/updates.py` and `kexvyn/update_window.py`: Check for updates (window: `kexvyn/ui/update.ui`)
- `kexvyn/icons.py`: the button icons, and `kexvyn/selftest.py`: the built program's self-test
- `kexvyn/add_window.py`: the small windows of + Note, + Prompt and + To item
- `kexvyn/prompts_page.py`: the Prompts page, with its own layout `kexvyn/ui/prompts_page.ui` and tests `tests/test_prompts.py`;
  `kexvyn/prompts.py` reads and writes the prompts, and `kexvyn/prompt_window.py` shows the prompts of a file
- `kexvyn/comfy_server.py`: the ComfyUI addresses, and whether the chosen one is online. `kexvyn/generate.py` is the window
  of Generate again and Send to ComfyUI (`kexvyn/ui/generate.ui`), `kexvyn/comfy_boxes.py` finds a workflow's prompts and
  seed, `kexvyn/comfy_jobs.py` follows and cancels the jobs that were sent, and `kexvyn/queue_window.py` lists them
  (`kexvyn/ui/queue.ui`)
- `kexvyn/projects_page.py`: the Projects page, with its own layout `kexvyn/ui/projects_page.ui` and tests
  `tests/test_projects.py`; `kexvyn/projects.py` reads and writes the projects, and `kexvyn/project_bar.py` is Open project
  and Save project in Merge / Edit
- `kexvyn/storyboards_page.py`: the Storyboard page (`kexvyn/ui/storyboards_page.ui`), and `kexvyn/storyboard_window.py` the window
  where the scenes are planned (`kexvyn/ui/storyboard_window.ui`); `kexvyn/storyboards.py` reads and writes the storyboards.
  Tests in `tests/test_storyboards.py`
- `kexvyn/notes_page.py`: the Notes & Ideas page, with its own layout `kexvyn/ui/notes_page.ui` and tests `tests/test_notes.py`; `kexvyn/notes.py` reads and writes the notes (each note is a folder with note.json and copies of its clips and pictures)
- `kexvyn/win_thumbs.py`: on Windows, takes the Feed's thumbnails from Windows' own thumbnail cache when it has them
- `kexvyn/ui/quality_info.ui`: the text behind the information icon on the Quality & Motion tab
- `kexvyn/ui/app_settings.ui` and `kexvyn/ui/about.ui`: the Settings and About windows; `kexvyn/settings_choices.py` has the choices
  of the dropdowns in Settings, and `kexvyn/page_order.py` the order of the pages
- `kexvyn/first_start.py`: the window that asks for the folders the first time (`kexvyn/ui/first_start.ui`)
- `kexvyn/theme.py`: dark and light mode
- `kexvyn/exiftool.py` and `kexvyn/metadata_window.py`: the full metadata list (window: `kexvyn/ui/metadata_window.ui`)
- `kexvyn/metadata.py`: the hidden details in video files
- `kexvyn/lossless.py`: joins clips with plain cuts without compressing the picture again, and says when that can't be done
- `kexvyn/merge.py`: Merge / Edit's saving: makes the clips alike, joins them with each cut's transition
  (FFmpeg's xfade, or Seamless cut with RIFE), then saves the result like a single video.
  The page uses the Video page's controls with its own settings and list, kept under `merge_page` in the settings file
- `kexvyn/merge_preview.py`: Preview with transitions: a small temporary merge, and the window that plays it
- `kexvyn/timeline.py`: the strip on the Merge / Edit timeline: the clips as blocks, and the cuts between them;
  `kexvyn/sound_line.py` is the line that changes a clip's sound
- `kexvyn/images.py`: saving pictures on the Image page (format, size, sharpening, canvas, metadata).
  The Image page uses the Video page's controls with its own settings, kept under `images` in the settings file
- `kexvyn/text.py`: draws the text box
- `kexvyn/moving_logo.py`: reads the pictures of an animated logo
- `kexvyn/motion_controls.py`: position, movement and rotation controls, shared by the Logo and Text tabs
- `kexvyn/state.py`: remembers settings in `.kexvyn-qt.json` in your home folder, with a backup in `.kexvyn-qt.json.bak`
- `kexvyn/settings_file.py`: exports and imports the settings (Settings, General). Tests in `tests/test_settings_file.py`
- `kexvyn/error_log.py`: writes unexpected errors to `.kexvyn-qt.errors.txt` in your home folder (Settings, General, Show
  error log). Tests in `tests/test_error_log.py`
- `packaging/check_user_data.py`: makes Gallery, Notes, Prompts, Projects and Storyboard folders with the last release and checks that this
  version opens them without changing anything (`build.py` runs it first)
- `packaging/small_update.py`: makes the small update for Windows, and tells when a full version is needed (`build.py` uses it)
- `packaging/check_versions.py`: tells whether ExifTool, FFmpeg, RIFE, PySide6 and Python are the newest ones (`build.py` runs
  it too, and goes on either way). Tests in `tests/test_versions.py`

The code finds widgets by `objectName`. Move and restyle them freely, but keep those names.
Colors are in the `styleSheet` property of `MainWindow`, written for dark mode.
Light mode swaps each dark color for its partner in `kexvyn/theme.py`, so give a new color a partner there
(a test lists any color that has none). Blue and white are left alone.

## Build the Windows program

`py packaging/build.py` first checks that this version can't harm the Gallery, Notes, Prompts, Projects and Storyboard folders
made by the last release (`packaging/check_user_data.py`), then makes `dist/Kexvyn` (the program), tests it, and makes
`dist/Kexvyn-Setup.exe`.

When only Kexvyn's own files changed since the last full version, it also makes the small update, `dist/Kexvyn-Update-base1.zip`,
and tests it inside that full version, which it keeps in `dist/base1`. When Python, Qt, FFmpeg, ExifTool, RIFE or `starter.py`
changed, it stops and asks you to make `BASE` in `starter.py` 1 higher.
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
