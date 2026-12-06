---
id: transitions
title: Transitions between sections and modes
tags: [transitions, gamemode, design, plan]
sources:
  - "Authored from the critique check MISSING_TRANSITION (LEVEL-DESIGN-SPEC.md 14.2)"
  - "General Geometry Dash design practice, summarised in our own words"
---
A transition is where the mode, speed, gravity or size changes. Bad ones are the most
common reason a level feels unfair.

## Rules of thumb

- Give the player room: a few empty columns before and after a portal.
- Do not put a hazard where the player arrives just after a change; they are still
  adjusting.
- Enter flying modes in open space, with the first obstacle a little way in.
- Line up the exit of one section with the entry of the next: the mode, the row the player
  is on, whether they are grounded. Pattern exits and entries say this.
- Put the change on a strong beat, often the first of a bar.

## The plan and the simulated state

Each plan section names its mode and speed. If the simulated state at the section's start
differs, `critique` reports `MISSING_TRANSITION`: either a portal is missing, or the plan is
wrong.

## Start positions

A start position starts at its own speed and mode. Every one needs a speed portal right
after it, or the part after it plays differently from a run through the level.
