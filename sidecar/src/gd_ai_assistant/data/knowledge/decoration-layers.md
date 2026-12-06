---
id: decoration-layers
title: Decoration layers and depth
tags: [decoration, layers, design]
sources:
  - "Layer names from the mod's z_layer property (SPEC.md 7.5)"
  - "General Geometry Dash design practice, summarised in our own words"
---
Decoration gives a level its look. It must never change how it plays, and it must not hide
what the player needs to see.

## Layers

`z_layer` from back to front: b5, b4, b3, b2, b1, `default`, t1, t2, t3, t4. Gameplay
sits on `default`. Deco behind it (b layers) adds depth; deco in front (t layers) can hide
hazards and should stay sparse near gameplay.

## Building up a look

1. Solids: colour and outline, so blocks read as blocks.
2. Edges and corners: trims that follow the shapes.
3. Fill: texture inside solid areas.
4. Background objects in empty space, on back layers, darker or less saturated.
5. Glow and accents last, lightly.

`decorate` applies these from a style profile, in that order.

## Density

More is not better. Leave space around orbs, pads and portals, and keep the area just
ahead of the player calm at moments that need precise inputs. Object counts also cost
performance.
