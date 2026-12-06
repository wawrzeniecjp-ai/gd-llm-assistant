---
id: guide-effects
title: "Guide: effects with add_effect"
tags: [guide, effects, triggers, tools]
sources:
  - "Authored from the trigger macros (LEVEL-DESIGN-SPEC.md 12, effects.py)"
  - "Save strings checked against triggers made by hand in the game, 2026-12-06"
---
Colour changes, pulses, moves, fades, toggles and shakes are triggers. Use `add_effect` with
a macro from `list_effects`; never write trigger save strings by hand.

## Timing

Give `at` as `{"beat": [bar, beat]}` (or `[bar, beat, sub]`) when the plan has a bpm, else
`{"ms": level time}` or `{"x": ...}`. A trigger fires when the player passes its x.
`pulse_on_beats` fills a range with pulses, every beat or every N beats.

## Groups

To move or fade objects, `assign_group` them first (it allocates a free group if you give
none). A move, alpha or toggle on a group holding solids or hazards makes that span
unverifiable: the result lists it, and you must tell the user.

## Where triggers go

In a lane above the gameplay, from row 20 up; `preview` compiles without creating.
`list_effects_in_range` reads the triggers already there, decoded as macros.
