---
id: sync-basics
title: Syncing gameplay to the music
tags: [sync, music, design]
sources:
  - "Authored from the timeline and beat-grid tools (LEVEL-DESIGN-SPEC.md 8)"
  - "General Geometry Dash design practice, summarised in our own words"
---
A synced level puts the player's inputs, and the strongest effects, on the music's beats.

## What you need

The bpm and the song's offset (the time of the first beat). Ask the user; never guess the
bpm from the song's name. Record both in the plan. `beat_grid` then gives the x of every
beat for the section, accounting for speed portals.

## What to put on beats

- Inputs: jumps, orb hits, gravity flips. A press on a beat feels right; a press slightly
  off one feels wrong even when it works.
- Section changes and mode portals on the first beat of a bar, often after a build-up.
- Pulses and colour changes on strong beats (`pulse_on_beats`).

## Density follows the song

Calm music, few inputs; a drop, many. Use every beat for the most intense parts and every
second or fourth beat for the rest. A level that presses on every beat throughout is tiring.

## Checking

`place_grid` with `snap_to_beats` reports how far each orb and press is from a beat.
`critique` flags `OFF_BEAT` (a route press more than 35 ms from the nearest subdivision)
and `LOW_ALIGNMENT`.
