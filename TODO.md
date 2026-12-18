# Kexvyn to-do

Changes waiting for "update app".

## Keep users' Gallery and Notes safe (plan approved 2026-12-18; build in steps: Gallery first, then Notes)
Rule for all of it: only add things, never delete a file, loading never writes. Afterwards, run the
old-release check (a Gallery and Notes made with the last release, opened with the new code).
- [x] Gallery backup: after each save of gallery.json, a copy is kept as gallery.json.bak.
- [x] Gallery opens with a missing list: rebuilt by itself (backup first, then each info.json), with the message
      "The Gallery's list was missing, so it was rebuilt: N items put back. Nothing was deleted." A damaged list
      says to use Rebuild. (No separate warning bar: the layout stays the same.)
- [x] Rebuild Gallery (in the Gallery's folder dropdown): start from gallery.json.bak if it
      is good (keeps edited versions, category order, empty categories); add every missing item from its
      info.json (category, prompts, date); find edited versions again in each versions folder; a folder with
      a picture or clip but no info.json is added under No category, prompts read from the file. Save the
      current list as gallery.json.before-rebuild first, so a rebuild can be undone.
- [x] Notes recover by themselves: note.json.bak copy; a deleted or damaged note.json comes back from it (damaged
      one kept as note-damaged.json); with neither, a note folder with files comes back as "Recovered note".
- [x] Tests: list deleted, list damaged, item folder without info.json, note without note.json; everything
      that can come back does, and no file is ever removed.
- [x] Automatic check in the build (packaging/check_user_data.py): makes a Gallery and Notes with the last
      release's code, opens them with the new code, and stops the build if anything changed or vanished.
- [x] Info about updates: README section "Updates keep your Gallery and Notes safe" (updates never change or
      remove your folders; how to rebuild if a file gets lost); the same on the wiki Gallery and Notes &
      Ideas pages, with a Rebuild section; a line about it in every release's notes.

## Presets and Quick-Clip (plan approved 2026-12-18; build presets first, then Quick-Clip)
- [x] Video page (Single / Batch and Merge / Edit): a **Preset** dropdown, beside + Add video (the tab row had no room after the Save tab).
      Picking a preset fills every tab (Logo, Text, Audio, Color, Metadata, Quality & Motion, Format & Size, Save).
      At the bottom: "Save current settings as new preset…" (asks for a name), "Update “name”", "Rename…",
      "Delete…" (asks first). Kept in the settings file; only add fields, never break old presets.
- [x] Each preset has an "Also add to the Gallery" tick box, off by default (used by Quick-Clip).
- [x] Feed page: a **Quick-Clip** button beside Open / Show / Add to note. It shows one button per preset; the
      selected clips (several with Ctrl/Shift) are saved at once with that preset, to its Save tab's place,
      without opening the Video page or changing its settings. Status: "2 clips saved with “name”".
      With no presets: "Make a preset on the Video page first".
- [x] Tests (test_quick_clip, test_presets).
- [x] README and wiki (Video and Feed pages: presets, Quick-Clip, + / − Gallery; new screenshots) at "update github".

## Gallery: a missing or damaged info.json in an item folder (approved 2026-12-18)
- [x] When an item's info.json is missing or damaged, show its prompts and ComfyUI settings read from the item's
      own file instead (read only; the Models filter and search use them too).
- [x] Rebuild also repairs such items: writes a new info.json from the list entry and the file's prompts; a
      damaged one is kept as info-damaged.json.
- [x] Keep a merged clip's "Made from" in the gallery.json entry too (only adding), so Rebuild can bring it back.
- [x] Tests, and the old-release check (packaging/check_user_data.py) still passes.

## Feed: a picture viewer inside Kexvyn, like IrfanView (asked 2026-12-18, built 2026-12-18 in kexvyn/viewer.py)
- [x] Double-click a file in the Feed: it opens large in Kexvyn's own viewer window (dark, picture fitted to the window).
- [x] Step through the Feed's other files from there, in the Feed's order and filter (only the ticked kinds, the chosen folder).
      Decided 2026-12-18 (user liked the suggestions): mouse wheel and arrow keys = next / previous, like IrfanView;
      Ctrl + wheel = zoom, drag to look around when zoomed; Esc closes; F or a double-click = full screen.
- [x] Settings: a choice for what a double-click in the Feed does: "Kexvyn's viewer" (default) or "The Windows program"
      (the old way). The Open button keeps opening the Windows program.
- [x] **+ Gallery in the viewer** (asked 2026-12-18): add the file being shown to the Gallery, the same way as the Feed's
      + Gallery button (the gallery folder chosen on the Feed, the same Add popup); a file already in a gallery shows a
      tick, and − Gallery is offered, as on the Feed. The Feed's ticks update when the viewer closes.
- [x] Clips play in the viewer with sound off, looping. The Feed gets the viewer first; the Gallery may get it later.
- [x] Tests (test_feed: viewer, filter and clips, zoom and drag-out, gallery buttons, Settings choice).
- [ ] README (Feed list) and wiki Feed and Settings pages at "update github". No new dependencies (Qt can show pictures and play clips).
- [x] Drag-out (asked 2026-12-18): not zoomed in, dragging the picture drags the file to ComfyUI or a folder (copied);
      zoomed in, dragging looks around; the grip button in the top bar drags the file at any zoom.

## Viewer: correct and touch up pictures (asked 2026-12-18; build in two steps, explain the plan first)
Decided 2026-12-18: pictures only (clips are corrected on the Video page as now). Saving makes a NEW file beside the
original, name ending _edit (never overwrites: _edit_2 and so on); the original is never changed. It shows up in the
Feed by itself. Undo / Redo (Ctrl+Z / Ctrl+Y) for every change. No OpenCV: start with numpy only (user decided);
add OpenCV (opencv-python-headless, ~40 MB) later only if the simple spot heal isn't good enough, after asking.
Step 1, corrections:
- [x] Colour sliders: brightness, contrast, saturation, warmth (reuse color.py's Grade and apply()), live in the viewer.
- [x] Rotate 90° left / right, flip sideways / upside down.
- [x] Crop: drag a box; free, or fixed shapes 1:1, 9:16, 16:9 (and 4:5, 3:2 if room).
- [x] Auto fix: one button that stretches colours and contrast (auto levels).
- [x] Save (new file beside it) and a Reset back to the original; tests.
- [ ] README Feed list and wiki Feed page: the viewer's Edit panel, at "update github".
- [x] Save as… button beside Save (asked 2026-12-18): a Windows save window that opens in the picture's folder with
      name_edit.png filled in; you can pick another folder, name and kind (PNG, JPG, WebP). PNGs keep their ComfyUI text.
      Picking an existing file: Windows asks "Replace?" first. Test it.
- [x] "Save to Gallery" button, third beside Save and Save as… (asked 2026-12-18): saves the new _edit file beside the
      original (as Save does), then adds it to the gallery through the same popup as + Gallery (category, notes,
      prompt read from the file). The viewer stays on the picture. Test it.
Step 2, brushes (each with size and strength sliders and a round outline that follows the mouse):
- [ ] Spot heal: paint over a blemish, it is filled from around it (numpy).
- [ ] Clone: Alt-click a good area, then paint it over a bad one.
- [ ] Smudge: drag to push the colours along.
- [ ] Soften: paint to blur a small area.
- [ ] Tests; README and wiki (Feed page: the viewer's tools) at "update github".

## Notes & Ideas
- [x] Decided 2026-12-18: no moving. When the notes folder is changed, existing notes stay in the old folder (as today).

## Done 2026-12-18
- [x] Bend slider on the Text tab, under Rotation (5725750)
- [x] Half-size position grid and a Movement dropdown on the Logo and Text tabs; the window fits small screens again (5725750)
- [x] Drift shows a dashed box in the preview (5725750)
- [x] Audio tab: On box to turn the added audio off without removing it (5725750)
- [x] Rounded Font and Movement dropdowns; Gallery Remove tooltip says Recycle Bin (5725750)
- [x] Notes & Ideas page, with the first-time "Where should your notes be saved?" question
- [x] Merged clips go into the Gallery: new save popup choices, "Made from" links, merge badge, Merged filter
- [x] Gallery thumbnails no longer flicker when the scroll bar comes and goes
- [x] Merge badge: twice the size, top right, logo gradient ring; its colours can be changed in Settings
- [x] Text Shape dropdown: Bend, Wave and 3D (extruded letters), sharing one slider
