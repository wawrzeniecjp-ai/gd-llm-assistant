---
id: guide-decoration
title: "Guide: decorating with styles"
tags: [guide, decoration, style, tools]
sources:
  - "Authored from the style and decorator tools (LEVEL-DESIGN-SPEC.md 11)"
---
To dress a part like another: `extract_style` on the dressed part (it saves a named style
in the plan), then `decorate` the other part with it. Run `preview: true` first to show the
counts and a picture, then apply.

## The gameplay invariant

`decorate` places deco and recolours solids only, and checks itself: if gameplay changed, it
undoes its own work and errors. Never use `clear_existing_deco` without the user's agreement.

## Afterwards

Name the style in the plan section's `style`, so `critique` reports `STYLE_DRIFT` against
it. Then `critique` the section: deco can hide hazards (see readability).

## Columns

When the user names columns, give `extract_style`, `decorate` and `critique` `cols`
(inclusive) rather than an `x_range`.
