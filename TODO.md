# Kexvyn to-do

Changes waiting for "update app".

## Text tab
- [ ] Text shapes (step 1 done: Bend slider for arch / smile, the box bends with the text; next: Wave, then 3D): let the text follow a shape, e.g. curved (arc), wavy, 3D (extruded/perspective) and similar.
      Text is drawn with QPainter in `kexvyn/text.py`, so the shapes can be drawn there; the preview and the export both use that picture.

## Logo and Text tabs
- [ ] When Movement is Drift, show the drift area in the preview (like Bounce's dashed box). Drift circles the chosen place: 6% of the video's width sideways and 4% of its height up and down, one round every 6 seconds (`video.py`, `tracks`). Show a dashed box around everything the logo or text covers while drifting, which moves with it when it's dragged; it can't be resized, unlike Bounce's box.

## New page: Notes & Ideas
- [ ] A Notes & Ideas page: separate notes, each can have clips or pictures added to it. Big change: plan given 2026-12-18, waiting for OK.

## Gallery
- [ ] Fix the Remove button's tooltip (`galleryRemoveButton` in `kexvyn/ui/main_window.ui`). It says "Moves it to the Trash folder inside the gallery folder", but Remove uses the Recycle Bin (Trash on Mac/Linux), and the gallery's own Trash folder only on network and removable drives. Make the tooltip say that.
