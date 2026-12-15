# Brief: the Merge Clips page with a timeline

You are working on **Kexvyn**, a PySide6 (Qt) desktop app for Windows. It lives in
`Kexvyn-Qt` (version 0.3.0, Python 3.12 run with `py -3`). Git is local only: never push.
Do not touch the older Tkinter copy in `Kexvyn`.

Read `README.md` first for the file layout, then `kexvyn/join.py` and the "Join into one video" part of
`kexvyn/app.py` (search for `# ----- Join into one video`). The last commit, 837a3e7, added joining. This task
builds on it.

## Goal

Move the joining feature off the Video page onto its own page, **Merge Clips**. Add a timeline strip at the
bottom where each cut between clips can have its own transition. Use the word "merge" everywhere the app now
says "join".

## What exists now (commit 837a3e7)

- The Video page has "Save each" / "Join into one" buttons above the file list (`saveEachButton`, `joinButton`).
  In Join mode the ticked rows are numbered, the list can be reordered by dragging or with Alt+Up/Down, and a
  summary line (`joinSummaryLabel`) shows the total length.
- A **Join** tab (`joinTab`, after Metadata) has:
  - the transition buttons (`joinCutButton` … `joinSeamlessButton`) and the `joinMoreCombo`;
  - the length sliders (`joinSecondsSlider` 0.2–3 s, `joinFramesSlider` 2–12 frames, for Seamless cut);
  - `joinCrossfadeCheck`;
  - the size combo and the Blurred/Black fill;
  - **Try transition**.
- On the Save tab, `joinNameEdit` holds the name of the joined video.
- `join.py`: `Joiner.join(clips, dst, settings, options)` saves a joined video, and `Joiner.sample(...)` makes
  the Try transition clip. `JoinOptions` has **one** transition for all cuts. `_transitions` builds an xfade
  chain, and `_seamless` makes the Seamless cut with RIFE.
- `JoinThread` in `app.py` runs the save. Each joined row gets a ✓ (`MARK_ROLE`) with the tooltip "Joined into …".
- **How pages work:** the Images page is not a separate widget. It is the same `videoPage` in another *mode*
  (`self.mode` is "video" or "image", switched by `set_mode`/`show_page`). Each mode keeps its own file list
  (`self.page_files`) and its own settings (`page_state`/`apply_page_state`, saved per page).

## What to build

### 1. The page
- Add a top-bar button **Merge Clips** after Images (`mergePageButton`). The simplest way is a third mode,
  "merge", on the same `videoPage`, so Logo, Text, Color, Metadata, Quality & Motion and Save keep working
  for the merged video. Its file list is its own, separate from the Video page's.
- Remove `saveEachButton`/`joinButton` and Join mode from the Video page: the Video page always saves each.
- On Merge Clips, the list is always numbered and can be reordered, the summary line always shows, and the
  Merge tab (the renamed Join tab) is always visible. Hide the Merge tab on the Video and Images pages.
- Drops: dropping videos on Merge Clips adds them, and pictures get the same "What is this picture for?"
  window as on the Video page. A dropped folder adds the videos in it.

### 2. The timeline strip (bottom of the Merge Clips page)
- Each ticked clip is a block whose width matches its length. It shows a few frames from the clip, made
  with FFmpeg in the background (see how `gallery.py` makes thumbnails; `Task` in `gallery_page.py` runs
  work in the background).
- Between blocks is a **gap** showing the transition (an icon from `icons.py`, or a short name). Cut looks
  like a plain thin line.
- Right-clicking a gap opens a menu of the transitions: the seven buttons, a "More" submenu, and lengths.
  Clicking a gap selects that cut: the Merge tab then shows and edits **that cut's** settings, and Try
  transition makes that cut.
- Dragging a block reorders the clips. The strip and the file list must always show the same order.
- Right-clicking a block offers Remove, Show in folder and Untick.
- The preview plays the selected clip.
- Height about 100–120 px. The window's smallest height is about 700 px (`test_settings_survive_a_restart`
  checks that a 1100×700 window keeps its size), so make room by laying the page out differently. Do not
  just make the window taller.
