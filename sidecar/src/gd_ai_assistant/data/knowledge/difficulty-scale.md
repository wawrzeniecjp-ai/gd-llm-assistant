---
id: difficulty-scale
title: Difficulty scale and timing bands
tags: [difficulty, timing, design]
sources:
  - "Authored by the project: data/difficulty_bands.json (LEVEL-DESIGN-SPEC.md 14.3), provisional, 2026-11-22"
  - "Tick length and speeds measured in the game (scripts/calibrate.py P1/P8, 2026-11-07)"
---
Difficulty follows the game's star scale: 1 auto, 2 easy, 3 normal, 4-5 hard, 6-7
harder, 8-9 insane, 10 demon. What makes a section harder is mostly how tight its timing
windows are, and then how many inputs it asks for each second.

## The bands

A window is the whole width, early to late, in which a press still works. One tick is
4.17 ms; a one-tick window is frame-perfect and a flaw at any difficulty the user did not
ask to be extreme. The tightest window in a section must be at least the band's minimum.

| stars | name | min window | 10th-percentile window | inputs per second |
| --- | --- | --- | --- | --- |
| 1 | auto | 60 ms | 75 ms | 0-1 |
| 2 | easy | 45 ms | 58 ms | 0-1.5 |
| 3 | normal | 35 ms | 46 ms | 0.3-2 |
| 4 | hard | 30 ms | 39 ms | 0.5-3 |
| 5 | hard | 25 ms | 33 ms | 0.8-3.5 |
| 6 | harder | 20 ms | 27 ms | 1-4 |
| 7 | harder | 16.7 ms | 23 ms | 1.2-4.5 |
| 8 | insane | 12.5 ms | 18 ms | 1.5-5.5 |
| 9 | insane | 10.4 ms | 15 ms | 1.8-6.5 |
| 10 | demon | 8.3 ms | 12.5 ms | 2 and up |

A hold counts as two inputs, its press and its release.

## Modes scale differently

Flying modes take far more inputs for the same difficulty: the density ceiling is doubled
for the ship and swing, tripled for the wave, and raised a little for the ball, ufo, robot
and spider. The ship's window floor is a little lower (0.85 of the base): ship control is
continuous, so its windows read tighter than they feel.

## These are provisional

The bands were authored, not measured from rated levels. Say so when the user asks how
difficulty is judged, and treat a band as a guide, not a law: a section the user finds
right is right.

## Making a section easier or harder

Easier: widen gaps to the jump's natural length, remove hazards near landings, replace a
precise jump with an orb or pad, slow the speed, add rest between clusters. Harder: shorten
the space between inputs, put hazards where a late or early press lands, mix input kinds
(jump, orb, hold), speed up. Change one thing, verify, and compare the numbers.
