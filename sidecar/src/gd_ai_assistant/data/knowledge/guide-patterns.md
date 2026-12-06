---
id: guide-patterns
title: "Guide: building from the pattern library"
tags: [guide, patterns, gameplay, tools]
sources:
  - "Authored from the pattern library (LEVEL-DESIGN-SPEC.md 10, patterns.py)"
---
`search_patterns` finds verified pieces of gameplay (spikes, stairs, orb pits, ship
corridors, portals in and out) by mode, speed, difficulty and tags. `place_pattern` puts one
at a column, verified there. A section built from patterns is quicker and safer than one
written cell by cell.

## Chaining

Match each pattern's exit (mode, row, grounded) to the next one's entry, leave a few empty
columns between them, and verify the whole section at the end. Write with `place_grid` what
no pattern covers.

## Variants

`rescale_speed:<speed>` re-spaces a 1x pattern for another speed; `flip_gravity` turns a
cube or robot pattern upside down. Either is refused if the result does not play.

## Saving the user's work

`extract_pattern` saves a stretch of the user's own level as a pattern. Only when they ask.
