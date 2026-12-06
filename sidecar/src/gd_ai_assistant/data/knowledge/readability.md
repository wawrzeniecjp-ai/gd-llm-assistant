---
id: readability
title: Readability (can the player see what to do)
tags: [readability, design, decoration, critique]
sources:
  - "Authored from the critique checks (LEVEL-DESIGN-SPEC.md 14.2)"
  - "General Geometry Dash design practice, summarised in our own words"
---
A section is readable when a player seeing it for the first time can tell where to press.
Unreadable gameplay feels unfair even when it is easy.

## What hurts readability

- Hazards hidden behind deco drawn in front of them (`OCCLUDED_HAZARD`).
- Hazards close to the background's colour (`LOW_CONTRAST`).
- Landings off screen when the player presses (`BLIND_INPUT`).
- Gameplay invisible or switched off by a trigger (`INVISIBLE_GAMEPLAY`).
- Fake gameplay: deco shaped like a block or spike that does nothing, or a real block that
  looks like deco. Use it only as a deliberate trick the user asked for.
- Visual noise right at the point of input: glow, particles and pulses that fill the
  screen at the moment the player must judge a gap.

## What helps

- Solids that look solid and stand out from the background.
- Hazards in a colour that contrasts with both the solids and the background.
- Orbs and pads with space around them, so it is clear which one is next.
- Portals announced: a few empty columns before a mode or speed change.
- Consistency: the same object meaning the same thing throughout a level.

## Checking

`critique` reports the measurable parts. A schematic shows structure without deco; a
screenshot shows what the player sees. Compare them.
