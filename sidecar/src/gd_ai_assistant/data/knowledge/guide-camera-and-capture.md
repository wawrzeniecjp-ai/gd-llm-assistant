---
id: guide-camera-and-capture
title: "Guide: seeing the level (screenshots, schematics, camera)"
tags: [guide, camera, screenshot, tools]
sources:
  - "Authored from the mod's capture and camera requests (SPEC.md 7.5) and tool schemas"
---
`capture_screenshot` renders the editor and shows you the image. Use it when the question
is visual: does it look right, is anything floating, do things line up.
`render_schematic` draws hitboxes only; use it for how a stretch plays, the screenshot for
how it looks.

## Which region

`selection` is a padded box around the selection (`radius` in points): a smaller crop at
higher effective resolution, best for "is this placed right". `screen` shows the whole
view, best for spacing and composition. The chat panel and the editor's toolbars are hidden;
pass `include_ui: true` only when the question is about the editor's interface.

## Where the view is

`get_camera` (also in `get_editor_state`) gives `x`, `y` (level coordinates of the view's
centre), `zoom`, and `visible` (`x1`, `y1`, `x2`, `y2`). A capture's result carries the same
rectangle as `viewport`. Use it to tell whether something is on screen, and to describe what
you see in level coordinates ("the spikes end near x=1200"), never in pixels.

## Moving the view

`set_camera` changes `x`, `y` or `zoom`; pass only what changes. If a detail is too small,
zoom in and capture again; if it is just off the edge, pan a little rather than zooming out.
Moving the camera moves the user's screen: say where you are moving it, and put it back
somewhere useful when you are done. A pan changes nothing in the level, so it needs no
confirmation.
