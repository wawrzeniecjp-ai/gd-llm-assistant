---
id: guide-gridtext
title: "Guide: GridText in detail (tall objects, custom legends, placement)"
tags: [guide, gridtext, gameplay, tools]
sources:
  - "Authored from the GridText format (LEVEL-DESIGN-SPEC.md 5) and grid.py"
  - "Snap offsets measured in the game (spike S-L9, scripts/check_snap.py)"
---
The core prompt has the header and the characters. This is the rest.

## Tall objects and unknowns

A tall object takes one character, in the cell holding its centre. `render_grid` marks the
other cells it covers with `:`, which `place_grid` ignores. A mode portal covers the cell
above and below its own. `?` means something is there that GridText cannot show exactly; it
is listed in `extras` and can never be written.

## Custom legends

Other objects go in a `legend`: `{"a": {"id": 1338, "rotation": 90}}`. Usable characters:
`0`, `6`, `7`, `8`, `9`, the lowercase letters the built-in legend does not use, and
`$ % ( ) [ ] { } | / \ ' "`. An entry sits at its cell centre, or flush with one edge with
`"align": "top"` (or `bottom`, `left`, `right`); the editor puts half-height blocks at the
top. When `render_grid` shows custom characters, its `legend_for_place_grid` recreates them:
pass it back unchanged. Ids in a legend come from the catalog or the level, never memory.

## Where things sit in a cell

Small spikes and pads sit on the floor of their cell, half slabs (`-`) at the top: exactly
where the editor places them.

## Writing

Read with `render_grid`, edit the text, write with `place_grid`, read again to check.
`mode: "add"` (default) fills only non-empty cells and refuses if one already holds
gameplay; `mode: "replace"` rebuilds the rectangle (deco and triggers are kept).
`preview: true` returns the object list without building. `verify` checks the block as it
is built. Prefer one `place_grid` to many `create_objects` calls; keep `create_objects` for
objects deliberately off the grid.

## Start positions

Every start position needs a speed portal right after it. A start position starts at its
own speed (1x unless set), not the speed the level had reached there.

## Columns and x

Column `c` spans x = 30c to 30c+30. When the user names columns ("40 to 70"), pass `cols`
(inclusive) to the tools that take it rather than an `x_range`: column 70 ends at x 2130.