- Not in this task: trimming clips by dragging their edges.

### 3. A transition for each cut
- Change `JoinOptions` (rename it `MergeOptions`) so it holds a default transition and length, plus a dict of
  per-cut overrides keyed by the pair of clip paths. Keying by the pair means a cut keeps its transition
  when the clips around it move. A cut with no override uses the default.
- `_transitions` already builds each cut separately, so give each xfade its own type, offset and length. The
  total length is the sum of the clips minus each cut's overlap. The summary line must use the same sum.
- Mixing Seamless cut with xfade cuts in one video: a good approach is to first make each Seamless cut's
  frames (the `_between` code) and splice them into the clips next to it, then run the xfade chain over the
  result. Keep the rule that the clips must be long enough, and report clearly when they are not.
- Remember the per-cut choices in the page's saved state.

### 4. Wording
In the interface and the tests:
- "join" becomes "merge": the Merge tab, "Merged into …", "Name of the merged video",
  "Tick at least two clips to merge them.", "The merged video was not saved".
- Rename the widgets, classes and files to match (for example `join.py` becomes `merge.py`, `JoinThread`
  becomes `MergeThread`, `joinTab` becomes `mergeTab`). Update `README.md`, and the self-test line
  "join: ok" becomes "merge: ok".
- "Seamless cut" and "Try transition" keep their names.
- Don't use trademark names (for example DaVinci or Resolve) anywhere in the app.

## Rules for this project

- **Never take focus from the user's window.** Tests and screenshots run off-screen: the tests already set
  `QT_QPA_PLATFORM=offscreen`. Check how something looks with `widget.grab().save(...)` on an off-screen
  window, never with a screen capture. Do not start, restart or close the user's running Kexvyn window
  unless they ask. When they do, stop only the program you started, by its process id.
- **Light mode:** every dark hex colour in a `.ui` file needs a partner in `theme.LIGHT`
  (`test_every_dark_colour_has_a_light_partner` checks this). Check screenshots in both dark and light.
- In tab titles, write `&&` to show `&`. Use a `QButtonGroup` for buttons where only one can be chosen
  (not `autoExclusive`).
- Use `QTimer.singleShot(0, self.ui, ...)`, with the window as the receiver, so a delayed call is dropped
  if the window closes.
- Tests that open a dialog must answer it (see `answer_picture_window` in `tests/test_app.py`). Otherwise
  the off-screen run hangs.
- The rules in `Kexvyn\CLAUDE.md` also apply. Keep the `exiftool_files` folder beside
  `exiftool.exe`, don't bring back the old width-lock code for the Logo tab buttons, and keep `app.ico`
  a standard Windows icon. **When stuck:** if the same problem fails after two fixes, stop and tell the user.
- The user decides when changes go in. A message line starting with "Q:" is a question only: answer it,
  don't change anything.
- Plain, friendly words in the interface (the users aren't video experts). Short hints under controls.

## Checking

- Add tests in `tests/test_app.py` for at least:
  - the page switching (Merge tab only on Merge Clips; the Video page has no join buttons);
  - reordering in both the list and the strip;
  - a per-cut transition chosen by right-clicking a gap;
  - the merged length with mixed transitions, including one Seamless cut (skip it when there is no
    `video.RIFE`);
  - the ✓ marks;
  - the per-cut choices remembered after a restart.
- Run every test with a time limit, so a hang is noticed:
  `timeout 1200 py -3 -m unittest discover tests` (98 tests pass at commit 837a3e7).
- Run the self-test off-screen:
  `QT_QPA_PLATFORM=offscreen py -3 main.py --self-test report.txt`. It must end with ALL OK.
- Look at off-screen screenshots of the Merge Clips page (dark and light, at 1100×700 and larger) before
  calling it done.
- Commit locally with a clear message. Do not rebuild the installer unless asked.
