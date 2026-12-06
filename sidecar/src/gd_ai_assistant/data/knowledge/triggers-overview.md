---
id: triggers-overview
title: Triggers overview
tags: [triggers, effects, design]
sources:
  - "Trigger macros and their save strings checked in the game, 2026-12-06 (LEVEL-DESIGN-SPEC.md 12.6)"
  - "General Geometry Dash editor knowledge, summarised in our own words"
---
Triggers are invisible objects that do something when the player passes their x. They
are how a level gets its effects.

## The common ones

- **Colour**: changes a colour channel over a time. Section palettes, a flash on the drop.
- **Pulse**: flashes a channel or a group to a colour and back. Beat sync.
- **Move**: moves a group by an offset, with easing. Moving deco, and moving gameplay.
- **Alpha**: fades a group's opacity.
- **Toggle**: turns a group on or off.
- **Shake**: shakes the camera.

## Groups

Move, alpha, toggle and group pulses act on groups: objects carry group ids, and a trigger
targets one. Give objects a free group before targeting it.

## Effects on gameplay

A move, alpha or toggle on solids or hazards changes how the level plays, and the
simulator cannot follow it: those spans become unverifiable. Keep effects on deco unless
the user asks for moving gameplay, and say what could not be checked when they do.

## Using them well

Effects follow the music: changes on bar starts, pulses on beats, the strongest on the
drop. A few strong effects read better than constant motion, and nothing should flash
across the screen at a moment that needs a precise input.
