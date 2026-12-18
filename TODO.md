# Kexvyn to-do

Changes waiting for "update app".

## Text tab
- [ ] Text shapes, next steps: **Wave**, then **3D** (extruded/perspective) and similar. Step 1, the Bend slider (arch / smile), is done.
      Text is drawn with QPainter in `kexvyn/text.py`, so the shapes can be drawn there; the preview and the export both use that picture.

## Merge / Edit and the Gallery
- [ ] Merge save popup: today "Next to the original clips" means the first clip's folder, which can be inside a gallery item. Change it to:
  - **Add to the Gallery** (default when any clip came from the Gallery): the merged video becomes a new Gallery item (thumbnails, info, category). It remembers what it was **made from** (clip names, and their Gallery item ids when they came from the Gallery); the item view shows "Made from: 0012, 0015", click one to jump to that item. A small **merge badge** on the thumbnail, like the pencil for edited versions. Uses the gallery folder the Gallery page shows; a small dropdown in the popup to pick another when there are several.
  - **Choose a folder…** as today, with an optional tick box **"Also add to the Gallery"**.
  - **Same folder as the first clip**, named clearly with the folder shown; only offered when none of the clips are Gallery copies (never save inside a gallery item's folder).
  - Gallery filter: a **Merged** tick box beside Images, Videos and Edited, showing only merged clips.
  - Big change (merge popup, saving, gallery item info and view): explain the plan and wait for OK; remind to commit first.

## Notes & Ideas
- [ ] Maybe later: when the notes folder is changed and notes already exist, offer to move them to the new folder (today they stay in the old one).

## Done 2026-12-18
- [x] Bend slider on the Text tab, under Rotation (5725750)
- [x] Half-size position grid and a Movement dropdown on the Logo and Text tabs; the window fits small screens again (5725750)
- [x] Drift shows a dashed box in the preview (5725750)
- [x] Audio tab: On box to turn the added audio off without removing it (5725750)
- [x] Rounded Font and Movement dropdowns; Gallery Remove tooltip says Recycle Bin (5725750)
- [x] Notes & Ideas page, with the first-time "Where should your notes be saved?" question
