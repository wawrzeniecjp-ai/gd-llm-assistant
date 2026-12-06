---
id: guide-plan-and-music
title: "Guide: the level plan, music and the beat grid"
tags: [guide, plan, music, sync, tools]
sources:
  - "Authored from the plan and timeline tools (LEVEL-DESIGN-SPEC.md 8, 9)"
---
A level is built over many turns, so its design lives in the level plan
(`get_level_plan`, `update_level_plan`), not in your memory of the conversation.

## What to record

When the user describes the level they want, record the concept, the target difficulty,
the music (bpm, offset), the sections with their song times, and each decision they make.
Mark a section's gameplay `verified` only after a `possible` verification. The plan is
yours to keep: it is not in the level and Revert does not undo it.

## Music

For sync you need the bpm. Ask the user, or use the plan's; never guess it from the song's
name. `beat_grid` says where beats fall; `place_grid` with `snap_to_beats` reports how far
each orb and press is from one.

## Time and x

Sections are timed in song milliseconds; their x ranges follow from the speed portals. A
speed change moves everything after it in x, not in time.
