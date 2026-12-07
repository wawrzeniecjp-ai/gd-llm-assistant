---
id: gamemode-basics
title: Game modes and speeds
tags: [gamemode, physics, design]
sources:
  - "Speeds measured in the game (scripts/calibrate.py P1/P8, 2026-11-07)"
  - "Mode behaviour and the cube jump as simulated with the calibrated physics (LEVEL-DESIGN-SPEC.md 6.10.1, 6.10.2)"
  - "Orbs and pads measured in the game (scripts/calibrate.py P6/P7/P16/P24, to 2026-12-07)"
  - "General Geometry Dash design practice, summarised in our own words"
---
Each mode is a different control scheme; the same obstacle plays differently in each.

## Speeds

Measured horizontal speed: 0.5x about 251 units a second, 1x 312, 2x 387, 3x 468, 4x 576.
One block is 30 units, so at 1x the player crosses about ten blocks a second. A speed
portal changes spacing for everything after it: a gap that is comfortable at 1x is a long
float at 0.5x and a tight jump at 3x.

## The modes

- **Cube**: jumps when pressed while on a surface; holding jumps again on landing. The
  backbone of most levels. At 1x a jump on flat ground is about four and a half blocks
  long and two blocks high (simulated with the measured physics).
- **Ship**: holding flies up, releasing falls. Built as corridors; the gap height sets the
  difficulty. Four blocks or more is relaxed, two is tight.
- **Ball**: each press flips gravity, on a surface only. Built as floor and ceiling
  alternating.
- **UFO**: each press is a small jump, in the air too. Built as floating obstacles with
  room to rise.
- **Wave**: holding goes diagonally up, releasing diagonally down, and it dies on any block
  it touches. Built as zigzag corridors; mini wave is much harder.
- **Robot**: like the cube, but the longer a press is held the higher it jumps.
- **Spider**: a press teleports it straight to the opposite surface and flips gravity.
- **Swing**: each press flips gravity, in the air too, so it weaves.

## Mini

The size portal's mini variant makes the player smaller and changes jump height and
corridor needs: ship and wave corridors can be narrower but feel tighter.

## Gravity

The gravity portal turns the player upside down: the ceiling becomes the floor. Use it to
reuse a pattern flipped, and give the player a moment to read the change.

## Orbs and pads

An orb fires when pressed while touching it, a pad on touch. In the cube at 1x:
- **Yellow** a jump (orb) or a big launch (pad); **pink** a smaller one.
- **Red** a stronger one: the orb about 1.4 x yellow, the pad 20 against yellow's 16.
  In the ship, ufo and swing it even passes their usual top speed for a moment.
- **Blue** flips gravity and sends the player gently to the new floor.
- **Green** flips gravity and jumps away from the new floor; fired in the air it
  reverses the jump. Upside down, falling onto the ground kills.
- **Black** slams the player towards the floor at full falling speed.
- **Dash** orbs (green, and pink which also flips gravity) carry the player in a straight
  line, gravity off, for as long as the press is held: the hold length is the design.
- **Spider** orbs and pads teleport the player to the surface opposite in any mode.

Each mode takes its own strengths (a ball's red orb is weaker than a cube's); the
simulator knows them.
