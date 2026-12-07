---
id: guide-verification
title: "Guide: verifying gameplay (verify_section, critique, playtest)"
tags: [guide, verification, simulator, difficulty, tools]
sources:
  - "Authored from the simulator's scope and results (LEVEL-DESIGN-SPEC.md 6, 6.10.1, 6.10.2)"
  - "Physics measured in the game: golden traces and calibration, 2026-11"
---
`verify_section` simulates the player with physics measured in the game and searches for
the presses that get through, with each press's timing window.

## The four results

- `possible`: a route exists. Only this lets you say a section is playable.
- `impossible`: fix it (`furthest_x` and `frontier_causes` say where and what), or tell the
  user plainly it cannot be beaten.
- `unverifiable`: the stretch holds something not simulated. Say it could not be checked
  and why; do not guess.
- `inconclusive`: the search was cut short. Not a no.

## What is simulated

Cube (either gravity, mini, pads), ship, ball, ufo and wave (mini or not), robot (held
presses jump higher: a tap under one block, a full hold about three and a half), spider (a
press teleports it to the opposite surface and flips gravity; a spike overhead kills it) and
swing (each press flips gravity, in the air too). With blocks, slabs, hazards, speed,
gravity, size and mode portals, and every orb and pad but two: yellow, pink, blue, red,
green, black, both dash orbs (flat, or pointing up to 45 degrees), and spider orbs and
pads in any mode.

Not yet: the teleport orb, the custom (toggle) orb, a dash orb pointing down, a mini
robot's orbs, a green orb fired standing on a block, a grounded mini cube squeezed under
a low block, and some flying modes meeting a block from below.
Group moves, alpha and toggle triggers on gameplay also make a span unverifiable. The
`reason` says which.

The wave dies on any block it touches. A ship, wave or robot route lists holds (`action`
"hold" with a release window). A dense flying stretch may be `inconclusive`.

## Difficulty

Timing windows are difficulty. One tick (about 4 ms) is frame-perfect: a flaw unless the user
asked for an extreme level. Pass `difficulty` (the plan section's, or easy, normal, hard,
harder, insane, demon) and the result judges against that band: `targets`, `violations`,
`in_band`. Fix `TIGHT_WINDOW` and `FRAME_PERFECT` (errors); weigh `TOO_DENSE` and
`TOO_SPARSE` (warnings). The bands are provisional (see difficulty-scale).

## critique

`critique` reviews a finished section like a playtester: everything `verify_section`
judges, plus hazards hidden behind deco or too close to the background colour, gameplay
hidden or switched off by triggers, the beat, and the plan's mode and speed at the start.
Run it before calling a section done; fix every `error` and critique again (one fix can
reveal the next). `not_checked` lists what it could not judge.

## simulate_inputs

Plays presses you choose, to test one timing or show why a run dies. It does not search: a
death means those presses fail, never that the section is impossible.

## playtest_verify

Replays the route in the real editor playtest. Only when the user asks to test in the game,
and never in a turn that changed the level: offer it instead. `confirmed` is the strongest
statement you can make. `failed_in_game` means the simulator was wrong there: say so and do
not call the section verified.
