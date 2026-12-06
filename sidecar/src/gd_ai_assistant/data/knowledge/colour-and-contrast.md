---
id: colour-and-contrast
title: Colour and contrast
tags: [colour, contrast, design, readability]
sources:
  - "LOW_CONTRAST threshold from LEVEL-DESIGN-SPEC.md 14.2 (WCAG relative luminance)"
  - "General colour and Geometry Dash design practice, summarised in our own words"
---
Colour sets the mood of each section and keeps gameplay readable.

## Palettes

Pick a few colours per section: a background, a main solid colour, an accent, and a hazard
colour. Shift the palette between sections to mark the song's parts; a colour change on the
drop's first beat is a strong effect.

## Contrast

Hazards must stand out from the background and from the solids around them. `critique`
uses the WCAG contrast ratio and warns below 2.0 between a hazard and the background. Aim
higher for anything the player must react to quickly. Light hazards on a dark background,
or the reverse, are the safe choice.

## Channels

Colours live on channels, so plan them: one channel for the main solids, one for
accents, one for glow. Changing a channel's colour with a trigger then recolours the whole
group at once, which is how colour changes and pulses on the beat work (see
triggers-overview).
