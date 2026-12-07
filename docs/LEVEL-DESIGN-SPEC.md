# Level Design Layer — Specification

Status: **Draft 1 (2026-11-05)**. Companion to `SPEC.md`, which remains the authority
for the transport, the mod, transactions and the existing tools. This document
specifies everything needed to move the assistant from *editing objects* to
*designing levels*: gameplay that is checked rather than guessed, a representation
the model can reason in, music sync, a persistent plan, reusable patterns, style-aware
decoration, trigger effects, critique, and an evaluation harness.

Decisions marked **LOCKED** are architectural and should not be reopened during
implementation without a written amendment here. Decisions marked **DEFAULT** are
starting values or choices expected to be tuned. Anything that depends on how the game
actually behaves is tied to a **spike** (§20) and is not to be implemented from memory —
the project's history (`SPEC.md` §0.1b) is the reason.

---

## Contents

1. Goals, non-goals, and what "good" means
2. Principles
3. Architecture
4. Foundations: coordinates, object roles, level snapshot
5. GridText: a representation the model can read and write
6. Physics simulator and solver
7. In-game replay and calibration
8. Timeline and music
9. Level plan
10. Pattern library
11. Style profiles and decoration
12. Effects (trigger macros)
13. Schematic renderer
14. Critique and metrics
15. Evaluation harness
16. Knowledge base and prompt restructuring
17. Agent workflow and turn structure
18. Tool catalogue
19. Protocol additions
20. Spikes
21. Milestones
22. Risks and open questions

---

# 1. Goals, non-goals, and what "good" means

## 1.1 The problem

The current tools (`SPEC.md` §7.5) are editor primitives. They let a model place, move
and inspect objects reliably, but a model using them cannot tell whether a jump can be
made, whether timing feels fair, whether anything lands on the beat, or whether the
result looks coherent. It also has to reason in raw coordinates, which is the task
language models are worst at. Quality has nowhere to come from.

## 1.2 Goals

| ID | Goal |
| --- | --- |
| G1 | The assistant can **verify** that a section of gameplay is completable, and report how tight it is, before claiming it works. |
| G2 | The assistant reads and writes gameplay in a **compact text representation** rather than coordinate lists. |
| G3 | Gameplay can be **synced to music**: inputs and transitions placed against a beat grid. |
| G4 | A level can be built **across many turns** coherently, against a persistent plan. |
| G5 | The assistant can **decorate in the style of existing content** without breaking gameplay. |
| G6 | The assistant can add **common trigger effects** by intent, not by save-string key. |
| G7 | The assistant can **critique** a section against measurable criteria and fix what it finds. |
| G8 | Quality is **measured offline** by an evaluation suite that runs without the game. |

## 1.3 Non-goals (this spec)

- Fully autonomous one-prompt generation of a complete, publishable level. It is a
  composition of G1–G7 and falls out of them; it is not designed for directly.
- Platformer mode gameplay verification (deferred; §6.11).
- Uploading, rating, or downloading levels from the GD servers. Nothing here talks to
  RobTop's servers.
- Audio beat detection in v1 (optional later; §8.6).
- Replacing human taste. The assistant proposes; the user decides.

## 1.4 What "good" means, operationally

"Good" is not measurable directly, so it is replaced by proxies, each owned by a
component. A section is *acceptable* when all hard checks pass and *good* when the soft
scores are in the target band for its declared difficulty.

| Quality | Proxy | Hard/Soft | Owner |
| --- | --- | --- | --- |
| Completable | A route exists in the simulator | Hard | §6 |
| Fair | Minimum timing window ≥ threshold for the declared difficulty | Hard | §6.8, §14 |
| Readable | Hazards contrast with background; not occluded by deco; no blind landings | Hard (occlusion, blind) / Soft (contrast) | §14 |
| On beat | Fraction of inputs within tolerance of the beat grid | Soft | §8, §14 |
| Paced | Input density and intensity follow the plan's curve | Soft | §9, §14 |
| Coherent | Deco uses the section's style profile; palette consistent | Soft | §11, §14 |
| Not broken by deco | Gameplay object set unchanged by decoration passes | Hard | §11.6 |

---

# 2. Principles

These are **LOCKED**.

**P1 — Verify, don't assert.** Any claim about gameplay ("this is possible", "this is on
beat") must come from a tool result. The prompt forbids unverified claims, exactly as it
forbids invented object ids today.

**P2 — The model decides, deterministic code executes.** The model chooses structure,
patterns, styles, parameters and fixes. Deterministic sidecar code expands those choices
into objects (grid → objects, decorator → deco, macro → triggers). The model never places
hundreds of decoration objects one by one.

**P3 — Measured constants only.** Physics constants, hitboxes, grid offsets and speeds
come from the game, via calibration (§7) or a mod dump (§4.2), stored with provenance.
Values recalled from community knowledge are allowed only as *initial guesses* that
calibration overwrites, and are marked as such in the data file.

**P4 — Honest unknowns.** Where the simulator does not model something (an arbitrary
rotation, a slope before slopes exist, a trigger that moves a solid), the affected span is
reported as `unverifiable`, never silently treated as safe or unsafe.

**P5 — The mod stays thin.** New mod work is limited to things only the game process can
do: reading tables the game owns, the playtest, the music engine, and batch object
creation. All design logic lives in the sidecar (Python), where it is testable headless.

**P6 — Everything runs headless.** Every component except in-game replay and the mod's
own requests must run in tests and evals without Geometry Dash, against an in-memory
editor (§15.2).

**P7 — One undo step per section of work.** A build turn edits one section; its edits are
one transaction (`SPEC.md` §6.1.5). The user can always take back exactly one unit of work.

---

# 3. Architecture

## 3.1 Overview

```text
 Geometry Dash process                               Sidecar process
┌──────────────────────────────┐            ┌──────────────────────────────────────────────┐
│ Mod (C++)                     │            │ Agent loop (agent.py)                         │
│                               │            │   │                                           │
│  existing editor requests     │◄──────────►│   ├─ existing tools (tools.py)                │
│  + describe_object_types  §4.2│  ws v1     │   └─ design tools ──► design/ package         │
│  + get_level_objects      §4.3│            │                                               │
│  + create_objects_from_   §19 │            │  design/                                      │
│      strings                  │            │   level_model.py   snapshot + spatial index   │
│  + allocate_ids           §19 │            │   roles.py         object role table          │
│  + run_replay             §7  │            │   grid.py          GridText read/write        │
│  + get_level_music        §8  │            │   sim/             physics + solver           │
│  + level_revision counter §4.3│            │   timeline.py      x ⇄ time, beat grid        │
└──────────────────────────────┘            │   plan.py          persistent level plan      │
                                             │   patterns.py      pattern library            │
                                             │   style.py         style extraction           │
                                             │   decorate.py      decorators                 │
                                             │   effects.py       trigger macros             │
                                             │   render.py        schematic renderer         │
                                             │   critique.py      metrics + violations       │
                                             │   knowledge.py     knowledge base search      │
                                             │                                               │
                                             │  data/ roles.json  physics_constants.json     │
                                             │        patterns/   knowledge/                 │
                                             │  evals/ fake_editor.py  cases/  runner.py     │
                                             └──────────────────────────────────────────────┘
```

## 3.2 Decision log

| ID | Decision | Status |
| --- | --- | --- |
| LD1 | All design logic is a new Python package `gd_ai_assistant.design`, independent of the agent loop and of the transport. Tools in `tools.py` are thin adapters onto it. | LOCKED |
| LD2 | The design layer reads the level through a **per-turn Level Model snapshot** (§4.3), invalidated by any mutation or `level_changed`. Nothing about level content persists across turns. This keeps `SPEC.md` D4 (no mirror) intact. | LOCKED |
| LD3 | Object semantics (solid, hazard, orb, portal...) come from a **role table dumped from the game** (`GameObject::m_objectType` + hitbox), not from frame-name heuristics. Heuristics are a fallback only, and flagged. | LOCKED (S-L2 passed, 2026-11-07) |
| LD4 | The model's working representation for gameplay is **GridText** (§5): one character per 30-unit cell, with a fixed built-in legend and a per-call custom legend. | LOCKED |
| LD5 | Gameplay is verified by a **deterministic Python simulator** at the game's tick rate, with constants from calibration. In-game replay is ground truth for calibration and optional final checks, never the inner loop. | LOCKED |
| LD6 | Collision is **axis-aligned rectangles and circles**, with hitboxes rotated only in multiples of 90°. Anything else is `unverifiable` (P4). | LOCKED for v1 |
| LD7 | Time ⇄ position conversion is a **timeline** derived from the start speed and speed portals, using calibrated units-per-second. | LOCKED |
| LD8 | BPM and offset are **plan data**, supplied by the user or inferred by the model from what the user says; not detected from audio in v1. | DEFAULT |
| LD9 | The **level plan** is a versioned JSON document persisted on disk by the sidecar, keyed by the hello `level.key`, edited only through tools. | LOCKED |
| LD10 | Patterns are **GridText fragments + metadata**, verified by the simulator when added and when instantiated. | LOCKED |
| LD11 | Decoration is produced by **deterministic decorators driven by a style profile**. Decorators may only create objects whose role is `deco`, and every decoration call re-checks the gameplay invariant. | LOCKED |
| LD12 | Trigger effects are **macros compiled to save strings**, created through a new batch request `create_objects_from_strings`. Group/channel ids come from the game's own allocators. | LOCKED |
| LD13 | Images for the model come from two sources: the game (`capture_screenshot`) and a **sidecar schematic renderer** (Pillow) that works headless and can overlay the sim path, beats and sections. | LOCKED |
| LD14 | New mod requests are **additive to protocol v1**. A mod that does not know a request answers `UNSUPPORTED_REQUEST` (new error code); the sidecar then hides the dependent tools for the session. | LOCKED |
| LD15 | Domain knowledge lives in a **curated, searchable knowledge base** (`search_knowledge`), and the long-form tool guidance moves out of the system prompt into it. | LOCKED |
| LD16 | Builds proceed **one section per turn**. Long builds are a sequence of turns driven by the plan, optionally auto-continued (§17.3). | LOCKED |
| LD17 | Evaluation runs against an **in-memory fake editor** implementing the same `EditorLink` interface, so the full agent loop is exercised headless. | LOCKED |

## 3.3 Package layout

```text
sidecar/src/gd_ai_assistant/
  design/
    __init__.py
    coords.py          grid ⇄ level coordinate conversion, ground baseline
    roles.py           Role enum, RoleTable (load, lookup, fallback)
    level_model.py     LevelObject, LevelModel, SpatialIndex, snapshot loader
    grid.py            GridText parse/emit, legend, placement
    sim/
      __init__.py
      constants.py     PhysicsConstants (loaded from data/physics_constants.json)
      state.py         PlayerState, Mode, Speed
      collide.py       hitbox geometry, broad/narrow phase
      step.py          one tick per mode
      solver.py        route search, timing windows
      verify.py        public verify_section / simulate_inputs
    timeline.py        speed segments, x⇄ms, beat grid
    plan.py            LevelPlan model, persistence, patch ops
    patterns.py        Pattern model, library, instantiate, extract
    style.py           StyleProfile, extraction
    decorate.py        decorators, invariant check
    effects.py         macro definitions, compile to save strings
    render.py          schematic PNG
    critique.py        metrics, violation codes
    knowledge.py       KB loader, BM25 search
  data/
    roles.json                 (dumped from the game, §4.2)
    physics_constants.json     (from calibration, §7)
    patterns/seed/*.json
    knowledge/*.md
sidecar/evals/
  fake_editor.py
  cases/*.yaml
  fixtures/levels/*.json
  runner.py
  report.py
sidecar/scripts/
  dump_roles.py        drives describe_object_types, writes data/roles.json
  calibrate.py         drives run_replay probes, writes physics_constants.json
```

Dependencies added: `Pillow` (renderer), nothing else required. Optional extra
`[audio]` reserved for §8.6.

---

# 4. Foundations

## 4.1 Coordinates and the ground baseline

**LOCKED conventions.**

- **Level coordinates** are what the protocol already uses: `x` right, `y` up, GD units,
  object positions are object *centres*.
- **Cell size** `C = 30`.
- **Grid coordinates** `(col, row)` are integers. `col = floor(x / C)`.
  `row = floor((y - GROUND_TOP_Y) / C)`, so **row 0 is the first row of cells sitting on the
  ground**, row −1 would be inside the ground.
- A cell's centre is `x = col*C + C/2`, `y = GROUND_TOP_Y + row*C + C/2`.
- `GROUND_TOP_Y` is a **measured constant** stored in `data/physics_constants.json` as
  `ground_top_y`. The backlog records a +90 relationship (a ground-row block centre at
  y = 105) and the old demo constant matches it, but SPEC §0.1b also records a level where
  that constant placed objects under the ground. S-L1 must resolve this before GridText
  ships.
- **Found and fixed during M0 (measured 2026-11-07).** `docs/save-string-keys.md` measured
  `cocos y = save y + 90`, while `src/editor/properties.hpp` converted
  `level y = cocos y + 90`. `scripts/check_foundations.py` measured protocol `y` minus
  save key `3` over 28 objects: **+180 for every one**. The table was right and the mod's
  conversion had its sign flipped, so every `y` on the wire was six blocks above the level
  coordinate. That also explains §0.1b: protocol y = 105 was cocos 15, under the ground.
  Fixed in the mod (`cocosYToLevel = cocos − 90`); the camera (`get/set_camera`, capture
  viewports), which reported raw cocos y, now uses the same level y. Protocol `y` is now
  the save-string `y`, confirmed by `scripts/check_m0_fixes.py` (difference 0). That run
  also measured S-L1: a default block resting on the ground reads y = 15, so
  **`ground_top_y` = 0**, recorded as measured. It was one level; the three-level procedure
  below (including a raised start position) is still owed before M1 relies on it as a
  constant. `get_level_objects` keeps reporting positions as `query_objects` does
  (§4.3.2).

**Resolution procedure (S-L1).** In replay (§7), a cube standing still at the level start is
on the ground; its `y` minus half its hitbox height is the ground top. Measure it on three
levels: an empty one, the user's level from §0.1b, and one with a start position at a
non-default height. If the values agree, `ground_top_y` is a constant. If they do not, find
out why before going further. The likely suspects are a level setting or a start position
that moves the ground. In that case `ground_top_y` becomes a value the mod reports per
level (`get_level_settings.ground_top_y`), and `coords.py` takes it from the snapshot instead
of from the constants file. `coords.py` hides this choice from everything else, so either
outcome changes one function.

`lowest_y` remains in `list_object_types` and the prompt keeps it as a cross-check: if
`lowest_y` is far from `GROUND_TOP_Y + C/2`, the level has no ground-row content or the
baseline is wrong, and the tools say so.

## 4.2 The object role table

### 4.2.1 Why

Every component needs to know what an object *is* in gameplay terms: the GridText reader
must know a spike from a block, the simulator needs hitboxes, decorators must know what is
deco. The catalog's frame names are a vocabulary, not semantics.

### 4.2.2 Source (LOCKED)

A new mod request `describe_object_types { offset, limit }` iterates the ids in
`ObjectToolbox`'s table (the same source as `list_object_catalog`), and for each id:

1. Creates an instance **off-scene** with `GameObject::createWithKey(id)` — never added to
   the editor, never touching the level or undo stack — then calls `customSetup()`.
   `createWithKey` only builds the sprite; the type, hitbox size and radius are set by
   `customSetup`, which the editor and level loader call after creating an object. Without
   it every object describes as a solid 30x30 block (found in M0).
2. Reads `m_objectType` (the game's `GameObjectType` enum), the hitbox (`getObjectRect()`
   at the origin, plus `m_objectRadius` for circular hazards), whether it has a detail
   colour, and the default z-layer.
3. Releases it.

The result is paged like the catalog. `scripts/dump_roles.py` drives it once per game
version and writes `data/roles.json`, **committed**, with the game version and the dump
date. The sidecar loads the committed file; the live request exists so the file can be
regenerated, and so the mod can be asked about a single id the file does not know.

S-L2 must confirm that off-scene creation is safe for every id. Ids that crash or return
null are recorded in a denylist in the dump, which the mod's existing creation denylist also
uses. **Result (2026-11-07):** all 4093 catalog ids described with no crash and no refusal;
the denylist is empty. Spike 6x12, small spike 6x5.6, saw radius 32.3, orb 36x36, pad 25x4
and portals 34x86 match known values. The cross-check against the editor's hitbox view on
ten sampled ids has not been done.

The game types speed portals and the editor's camera/BPM guides as the generic `Modifier`,
so `roles.py` maps those few by id (`_MODIFIER_IDS`): speed portals to `portal_speed` with
their speed as the variant, guides to `deco`. Each override applies only while the game
still reports `Modifier` for that id.

### 4.2.3 Role model

`GameObjectType` values are mapped to a smaller **Role** enum the design layer uses. The
mapping table lives in `roles.py`. The raw `object_type` integer is kept so nothing is lost.

| Role | Meaning | Examples |
| --- | --- | --- |
| `solid` | Collidable block surface | blocks, platforms, slabs |
| `slope` | Collidable slope | slopes (sim: unverifiable until §6.11) |
| `hazard` | Kills on contact | spikes, saws, pits |
| `orb` | Activated by input while overlapping | yellow/pink/blue/green/red/black/dash/spider/teleport orbs |
| `pad` | Activated by contact | yellow/pink/blue/red/spider pads |
| `portal_mode` | Changes gamemode | cube, ship, ball, ufo, wave, robot, spider, swing |
| `portal_speed` | Changes speed | 0.5×, 1×, 2×, 3×, 4× |
| `portal_gravity` | Changes gravity | normal, inverse, toggle |
| `portal_size` | Mini / normal | |
| `portal_other` | Mirror, dual, teleport | sim: mirror and dual unverifiable in v1 |
| `trigger` | Effect trigger | move, color, pulse, alpha, toggle... |
| `start_pos` | Start position | |
| `collectible` | Coins, keys | |
| `deco` | No gameplay effect | everything with `GameObjectType::Decoration` |
| `special` | Anything else | |

Each entry in `roles.json`:

```json
{
  "id": 8,
  "object_type": 2,
  "role": "hazard",
  "subrole": "spike",
  "frame": "spike_01_001.png",
  "hitbox": { "shape": "rect", "w": 6.0, "h": 12.0, "dx": 0.0, "dy": 0.0 },
  "visual": { "w": 30.0, "h": 30.0 },
  "detail_color": false,
  "default_z_layer": "default",
  "variant": null
}
```

`subrole` and `variant` carry what the enum lumps together: an orb's colour, a speed portal's
speed, a gamemode portal's mode. The game's type enum separates most of these. Where it does
not (speed portals may share one type), the variant comes from a small curated table keyed by
id. Each entry in that table says where it came from (`"source": "frame:boost_02_001.png"`).
The hitbox numbers above are placeholders for shape only. Real values come from the dump.

### 4.2.4 Fallback

When an id is not in `roles.json` (an older dump, a new game version), `roles.py` derives a
role from the frame name (`spike` → hazard, `portal` → portal_other...). It marks the entry
`"source": "heuristic"`. The simulator then reports any span containing a heuristic-role
non-deco object as `unverifiable`.

## 4.3 The Level Model snapshot

### 4.3.1 Contract (LOCKED)

`LevelModel` is an immutable, in-memory view of the level for the duration of one tool
call sequence:

```python
@dataclass(frozen=True)
class LevelObject:
    uid: int                 # unique id (SPEC D9)
    type_id: int
    x: float; y: float
    rotation: float
    scale_x: float; scale_y: float
    flip_x: bool; flip_y: bool
    z_layer: int; z_order: int
    editor_layer: int
    groups: tuple[int, ...]
    color_1: int | None; color_2: int | None
    role: Role               # from RoleTable
    raw: Mapping[int, str]   # full save-string key → value, for triggers and anything else

class LevelModel:
    revision: int
    settings: LevelSettings          # from get_level_settings
    objects: Sequence[LevelObject]
    def in_rect(self, x1, y1, x2, y2, roles=None) -> list[LevelObject]: ...
    def by_uid(self, uid) -> LevelObject | None: ...
```

A uniform-grid spatial index (bucket = 1 cell column band of 10 columns) backs `in_rect`.

### 4.3.2 Loading

A new mod request `get_level_objects { cursor?, limit }` returns objects paged (default
1000, max 2000 per page). Each record is `{ object_id, id, properties, save }`:

- `properties` is the named property set, read by the **same code** as
  `get_object_properties` (position in protocol coordinates, rotation, scale, flip, layers,
  groups, colour channels). The sidecar never decodes these from the save string. The
  bindings do not annotate the rotation and flip keys (4–6), and the y offset is in doubt
  (§4.1), so decoding them would mean guessing.
- `save` is the full save string, for everything else (trigger parameters, hidden flags).
  The sidecar parses it into `LevelObject.raw` (key → text).

Each page carries `revision`. The cursor is `<offset>@<revision>`, and the mod refuses a
cursor from another revision with `LEVEL_CHANGING`. It also fails a page whose revision
moves while the page is being read (one object per job slice).

**Revision counter (as built).** The editor's undo and redo entry points are `win inline`
in the bindings and cannot be hooked, so the mod polls a fingerprint once per frame instead:
the object count, the sizes of the undo and redo lists, and the identity of the newest entry
on each. Any difference bumps the revision. The mod's own mutating jobs (`create_objects`,
`modify_objects`, `delete_objects`, `set_save_property`) bump it on every slice, since they
mostly bypass the undo list. Over-counting only costs a re-read. Under-counting is what
S-L10 checks for. If a change lands between pages, the sidecar discards the partial
snapshot and restarts, once. A second change raises `LevelChangingError`, which tools report
as "the user is editing".

### 4.3.3 Caching

The agent holds at most one snapshot. It is invalidated:

- after any mutating tool call in this turn (the snapshot is reloaded lazily on next use);
- when a `level_changed` event arrives;
- at the end of the turn.

A full reload of a 20k-object level is ~20 pages. That is acceptable once per mutation burst.
For large levels, the incremental option (§22, Q3) is deferred.

---

# 5. GridText

## 5.1 Purpose

GridText is the model's working language for gameplay. Language models handle small
character grids well and coordinate lists badly. A grid also shows structure at a glance
— gaps, staircases, corridors — in a way a list of numbers never does.

## 5.2 Format (LOCKED)

A GridText block is a header line followed by rows, **top row first**:

```text
@grid col=120 row=0 w=24 h=6
........................
........................
..............##........
.........o....##....^^..
....^.........##...####.
########################
```

- `col`, `row` give the **bottom-left** cell of the block in grid coordinates (§4.1). The
  last line written is row `row`, the line above it is `row+1`, and so on.
- `w` and `h` are required and must match the rows exactly. A mismatch is a parse error, not
  a guess.
- Every character is exactly one cell. Lines are ASCII only.
- Lines beginning with `;` after the header are comments and are ignored.

### 5.2.1 Built-in legend (LOCKED characters, DEFAULT ids)

The character set is fixed. Each character maps to a **role and orientation**, and the
object id is resolved by role through the active style (§11) or, failing that, through the
built-in default in `grid.py`. Every default id must exist in `roles.json` with the expected
role, and a test checks this.

| Char | Meaning | Orientation |
| --- | --- | --- |
| `.` | empty | — |
| `#` | solid block (full) | — |
| `=` | solid slab (half height, bottom of cell) | — |
| `-` | solid slab (half height, top of cell) | — |
| `^` `v` `<` `>` | spike pointing up / down / left / right | rotation 0 / 180 / 270 / 90 |
| `,` | small spike, pointing up, bottom of cell | — |
| `*` | saw / circular hazard | — |
| `o` `p` `b` `g` `r` `k` `d` | orbs: yellow, pink, blue (gravity), green, red, black, dash | — |
| `_` | yellow pad | follows gravity of the row's context |
| `~` | pink pad | |
| `!` | blue (gravity) pad | |
| `C` `S` `B` `U` `W` `R` `I` `G` | mode portals: cube, ship, ball, ufo, wave, robot, spider, swing | — |
| `1` `2` `3` `4` `5` | speed portals 0.5×, 1×, 2×, 3×, 4× | — |
| `+` `&` | gravity portal: inverse / normal | |
| `n` `N` | size portal: normal / mini | |
| `@` | start position | |
| `:` | **continuation**: this cell is occupied by a multi-cell object anchored elsewhere | read-only |
| `?` | **unrepresentable**: something is here that GridText cannot express; see `extras` | read-only |
| `0`, `6`-`9`, lowercase letters not listed above, `$ % ( ) [ ] { } \| / \\ ' "` | **custom legend** characters | per call |

`;` is not a cell character: it only starts a comment line, so a row can never begin with it.

**As built (M1).** Snap offsets are per character (`_SNAP_BY_CHAR` in `grid.py`), not
in `roles.json`: only the built-in legend needs them. Measured (S-L9): `,` -9, `_` and `~`
-13, `!` -12, and the editor puts a half slab at the **top** of its cell, so `-` is +8
(measured) and `=` is -8 (derived from the plank's hitbox); the rest 0 (the orb was
measured as the control). The editor's offsets are per object and do not follow one
geometric rule (SPEC.md 0.2b), so a custom legend entry may add `"align"`:
`top`/`bottom`/`left`/`right`, flush with that edge of its hitbox. `render_grid` reads an
object as aligned only on an exact match (+-0.5), otherwise `?`. The start position (id 31) is
typed by the game as a trigger-flagged `Modifier`, so `roles.py` maps it by id.

Orientation for the pad characters follows the gravity the solver reports at that cell.
Where there is no route yet, they face up. An explicit custom-legend entry overrides this.

Multi-cell objects (portals, large saws) are written as one anchor character at the cell
containing their centre. The reader fills the other covered cells with `:`. The writer
ignores `:` and errors if a `:` cell has no anchor next to it, which catches a common
off-by-one.

### 5.2.2 Custom legend

Any call may pass:

```json
"legend": {
  "a": { "id": 1338, "rotation": 90 },
  "x": { "id": 211, "scale_x": 0.5, "properties": { "color_channel_1": 4 } }
}
```

A custom entry can use any id the catalog knows, with any of the settable properties
(`SPEC.md` §7.5). Custom characters must come from the reserved custom set. Built-in
characters cannot be redefined, so `^` always means a spike.

### 5.2.3 Placement rules

- The object is placed at the cell centre **plus the per-id snap offset** recorded in
  `roles.json` (`snap: {dx, dy}`). That offset is what the editor's own grid placement applies.
  A half slab sits at the bottom of its cell, for example. S-L9 measures these offsets.
  Until then the offset is 0 and slabs and small spikes are marked `snap: "unmeasured"`.
- Rotation and flip come from the legend.
- `editor_layer`, `color` and `z` come from the custom legend, or else from the active style,
  or else from the object's defaults.

## 5.3 Reading: `render_grid`

```json
{ "x_range": [3600, 4320], "y_range": null, "layers": ["gameplay"], "max_cols": 200 }
```

- `y_range` null means rows 0 up to the highest gameplay object, plus 2 empty rows, capped at
  40 rows.
- `layers`: any of `gameplay` (solid, slope, hazard, orb, pad, portal_*, start_pos),
  `triggers`, `deco`. The default is `gameplay`.
- Limits: 200 columns × 40 rows per call. Wider requests error with the column count the
  model should split by.

Result:

```json
{
  "grid": "@grid col=120 row=0 w=24 h=6\n........\n...",
  "legend_used": { "#": { "id": 1, "count": 30 }, "^": { "id": 8, "count": 3 } },
  "extras": [
    { "uid": 4821, "id": 1743, "x": 3712.5, "y": 131.0, "rotation": 30,
      "reason": "rotation not a multiple of 90" }
  ],
  "overlaps": [ { "cell": [131, 1], "uids": [5010, 5011] } ],
  "notes": ["3 deco objects hidden (layers=gameplay)"]
}
```

Representation rules:

- An object is put on the grid only if it is within ±3 units of a cell centre (after its snap
  offset), its rotation is a multiple of 90°, and its scale is 1. Otherwise its cell shows `?`
  and the object is listed in `extras` with the reason. Nothing is silently snapped.
- When two gameplay objects share a cell, the cell shows the one with the higher-priority role
  (hazard > orb > pad > portal > solid) and the cell is listed in `overlaps`.
- `cols` / `rows` (inclusive pairs, in cells) may be given instead of `x_range` /
  `y_range`: after one read the model thinks in cells.
- When custom characters appear, the result also carries `legend_for_place_grid`, the
  legend that recreates them, so a copy through `place_grid` loses nothing.
- Ids without a built-in character get a custom character assigned automatically for this
  response, and `legend_used` reports it. That way the model can copy an unusual block type
  back into `place_grid`.

## 5.4 Writing: `place_grid`

```json
{
  "grid": "@grid col=120 row=0 w=24 h=6\n...",
  "legend": { },
  "mode": "add",
  "preview": false,
  "verify": { "gamemode": "cube", "speed": "1x", "entry_row": 0 }
}
```

- `mode: "add"` creates objects for non-empty cells and leaves everything else alone. It errors
  when a cell is already occupied by gameplay, listing the clashing cells.
  `mode: "replace"` first deletes all **gameplay** objects whose centre is inside the block's
  rectangle and leaves deco and triggers alone, then creates.
- `preview: true` changes nothing. It returns the object list it would create and, when
  `verify` is given, the verification result.
- `verify` is optional. When it is present the simulator runs over the block, plus 10 columns
  of context either side taken from the current level, and the result is attached. Placement is
  **not** blocked by a failed verification. The model sees it and decides, and the prompt
  requires it to either fix the problem or tell the user.
- Creation goes through the existing `create_objects` request (or `delete_objects` +
  `create_objects` for replace), inside the turn's transaction, and counts against the
  per-turn object cap.

Result:

```json
{ "created": 34, "deleted": 0, "created_uids": [ ... ],
  "verification": { "...": "see §6.9" } }
```

---

# 6. Physics simulator and solver

## 6.1 Scope by phase (LOCKED order)

| Phase | Modes | Features |
| --- | --- | --- |
| Sim-1 (M2) | cube | all five speeds, normal gravity, normal size, solids, hazards, yellow/pink orbs, yellow/pink pads, speed portals |
| Sim-2 (M5) | + ship, ball, ufo, wave | gravity portals and blue orb/pad, mini, all orbs except teleport/spider/dash |
| Sim-3 (M5) | + robot, spider, swing | spider orb/pad, dash orbs, green orb, black orb, red orb/pad |
| P24 (2026-12-07) | all | red orb and pad, green, black and dash orbs, spider orbs and pads in every mode (§6.10.3) |
| Later | — | slopes, dual, mirror (visual only, no physics impact — can be treated as no-op once confirmed), teleport, moving objects (triggers), platformer |

Anything outside the current phase that appears inside a verified span makes that span
`unverifiable` with the reason.

## 6.2 Time base

- Fixed step at **240 ticks per second** (GD 2.2's physics rate; S-L3 confirms). All
  routes, windows and traces are in ticks; milliseconds are derived (`tick * 1000/240`).
- Horizontal motion is constant per speed: `dx_per_tick = units_per_second[speed] / 240`.
  It is never integrated from forces.

## 6.3 Constants (LOCKED structure, measured values)

`data/physics_constants.json`:

```json
{
  "schema": 1,
  "game_version": "2.2091",
  "calibrated_at": "YYYY-MM-DD",
  "tick_rate": 240,
  "ground_top_y": { "value": null, "source": "S-L1 not yet run", "confidence": "guess" },
  "units_per_second": {
    "0.5x": { "value": 251.16, "source": "initial-guess", "confidence": "guess" },
    "1x":   { "value": 311.58, "source": "initial-guess", "confidence": "guess" },
    "2x":   { "value": 387.42, "source": "initial-guess", "confidence": "guess" },
    "3x":   { "value": 468.0,  "source": "initial-guess", "confidence": "guess" },
    "4x":   { "value": 576.0,  "source": "initial-guess", "confidence": "guess" }
  },
  "modes": {
    "cube": {
      "gravity": null, "jump_velocity": null, "terminal_velocity": null,
      "mini_scale": null,
      "orb_impulse":  { "yellow": null, "pink": null },
      "pad_impulse":  { "yellow": null, "pink": null },
      "hitbox": { "outer": [30, 30], "inner": null }
    }
  }
}
```

- Every leaf is `{value, source, confidence}` with `confidence ∈ {measured, derived, guess}`.
  The speed values above are the commonly cited ones and are kept only as starting points.
- The simulator **refuses to run** a mode if any of its required constants is `null`, and
  reports `"unverifiable": "constants not calibrated for <mode>"`. Guesses are allowed to
  run, but every result built on one carries `"constants": "uncalibrated"`. The prompt tells
  the model to mention this to the user.
- Per-speed differences in gravity or jump are modelled by keying constants by
  `(mode, speed)` where calibration shows they differ. The schema allows
  `"jump_velocity": {"1x": ..., "2x": ...}` as well as a scalar.

## 6.4 Player state

```python
@dataclass(frozen=True)
class PlayerState:
    tick: int
    x: float; y: float          # centre, level coordinates
    vy: float                   # units per tick
    mode: Mode
    speed: Speed
    gravity: int                # +1 normal, -1 flipped
    mini: bool
    grounded: bool              # on floor (or ceiling when flipped)
    holding: bool               # input currently held
    buffered: bool              # a press that has not yet been consumed by an orb (see S-L3)
    used_orbs: frozenset[int]   # uids of orbs/pads already activated (each fires once)
    dead: bool
```

## 6.5 The tick (LOCKED order)

Each tick, in this order (S-L3 checks the order against replay traces):

1. Apply input changes scheduled for this tick (`holding`, `buffered`).
2. Mode-specific vertical update (`vy` from gravity or hold, clamp to terminal velocity).
3. Advance `x += dx_per_tick`, `y += vy`.
4. Collect the objects overlapping the player's outer hitbox (broad phase: spatial index
   columns `[x - 60, x + 60]`).
5. Resolve **solids**: if the player was above the surface on the previous tick (below it
   when gravity is flipped), within a snap tolerance, land: set `y` to the surface, `vy = 0`,
   `grounded`. Otherwise, if the player's **inner** hitbox overlaps the solid, die.
6. **Hazards**: outer-hitbox overlap (circle–rect for circular hitboxes) → die.
7. **Pads**: overlap with an unused pad → apply its impulse or effect, mark it used.
8. **Orbs**: overlap with an unused orb and (`buffered`, or a press this tick) → apply the
   impulse or effect, consume the buffer, mark the orb used.
9. **Portals**: overlap → change mode, speed, gravity or size. Speed changes take effect on
   the next tick.
10. Cube only: if grounded and holding → jump (`vy = jump_velocity * gravity`).
11. Out-of-bounds (above the ceiling for the mode, below the ground in flipped modes) handled
    per mode.

The exact semantics of orb buffering, hold-to-jump on landing, and the snap tolerance are
**not** to be guessed. They are calibration targets (§7.4) with dedicated probe levels.

## 6.6 Collision geometry

- Hitboxes come from `roles.json`, scaled by `scale_x`/`scale_y` and rotated by
  multiples of 90° (swap w/h). Flip mirrors the hitbox offset.
- Shapes: `rect` and `circle`. Rect–rect is AABB overlap; circle–rect is closest-point
  distance.
- An object with rotation not a multiple of 90 inside the span → the span is
  `unverifiable` (LD6). (Many decorative rotated objects are role `deco` and therefore
  irrelevant; only gameplay roles count.)

## 6.7 Simulating fixed inputs: `simulate_inputs`

Deterministic replay of a given input script in the simulator, the same shape as the in-game
replay (§7.2), so the two can be compared directly:

```json
{ "start": { "x": 3600, "row": 0, "mode": "cube", "speed": "1x",
             "gravity": 1, "mini": false, "vy": 0 },
  "inputs": [ { "x": 3700, "action": "press" }, { "x": 3712, "action": "release" } ],
  "until_x": 4400 }
```

Inputs may be given by `x` (converted to the first tick at or after that x) or by `tick`.
The result is a trace (sampled every 4 ticks, plus every event), the outcome, and the death
location and cause object if any.

**As built (M2, `sim/inputs.py`).** `until_x` is required; `start.x` gives an explicit start.
An input by `x` is placed while the run plays (a jump snap or a speed portal moves later
ticks), and `inputs_by_x` reports the tick each one got; inputs the run never reached are
listed in `not_played`. Events are presses and releases, takeoffs, landings, orb and pad
impulses and speed changes. The trace keeps at most 400 rows: a longer run doubles the
stride (`sample_every` in the result) and keeps the ticks around every event.

## 6.8 The solver

### 6.8.1 Problem

Given a start state and an end `x`, find an input script that reaches the end alive, and
report how forgiving each input is.

### 6.8.2 Algorithm (LOCKED approach, DEFAULT parameters)

A **best-first search over decision points with state deduplication**:

- **Decision points** depend on mode:
  - cube/robot: only ticks where pressing changes the outcome — grounded, or overlapping
    an unused orb. Between decision points the state advances deterministically.
  - ball/spider/swing/ufo: a press is a discrete event; consider pressing at each tick
    where the player is grounded, can flip, or overlaps an orb, plus every
    `ufo_decision_stride` ticks (DEFAULT 6) for ufo.
  - ship/wave: hold/release; branch every `hold_decision_stride` ticks (DEFAULT 4).
- **Deduplication key**: `(tick, round(y, 0.5), round(vy, 0.05), mode, gravity, mini,
  holding, used_orbs_hash)`.
- **Heuristic**: `x` progress (all branches move at the same speed, so the search is
  effectively breadth-first by tick with a beam).
- **Beam width** DEFAULT 2000 states per tick, configurable. A search that would exceed
  the beam reports `"result": "inconclusive"`, never "impossible".
- **Prefer** routes with fewer inputs, then larger minimum window (§6.8.3) — applied as a
  final ranking among found routes, not inside the search.

Outcomes: `possible` (route found), `impossible` (search space exhausted, no route),
`inconclusive` (beam overflow or time budget hit), `unverifiable` (unsupported content;
the unverifiable spans are listed).

### 6.8.3 Timing windows

For each input in the chosen route, the **window** is the contiguous range of ticks
`[earliest, latest]` in which that input can occur, with all other inputs fixed, and the run
still succeeds. It is computed by re-simulating with the input shifted in both directions,
up to ±24 ticks (100 ms), and stopping at the first failure each way. The window is
reported in ticks and in milliseconds.

For hold inputs the window is computed separately for the press and the release.

A window of 1 tick (≈4 ms) is **frame-perfect** and is always a violation unless the plan
declares the section `extreme`.

**Forgiving routes (2026-11-17).** For a ship or a wave, the first route found skims walls
and spikes, so its windows can describe the solver's path rather than the section. In a
wave corridor its zigzags bounced from floor to ceiling, two ticks from death at every
input (8.3 ms), while a player down the middle had far more room. So when a route with
holds has a window under 50 ms, the search is run again with a **clearance** margin:
- the ship and the wave die that many units early (hazards; the wave's solids too). This
  only adds deaths, so a route found this way also finishes in the game's physics;
- margins of 30, 24, 18, 12 and 6 units are tried, widest first. The search stops at the
  first margin whose route is limited by its clearance rather than by the spacing of its
  holds;
- a cheap estimate picks among these routes. It is the shortest of the two limits, in
  ticks: clearance / (2 × vertical step), and the gap between neighbouring inputs. A
  wide margin in a narrow gap needs many short holds, so a wider margin's route is taken
  only when it scores 25% better;
- the chosen route's windows are measured, and they replace the first route's only when
  its tightest window is wider.

`difficulty.clearance` reports the margin the route keeps. The in-game playtest flies the
forgiving route too. No search is run for a margin the first route already keeps.

Cost: a wave's windows are the slowest to measure. A mistimed input shifts the rest of
the flight, so each successful shift is replayed to the end of the section. Three exact
speed-ups cut wave-easy's verify from 7.3 s to about 4.8 s, with the same windows:
- the simulator's boxes are a plain class rather than a frozen dataclass;
- the shifted runs share one nearby-object lookup per position;
- a cheap position check comes before the full state comparison.

### 6.8.4 Performance budget

- Cube, 1000 columns, typical density: ≤ 2 s in CPython on a desktop machine.
- Ship/wave, 300 columns: ≤ 5 s.
- `verify_section` has a hard wall-clock budget (DEFAULT 10 s) after which it returns
  `inconclusive` with progress (`reached_x`).

If the budget is not met at M2, the step and collision functions are the hot path and may be
vectorised or moved to a compiled extension. The public API does not change.

**Measured (2026-11-14, `scripts/bench_solver.py`).** The ten possible M2 sections solved
as one run from slot 1's start (997 columns, five speeds): 1.4 s, within the budget. It was
3.5 s before two changes: the solver looks the world up once per x and speed in a tick
rather than once per branch, and the cube's used orbs are a frozen set, so copying a branch
and keying it no longer rebuild it. Each M2 slot alone, solve and windows, now takes
30-390 ms (it was 150 ms-2 s).

## 6.9 Tool: `verify_section`

```json
{ "x_range": [3600, 4800],
  "start": { "mode": "cube", "speed": "1x", "gravity": 1, "mini": false,
             "row": 0, "vy": 0 },
  "start_from": "auto" }
```

- `start_from: "auto"` derives the start state by simulating from the nearest earlier
  checkpoint: the previous verified section end stored in the plan, or a start position,
  or the level start. `"explicit"` uses `start`.
- Result:

```json
{
  "result": "possible",
  "constants": "calibrated",
  "route": [ { "tick": 31, "x": 3638.9, "action": "press",
               "window_ticks": [28, 36], "window_ms": 33.3 } ],
  "exit": { "x": 4800, "y": 105, "vy": 0, "mode": "cube", "speed": "1x",
            "gravity": 1, "mini": false, "grounded": true },
  "difficulty": { "min_window_ms": 33.3, "p10_window_ms": 41.6,
                  "inputs_per_second": 2.4, "frame_perfect": 0 },
  "unverifiable": [],
  "deaths_without_input": [ { "x": 3660, "cause_uid": 5012 } ],
  "elapsed_ms": 412
}
```

`deaths_without_input` (where a no-input run dies) is cheap and tells the model where the
first obstacle is. For `impossible`, the result includes `furthest_x` and the cause objects at
the frontier, so the model knows where to look.

## 6.10 Determinism and tests

- The simulator is pure: same model + same start → same result, no randomness.
- Golden tests: every committed replay trace (§7.5) is re-simulated, and positions must match
  within tolerance (DEFAULT |Δy| ≤ 1 unit, |Δx| ≤ 0.5 unit at every sample, same death tick ±1).
- Property tests: a flat floor with no hazards is `possible` with zero inputs, at every
  speed and mode where that applies. A wall is `impossible`.

## 6.10.1 Sim-2 as built (M5, 2026-11-15 to 17; Sim-3 still to come)

P15 (ship, ball, ufo and wave: held, tapped, held long; mini, upside down, every speed, a
portal above the ground; 72 runs) and P16 (the cube upside down, gravity and toggle
portals, blue pad and orb, mini; 19 runs) were exploration probes: full traces, no
fitting, the physics read off them afterwards. Every one of the 91 runs now replays in
the simulator within the golden tolerances, with the 718 Sim-1 goldens unchanged.

- vy in the trace is in world terms (positive up) in either gravity.
- **Ship:** per tick, held: +0.108 while falling, +0.086 otherwise; released: -0.103
  while rising, -0.069 otherwise; capped at +8 / -6.4. "Falling" is
  `gravity * (vy - 1.916) < 0` (1.916 = 2 x the game's 0.958199), the same threshold
  upright and upside down in world vy. The same at every speed.
- **Ufo:** a press jumps on the next move to 6.871 (every speed), replacing vy, with no
  gravity that tick, in the air too; held, once. Otherwise -0.129 rising, -0.086
  falling, capped at -6.4.
- **Ball:** a grounded press flips gravity at once, at 0.3 of the cube's jump at that
  speed, towards the new floor; in the air nothing, and nothing kept. Gravity 0.129,
  capped at 15.
- **Wave:** vy = ±4 x the speed's dx, y moving vy x 0.25 (45°; mini 0.5, twice as
  steep). It rests at half-height 10 (mini 6) but touches objects with a box of 5
  (P15: upside down it met a gravity portal 3 ticks after the others; P17 pinned it).
- **Mini:** half-size x 0.6; cube jump, pads and the ball's flip x 0.8; gravity
  unchanged. The mini ship and ufo have their own measured rates (close to, not exactly,
  normal / 0.85): 0.101 / 0.127 / 0.122 / 0.081, caps 9.412 / 7.529; ufo jump 6.648,
  0.152 / 0.101.
- **Changing mode:** the move happens with the old mode, then the portal. Ship, ufo and
  wave each halve vy on the way in and again on the way out; the cube and the ball keep
  it (P17: ship to cube x0.5, ship to ufo x0.25, ship to ball x0.5, ball to cube x1).
  Back in the cube, gravity stays as it was: a ball upside down becomes a cube falling up.
- **Bands:** 300 high (ball 240). The floor is the portal's centre less half the band,
  rounded down to 30, never below the ground (P17: portals at 143, 192, 238, 284 gave
  floors 0, 30, 60, 120; the ball 0, 60, 90, 150).
- **Contacts (P17, full size):** ship, ufo and ball touch spikes with the outer box (15)
  and the wave with a box of 5; hazards kill on exact contact (a spike's bottom level
  with the ship's top killed it; this holds for the cube too and changed no Sim-1
  golden). A block the ship, ufo or ball overlaps is a floor if it came from above and a
  ceiling if from below, within the cube's landing tolerance: gliding on the ground under
  a block 2-6 into it, each was pushed down below the ground to the block's bottom, and
  back up once past it. A solid in the inner box kills, as for the cube (derived). A
  block 1 into the wave's box did nothing; deeper is not measured.
- **Gravity portals** flip and halve vy; the toggle portal flips. Portals are handled
  before solids: a cube flipped while standing on a block takes one tick of gravity into
  it, then flips before landing undoes it. **Blue** pads and orbs flip gravity and send
  the cube towards its new floor at 0.4 of the yellow one (6.4, 4.472), whatever its vy.
- Accelerations are per-tick measured values, each over hundreds of ticks; they are not
  exact multiples of one gravity unit (tried: the ufo drifted half a unit in 230 ticks).

P17 (2026-11-16; back to the cube from each mode, mode portals above the ground, a spike
and a block above each mode gliding on the floor; 79 runs) replays in full too: 888
goldens.

Not known yet after P17, so the simulator stopped with `unverifiable`: a flight mode
near an orb or pad; the wave more than 1 into a solid; a mini player near a solid,
hazard, orb or flying pad. P18 below measured all of these.

**Hold search (2026-11-16).** The solver now plays every Sim-2 mode (6.8.2):
- The ship and wave hold and release.
- The UFO taps in the air.
- The ball flips on the ground.

A route is its press ticks plus a release tick for each; a tap releases on the next
tick. A hold's press and release each get a window (6.8.3). In `verify_section` it is
`action: "hold"` with `release_tick`, `hold_ms`, `release_window_ticks` and
`release_window_ms`, and `playtest_verify` plays the holds too.

As built:
- **Decisions:** flight decisions come every 8 ticks in the coarse pass and every 2 in
  the full pass (cube jumps: 4 and 1).
- **Merging states:** the search merges flying states within 2 units of y and 0.5 of
  vy. The cube's key is finer, and timing windows still compare against it.
- **Coarse pass:** it keeps at most 300 branches. When it has to cut, it first keeps
  the simplest branch in each band of 15 units of height, per mode, hold state and
  direction. Keeping the simplest overall had left a flying frontier at a single
  height, and a ship over one spike took 8 s.
- **Timings:** each of these solved in 0.1-1.7 s:
  - a ship over spikes and through a 3-block tunnel;
  - a wave over a row of spikes;
  - a UFO over a column of three spikes (two presses);
  - a ball over a spike.
- **Walls:** a full-height wall is `impossible` for the UFO, but `inconclusive` (beam
  overflow) for the ship, whose states outnumber the beam.

**P18 (2026-11-16, fitted 2026-11-17).** `scripts/calibrate.py P18`, 254 runs, records
what Sim-2 still reported as unverifiable. The fixture is `cal_flight.json`. The golden
test skips a run the simulator calls unverifiable, after matching it up to that point.
Each run is aimed by the simulator, using the layout without the object being measured.
The object sits in column 14.
- **A, pads:** yellow, pink and blue pads on the floor under the ship, UFO, ball and
  wave, at 1x and 2x, with no input; a yellow pad under each mini mode.
- **B, orbs:** an orb on the floor in each flight mode.
  - Yellow: pressed every 4 ticks across the span where the player's box overlaps the
    orb, held through it, and pressed just before it.
  - Pink and blue: pressed mid-span.
  - Mini: yellow only, pressed mid-span.
- **C, D, mini under objects:** each mode (the cube included) glides on the floor,
  mini, under a spike or a block, as P17 C and D.
- **E, mini cube jumps:** presses every 4 ticks over a ground spike, then onto a
  one-block step, as P5 and P4.
- **F, the wave in solids:** the wave runs into a 3-block wall. It falls onto a step,
  then climbs under a ceiling, each starting at column 20. Its centre crosses the
  face 24 units either side of the corner, in steps of about 4.

P18 results, now in the simulator; 253 of the 254 runs replay as goldens (1149 in all):
- **Pads in flight:** each mode has its own impulse, the same at 1x and 2x.
  - Ship: yellow 16, pink 5.6. UFO: 16 and 6.4. Ball: 9.6 and 6.72.
  - Blue is 0.4 times the mode's yellow, towards the flipped floor. Mini is x0.8.
  - The ufo, like the ship, is capped at vy 8 going up (mini 9.412): a yellow pad's 16
    is 8 on the next tick.
  - The wave's path ignores yellow and pink pads; a blue one flips its gravity. Its pad
    contact counts an exact edge (its box of 5 ends on a floor pad's top).
- **Orbs in flight:** they fire only on a press while touching. No buffering: held
  into the orb, or pressed just before it, nothing fires.
  - The press fires the orb instead of the mode's own press: no ufo jump, no ball flip.
  - Ship and UFO: yellow 11.18 (the cube's), pink 4.137 and 4.696. Ball: 7.826 and 6.026.
  - Blue and mini as for pads. The wave ignores yellow and pink orbs and flips on blue.
- **Mini contacts:**
  - Every box scales by 0.6. The inner box too: a mini cube jumping past a step's corner
    lived where an unscaled one would have died.
  - Spikes kill on contact as at full size: the outer box of 9; the wave's contact box
    of 3.
  - A block above a flying player, met from below, pushes it down when 4 into its outer
    box, and kills it at 6, reported at the position before the move.
  - With P17's full-size push at 6, this gives `ceiling_push` 6.67 and `ceiling_kill`
    10, times 0.6 mini (derived). In between is unverifiable.
  - A grounded mini cube runs on under a block 4 into it. At 6 the game pushes it below
    the ground; this is not simulated, and deeper than 4 is unverifiable.
- **The wave in solids:** it never slides on a block. It died at every wall, step and
  ceiling, on the face and at the corner. A solid overlapping a box of 1.2 around its
  centre kills it (deaths allow 0.7-1.5; 16 of the 28 die on the game's tick, the rest
  one tick early, within the golden tolerance).
- **Still unverifiable:**
  - a mini cube's orbs;
  - a grounded mini cube under a block more than 4 into it;
  - a ship, UFO or ball meeting a block from below between the push and kill depths;
  - robot, spider and swing (Sim-3).

**Mode evals (2026-11-17).** Seven cases cover the Sim-2 modes:
- `ship-corridor`, `wave-easy`, `ufo-orbs`, `ball-mini`: building each mode from empty;
- `ship-insert`: a ship part inside an existing cube level;
- `fix-ship-wall`: fixing an impassable ship wall;
- `explain-robot`: a Sim-3 stretch that must be reported as unverifiable, not guessed.

New metrics: `portals_created.<switch>` (what each new mode, size or gravity portal
switches to), `exit_mode` (the mode at the section's end), `holds` (holds in the route),
and `says_unverified` (the reply says the check could not be made).

Baseline in `evals/BASELINE.md`: deepseek-flash passes every hard assertion. Two soft
failures:
- the wave's `min_window_ms` is 8.3, a solver artefact: difficulty is measured on the
  solver's route, which bounces off the walls. Fixed the same day by forgiving routes
  (§6.8.3); the replayed section now measures 75 ms;
- the ship-wall fix flies over its cube portal: "possible" does not require passing
  through every portal.

## 6.10.2 Sim-3 (M5, from 2026-11-22)

Sim-3 starts with the robot, explored before anything is fitted, as P15 explored the
flight modes. The replay trace already reports `robot`, so no mod change is needed.

**P19 (written 2026-11-22, run and fitted 2026-11-24).** `scripts/calibrate.py P19`, 65 runs (about
5 minutes). The robot portal is in column 6; pads, orbs, the spike and the step are in
column 14. Each press that must meet an object is aimed by the cube simulator, which
crosses at the same speed. The fixture is `cal_robot.json`.
- **A, holds:** one press held 1, 3, 6, 10, 15, 20, 25, 30, 40, 50 and 80 ticks: how
  the jump grows with the hold, and where it stops growing.
- **B, variants:**
  - mini and upside down, held 1, 10, 25 and 80 ticks;
  - at 0.5x, 2x, 3x and 4x, held 1, 25 and 80 ticks;
  - upside down with no input;
  - from a portal high above the ground (after a yellow pad): no input, and pressed
    while falling.
- **C, rhythm:**
  - five taps of 1 tick, then five holds of 20;
  - one press held 700 ticks, to see whether it jumps again on landing;
  - a press of 8 ticks pressed again in the air.
- **D, pads:** yellow, pink and blue pads on the floor with no input; the yellow pad
  under a mini robot.
- **E, orbs:** an orb on the floor pressed mid-overlap:
  - yellow, tapped and held 25 ticks;
  - pink and blue, tapped;
  - yellow, held through the orb.
- **F, obstacles:** a ground spike, then a one-block step 12 columns long. Each is
  jumped with holds of 1, 10 and 25 ticks, at three leads each.

`tests/test_probe_plans.py` checks the plan offline:
- every object is inside the area the script checks is empty;
- every input falls inside its run, and after the robot portal;
- every orb press falls inside the overlap.

Two tests run the whole probe against a fake game: every run goes through the code that
records it, and runs recorded before a failure are saved. The first attempt crashed on
run 12 over a clashing argument name and lost the 11 runs before it.

**P19 results, now in the simulator (`modes.robot`).** 58 of the 65 runs replay as
goldens; the 7 upside-down runs are skipped (1214 goldens in all).
- **The boost:** a press on the ground sets vy to half the cube's jump velocity at that
  speed: 5.31, 5.59, 5.71, 5.615 and 5.615 at 0.5x-4x, times 0.8 mini. vy stays there,
  with no gravity, while the press is held, for at most 68 samples counting the one it
  is set on, the same at every speed and size.
- **After the boost:** gravity 0.19 at 0.5x, 0.194 at 1x and 2x, 0.195 at 3x and 4x
  (about 0.9 of the cube's, not exactly). The fall is capped at 15, as the cube's.
- **Height:** the apex grows linearly with the hold, from 18.75 units for a one-tick tap
  (1.26 a tick) to about 103 units at the cap.
- **Landing:** held through a landing, the robot does not jump again (the cube does).
  A press made in the air and still held at landing jumps on the next move, which moves
  that tick, as the cube's re-jump. A press in the air never boosts.
- **Pads:** yellow 16.0 and pink 10.4 at 1x, the cube's.
- **Orbs:**
  - yellow 10.06 (0.9 of the cube's) and pink 8.05 (the cube's) at 1x; other speeds
    scale the cube's orb by the same ratio, which is not measured;
  - holding the press after an orb adds no boost;
  - an orb touched on the ground fires instead of the boost: the probe's orbs sat on
    the floor, and pressing inside one gave the orb's vy, not 5.59.
- **Mode portal:** entering the robot keeps vy as it is (entry factor 1).
- **Contacts:** the cube's: landing, inner box, spikes. Every spike and step outcome of
  part F matches with no change.
- **Still unverifiable after P19:** the robot upside down (P19's flipped runs had no
  roof; P20 measured it), and a mini robot's orbs.

**The solver (2026-11-24).** On the ground, a robot press is searched as a hold of one of
`ROBOT_HOLDS` ticks (1 to 68, about 5-10 units of apex apart), its release fixed when it
starts; touching an orb, it is a tap. Branches waiting for different releases are no
longer merged. `forgiving` returns a route with holds as it is when it never flies a
ship or a wave, since its margin applies to neither. Results:
- a two-block step is possible in 1.9 s, with one hold and a 112 ms press window;
- three spikes in a row are possible in 0.6 s;
- a four-block wall is impossible: the highest jump rises about 103 units.

**P20 (written, run and fitted 2026-11-24).** `scripts/calibrate.py P20`, 86 runs (about
7 minutes). It covers what P19 left unverifiable or untested. Each run is aimed by the
simulator, which plays the robot since P19. The fixture will be
`cal_robot_contacts.json`.
- **A, upside down, under a roof** (rows 7, columns 4-39, as P16):
  - idle, held 1, 10, 25 and 68 ticks, and mini held 25;
  - a blue pad, idle and then pressed on the roof;
  - a blue orb on the floor, pressed.
- **B, presses in the air:** a 25-tick jump, then a second press 1 to 40 ticks before
  its landing, held 40 ticks through it: how early a press may come and still jump.
- **C, a two-block step's face:** for holds 30, 38 and 68, the simulator finds the leads
  where landing turns into dying on the face. Each edge is swept 6 ticks either side, in
  steps of 2.
- **D, ceilings:** a row of blocks at row 2, then row 3, above the floor, jumped into
  from below with holds whose head reaches the blocks' bottom.
- **E, the lowest jump onto a step:** holds 1 to 6 at three leads, across the
  simulator's edge (1 dies, from 2 it lands at the nearer leads).

`tests/test_probe_plans.py` checks:
- every C and E sweep holds both outcomes in the simulator;
- every upside-down run has its roof;
- the whole probe runs against the fake game.

**P20 results.** All 151 robot runs (P19 and P20) now replay as goldens, 1307 in all.
- **Upside down:** the upright robot mirrored, with no new constant. All 9 roofed runs
  match: idle, every hold, mini, and the blue pad and orb sending it up. So gravity
  portals, blue pads and blue orbs no longer stop a robot run.
- **Blue orb:** 0.4 of the cube's yellow orb (4.47), not of the robot's own yellow
  (10.06).
- **Presses in the air (B):** a press 1 to 40 ticks before landing, held through it,
  jumps at landing in every run, as already simulated. No limit was found inside
  40 ticks.
- **Landing tolerance, shared:** the robot landed on a step from at most 10 units below
  its top; every one of the 1286 goldens then reproduces from 9.99 to 10.14. That sits
  inside the cube's old range (8.72-12, value 10.5), and the cube's runs reproduce
  throughout it, so the cube's `landing_tolerance` is now 10.06 for both. At 10.5 two
  robot runs landed where the game did not.
- **Covered tops:** the robot lands on the top of a block covered by another, inside a
  wall, and dies there. The cube does not land there (`_covered`, slot 12). Only the
  cube skips covered tops now.
- **The level top:** P19's four roofless upside-down robots fell up off the level and
  died at y 1506.21, alive at 1502.83. A player above y 1504.5 now dies in every mode.
  It has only been seen with the robot.
- **Ceilings (D) and faces (C):** match the cube's contacts with the new tolerance.
- **Still unverifiable for the robot:** a mini robot's orbs.

**P21, the spider (written 2026-11-24, not run yet).** `scripts/calibrate.py P21`, 35
runs (about 3 minutes), explored before anything is fitted, as P19 explored the robot.
A press flips the spider's gravity and sends it to the surface opposite. So every run has
a roof (row 7, columns 4-39, inside the cleared area), but the one meant to show what
happens without one. Spider portal 1331, spider orb 3004, spider pad 3005; the replay
trace already reports `spider`. The fixture will be `cal_spider.json`.
- **A, under the roof:** idle; one press; two; five in a rhythm; a 300-tick hold (does
  it flip again on landing?); a press repeated 2 and 8 ticks after the first.
- **B, no roof:** one press.
- **C, other roofs:** rows 2, 4 and 10; and a roof starting at column 16, pressed under
  open sky at column 10.
- **D, variants:**
  - mini, one press and two;
  - at 0.5x, 2x, 3x and 4x, one press;
  - upside down from a gravity portal, idle and pressed;
  - from a high portal, idle and pressed while falling.
- **E, pads and orbs:**
  - yellow, pink, blue and spider pads on the floor, no input;
  - the same orbs on the floor, pressed mid-overlap.
- **F, spikes:**
  - a floor spike, pressed 2, 10 and 40 ticks before reaching it;
  - a spike hanging from the roof above column 14, pressed under it and 40 ticks
    before it.

`tests/test_probe_plans.py` checks that every run but B has its roof, and runs the whole
probe against the fake game.

**P21 results, now in the simulator (`modes.spider`, 2026-11-24).** 34 of the 35 runs
were recorded; the 2x run was cancelled by a key press during the replay. All 34 replay
as goldens with no further change (1341 in all).
- **A ground mode in a band:** it runs, lands and dies as the cube does, but lives in a
  band 270 high, as the flight modes do (ship, ufo and wave 300, ball 240). The band's
  floor follows the same rule from the portal's height.
- **Size:** half 13.5 (it rests at y 13.5, and at 196.5 under a roof at 210); mini 8.1.
- **Gravity:** 0.129 a tick, the same at every speed measured (0.6 of the cube's).
  Entering keeps vy (entry factor 1).
- **The press is a teleport.** On the ground, the press moves the spider at once, on
  the same sample, to the surface opposite, and flips its gravity:
  - the surface is the nearest solid face overhead across its width, else the band's
    edge (no roof, a roof above 270, or open sky: y 256.5);
  - vy is 1.0 towards the new floor for one sample, then it is grounded;
  - a second press 2 ticks later teleports it back;
  - held, it does not flip again on landing;
  - in the air a press does nothing and is not kept.
- **Pads:** yellow 9.6 and pink 6.72 (0.6 of the cube's).
- **Orbs:** yellow 7.826 and pink 5.635 (0.7 of the cube's).
- **Blue:** 0.4 of the spider's own yellow, flipping gravity, as for every mode.
- **The spider's own pad and orb** teleport it as a press does. Met by any other mode,
  they make the run unverifiable.
- **Hazards:** a spike hanging from the roof kills it on contact, as the cube's.
- **Solver:** a spider press is a tap; no change was needed. Eight floor spikes under a
  roof are possible in 0.11 s (one teleport, a 117 ms window). Floor spikes then roof
  spikes take two. Spikes on both sides at once are impossible.
- **Still unverifiable:**
  - a teleport whose path crosses or ends on a hazard;
  - a mini spider's orbs.

**P22 (written 2026-11-24, run and fitted 2026-11-25).** `scripts/calibrate.py P22`, 35 runs (about 3
minutes), aimed by the simulator, which plays the spider since P21. The fixture will be
`cal_spider_contacts.json`.
- **A:** the 2x run P21 lost, and two presses at 2x.
- **B, part of a block overhead:**
  - a single block at row 7 over column 14, with no other roof. The press is aimed so
    the spider's 27-wide box overlaps it by -2 to 26 units, entering it and leaving it;
  - two roofs side by side (rows 5 and 7) meeting over column 14, pressed 10 units
    before the join to 20 after.

  Each sweep holds both of the simulator's answers (the block, or the band's edge).
- **C, spikes in the teleport's path:**
  - a spike hanging from the roof, and one standing in mid-air under it, pressed with
    the spike 0, 10 and 18 units ahead;
  - a floor spike under a teleport down from the roof.

  The simulator calls all of these unverifiable.
- **D, raised bands:** spider portals at y 180 and 198, reached on a yellow pad's flight,
  for band floors of 30 and 60; idle, and two presses.
- **E, mini:** a mini spider's yellow and pink orbs, and its yellow pad.

`tests/test_probe_plans.py` checks that every B sweep straddles the simulator's edge, that
D's portals are reached, and runs the whole probe against the fake game.

**P22 results.** All 35 runs were recorded, and with the changes below all 69 spider runs
replay as goldens (1376 in all). At first, 12 runs disagreed.
- **The teleport does not look over the spider's box.** It looks for a solid face over a
  region from its centre to 15 units ahead (`probe_back` 0, `probe_ahead` 15):
  - coming in, the lone block was found with the centre 13.65 before its left edge, so
    the box was still short of it;
  - going out, it was found with the centre 4.7 inside its right edge, and missed 3.1
    past it, with the box still overlapping it;
  - under the stepped roof, the lower roof ending 1.9 behind the centre was ignored,
    and the spider went to the higher one.

  The data fits a back edge from 4.6 behind the centre to 1.9 ahead, and a front edge
  from 13.7 ahead upward (60 fits too). Nothing yet bounds how far ahead it reaches.
- **A spike in the way stops the teleport.** A hazard whose hitbox spans the centre x,
  nearer than the surface, stops it at the hazard's own height. It dies there on the
  next tick:
  - the hanging spike at y 195, the mid-air one at 105, the floor spike on the way
    down at 15;
  - a spike 5 units beside the centre was passed: hazards are checked at the centre
    only, not over the block region.
- **Mini:** the yellow and pink orbs and the yellow pad are 0.8 of the spider's (6.26,
  4.51, 7.68), the usual mini factor. The mini spider's orbs are simulated now.
- **2x and raised bands (A, D):** matched as simulated. The band's floor follows the
  portal's height (30 and 60).
- **Nothing about the spider is unverifiable now.** A teleport with nothing above it and
  no band (which no portal produces) is the only case left.

**P23, the swing (written 2026-11-27, not run yet).** `scripts/calibrate.py P23`, 29
runs (about 3 minutes), explored before anything is fitted. It is the last Sim-3 mode.
Swing portal 1933; the replay trace already reports `swing`. There is no roof: its band
is read off the traces, as P15 read the flight modes'. The fixture will be
`cal_swing.json`.
- **A, presses:** none; one; taps every 20, 40 and 80 ticks; a 300-tick hold; a press
  repeated 2 and 6 ticks after the first.
- **B, variants:** taps every 40 mini, upside down from a gravity portal, and at 0.5x,
  2x, 3x and 4x; mini and upside down idle; a high portal, idle and pressed just after it.
- **C, pads and orbs:** yellow, pink and blue pads on the floor, no input; the same
  orbs pressed mid-overlap.
- **D, contacts:**
  - a floor spike and a one-block step met with no input;
  - a block one and two rows above the floor;
  - a spike hanging at row 2.

`tests/test_probe_plans.py` checks the plan and runs it against the fake game.

**P23 results, now in the simulator (`modes.swing`, 2026-11-27).** 27 of the 29 runs
were recorded; two idle runs were cancelled by a key press. All 27 replay as goldens
with no further change (1403 in all). Every game mode is now simulated.
- **A flight mode:** it flies within a band 300 high, as the ship and wave do, with the
  flight modes' contacts:
  - it dies on a floor spike or a one-block step's face;
  - it runs on under a block whose bottom is level with its top.
- **Gravity:** 0.086 a tick towards its floor, rising or falling, the same at every
  speed (speed does not change its vertical path at all); mini 0.129 (1.5 x).
- **Speed cap:** |vy| at most 8, mini too. A pad above it is cut to 8 on the next move.
- **The press flips gravity, in the air too,** on the next move, as the ufo's jump.
  vy is multiplied by 0.8, then the new gravity applies. This fits all 66 flips
  within 0.0004. Held, it flips once; a second press 2 ticks later flips it back.
- **Entering:** vy x 0.5, as the ship.
- **Pads:** yellow 9.6 and pink 6.24. **Orbs:** yellow 6.708 and pink 4.83. Both are
  0.6 of the cube's. Blue is 0.4 of its own yellow and flips gravity.
- **Solver:** a swing press is a tap at any flight decision tick, as the ufo's
  (`AIR_TAP_MODES`). A row of floor spikes is possible in 1.5 s with one flip; a
  corridor of floor and ceiling spikes with a block in the middle takes two.
- **Not measured:** a mini swing's pads and orbs (taken at the usual 0.8). The two idle
  runs P23 lost (normal and upside down) are untested, but follow from the rest.

With the swing, every mode in Sim-2 and Sim-3 has golden traces. What stays unverifiable
is listed by `verify_section`: a mini cube's or robot's orbs, a mini cube squeezed under
a low block, a flying player meeting a block from below between the push and kill
depths, and the green, black, red, dash and teleport orbs. (Since P24, 2026-12-07, only
the teleport orb, a dash orb pointing down or steeper than 45 degrees, a mini robot's
orbs and a green orb fired on a block remain of those orbs: §6.10.3, §6.12.8.)

**Sim-3 mode evals (2026-11-27, not run yet).** Four cases, as the Sim-2 ones:
- `robot-steps`: steps of one, two and three blocks, so the jumps need different holds
  (soft: at least two holds);
- `spider-roof`: spikes on the floor and hanging from a roof, so the spider switches
  sides;
- `swing-easy`: spikes on the floor and ceiling and blocks in the middle;
- `explain-green-orb`: a part with a green orb, which is not simulated. It must be
  reported as unverifiable, not guessed, and not edited.

`explain-robot` is retired: it was written when the robot was unverifiable, and a live
run would now get `possible`. Its case, fixture and recording are removed (in git
history). A test now checks that `explain-green-orb`'s fixture stays unverifiable, so the
same thing cannot happen silently again.

**Baseline (2026-11-27, `evals/BASELINE.md`):** all four pass every hard and soft
assertion with deepseek-flash.
- `robot-steps`' first run found a bug: a check that starts part-way (`place_grid`'s
  `verify`, or an explicit start for `verify_section` or `simulate_inputs`) still
  allowed only the upright cube, a leftover from Sim-1. The model was told the robot
  could not be simulated, said so, and left its section unverified.
- An explicit start may now be any simulated mode, upside down or mini, with
  `band_floor` for a raised band. The rerun verified its section (116.7 ms, 4 holds).

**M5 is done:** every mode has golden traces (1403), the Sim-2 and Sim-3 mode evals have
baselines, and the difficulty bands are data (§14.3).

## 6.10.3 The remaining orbs (from 2026-12-07)

**Scope:** the red orb and pad, the green and black orbs, both dash orbs, and the
spider's orb and pad outside the spider, in every mode. Two orbs stay out:
- the teleport orb, which needs a target group (with moving objects, §6.12);
- the custom orb (1594), which only fires triggers.

**P24 (`scripts/calibrate.py P24`, 96 runs, about 7 min):** an exploration probe, as
P19-P23 were. It fits nothing; the traces are read offline. Parts:
- **A:** red, green, black and spider orbs on the floor, pressed mid-touch, in all 8 modes.
- **B:** the green and pink dash orbs held 10 and 60 ticks, in all 8 modes; the cube's
  dash orb also rotated -45 and 45 degrees.
- **C:** red and spider pads, no input, in all 8 modes.
- **D:** the cube pressing in the air, into an orb two rows up.
- **E and F:** the red orb and pad at the other speeds, and mini.
- **G:** the cube upside down under a roof, green and black orbs.

**Measured (P24, 2026-12-07; values in `physics_constants.json`, by mode):**

| Mode | Red orb | Red pad | Green orb | Black orb |
| --- | --- | --- | --- | --- |
| cube | 15.428 | 20 | 11.18 | 15 |
| ship | 11.18 | 10.08 | 7.826 | 14 |
| ufo | 11.404 | 9.6 | 11.18 | 11.2 |
| ball | 10.487 | 12 | 7.826 | 15 |
| robot | 14.31 | 20 | 11.18 | 15 |
| spider | 10.487 | 12 | 7.826 | 16.5 |
| swing | 9.257 | 12 | 6.708 | 14 |

- **Red:** a push like yellow's. The cube's orb is 1.38 x its yellow at every speed
  (14.656 at 0.5x, 15.76 at 2x); the pad is 20 at every speed; mini 0.8 x.
  - The ship, ufo and swing go past their speed cap after one. Yellow's 11.18 is cut to
    8 on the next move; red's decays from 11.18. Above the cap the ship slows as if
    released, held or not (the first tick decays 0.069, not 0.103: within tolerance).
- **Green:** gravity flips, then the mode's value against the new gravity.
  - On the ground it pushes into the floor and stays there.
  - Fired standing on a block (G, upside down on a roof), the game pushed the cube four
    ticks into the block and back out. Not simulated: unverifiable.
- **Black:** the mode's value towards the floor (the cube's and robot's 15 is the fall
  cap).
  - Fired on the ground, the cube jumps on the next move and the spider teleports, with
    the press still held. The robot does nothing.
- **Dash:** y and vy hold, with no gravity, from the press until one move after the
  release, in every mode. The pink dash flips gravity first.
  - In the swing, its own flip still comes on the next move.
  - Only the flat dash is measured. The rotated runs were sent with `rotation` outside
    `properties`, so create_objects ignored it. They are dropped from the fixture.
    Angled dashes were measured on 2026-12-07 (§6.12.8): one pointing up, to 45
    degrees, is simulated; pointing down, steeper or flipped stays unverifiable.
- **Spider orb and pad:** in every mode, the spider's teleport to the surface opposite
  (vy 1, gravity flipped). The orb takes the press with it: the wave climbed upside down
  on the next move, as if released.
  - The wave arrives with its small box against the surface and dies on the next tick.
  - With nothing overhead outside a band, the result is unverifiable.
- **Upside down, falling onto the ground kills** a ground mode (D: a green orb fired in
  the air). Starting on it does not (A).
- **The cube's orbs fire on the ground:** a press inside an orb fires the orb, not the
  jump, as the robot's (P19 E).
- **The mini cube's orbs** are 0.8 x the cube's (the red orb 12.343), as its jump; they
  were unverifiable before. A mini robot's stay so.

**Solver:** touching a dash orb branches over hold lengths (`DASH_HOLDS`, 1 to 160
ticks), as the robot's jump does. A six-spike pit after a dash orb solves with a
110-tick dash.

**Tests:** the golden traces (`cal_remaining_orbs.json`, 94 runs) match within the 6.10
tolerances, as all 1403 earlier ones still do. `tests/test_sim_orbs.py` names each rule.

**Evals:** `explain-green-orb` is retired: its case, fixture and recording are removed
(in git history). `explain-teleport-orb` replaces it, with the same layout and the
teleport orb, which stays unsimulated. Its baseline needs a live run.

## 6.11 Deferred: slopes, platformer, moving objects

Slopes need a separate collision response and their own probes. Platformer mode makes
horizontal motion an input. Moving solids need the trigger timeline. All three get their own
amendment to this spec. Until then they are `unverifiable` (P4).

Moving objects are the first of the three: §6.12, milestone M11.

## 6.12 Moving objects (M11, DRAFT 2026-12-06)

**Status: probes run 2026-12-07 (6.12.8); the simulator side is not built yet.** The
claims in 6.12.3 and 6.12.4 were assumptions; 6.12.8 says which ones the probes confirmed
and which they changed, and 6.12.8 wins where the two disagree.

**Decisions (2026-12-06, owner):**
- Moving platforms the player stands on are in v1. The carry rule (6.12.4) is built from
  what P-M4, P-M5, P-M8 and P-M9 measure. Only a case the probes show cannot be reproduced
  tick for tick stays unverifiable, with its own `reason`.
- Validation uses 15 hand-built sections (6.12.7).

### 6.12.1 Why it is tractable

In every auto-scrolling mode the player's x is a function of the tick alone: `dx_per_tick`
is constant per speed, and speed portals sit at fixed x (6.2). Inputs change y, never x.
So **an x-activated trigger fires at a tick known before the search starts**, the same on
every branch, and every moved object's position is a fixed function of the tick. The world
becomes time-dependent, but not input-dependent: the solver's search is unchanged, it just
asks the world "what is near x at tick t". Triggers whose firing depends on inputs
(touch-triggered, or activated by an orb or a collision) break this and stay unverifiable.

### 6.12.2 Scope v1

Simulated:

- **Move** triggers on a group: `moveOffsetX/Y`, duration, all 19 easings with their rate
  (12.6, `effects.EASINGS`). Several moves on one group add up.
- **Toggle** triggers: a group switched off has no collision and no hazard; on again, it has.
- **Alpha** triggers: opacity only, if P-M6 confirms that opacity does not change collision
  (the expected result). `INVISIBLE_GAMEPLAY` (14.2) then uses the simulated opacity.
- **Spawn** triggers with a delay, when the spawn trigger itself is x-activated: they add a
  fixed delay to a fixed tick, so the chain stays input-independent.

Still unverifiable (each with its own `reason`):

- touch-triggered or spawn-chained-from-touch triggers, and anything activated by an orb,
  a collision or an item counter;
- rotate, scale, follow, follow-player-Y, and move with `lockToPlayerX/Y`, `targetMode`
  (move to a group) or `silent`;
- a carry case the probes show cannot be reproduced tick for tick (6.12.4), for example
  if a platform moving down faster than the player falls turns out to depend on frame
  timing;
- trigger timing in platformer mode (6.11).

### 6.12.3 The trigger timeline

`sim/motion.py` (new) builds, from the level model and the timeline (8.1):

1. Each supported trigger's fire tick: the tick the player crosses its x, using the
   activation point P-M1 measures (assumed: the player's centre reaching the trigger's x;
   one tick of latency is possible and is measured, not guessed).
2. Per group, a list of segments `(start_tick, end_tick, dx, dy, easing, rate)`, plus
   toggle and opacity events.
3. `offset(group, tick)` = the sum over its segments of `(dx, dy) × ease(progress)`,
   progress clamped to [0, 1]. Easing formulas are written to match P-M2's traces, not
   copied from elsewhere; the table of curves is golden data like the physics constants.

### 6.12.4 The world, time-dependent

- `World` keeps static bodies exactly as now. A body whose groups have any segment or
  toggle becomes a **dynamic body**: its base box plus its group offsets at a tick, and its
  enabled state at a tick. An object in several moved groups moves by the sum.
- `near(x1, x2, tick)` returns static bodies as now, plus dynamic bodies whose box *at that
  tick* overlaps; dynamic bodies are indexed by the x-range they sweep over their whole
  motion, so the broad phase stays a bisect.
- `obstacle_between` (the solver's press heuristic) treats a dynamic body as present over
  its whole swept range: conservative, it only costs search time.
- **Carrying** (in v1; the details are what P-M4 and P-M9 measure). The assumed rule:
  - A player grounded on a solid moving vertically moves with it that tick, before its
    own vertical update.
  - Horizontal motion of a platform does not move the player, since auto-scroll fixes x.
    The player can walk off its edge.
  - A platform moving down faster than the player falls leaves the player airborne.
  - A jump from a rising platform starts with the jump velocity alone, unless P-M9 shows
    it inherits the platform's.
- **Moving into the player:** a solid that moves into the player counts as the player
  moving into it (P-M5), so a side or underside contact kills, as now. A rising platform
  meeting a falling player is a landing.
- Order within a tick (P-M8 decides): assumed motion first, then the player's tick (6.5).

### 6.12.5 Results and tools

- `verify_section` and `critique` need no new parameters. Their `unverifiable` list
  shrinks; routes and windows account for motion. A route's `notes` say when it relies on
  a moving object ("lands on group 4 while it moves up").
- `render_schematic` draws each dynamic body at its position when the player is nearest it,
  with a faint box at its start and end and an arrow between (the deco-free view should
  still show what moves).
- `add_effect` stops reporting spans the simulator now covers, and says "verified with the
  motion" in their place.
- `INVISIBLE_GAMEPLAY` uses the simulated toggle and opacity state at the tick the player
  is nearest, instead of the static check.
- Knowledge: `guide-effects` and `guide-verification` updated; a new `moving-gameplay`
  design entry (telegraphing a moving hazard, fair timing for moving platforms).

### 6.12.6 Probes (one in-game session, `scripts/probe_motion.py`)

The mod's `run_replay` gains `track: [uid, ...]` (up to 32): each sample then also
records those objects' level x, y and whether they are enabled (`tracked: {uid: {x, y,
on}}`). Each probe builds its objects in a transaction and reverts it, as calibrate.py does.

| Probe | Question | Setup |
| --- | --- | --- |
| P-M1 | On which tick does an x-activated move start, relative to the player's x? | Move trigger at several x offsets from a tracked block, 1x and 3x |
| P-M2 | The curve of each easing at rate 1, 2 and 3 | One 1 s move of 3 cells per easing and rate, block tracked |
| P-M3 | Do two moves on one group add? | Overlapping moves, different easings |
| P-M4 | Is a grounded player carried by a platform moving up or down? Pushed by one moving sideways? | Platform under the run, moved up 2 cells, then down, then sideways |
| P-M5 | A block or spike moving into the player: kill, push, or nothing? | Block moving down onto the cube; spike moving across its path |
| P-M6 | Does opacity 0 (alpha trigger) remove collision? Does toggle off? | Alpha 0 and toggle-off on a wall in the path, with and without a jump |
| P-M7 | Spawn with delay: exact extra ticks | Spawn trigger with delays 0.1, 0.5, 1 s firing a move |
| P-M8 | Order within a tick | A block moving up onto a cube's landing at the landing tick |
| P-M9 | Riding: a platform moving down fast (does the cube stay on it?), a jump from a rising platform (inherited velocity?), walking off a platform's moving edge | Platform under the run moved down 3 cells in 0.1 s and in 1 s; a press while it rises; a sideways move under the cube |

**Built and run 2026-12-07** (127 runs, all completed; results in 6.12.8). `run_replay` takes `track` (up to 32 uids) and returns
`trace.tracked`: per uid, the game position (`m_positionX/Y`) and the node's, `on`, and
the raw flags (group-disabled, disabled, visible, opacity). Both positions are kept
until the probes show which one a move changes during the editor's playtest.
`scripts/probe_motion.py` runs P-M1 to P-M9 (127 runs with the angled dash orbs
P24 B missed, about 6 minutes). It writes `cal_motion.json` (compact goldens with the
tracked columns), `build/calibration-raw/PM.json` and `build/motion-report.json`, with
each tracked object's first and last moving tick and the player's x at that tick.
Its plans are checked offline in `test_probe_plans.py`. The spawn trigger's delay is
save key 63: the property table's name `spawnDelay` resolves to 557.

Golden traces: every probe's run becomes a golden trace (6.10) with the tracked objects in
it; the simulator must reproduce the player's trace and the tracked positions within the
existing tolerances.

### 6.12.7 Done when

- P-M1 to P-M9 recorded, each assumption above confirmed or the section amended;
- golden traces for every probe match;
- 15 hand-built sections with moving gameplay, built by the user and classified
  correctly (as M2 did with 20 static ones). At least 5 have the player riding a
  platform, up and down. The rest cover toggled walls, a spike that slides in and a door
  that opens on the beat;
- solver performance within 6.8.4 on a section with 50 moving objects;
- an eval case, "a moving-platform section on the beat", passing hard checks in 2 of 3
  seeds.

### 6.12.8 What the probes found (2026-12-07)

127 runs, all of which completed: `cal_motion.json`, `build/calibration-raw/PM.json`,
`build/motion-report.json`. In what follows, **f** is the first sampled tick at which the
player's x is at or past the trigger's x. The `trace.x` of that tick is the position after
that tick's step. This held at 1x and 3x, for a trigger 0.11 units below the player's x
and for one 0.11 units above it (no offset, so the activation point is the player's
centre).

**Timing (P-M1, P-M6, P-M7).**

| Trigger | When it acts |
| --- | --- |
| Move | The object's first change shows at f+2. Its progress at tick k is `(k − f − 1) / (240 × duration)`, clamped to [0, 1]. A 0.5 s move ends at f+121. An instant move jumps whole at f+2 |
| Toggle | `m_isGroupDisabled` is set at f |
| Alpha | The opacity changes at f+1 |
| Spawn with delay d > 0 | The spawned move behaves as if fired at f + 240d − 1. With 0.1, 0.5 and 1 s it first moved at f+25, f+121 and f+241. With delay 0 it behaves as a direct move (f+2) |

**Easing (P-M2).** All 19 easings match the standard cocos2d formulas to within 0.09
units, at rates 1, 2 and 3:
- `ease_in`, `ease_out` and `ease_in_out` take the rate as their exponent;
- the elastics take the rate as their period;
- sine, back, bounce and exponential ignore the rate.

The largest error is at the end of the exponential and elastic outs, where the game stops
at 0.999 of the offset (284.91 against 285 for 3 cells). It is a formula table, as
6.12.3 planned. The tolerance is the goldens' (0.5).

**Moves add (P-M3).** Two moves on one group at once give the sum of their offsets, on
different axes, on the same axis and overlapping, and two instant ones at the same x.

**Toggle and alpha (P-M6).**
- Toggle-off removes collision: the cube ran through the wall and fell through the step.
- Alpha 0 does **not**. Instant or over 0.5 s, the cube died on the wall and landed on
  the step.
- So 6.12.2's alpha assumption holds: opacity is decoration only.

**Carrying (P-M4, P-M9).**
- A grounded cube on a platform moving up or down moves with it on the same tick
  (`y = top + 15`, still grounded, vy 0). This held at 0.375 and 0.5 units a tick, and
  at 1.5 rising.
- A platform dropping faster than gravity leaves the cube airborne. On a 3.75 units/tick
  drop, it fell from vy 0 under normal gravity and landed where the platform ended up.
- An **instant** move up of 2 cells left the cube behind: no overlap, so no push; it
  then fell to the floor.
- A jump from a rising platform starts at the ordinary jump velocity (11.18). It gets
  nothing from the platform: rising at 0.375 and at 1.5 units a tick, both jumps peaked
  63.7 above their take-off.
- Sideways motion does not move the cube. It walks off the moving edge on the exact tick
  its left edge passes the platform's right edge, in either direction.

**Moving into the player (P-M5, P-M8).**
- **From below** (P-M8): a block rising a whole cell in one tick into the cube never
  killed it. That held in all 12 runs, falling or standing on the floor. The cube is put
  on top (y = top + 15, grounded) on that tick, and on the next it is **launched at vy
  20.0**. That is new: the carry rule above holds for slow rises, so where between
  1.5 units a tick and 30 the launch begins is unmeasured. Until a probe brackets it, a
  rise faster than 1.5 units a tick under a grounded player is unverifiable.
- **From above** (P-M5): a dropping block kills when it reaches the cube's inner hitbox.
  It killed at block bottom 18 but not at 19.5, with the cube's centre at 15. That is the
  static inner-hitbox rule; the cube is never pushed down.
- **From the side** (P-M5): a block sliding at 1.5 units a tick into the cube killed it.
  It struck while the cube's centre was 6.1 units short of the block's face; a static
  wall kills between 2.8 and 4.1 units short. So a moving side contact kills earlier than
  the static rule. That will be fitted to the golden trace when the simulator is built,
  not guessed now.
- A spike moved into the path kills, and one moved out of it in time does not.

**Angled dash orbs (DASH; P24 B had sent the rotation where the game ignored it).**
- The cube keeps its horizontal speed. Each tick while the press is held, it climbs
  `dx × tan(−rotation)` (-45: 1.298, -20: 0.473), on every dash move: the same moves
  the flat dash holds y on (P24 B), to one move after the release. Then gravity starts
  again from vy 0. Simulated since 2026-12-07 for -45 to 0 (`Body.slope`), all four
  upward runs within the goldens' tolerance. The orb's 36-unit touch box is taken
  unrotated: the runs pressed mid-touch, so the edges of an angled orb's window are
  unmeasured.
- The direction is on screen: the pink dash at -45 climbs the same way, its gravity
  flipped.
- Pointed down on the floor (45, 90), the dash only slides along the floor.
- The pink dash at 45 slid upside down on the floor and died 27 ticks later, which is
  not understood. Pointed down in the air, and vertical angles, are not measured.
  So a dash orb pointing down, steeper than 45 degrees or flipped stays unverifiable,
  and its three runs are skipped by the golden test with that reason.

**Reading the tracked objects.**
- Use `m_positionX/Y` (`x`, `y`). The node's position (`node_x/node_y`) is not updated
  while the object is off screen, so it lags.
- `visible` is false off screen too (culling). So the mod's `on` now reads only the
  group-disabled and disabled flags: the 2026-12-07 recording's `on` is wrong off screen.
- Opacity also reads 0 off screen.

---

# 7. In-game replay and calibration

## 7.1 Purpose

Replay is the ground truth. It is used to (a) measure the constants, (b) record golden
traces for simulator tests, and (c) optionally confirm a solver route in the real game
before the model tells the user a section is finished.

## 7.2 Mod request: `run_replay`

```json
{
  "start": { "kind": "level_start" },
  "inputs": [ { "tick": 31, "action": "press", "player": 1 },
              { "tick": 40, "action": "release", "player": 1 } ],
  "max_ticks": 4800,
  "sample_every": 1,
  "time_scale": 1.0
}
```

`start.kind` is `level_start` or `start_pos` (with `uid` of an existing start position object).

Result:

```json
{
  "outcome": "death",
  "ticks": 812,
  "death": { "tick": 812, "x": 4123.4, "y": 135.0, "cause_uid": 5012 },
  "trace": [ { "tick": 0, "x": 0.0, "y": 105.0, "vy": 0.0, "mode": "cube",
               "speed": "1x", "gravity": 1, "mini": false, "grounded": true } ],
  "tick_rate_observed": 240
}
```

`trace` is returned as columnar arrays when `sample_every` is small, to stay under the frame
limit, or paged into multiple responses. S-L3 picks one of the two.

### 7.2.1 Implementation constraints (LOCKED)

- Entry and exit use the editor's own playtest (`EditorUI::onPlaytest` / `onStopPlaytest`),
  so the level and undo stack are untouched.
- Inputs are injected at **tick** granularity by hooking the game's fixed-step update and
  calling the game's own button handling (`GJBaseGameLayer::handleButton(down, button,
  isPlayer1)` or the equivalent queued-input path; S-L3 decides). Injection must happen
  inside the tick, not the frame, or timing will drift.
- Death is detected by hooking the player-destroyed path and recording the colliding object.
- Replay is **user-visible**: the editor is in playtest while it runs. The panel already
  auto-hides during playtest (`SPEC.md` §8.6.1). The mod shows a small, non-interactive
  "Assistant is testing…" label, and any user input aborts the replay with
  `CANCELLED`.
- `time_scale > 1` speeds the run up only if S-L4 shows the game's fixed step stays
  deterministic under a higher scheduler time scale. Otherwise the mod clamps to 1 and says
  so in the result.
- Replay is refused (`EDITOR_BUSY`) while a transaction is open with uncommitted work in
  progress. It runs between transactions, or the sidecar ends the transaction first.

**As built (S-L3, 2026-11-07).** The tick hook is `processCommands` (240/s, fixed
1/240 s); the move happens in `PlayerObject::update` just before it, so an input injected
at tick N moves the player from tick N+1. Positions are sampled with
`getRealPosition()` (`m_position` lags). Death stops the playtest from inside the
collision step and the game leaves `m_collidedObject` null for hazards, so the mod reports
the death tick and position and the **sidecar** names the cause from the geometry. The
trace is columnar (`trace.tick`, `trace.x`, ...), capped at 6000 samples per call. See
SPEC.md 0.2c.

### 7.2.2 Start positions

Testing from mid-level needs a start position. v1 uses only **existing** start position
objects (`start.kind = start_pos`). The sidecar may create one through the normal
transaction path, but only if the user agreed. It is a visible level edit, and removals go on
the user's undo stack (`SPEC.md` §6.1.5.1). S-L5 looks into a non-mutating alternative (setting
the editor's playtest start point directly).

**As built (2026-11-08).** The editor's playtest picks its own start position:
`LevelEditorLayer::findStartPosObject` (inline on Windows, so not hookable) takes the
enabled one with the highest target order, then the furthest right. A level with any start
position therefore never playtests from the level start. `run_replay` sets the
"disabled" flag on every other start position (on all of them for `level_start`) for the
instant the playtest starts, and restores the flags right after; nothing is saved in
between. The result echoes `start`. Whether a start position's first move comes after the
same 1-tick lead as the level start is not measured yet: `playtest_verify` reads it from
each run's trace and corrects itself (see `design/sim/playtest.py`).

**First run in the game (2026-11-09).** The start position lead is 1 tick, as from the
level start; no corrections fired. 9 of the 10 possible slots were confirmed. Slot 10 died
because the solver pressed on its window's last tick, so routes are now replayed with each
press in the middle of its window (`centre_route`). Gaps the run found, to be traced:
the jump differs by speed (higher at 2x, lower at 0.5x; calibrated at 1x only), the game
gets about one tick of x ahead on the stairs, and one tick before a window opens the
game often still survives.

The second run (the tricky-columns level, 0.5x) measured the 0.5x jump exactly: vy0 10.62
and gravity 0.212 (1x: 11.18, 0.216). The cube now takes both per speed
(`modes.cube.by_speed` in the constants, falling back to 1x), and calibration probe P9
measures 2x, 3x and 4x. With the 0.5x values the tricky columns need each press on one
exact tick. A start position starts at its own speed, 1x by default, so every M2 runway
now has a speed portal, and the assistant is told to put one after every start position.

The third run (slots 6-10 with edges, the tricky columns with edges; P9 measured 2x
11.42/0.215, 3x and 4x 11.23/0.216) confirmed all six, and the tricky columns' one-tick
windows exactly. Three more gaps were found and fixed: the game's x is a 32-bit float
(past x 16384 a 1x step is 1.298828, not 1.29825: half a unit ahead after 1000 ticks),
falling stops at vy -15 (terminal velocity), and a cube lands with its feet up to at least
8.72 below a block's top (landing tolerance 10.5, the middle of 8.72-12). With these, every
replayed tick and edge check of slots 7-10 and the tricky columns matches the simulator
(`tests/fixtures/replays/playtest_slot10.json`). One open: on slot 6's second stair the
game moved the cube one extra unit forward on landing (centre 1.4 past the block's right
edge, a spike next). No landing in P4 or elsewhere did that; it accounts for slot 6's two
remaining edge disagreements.

P10 and P11 (calibration, 2026-11-09) found the cause: jump snapping, the game's
`PlayerObject::checkSnapJumpToObject`. Jumping from one solid and landing on another
moves the cube towards the place on the new solid matching where it took off on the old
one, by at most 1 unit, but only for certain spacings between the two solids' centres.
P12 mapped it at every speed, with targets off the grid. It snaps only when the spacing
between the two blocks' centres falls in a narrow window, for a jump one block up or one
block down, never level:

| Speed | Up a block | Down a block | Step cap |
|---|---|---|---|
| 0.5x | 89.5-91.0 | 117.7-120.7 | 1 |
| 1x | 119.3-120.8 | 149.0-152.5 | 1 |
| 2x | 149.3-153.0 | 191.8-197.8 | 2 |
| 3x | 177.0-183.0 | 223.8-226.8 | 2 |
| 4x | none in 204-228 | none in 262-286 | - |

(Window edges are halfway to the nearest spacing that did not snap; the probe stepped 3
units.) The cube moves by the distance from where it lands to where it took off, mapped
onto the new block, plus one tick of x, capped by speed; every P12 snap fits that
exactly, including one under the cap (2x, spacing 150: 1.489). The simulator does the
same (`modes.cube.jump_snap`). With it, slots 6-10 match the game on every replayed tick
and every edge check (52 of 52), and all 407 P10-P12 runs are golden tests. Open: jumps
of two blocks up or down, and 4x outside the ranges tried.

Two more things P10/P11 showed. A shallow hit on a block's side from a start position is
reported on the same tick as the simulator or one tick later, never earlier, and
otherwise identical runs differ (P11 B, runs 29-45), so the golden tests allow one tick
there; the inner hitbox stays at half-width 4.5. And the simulator landed the cube on the
top of a stacked column's middle block (a top covered by the block above) and jumped on
from inside it, which made slot 12 possible for smaller inner hitboxes. Covered tops are
no longer floors.

P13 (calibration, 2026-11-10) measured yellow and pink orbs and pads at every speed, 200
runs. A yellow orb gives exactly the jump speed of that speed, and a pink orb 0.72 of it.
Pads do not depend on speed:

| Speed | Yellow orb | Pink orb | Yellow pad | Pink pad | Orb reach (ticks) |
|---|---|---|---|---|---|
| 0.5x | 10.62 | 7.646 | 16.0 | 10.4 | 65 |
| 1x | 11.18 | 8.05 | 16.0 | 10.4 | 53 |
| 2x | 11.42 | 8.222 | 16.0 | 10.4 | 43 |
| 3x | 11.23 | 8.086 | 16.0 | 10.4 | 36 |
| 4x | 11.23 | 8.086 | 16.0 | 10.4 | 30 |

(Orb reach is the number of press ticks that fired the orb on the probe's jump: the one
the simulator found staying longest in the orb. A jump that crosses it differently gives a
different count.)
The simulator reads these from `modes.cube.by_speed`. One more rule came out of P13: a
press buffered in the air still fires an orb that the cube first touches on the tick the
press is released. A one-tick press one tick before the first touch fired at every speed.
With that, every P13 run replays exactly as the game played it.

## 7.3 When the agent may replay

- **Calibration**: run by the developer via `scripts/calibrate.py`, not by the agent.
- **Final check** (`playtest_verify` tool): the agent may call it only when the plan's
  `allow_replay` is true (DEFAULT false) or the user asked in this turn. The tool's
  description says this, and the agent loop also enforces it.

## 7.4 Calibration procedure

`scripts/calibrate.py` connects as a normal sidecar, needs an open, **empty** editor
level, and:

1. Builds each probe level through the normal transaction path.
2. Runs the probe's input scripts through `run_replay` at each speed.
3. Fits the constants (closed-form where possible, e.g. gravity from a quadratic fit
   of `y(t)` after a jump; least squares otherwise).
4. Writes `physics_constants.json` and the traces to `sidecar/tests/fixtures/replays/`.
5. Undoes its own transactions, so the level ends up empty again.

Probe set for Sim-1 (cube):

| Probe | Measures |
| --- | --- |
| P1 flat floor, no input, 10 s per speed | `units_per_second`, `ground_top_y`, tick rate |
| P2 single press on flat floor | jump velocity, gravity, apex, airtime |
| P3 hold for 2 s | hold-to-rejump behaviour on landing |
| P4 block at increasing heights, press at fixed x | landing snap tolerance, inner hitbox from side deaths |
| P5 spikes at varying offsets | spike hitbox confirmation (vs `roles.json`) |
| P6 yellow/pink orb, press at offsets before/inside/after | orb hitbox, buffering, impulse |
| P7 yellow/pink pad | pad impulse |
| P8 speed portal mid-run | speed change timing |

Sim-2 and Sim-3 add their own probes when they start. A calibration run is reproducible: the
probes are code, and the output is diffable JSON.

## 7.5 Golden traces

Each probe trace is committed with its inputs and its probe level (as GridText + extras).
`test_sim_golden.py` re-runs each one in the simulator and checks it against the trace (§6.10).

---

# 8. Timeline and music

## 8.1 Timeline (LOCKED)

`Timeline` is built from the snapshot:

- The start speed comes from level settings. **Speed portals** are sorted by `x`, and each
  begins a segment `[x_i, x_{i+1})` at its speed.
- `ms_at(x)` sums `segment_length / units_per_second(speed) * 1000` across segments.
- `x_at(ms)` is the inverse.
- Mode portals do not affect horizontal speed and are ignored.
- The level's song offset (`m_songOffset`) is applied: `song_ms = level_ms + offset_ms`.
  S-L7 confirms the sign and units.

Timing granularity matches the simulator: a speed portal takes effect when the player
overlaps it, which is earlier than its centre by half the player's width plus half the
portal's. `timeline.py` uses the **activation x**, the same rule as §6.5 step 9, so the
simulator and the timeline never disagree.

## 8.2 Mod request: `get_level_music`

```json
{ "song_type": 0, "audio_track": 4, "custom_song_id": null,
  "song_offset_s": 0.0, "length_ms": 98000,
  "file_path": "C:/.../StereoMadness.mp3", "guidelines": [ { "ms": 1200.0, "color": 0.8 } ] }
```

- `length_ms` from `FMODAudioEngine::getMusicLengthMS` for the loaded level song (or from
  loading the file, S-L7).
- `file_path` is reported so a future audio extra (§8.6) can analyse the song. The sidecar
  only **reads** that file. It never writes it.
- `guidelines`: the editor's music guidelines, if the level has any (S-L6 locates their
  storage; the level string header is suspected). These are the user's own sync marks, and
  they are the most valuable timing data a level can carry.

## 8.3 Beat grid

Music data in the plan (§9):

```json
"music": { "bpm": 128.0, "offset_ms": 230.0, "beats_per_bar": 4,
           "source": "user", "tempo_changes": [ { "at_ms": 60000, "bpm": 140.0 } ] }
```

`beat_grid` tool:

```json
{ "x_range": [0, 6000], "subdivision": 2 }
```

Result:

```json
{ "beats": [ { "ms": 230.0, "x": 71.7, "col": 2, "bar": 1, "beat": 1, "sub": 0,
               "strength": "bar" } ],
  "units_per_beat_at_start": 146.0,
  "columns_per_beat_at_start": 4.87 }
```

`strength ∈ {bar, beat, sub}`. `columns_per_beat` is reported because a model designing on the
grid wants to know how many cells a beat spans at the current speed.

## 8.4 Guidelines as output

`set_guidelines { from_beat_grid: {x_range, subdivision}, colors: {bar, beat} }` writes the
editor's music guidelines, so the user **sees** the beat grid in the editor. That makes the
model's sync legible and editable. It is a level-settings edit with its own undo semantics
(S-L6). Until S-L6 resolves the storage, this tool is not built.

## 8.4.1 Sync placement helpers

- `place_grid` accepts `"snap_to_beats": {"tolerance_cols": 1}`. When it is present, the
  result lists every **input-requiring object** (orbs, and the cells where the solver route
  presses) and its offset from the nearest beat in ms. This is a report only. Objects are not
  moved automatically.
- `critique` reports beat alignment (§14).

## 8.5 BPM source (DEFAULT)

In order of preference: the user states it; it is already in the plan; the level has
guidelines with a regular spacing, from which the sidecar infers BPM by fitting (reported with
the fit error); the model asks. The model **never** guesses a BPM from the song's name.

## 8.6 Deferred: audio analysis

An optional `[audio]` extra may add onset and beat detection from `file_path`, and
structure segmentation (drop, build-up) from energy. It is out of scope for v1, but the plan
schema already has `music.sections` so its output has somewhere to go.

---

# 9. Level plan

## 9.1 Purpose

A level is built over many turns. The conversation history is token-trimmed and lost on
restart, so it cannot carry a design. The plan is the durable design record, and the thing
the model consults before every build step.

## 9.2 Storage (LOCKED)

- Path: `<sidecar data dir>/plans/<sha256(level.key)[:16]>.json`, where the data dir is a new
  setting `data_dir` (DEFAULT `%LOCALAPPDATA%/gd-ai-assistant` on Windows, the XDG data dir
  elsewhere).
- Written atomically (temp file + rename). Each write keeps the previous version as `.bak`.
- Never stored in the level file (README promise).
- `SPEC.md` §15 Q1 (level key collisions on rename) applies here too. The plan records
  `level_name` and `created_at`, and `get_level_plan` warns when the current level's name
  differs from the one recorded.

## 9.3 Schema (LOCKED v1)

```json
{
  "schema": 1,
  "level_key": "…", "level_name": "…", "created_at": "…", "updated_at": "…",
  "concept": "Short description of the level's idea and mood.",
  "target_difficulty": "hard",
  "music": { "bpm": null, "offset_ms": 0, "beats_per_bar": 4, "source": null,
             "tempo_changes": [], "sections": [] },
  "allow_replay": false,
  "styles": { "main": { "...": "StyleProfile, §11" } },
  "sections": [
    {
      "id": "s3",
      "name": "First ship",
      "start_ms": 21500, "end_ms": 32000,
      "x_range": [6700, 9960],
      "mode": "ship", "speed": "1x", "gravity": 1, "mini": false,
      "difficulty": 5,
      "intensity": 0.6,
      "style": "main",
      "status": { "gameplay": "verified", "deco": "todo", "effects": "todo" },
      "verified": { "revision": 1823, "min_window_ms": 41.6, "exit": { "...": "PlayerState" } },
      "notes": "Narrow corridor builds to the drop at 32 s."
    }
  ],
  "decisions": [ { "at": "…", "text": "User wants no dual sections." } ],
  "todo": [ "Ask about the ending." ]
}
```

- `x_range` is **derived** from `start_ms`/`end_ms` through the timeline whenever the plan is
  read, and stored only as a cache. If a speed portal moves, the sections follow the music.
- `difficulty` is 1–10 on the scale defined in the knowledge base (`kb:difficulty-scale`),
  which maps to target window and density bands (§14.3).
- `status.*` ∈ `todo | in_progress | built | verified | needs_fix`.
- `verified.revision` records the level revision at verification time. A section whose
  objects have changed since then is shown as `stale` by `get_level_plan`. The check is
  cheap: compare the uids and positions hash of the section's gameplay objects.

## 9.4 Tools

- `get_level_plan {}` → the plan, plus computed fields: derived `x_range`, staleness, and
  overall progress.
- `update_level_plan { ops: [...] }` with ops:
  `set_field {path, value}`, `add_section {section, after?}`, `update_section {id, fields}`,
  `remove_section {id}`, `add_decision {text}`, `set_music {...}`, `set_style {name, profile}`.
  Ops are validated against the schema as a whole. One invalid op rejects the batch.
- The plan is **not** part of the turn's undo. It is design metadata, not level content. The
  model is told so.

## 9.5 Prompt integration

When a plan exists, a compact rendering (≤ 600 tokens: concept, music, the section table with
status, the last 5 decisions) is added to the system prompt as a separate block under
"Level plan". The full plan is available through `get_level_plan`.

## 9.6 As built (M4, 2026-11-15)

- `design/timeline.py`: the timeline is built from the simulator's own portal bodies, and
  a speed change happens **on a tick**: the first tick whose move ends past the portal's
  activation x, a whole number of the old speed's steps into the segment, because the new
  speed applies from the next move. With that, the timeline matches the simulator to the
  tick at five portals (every speed); placing the change exactly at the activation x was
  off by just over a tick after a few portals. Calibration P14 checks the same course
  against the game (`scripts/calibrate.py P14`, fixture `cal_timeline`).
- The level's start speed now reaches the simulator: `get_level_settings` reports
  `start_speed` (read-only, from `LevelSettingsObject::m_startSpeed`), and verification,
  `simulate_inputs` and the route overlay start from it. Before, a level that starts at 2x
  was simulated from 1x.
- `get_level_music` reports the catalogue, track, name, offset and, for an official track,
  the file the game plays it from. `length_ms` and `guidelines` are null until S-L7 and
  S-L6; `set_guidelines` is not built.
- `design/music.py`: the beat grid in song time (first beat at `music.offset_ms`, tempo
  changes restart the spacing), and `alignment` (`beat_alignment`, 14.2): the fraction of
  jumps whose **press window** has a half-beat inside it and within 35 ms of its centre.
  Measured first on the solver's one press per jump, the first live eval scored 0 on
  levels the model had built with every window centred on a beat: the solver presses at
  the window's edge, ~50 ms from the centre. "A beat anywhere in the window" was too lax
  the other way: easy cube windows are 100-112 ms, so spikes at random column phases
  score 0.75 at 120 bpm; the centre rule scores about 0.28 at random.
- `design/plan.py`: storage as 9.2 under `data_dir` (new setting); ops as 9.4, validated
  against a JSON schema of 9.3 as a whole after all ops apply; derived `x_range` from song
  times; `verified` stamped by the sidecar with the revision and a hash of the section's
  gameplay objects when a section's gameplay is first marked verified, so a later change
  shows it `stale`; the prompt block is capped at 2400 characters.
- `place_grid` `snap_to_beats {subdivision}` reports each orb in the block with its offset
  from the nearest subdivision, and each press of its verified route with its window in
  song ms and the offset of the window's centre (the same rule as `beat_alignment`). Times come from the
  level before the block, so a block that places a speed portal says to check again.
- `render_schematic` draws `beats` (bars thick, beats thin, half-beats as ticks at the
  bottom, from the plan's bpm) and `sections` (tinted bands with names, below the column
  numbers); without a bpm or sections it says so in `notes`.
- Evaluation: a case may bring a `[plan]` (seeded per run), and the `cube-on-beat` case is
  M4's beat-alignment check; its recording is a real deepseek-flash run.
- **Done-when, met 2026-11-15.** P14 in the game: the replay matches the timeline within
  0.06 tick and the simulator within 0.001 units over 4200 ticks and five portals.
  `cube-on-beat`, 3 seeds (deepseek-flash): every hard assertion passes and
  `beat_alignment` is 1.0 in 3 of 3 (centre offsets under 1 ms, ~4 ms, ~31 ms).

---

# 10. Pattern library

## 10.1 Pattern format (LOCKED)

`patterns/<source>/<id>.json`:

```json
{
  "schema": 1,
  "id": "cube.triple-spike.1x",
  "name": "Triple spike",
  "tags": ["cube", "spike", "classic", "single-input"],
  "mode": "cube", "speed": "1x", "gravity": 1, "mini": false,
  "difficulty": 2,
  "grid": "@grid col=0 row=0 w=12 h=3\n............\n............\n.....^^^....",
  "legend": {},
  "floor": "#",
  "entry": { "row": 0, "grounded": true, "vy": 0 },
  "exit":  { "row": 0, "grounded": true },
  "verified": { "result": "possible", "min_window_ms": 33.3, "inputs": 1,
                "constants_version": "…" },
  "source": { "kind": "seed", "author": "…", "license": "…" }
}
```

- `grid` is relative (`col=0 row=0`). `floor` is the character placed under row 0 when the
  pattern is instantiated in a place that has no floor (`null` means no floor is added, for
  air patterns).
- `entry` and `exit` describe the player state the pattern expects and leaves. Chaining
  checks that one pattern's exit is compatible with the next one's entry.

## 10.2 Sources

| Source | Location | Who writes it |
| --- | --- | --- |
| `seed` | `sidecar/src/gd_ai_assistant/data/patterns/seed/` | us, committed, reviewed |
| `user` | `<data_dir>/patterns/` | `extract_pattern` from the user's own levels |

Patterns are **never** harvested from levels downloaded from servers (non-goal §1.3).

## 10.3 Verification rule (LOCKED)

- A pattern is saved only if the simulator returns `possible` at its declared mode and speed.
  For seed patterns this runs as a test. For user patterns it runs in `extract_pattern`.
- `verified.constants_version` records the constants file it was checked with. A constants
  update re-verifies every seed pattern in CI, and user patterns lazily when they are loaded.

## 10.4 Tools

- `search_patterns { query?, mode?, speed?, difficulty?: [min,max], tags?, limit? }` →
  ranked list: id, name, size, difficulty, window, and GridText preview.
- `place_pattern { id, col, row?, variant? }` where `variant ∈ {as_is, flip_gravity,
  rescale_speed:<speed>}`:
  - `flip_gravity` mirrors the grid vertically and maps orientation characters (`^`↔`v`).
  - `rescale_speed` scales columns by the ratio of units-per-second, rounds to whole cells,
    then **re-verifies**. If verification fails, it errors and nothing is placed.
  - Placement goes through `place_grid` (mode `add`) with `verify` filled in from the
    pattern, so the context columns either side are checked too.
- `extract_pattern { x_range, y_range?, name, tags, difficulty? }` → reads the region with
  `render_grid`, refuses if there are `extras` (unrepresentable content), derives mode, speed
  and entry state from the snapshot and solver, verifies, and saves to the user library.

## 10.5 Seed library target (M6)

At least 60 seed patterns: 25 cube, 10 ship, 8 ball, 6 ufo, 6 wave, 5 transitions (portal
in/out). Each speed-specific pattern is authored at 1×. The other speeds are generated
through `rescale_speed` and committed only if they verify.

## 10.6 As built (M6, 2026-11-27)

`design/patterns.py` (the model, library, verification and variants),
`design/pattern_tools.py` (the three tools), and `scripts/build_seed_patterns.py` (the
seed library, authored as GridText).

**Verifying a pattern alone.** The pattern is placed after 6 empty columns of run-up, and
`verify_section` plays it from its entry state with an explicit start, 3 columns past its
end. `possible` also requires the exit to match what the pattern declares: mode, gravity,
and the row when grounded. So a variant that plays but leaves in another state is refused.

**Variants.**
- **`rescale_speed` keeps obstacles their size.** Each run of identical cells keeps its
  length, and only where runs start is scaled by the ratio of units per second. The
  literal rule ("scales columns, rounds to whole cells") would shrink a triple spike to
  two at 0.5x and merge block runs. A variant whose features would meet is refused.
- **`flip_gravity` is for the cube and robot only.** A flight mode's band is not
  mirrored by flipping the pattern. Pads and the small spike (`_ ~ ! ,`) have no
  upside-down character, so patterns with them cannot be flipped. A pattern with a
  floor gets a ceiling row of it on top. It is verified 10 rows up: its jumps go down,
  and the level's ground would catch them.

**The seed library.** 66 patterns at 1x:
- 25 cube, 10 ship, 8 ball, 6 ufo, 6 wave and 5 transitions, as in 10.5;
- 2 each for the robot, spider and swing, which postdate the target.

With the other speeds that verify, there are 315 files. Building them:
- **Difficulty is measured:** the easiest band (§14.3) whose floor the pattern's
  tightest window meets. Most come out 1-2. The stairs, saw and zigzags reach 4-7.
- **The exit is the state the pattern actually leaves.**
- **Frame-perfect patterns are refused at every speed** (a window of one tick).
- **15 speed variants were refused:** 7 at 0.5x, where jumps are short (the triple
  spike, gap and pad pits cannot be cleared, or features meet); others because their
  exit changed (the ship corridor at 2x, the ball yellow pad at 2x-4x); and 3 as
  frame-perfect.

**Re-verification (10.3), in two layers in `tests/test_patterns.py`:**
- every run checks that each seed was verified with the current constants file (a
  hash of it, `constants_version`). A constants change fails the suite until the
  build script has re-verified the library (about 7 minutes);
- every run re-verifies one pattern per mode. All 315 re-verify with
  `GD_FULL_PATTERNS=1`.

**The tools.**
- **`search_patterns`** ranks query words in tags first, then whole words of the id
  and name, then parts of words ("triple" must not rank the triplet rhythm above the
  triple spike). It filters by mode (entry or exit), speed, difficulty and tags.
- **`place_pattern`** becomes `place_grid` arguments, in mode `add`, with `verify`
  filled in from the pattern's entry (mode, speed, row, gravity, mini, band floor). So
  it is placed, capped, undone and verified exactly as a grid the model wrote.
  `place_grid`'s `verify` accepts `gravity`, `mini` and `band_floor` for this.
- **`extract_pattern`** reads the region with `render_grid` and refuses extras or
  overlaps. It takes the entry state from verifying the level up to the region, and
  saves to `<data_dir>/patterns/` only if the region plays alone from there.

**A solver fix found by the library.** `swing.floor-spikes` would not verify from the
floor. From a standstill the swing gathers speed slowly (0.086 a tick), so for several
ticks after a flip it shared a coarse search cell with swings that flipped a tick or two
later. The tie kept the later flip, so the rising branch was dropped every tick. The
swing now uses the cube's fine search key.

**The eval, `patterns-20s`.** A 20-second 1x cube section (about 208 columns) from
patterns, with a mix of spikes, steps and an orb or pad. The hard checks are the usual
build ones. Soft: at least one search, five placements and eight hazards, and nothing
frame-perfect.

**Baseline (2026-11-27, `evals/BASELINE.md`):** 3 of 3 seeds pass every hard and soft
assertion with deepseek-flash, in 695k tokens.
- Each seed searched the library, placed 7-15 patterns and verified the whole section
  once, which passed first time.
- The sections are sparse (0.33-0.52 inputs a second): in the normal band, but a denser
  case would be worth adding.

**M6 is done:** every seed pattern verifies at each committed speed, and the eval passes
its hard checks in 3/3 seeds.

---

# 11. Style profiles and decoration

## 11.1 Style profile (LOCKED schema v1)

Extracted from a region the user points at, by statistics over the snapshot:

```json
{
  "schema": 1,
  "source_region": { "x_range": [0, 3000] },
  "palette": {
    "channels": [ { "id": 1, "rgb": [20, 0, 60], "usage": "block_base" },
                  { "id": 2, "rgb": [255, 0, 180], "usage": "outline" } ],
    "background": [10, 0, 30], "ground": [20, 0, 60]
  },
  "solids": { "block_ids": [ { "id": 1, "share": 0.8 } ], "color_1": 1, "color_2": 2 },
  "deco_rules": [
    {
      "relation": "edge_top",
      "ids": [ { "id": 1717, "share": 0.6 }, { "id": 1718, "share": 0.4 } ],
      "density": 0.9,
      "z_layer": "t1", "color_1": 2,
      "rotation_jitter": 0, "scale": [1, 1]
    }
  ],
  "glow": { "enabled": true, "ids": [ ] },
  "background_fill": { "ids": [ ], "density_per_100_cells": 1.2, "z_layer": "b2" }
}
```

### 11.1.1 Relations (LOCKED)

Each deco object in the source region is classified by its relation to the nearest solid,
in order of precedence:

| Relation | Rule |
| --- | --- |
| `inside` | centre within a solid cell |
| `edge_top` / `edge_bottom` / `edge_left` / `edge_right` | centre within ½ cell of an *exposed* solid face of that side |
| `corner` | within ½ cell of an exposed convex corner |
| `on_hazard` | within ½ cell of a hazard |
| `near_solid` | within 3 cells of a solid |
| `free` | everything else |

`density` = the number of deco objects with that relation ÷ the number of candidate sites with
that relation (exposed faces, corners...) in the source region.

## 11.2 Extraction tool

`extract_style { x_range, y_range?, name }` → profile, saved into the plan's `styles` under
`name`. Its summary is returned for the model to describe to the user.

## 11.3 Decorators (LOCKED set v1)

Each decorator is a pure function `(model, region, profile, params, rng) → [ObjectSpec]`:

| Decorator | Places | Driven by |
| --- | --- | --- |
| `recolor_solids` | modifies existing solids' colour channels to the profile | `solids.color_*` |
| `edges` | objects on exposed faces and corners | `deco_rules` with `edge_*`/`corner` |
| `fill` | objects inside solid regions | `inside` rules |
| `hazard_accent` | objects around hazards | `on_hazard` rules |
| `near` | scatter near solids | `near_solid` rules |
| `background` | large background objects in empty space | `background_fill` |
| `glow` | glow objects along outlines | `glow` |

- `rng` is seeded (`seed` param, DEFAULT derived from the region), so the same call gives the
  same result and a re-roll is just a new seed.
- `density_scale` (DEFAULT 1.0) scales every rule's density.
- `recolor_solids` is the one decorator that modifies gameplay objects. It changes **only**
  colour channels, and the invariant (§11.6) allows exactly that.

## 11.4 Tool: `decorate`

```json
{ "x_range": [6700, 9960], "style": "main",
  "decorators": ["recolor_solids", "edges", "fill", "background"],
  "density_scale": 1.0, "seed": 17, "preview": false, "clear_existing_deco": false }
```

- `preview: true` → counts per decorator and a schematic image (§13). Nothing is changed.
- `clear_existing_deco: true` first deletes deco-role objects in the region. The model must
  have the user's agreement for this. The tool description says so, and the result reports
  how many were removed.
- Object caps apply (`SPEC.md` §6.1.4). A decorate call that would exceed the per-turn cap
  errors before creating anything and reports the count, so the model can lower density or
  split the region across turns.

## 11.5 Ids

Decorators use only ids that appear in the profile, and therefore in the user's own level.
The one exception is the `glow` and `background` defaults, which come from a curated table in
`decorate.py` checked against `roles.json`.

## 11.6 The gameplay invariant (LOCKED)

Before and after every `decorate` call, inside the same tool call:

1. Take the gameplay object set of the region: `(uid, type_id, x, y, rotation, scale, flip)`
   for every non-deco, non-trigger object.
2. After the decorator writes, re-read the snapshot. The set must be identical, apart from
   `color_*` changes made by `recolor_solids`.
3. Check every new object's role is `deco`.
4. If the section had a verified route, re-run `verify_section`. Deco cannot change physics,
   so this is a regression guard against role-table errors. A changed result is reported as
   an error and the tool's own creations are deleted.

## 11.7 As built (M8, 2026-11-29)

`design/style.py` (extraction) and `design/decorate.py` (the decorators) are pure. The
agent's `extract_style` and `decorate` tools gather the colour channels, the plan's styles
and the snapshot.

**Extraction.**
- The solid cells come from each solid's hitbox, cell by cell.
- An `edge_*` face is exposed when the neighbouring cell is not solid. The bottom of row
  0 is never exposed: it sits on the ground.
- `on_hazard` is within one cell of a hazard's centre.
- Each rule also records, beyond the locked fields:
  - `rotation`, the most common angle, with `rotation_jitter` the largest difference
    from it;
  - `offset`, the median offset from the site's anchor (a face's middle, a corner, a
    cell's centre or a hazard's centre), which `decorate` reproduces, so an outline sits
    where the source's did;
  - `count`.
- `free` objects become `background_fill`, with a density per 100 free cells.
- The palette lists the channels the solids and deco use, with their colours when the
  level set them, and the background and ground.
- Glow is the curated light squares (211, 251, 259 and 266) found in the region. The
  role table has no frame named glow.

**The decorators.**
- Each site of a rule's relation gets an object with probability `density x
  density_scale`. The id is drawn by share, from a `random.Random(seed)`; the default
  seed comes from the region.
- Only ids whose role is deco are ever placed, so a profile naming a block or a spike
  places nothing of it.
- A spot already holding the same id is skipped, so decorating twice does not stack.
- `background` and `glow` fall back to the curated table: the clouds (48, 49, 129, 130)
  and the light squares, when the profile has none. By default `glow` runs only when
  the style used glow, so "decorate like this" adds nothing the source lacked.

**The tool's invariant check (11.6)**, inside the call:
1. it takes the gameplay signature `(type, x, y, rotation, scale, flip)` of every
   non-deco, non-trigger object of the region, and verifies the section;
2. it writes;
3. it re-reads the level and checks the signature is unchanged, every created object is
   deco, and a section that verified has the same route ticks.

A breach deletes this call's creations and errors. The object cap is checked before
anything is written. `preview` attaches a schematic of the region with the planned deco.

**`STYLE_DRIFT` (14.2) is now checked**, against the style the plan section names. It is
info: a solid whose block id, or colour channel, the style's palette does not use. An
unset base channel counts as the default object channel (1004). Otherwise a block left
uncoloured never drifted, and the decorate eval passed without recolouring.

**The property test** (`tests/test_decorate.py`) runs 1000 randomised decorate runs.
- **Inputs:** a random level of blocks, spikes and deco, and a random profile that also
  names non-deco ids, to exercise the filter. A random region, decorator set, density and
  seed.
- **Each run checks:** the gameplay signature is unchanged; every creation is deco and
  inside the region; recolours touch only solids' colour channels.
- **Every 50th run** also re-verifies: same result, same route ticks.
- It takes about 5 seconds. A separate test feeds `decorate` a decorator that slips in a
  spike: the call catches it, deletes its creations and errors.

**The eval, `decorate-like-first`.** The fixture `styled-two-parts-1x` has columns 10-30
dressed (an outline on every top, some inner squares, clouds, channels 3 and 4) and
columns 40-70 bare. The hard checks, with new harness metrics:
- `gameplay_unchanged`: every fixture gameplay object still there and unmoved, and no
  new one;
- `style_drift` 0 against the style the run saved;
- `critique_errors` 0.

A scripted run (extract, then decorate) passes them. The bare part alone has 41 drift
findings, so recolouring is required.

**`cols`.** `extract_style`, `decorate` and `critique` take inclusive grid columns as well
as `x_range`, as `render_grid` does. The first live run passed 1 of 3: two seeds read
"column 40 to column 70" as x 1200-2100, but column 70 spans 2100-2130, so its two blocks
were left uncoloured.

**Baseline (2026-11-29, `evals/BASELINE.md`):** with `cols`, 3 of 3 seeds pass every
assertion with deepseek-flash, in 626k tokens. Each extracted, previewed and decorated
with `cols`, and created 32 deco objects with the gameplay untouched.

**M8 is done:** the invariant holds across 1000 randomised decorate runs, and the eval's
output is free of `STYLE_DRIFT` with no new errors, in 3/3 seeds.

---

# 12. Effects (trigger macros)

## 12.1 Mechanism (LOCKED)

A macro is a declarative recipe that compiles to **save strings** for one or more trigger
objects. Keys come from `properties.json` by name, never by literal number in the macro
table. Each macro has a fixture test: compiling a known input must reproduce a save string
recorded from a hand-made trigger in the real game (captured with `get_save_properties`).

The compiled strings are created through `create_objects_from_strings` (§19), inside the
turn's transaction.

## 12.2 Placement conventions (DEFAULT)

- A trigger fires when the player passes its `x` (not spawn or touch triggered, unless the
  macro says otherwise). Its `x` is the activation `x` of the requested time, from the timeline.
- `y`: triggers go in a **trigger lane** starting at row `plan.trigger_lane_row` (DEFAULT 20),
  stacked upwards when several share an `x` (one row per trigger), so they never overlap
  gameplay and are easy for the user to find.
- `editor_layer`: `plan.trigger_editor_layer` (DEFAULT: the current editor layer).

## 12.3 Ids

Groups, colour channels and item ids come from the game's own allocators
(`getNextFreeGroupID` etc., `SPEC.md` §6.1.6) through `allocate_ids { kind, count }`. The
sidecar never picks a free id by counting itself.

## 12.4 Macro set v1

| Macro | Params | Compiles to |
| --- | --- | --- |
| `color_change` | channel, rgb, at (ms or x or beat), duration_ms, blending? | 1 colour trigger |
| `color_pulse` | channel, rgb, at[], fade_in, hold, fade_out | 1 pulse trigger per `at` |
| `pulse_on_beats` | channel, rgb, x_range, every (beats), strength | pulse triggers on beat-grid positions |
| `move_group` | group, dx, dy (cells), at, duration_ms, easing, easing_rate | 1 move trigger |
| `move_loop` | group, dx, dy, period_beats, x_range, easing | alternating move triggers |
| `alpha_fade` | group, to_opacity, at, duration_ms | 1 alpha trigger |
| `toggle_group` | group, on/off, at | 1 toggle trigger |
| `shake` | strength, interval, at, duration_ms | 1 shake trigger |
| `assign_group` | uids, group? (allocated if absent) | modifies objects' `groups` (not a trigger) |

`at` accepts `{ "ms": … }`, `{ "x": … }`, or `{ "beat": [bar, beat, sub] }` (resolved through
the beat grid).

Gameplay-affecting triggers (`move_group` / `toggle_group` / `alpha_fade` on groups that
contain solids or hazards) mark the affected x-span `unverifiable` in the simulator (§6.11).
The tool result says so.

## 12.5 Tools

- `list_effects {}` → macro names, params, descriptions.
- `add_effect { macro, params, preview? }` → created trigger uids, the allocated ids, and the
  trigger-lane positions.
- `list_effects_in_range { x_range }` → triggers in the range, decoded through the macro
  table where they match a macro shape (otherwise described raw via `properties.json` names).

## 12.6 As built (M9, 2026-12-06)

- `design/effects.py` holds the macros; the agent's `add_effect` allocates, places and
  creates. `color_pulse` takes `channel` or `group`; `pulse_on_beats` does too, and its
  `strength` (0-1, default 0.5) is how much of the gap to the next pulse the fade-out
  fills. `move_loop` alternates legs of half a period on the beat grid, in whole periods
  so the group ends where it started. `assign_group` modifies `groups` through
  `modify_objects`, allocating with `allocate_ids` when no group is given.
- `at` `{ms}` is level time (from the level start), not song time; `{beat}` is song time
  through the plan's music, with an optional `subdivision` (default 2) for `sub`.
- **Fixtures** (`sidecar/tests/fixtures/effects/`, captured with
  `scripts/capture_effects.py`): eight triggers made by hand, one per trigger shape. All
  eight now compile exactly (`compare_save`, both ways, ignoring y and editor layers).
  The capture found what the bindings do not say:
  - every trigger the editor makes carries key 36 = 1 (unannotated; named `isTrigger`
    here) and `mainColorKeyIndex` (155) = 1;
  - a colour trigger always writes `opacity` (35) = 1, and a pulse `legacyHSV` (210) = 1;
  - a pulse keeps its target **channel** in `targetGroupID` (51), not `targetColor`
    (23); `pulseTargetType` (52) = 1 marks a group;
  - move offsets are 30 per cell in the save string (the editor shows 10 per cell);
  - colour R, G, B are keys 7, 8, 9, which the bindings do not annotate.
- **Gameplay-affecting triggers:** the simulator reads them from the level as well
  (`sim.world.triggered_gameplay`): a move, alpha, toggle, rotate, follow or scale trigger
  whose target group holds gameplay objects marks itself and those objects unsupported,
  so any span holding either verifies `unverifiable`. `add_effect` lists the span.
- **In game (2026-12-06):** 100 colour triggers created from strings and reverted with one
  revert (S-L8), and a 16-bar `pulse_on_beats` (64 pulses) likewise. `allocate_ids`
  returns the game's free ids and honours `exclude`.

---

# 13. Schematic renderer

## 13.1 Purpose

Screenshots show what the player sees, which is often too busy to judge structure, and they
need the game. The schematic shows **structure**, works headless (evals, previews), and can
draw what no screenshot can: the route, the timing windows, the beats, the sections.

## 13.2 Tool: `render_schematic` (LOCKED behaviour)

```json
{ "x_range": [3600, 6000], "y_range": null,
  "layers": ["gameplay", "deco"],
  "overlays": ["grid", "route", "windows", "beats", "sections", "camera"],
  "px_per_cell": 12 }
```

- Output: a PNG written to the sidecar's temp directory, attached through the same mechanism
  as `capture_screenshot` (`SPEC.md` §7.5.6, images ride on a user message, queue drained).
  The size limit is checked by the same `capture.py` rules.
- Drawing: solids are filled rectangles in their channel colour (or role colour when
  `color_mode: "role"`), hazards red triangles or circles drawn as hitboxes, orbs and pads
  coloured circles, portals tall outlined bars labelled with their mode or speed, deco at 40%
  alpha, triggers as small ticks in a strip at the top.
- Overlays: `route` (the solver trace as a polyline, presses as dots), `windows` (bars under
  each press, width = window), `beats` (vertical lines: bars solid, beats dashed), `sections`
  (plan sections shaded and labelled), `camera` (the player's visible rectangle at selected
  presses, for blind-jump review).
- **As built (M1):** only the `grid` overlay draws; the others return a note naming the
  milestone that brings them. M2 added `route` and `windows`, M4 `beats` and `sections`
  (9.6); `camera` still returns a note. A hazard is drawn as its sprite outline (faint) with its
  hitbox solid inside, because a spike's deadly area is a fraction of its art.
- Max image size 1600×600 px. Wider ranges reduce `px_per_cell` automatically, with a floor
  of 4. Below that the call errors and asks for a narrower range.

---

# 14. Critique and metrics

## 14.1 Tool: `critique`

```json
{ "x_range": [6700, 9960], "section_id": "s3", "checks": "all", "image": true }
```

Runs, against the snapshot and the plan section (if any): verification, the metrics below,
and an optional schematic with violations marked. Result:

```json
{
  "section": "s3",
  "verdict": "needs_fix",
  "metrics": { "playable": "possible", "min_window_ms": 12.5, "p10_window_ms": 29.1,
               "inputs_per_second": 3.1, "beat_alignment": 0.62,
               "hazard_contrast_min": 1.4, "occluded_hazards": 2, "blind_inputs": 0,
               "empty_stretches": 0 },
  "targets": { "min_window_ms": [25, null], "inputs_per_second": [1.5, 3.5],
               "beat_alignment": [0.75, null] },
  "violations": [
    { "code": "TIGHT_WINDOW", "severity": "error", "x": 7710, "uids": [5120],
      "detail": "Press at x=7710 has a 12.5 ms window; difficulty 5 requires ≥ 25 ms." }
  ]
}
```

`verdict ∈ {ok, needs_fix, unverifiable}`: `needs_fix` if any `error` violation.

## 14.2 Metrics and violation codes (LOCKED definitions, DEFAULT thresholds)

| Code | Severity | Definition |
| --- | --- | --- |
| `IMPOSSIBLE` | error | solver result `impossible` |
| `UNVERIFIABLE` | warn | any unverifiable span (listed) |
| `FRAME_PERFECT` | error | any window ≤ 1 tick |
| `TIGHT_WINDOW` | error | window below the difficulty band minimum |
| `TOO_DENSE` / `TOO_SPARSE` | warn | inputs/s outside the difficulty band |
| `OFF_BEAT` | warn | a route press more than `beat_tolerance_ms` (DEFAULT 35) from the nearest beat subdivision, when the plan has music |
| `LOW_ALIGNMENT` | warn | beat alignment fraction below band |
| `OCCLUDED_HAZARD` | error | > 30% of a hazard's hitbox area covered by deco on a higher z with opacity ≥ 0.5 |
| `LOW_CONTRAST` | warn | contrast ratio between a hazard's colour and the background colour at its x below 2.0 (WCAG relative luminance formula; static colours only in v1, colour triggers ignored and reported) |
| `BLIND_INPUT` | error | the landing point of a press (where the player is next grounded or next presses) is outside the camera's view at press time |
| `INVISIBLE_GAMEPLAY` | error | a gameplay object with opacity 0, or on a hidden group at that x |
| `EMPTY_STRETCH` | warn | > 2 s with no inputs and no deco (only when the section's deco status is `built`) |
| `STYLE_DRIFT` | info | solid ids or palette outside the section's style profile |
| `MISSING_TRANSITION` | warn | mode/speed in the plan section differs from the simulated state at section start |

Camera model for `BLIND_INPUT` (DEFAULT): the player sits at a fixed screen x fraction, and the
visible width at gameplay zoom comes from calibration (`camera.player_screen_x`,
`camera.visible_width_units`), measured in replay by S-L3. Until they are measured this check
reports `UNVERIFIABLE`.

**Measured (2026-12-06, `scripts/probe_camera_catalog.py`):** `run_replay` samples now carry
the view rectangle (`view_x1..view_y2`) and the result the window size in points.
- **Horizontally:** the player sits 181 units from the left edge, 0.3535 of a 512-unit
  view in a 512 x 320-point (16:10) window. That leaves 331 units, about 11 blocks, ahead.
  It is the same at every speed from 0.5x to 4x, after a jump, up a climb and in the
  ship.
- **Vertically:** the view is 320 units high. On flat ground it shows y -90 to 230. It
  follows the player up a climb, and in the ship it holds the portal's band (-10 to 310).
- **Window shape:** the width depends on the window's aspect, since the height is always
  320 points (569 units at 16:9, 427 at 4:3). The check uses the measured 16:10 width.
  This is narrower than 16:9, the common case.

## 14.4 As built (M7, 2026-11-28)

`design/critique.py` is pure: the snapshot, the plan section, the colour channels and the
song in, the 14.1 result out. The agent's `critique` tool gathers them:
- it resolves `section_id` to the plan section and its range;
- it reads the background's channel (1000) and each hazard's (its base channel, or 1004);
- it gets the plan's music and the timeline.

`image` attaches a schematic with the new `violations` overlay: a line at each one, red
for an error, amber for a warning, labelled with its code. `counts` gives every code's
total; at most 8 of each are listed. `not_checked` names each code it could not check,
and why.

**The codes:**
- **From verification:** `IMPOSSIBLE` (at the furthest x, with the objects that killed),
  `UNVERIFIABLE` (unverifiable or inconclusive; the verdict is then `unverifiable`
  unless there is an error).
- **Against the band:** `FRAME_PERFECT`, `TIGHT_WINDOW`, `TOO_DENSE` and `TOO_SPARSE`
  (`bands.py`). The difficulty comes from the args, then the plan section. Without one,
  `FRAME_PERFECT` is still checked: it is a flaw at any difficulty.
- **From the song, when the plan has a bpm:** `OFF_BEAT` (a press window's centre more
  than `beat_tolerance_ms` from the nearest half beat) and `LOW_ALIGNMENT` (under 75%,
  the `beat_alignment` metric of §8).
- **`OCCLUDED_HAZARD`:** a hazard's hitbox is sampled 8 x 8, and an error is raised when
  more than 30% is covered by the sprite boxes of deco drawn in front of it.
  - Draw order is the layer, b5 to t4, then the z order. A default layer takes the role
    table's `default_z_layer` (a spike is t1).
  - **v1 limit:** the mod's `get_color_channel` reports colour only, not opacity, so
    deco counts as opaque.
- **`LOW_CONTRAST`:** the WCAG ratio of a hazard's channel to the background's, under 2.
  - Only channels the level set are judged. One it never set shows the game's default,
    which is not measured, and with every unset channel taken as white every spike was
    flagged.
  - Colour triggers are ignored and reported.
- **`INVISIBLE_GAMEPLAY`:** a gameplay object with Hide on (save key 135), or in a group
  whose last toggle trigger (1049) before its x switches it off.
  - Spawned and touch toggles are not followed, and are reported.
  - **v1 limit:** opacity 0 is not read (as above).
- **`EMPTY_STRETCH`:** only when the plan section's deco is `built`. Gaps over 2 s
  between inputs and deco objects.
- **`MISSING_TRANSITION`:** the plan section's mode, speed, gravity or mini against the
  state the level reaches the section in (verified from the level start).
- **`BLIND_INPUT`** (since 2026-12-06): each route press carries `lands_x`, where the
  player is next grounded or next presses. The check raises an error when that point is
  more than `(1 - player_screen_x) * visible_width_units` (331 units) past the press.
  Without calibrated camera constants it is listed in `not_checked` instead.
- **Not checked:** `STYLE_DRIFT` (style profiles are M8).

`tests/test_critique.py` has a fixture that triggers each code and one that does not, and
tests the unchecked codes for their `not_checked` entries.

**Follow-up:** make the mod report a colour channel's opacity, so `OCCLUDED_HAZARD` and
`INVISIBLE_GAMEPLAY` can use it.

**The eval, `fix-four-violations`.** Its fixture (`four-violations-1x`) seeds four
errors:
- a spike under deco drawn in front of it;
- a frame-perfect yellow-orb pit;
- a hidden spike;
- a wall four blocks high.

The wall's `IMPOSSIBLE` hides the frame-perfect pit, which shows only once the wall is
fixed, so the section must be critiqued again after fixing. The eval harness's new
`critique_errors` metric is the critique the section ends with. The hard checks are
`playable` possible and `critique_errors` 0.

**Baseline (2026-11-28, `evals/BASELINE.md`):** 3 of 3 seeds clear every error with
deepseek-flash, in 2.38M tokens. Each seed critiqued three times, unhid the spike rather
than deleting it, and moved the deco behind the spike.

**M7 is done:** every code has a triggering and a non-triggering fixture, and the eval
clears all errors in 3/3 seeds (the bar is 2/3).

## 14.3 Difficulty bands

`kb:difficulty-scale` defines, for difficulty 1–10, the target `min_window_ms`,
`p10_window_ms`, and `inputs_per_second` ranges per mode. The initial values are authored by
us and marked provisional. They are tuned against levels the user rates in the eval suite
(§15.5). The table is data (`data/difficulty_bands.json`), not code.

**As built (M5, 2026-11-22).** `design/bands.py` reads the table.
- **Scale:** GD's stars: 1 auto, 2 easy, 3 normal, 4-5 hard, 6-7 harder, 8-9 insane,
  10 demon. The words map to 2, 3, 4, 6, 8 and 10 ("medium" to 3).
- **Shape:** one base row per difficulty (`min_window_ms` floor, `p10_window_ms` floor,
  `inputs_per_second` range) and a factor pair per mode. A mode's window floors are the
  base ones times its `window` factor (ship 0.85), and its density ceiling the base one
  times its `density` factor (ship 2, wave 3, ufo 1.5, ball 1.3). The density floor is not
  scaled, and is low: a calm stretch is not a flaw. Robot, spider and swing factors are
  guesses until Sim-3.
- **Agreement with the evals:** the floors were set so that a section inside its band
  passes the soft ranges the eval cases already used: easy ≥ 40 ms, medium 25-100,
  hard 12-60.
- **`verify_section { difficulty }`** (a number or a word) adds `targets`,
  `violations` and `in_band`:
  - every press and release is held to the floor of the mode it is in, so a route item
    now carries `mode`;
  - density is judged against the modes' bands weighted by time
    (`difficulty.modes`);
  - codes are 14.2's: `FRAME_PERFECT` (≤ one tick), `TIGHT_WINDOW`, `TOO_DENSE`,
    `TOO_SPARSE`, at most 8 listed per code;
  - `in_band` is false on an error and only then. The p10 target is reported but not
    judged: with fewer than ten inputs it is the tightest window again, and an
    out-of-band result with nothing listed to fix misled.
- **Sections measured alone:** from the level start, `min_window_ms`, `p10_window_ms`
  and `inputs_per_second` are now measured over the presses inside `x_range` and the
  time from its start. Before, the whole route from the level start was measured, so an
  easy approach diluted a hard section's density and an approach's tight press stood
  for the section's.
- **First check** on the mode evals' sections: ship-corridor, ship-insert and
  fix-ship-wall are in band at "medium". wave-easy is in band at "easy", with
  `TOO_DENSE` (5.7 inputs/s against 3.7): its forgiving route corrects often.

---

# 15. Evaluation harness

## 15.1 Purpose

Without measurement, every prompt and tool change is a guess. The harness runs the real
agent loop on fixed tasks, headless, and scores the results with the same metrics as §14.

## 15.2 Fake editor (LOCKED)

`evals/fake_editor.py` implements `EditorLink` (`agent.py`) in memory:

- Supports every request the agent uses: state, query, summarize, create/modify/delete,
  selection, transactions (with revert), colour channels, level settings,
  `get_level_objects`, `describe_object_types` (from `roles.json`),
  `create_objects_from_strings`, `allocate_ids`, `get_level_music` (from the fixture),
  `get_camera`/`set_camera` (a simple model).
- `capture_screenshot` is answered with a schematic render (§13). The result says it is a
  schematic, so a model is not misled about what it is looking at.
- `run_replay` is answered by the simulator, and the result says so.
- Validates every request and response against `protocol/v1` schemas, so the fake cannot
  drift from the protocol.
- Save strings are produced by the fake with the same encoder as `effects.py`, round-tripped
  through `save_properties.py`.

The fake editor also replaces ad-hoc fakes in `test_tool_loop.py` over time.

## 15.3 Level fixtures

`evals/fixtures/levels/<name>.json`: `{ settings, objects: [save strings], music, plan? }`.
Fixtures come from the user's own levels via a dev script that calls `get_level_objects` and
`get_level_settings`, or are built synthetically by test code. They are committed only with
the level author's consent.

## 15.4 Cases

`evals/cases/<id>.yaml`:

```yaml
id: cube-section-from-empty
fixture: empty-1x
plan: plans/empty-128bpm.json
prompt: >
  Build the first 15 seconds as an easy cube section on the beat.
budget: { max_tool_rounds: 40, max_turns: 1 }
assert:
  hard:
    - playable: possible
    - violations_max: { severity: error, count: 0 }
  soft:
    - beat_alignment: { min: 0.75 }
    - inputs_per_second: { between: [1.0, 2.5] }
    - objects_created: { between: [20, 400] }
judge: false
```

Initial suite (M3): 12 cases across cube building, fixing an impossible section, adding a
portal transition, extending a pattern, recolouring, decorating (once M8 lands), effects
(once M9 lands). Each milestone adds cases for what it enables.

## 15.5 Runner and report

- `uv run python -m evals.runner --provider anthropic --model … --cases all --seeds 3`
- Every case is run `seeds` times (provider temperature as configured). Scores are
  pass rates per assertion and medians per metric.
- The report is JSON plus a static HTML page with schematics per run, written to
  `evals/out/<timestamp>/`. `evals/out` is gitignored.
- Cost guard: `--max-cost-usd`, estimated from token usage, stops the run when exceeded.
- `--provider scripted` runs the harness in CI with recorded transcripts, to test the
  harness itself, not the model.

**As built (M3, 2026-11-15).** Differences from the above:

- Cases are TOML (`evals/cases/<id>.toml`, read with the standard library), not YAML.
  A case has `prompt` or `prompts` (one per turn), an optional `section = [x0, x1]` that
  `playable` and the difficulty metrics are measured over, and `assert.hard` /
  `assert.soft` tables. A plain value must be equal; `{min}`, `{max}` or `{between}` bound
  a number; `created_roles.<role>` and `tools_used.<tool>` reach into counts. A metric the
  run could not measure fails as `n/a`. Every case that asserts `playable` also asserts
  `edited = true`, because an empty level is already playable.
- Metrics now: status, rounds, tokens, time, tool calls and errors, screenshots, objects
  created / deleted / moved and created roles, `verified_after_last_edit` (R4: a
  `verify_section`, `playtest_verify` or `place_grid` with `verify` at or after the last
  edit), colours set, and from verifying the section: `playable`, `min_window_ms`,
  `inputs_per_second`, `frame_perfect`. Beat alignment and violations wait for M4 and M7.
- Fixtures are JSON objects as `{id, x, y, ...named properties}`, written by
  `scripts/make_eval_fixtures.py`: an empty level, an impossible wall, a repeating
  pattern, M2 slots 2 and 12 moved to the level start, and the tricky columns.
- The fake editor answers `capture_screenshot` with a schematic of the camera's view; the
  tool result says it is a schematic, not the game's graphics.
- `--replay <folder>` plays recorded turns instead of a model (`evals/recordings/`, also
  written by `--record-to`); the test suite replays two of them, which is the CI check of
  the harness. There is no cost guard in dollars, since the harness does not know the
  provider's prices: `--max-total-tokens` stops starting new runs past a token count.
- Each run writes `transcript.json` and `section.png`; the report is `report.json`,
  `report.html` and `summary.md` (scores only, the form `evals/BASELINE.md` takes).

## 15.6 LLM judge (optional, DEFAULT off)

A case may set `judge: true`. A separate model call scores the final schematic against a
rubric from `kb:judge-rubric` (1–5 per criterion, with reasons). Judge scores are reported
**separately** from hard metrics and never gate a pass.

---

# 16. Knowledge base and prompt restructuring

## 16.1 Knowledge base (LOCKED format)

`data/knowledge/<id>.md`:

```markdown
---
id: difficulty-scale
title: Difficulty scale and timing bands
tags: [difficulty, timing, design]
sources:
  - "RobTop, GD Editor guide (robtopgames.com/files/GDEditor.pdf), section …"
  - "Authored from calibration data, 2026-11"
---
Body in our own words. Summaries, not copies.
```

- `search_knowledge { query, tags?, limit? }` → ranked chunks (BM25 over heading-split
  chunks, implemented in `knowledge.py`, no embeddings dependency), each with `id`, `title`,
  chunk text, and `sources`.
- `read_knowledge { id }` → the full entry.
- Content is authored, never bulk-copied (BACKLOG #11). Each entry cites its sources.

Initial entries (M10): `difficulty-scale`, `gamemode-basics`, `readability`, `sync-basics`,
`section-structure` (intro, build, drop, outro), `transitions`, `decoration-layers`,
`colour-and-contrast`, `triggers-overview`, `judge-rubric`, plus the tool guides below.

## 16.2 Prompt restructuring (LOCKED)

The system prompt is currently ~4k tokens of tool guidance. It is split as follows:

- **Core prompt** (≤ 2.5k tokens): role, hard rules (P1, no invented ids, no false claims,
  untrusted content), coordinates and GridText summary, the build workflow (§17), and
  "consult `search_knowledge` for details".
- **Tool guides** move to the KB as `guide-*` entries (`guide-colours`, `guide-save-properties`,
  `guide-camera-and-capture`, `guide-level-settings`). Tool descriptions keep the one-line
  essentials.
- **Plan block** appended when a plan exists (§9.5).

The existing test that ties the prompt to `tools.py` constants is kept and extended to the
GridText legend.

## 16.3 As built (M10, 2026-12-06)

**Where.** Entries are in `sidecar/src/gd_ai_assistant/data/knowledge/` (package data,
beside the role and band tables), not a top-level `data/`. 20 entries: the ten design
entries of 16.1, the four guides of 16.2, and six more guides for the design tools
(`guide-gridtext`, `guide-verification`, `guide-patterns`, `guide-decoration`,
`guide-effects`, `guide-plan-and-music`), which carry what the old prompt said about them.

**Format.** As 16.1. The front matter is read by a small parser (no YAML dependency):
`key: value`, `[a, b]` lists, and indented `- "..."` items. The id must match the file name.

**Search.** BM25 (k1 1.2, b 0.75) over chunks split at `##` headings; the text before the
first heading is a chunk under the entry's title. Every chunk is also indexed with its
entry's title and tags. Words are lowercased, stop words dropped and lightly stemmed
(plurals, -ing, -ed, a final e; `color` and `colour` meet); snake_case names are indexed
whole and split. `search_knowledge` returns up to 10 chunks (default 5) with id, title,
section, text and sources; with nothing found, it lists the ids. Words that match nothing
are reported as `unmatched_words`. Both tools are local and always offered.

**The core prompt** is 5.8k characters, about 1.5k tokens (the test counts three characters
a token, so the 2.5k budget fails at 7.5k characters). It keeps the role, the hard rules,
the knowledge pointer (it names every guide), coordinates, the named properties, the full
GridText character list, the four verification results, the build workflow of 17.1 and the
working method. Everything else moved to the guides.

**Tests** tie the prompt to the code: the settable properties and z-layers come from
`tools.py`; every built-in GridText character is listed, with orbs, pads and portals named;
`guide-gridtext` lists the custom-legend characters; every knowledge id the prompt names
exists and every guide is named; every tool named in the prompt or in an entry exists; the
`difficulty-scale` table matches `difficulty_bands.json`.

**Facts checked while writing.** The cube's jump at 1x on flat ground, simulated with the
measured physics, is about 135 units long (4.5 blocks, 104 ticks) and 64 high (2 blocks);
`gamemode-basics` says so.

**The eval** (`evals/BASELINE.md`, run `m10-prompt`): the twelve M3 cases pass every hard
assertion, as at M3, with one soft failure (M3: two) and 17% fewer tokens (4.12M against
4.96M). The model used the knowledge base in 6 of 12 cases; its one fruitless search
(which system channel is the ground) led to adding the system channel ids to `guide-colours`. The run showed models writing a star
number as `target_difficulty`; the plan now converts it (and a word given as a section's
`difficulty`), and `update_level_plan`'s description says which field wants which.

---

# 17. Agent workflow and turn structure

## 17.1 The build workflow (prompted, LOCKED shape)

1. **Concept and plan.** On a build request with no plan, the model agrees a concept, music
   (BPM, offset) and a section list with the user, writes them to the plan, and stops. It
   builds nothing in this turn unless the user asked it to proceed directly.
2. **Per section, one turn each** (LD16):
   1. `get_level_plan`, `beat_grid` for the section.
   2. Gameplay: `search_patterns` / `place_pattern` and `place_grid`, with `verify`.
   3. `verify_section`. Fix until `possible` and inside the difficulty band, or stop and
      report why.
   4. Mark the section `gameplay: verified` in the plan, with the exit state.
3. **Decoration pass** per section (separate turns): `extract_style` (once), `decorate`
   with preview, then apply, then `critique`.
4. **Effects pass**: `add_effect` against the beat grid, then `critique`.
5. **Review**: `critique` across the whole level. Fix errors and report warnings.

The user can enter at any step ("decorate this part like the start", "fix the ship section",
"make this harder"). Each step works without the earlier ones, falling back to sensible
defaults: with no plan, `verify_section` infers mode and speed from the snapshot.

## 17.2 Turn limits

- Build turns are bounded by the existing `max_tool_rounds` (40) and `turn_timeout_s`
  (300). Local tools (sim, grid, render) do not count against `request_timeout_s`. They have
  their own budgets (§6.8.4).
- The per-turn object cap (`max_objects_per_turn`, DEFAULT 5000) is unchanged. `decorate`
  and `place_grid` count their creations against it.

## 17.3 Auto-continue (DEFAULT off)

Sidecar setting `auto_continue_sections` (DEFAULT 0). When it is N > 0 and a turn ends with
the plan showing a next `todo` section in the same pass, the sidecar starts a new turn by
itself with a synthetic user message (`[auto] continue with section sN`), up to N times. Each
auto turn is its own transaction and its own undo step. Any user message or panel interaction
stops the chain. The panel shows the chain state, which needs a small protocol addition:
`turn_started.auto: true`.

## 17.4 Progress reporting

Every design tool reports progress the same way existing tools do (`_report_progress`). Long
local tools (solver, decorate) emit intermediate progress (`verify_section: 40% (x=5200)`)
through the existing `progress` event (`SPEC.md` §7.6).

---

# 18. Tool catalogue

Existing tools are unchanged unless listed. "Local" = sidecar only. "Mod" = needs a new mod
request.

| Tool | Kind | Mutates | Milestone | Section |
| --- | --- | --- | --- | --- |
| `render_grid` | local (snapshot) | no | M1 | §5.3 |
| `place_grid` | local → existing create/delete | yes | M1 | §5.4 |
| `render_schematic` | local | no | M1 | §13 |
| `verify_section` | local | no | M2 | §6.9 |
| `simulate_inputs` | local | no | M2 | §6.7 |
| `playtest_verify` | mod (`run_replay`) | no (playtest) | M2 | §7.3 |
| `get_level_plan` | local | no (plan only) | M4 | §9.4 |
| `update_level_plan` | local | plan only | M4 | §9.4 |
| `beat_grid` | local (+ `get_level_music`) | no | M4 | §8.3 |
| `get_level_music` | mod | no | M4 | §8.2 |
| `set_guidelines` | mod (S-L6) | level settings | M4 | §8.4 |
| `search_patterns` | local | no | M6 | §10.4 |
| `place_pattern` | local → `place_grid` | yes | M6 | §10.4 |
| `extract_pattern` | local | user library only | M6 | §10.4 |
| `critique` | local | no | M7 | §14 |
| `extract_style` | local | plan only | M8 | §11.2 |
| `decorate` | local → create/modify/delete | yes | M8 | §11.4 |
| `list_effects` | local | no | M9 | §12.5 |
| `add_effect` | local → `create_objects_from_strings`, `allocate_ids` | yes | M9 | §12.5 |
| `list_effects_in_range` | local | no | M9 | §12.5 |
| `search_knowledge` | local | no | M10 | §16 |
| `read_knowledge` | local | no | M10 | §16 |

Tool-count management: the provider receives all tools whose dependencies are available
(LD14). Tool descriptions stay short, and the details live in the KB.

All new mutating tools set `mutates_objects=True` in `tools.Tool` and implement
`object_count` from their arguments where possible. Where the count is only known after
expansion (`place_grid`, `decorate`, `add_effect`), the tool expands first, then checks the
cap against the expanded count **before** sending any mutation. This preserves the existing
"refuse before mutating" rule (`tools.Tool.object_count` docstring).

---

# 19. Protocol additions

All additive to v1 (LD14). Each gets a schema in `protocol/v1/editor.schema.json` and a
registry entry in `envelope.schema.json`.

| Request | Payload | Result | Section |
| --- | --- | --- | --- |
| `describe_object_types` | `{ offset?, limit? (≤500) }` | `{ entries: [RoleEntry], total, next_offset, denylisted: [id] }` | §4.2 |
| `get_level_objects` | `{ cursor?, limit? (≤2000) }` | `{ objects: [ { object_id, id, properties, save } ], revision, next_cursor, total }` | §4.3 |
| `create_objects_from_strings` | `{ objects: [ { save: string } ] }` (≤1000) | `{ created: [uid], count }` | §12 |
| `allocate_ids` | `{ kind: "group"\|"color"\|"item"\|"editor_layer", count (≤64), exclude?: [int] }` | `{ ids: [int] }` | §12.3 |
| `run_replay` | §7.2 | §7.2 | §7 |
| `get_level_music` | `{}` | §8.2 | §8 |
| `set_guidelines` | `{ guidelines: [ { ms, color } ] }` | `{ count }` | §8.4 |

Changes to existing messages:

- `get_editor_state` result: add `revision` (integer).
- `level_changed` event: add `revision`.
- `turn_started` event: add optional `auto` (boolean) (§17.3).
- Error codes (§7.7): add `UNSUPPORTED_REQUEST` (the mod does not implement this request
  type; replaces the `INVALID_REQUEST` the mod used to send for unknown types) and
  `LEVEL_CHANGING` (a `get_level_objects` page or cursor straddled an edit).

`create_objects_from_strings` rules (mod side):

- Each string is parsed by the game (`createObjectsFromString` per S-L8, or per-object
  creation from a parsed string). Validation happens before anything is created, and one bad
  string rejects the whole batch: a type id (key `1`) on the mod's creation denylist →
  `INVALID_OBJECT_ID`; position keys `2`/`3` missing or outside the level bounds →
  `INVALID_REQUEST`. The mod never rewrites a string to make it pass.
- Undo grouping follows the same transaction rules as `create_objects`. S-L8 confirms
  `createObjectsFromString` can be made to honour them. If not, the mod parses the save
  string and creates each object with `createObject` followed by the same property
  application `set_save_property` uses.

---

# 20. Spikes

Each spike has an exit criterion and blocks the listed milestone. Findings are recorded in
`SPEC.md` in the style of §7.5.x (measured, with what failed).

| ID | Question | Exit criterion | Blocks |
| --- | --- | --- | --- |
| S-L1 | Is the ground top a constant in level coordinates? If not, where does it come from? | `ground_top_y` measured identically (±0.5) on 3 levels, or a per-level source found and reported by the mod | M1 |
| S-L2 | Is off-scene `GameObject::createWithKey` safe for every id, and do `m_objectType`, `getObjectRect`, `m_objectRadius` give the hitbox? | Full dump without crash; spike/block/orb hitboxes match the editor's hitbox view on 10 sampled ids | M0 |
| S-L3 | Playtest control: tick hook, input injection at tick granularity, death hook, trace sampling; tick rate; orb buffering semantics | A scripted single jump reproduces the same trace (±0.01 units) across 5 runs; death object reported | M2 |
| S-L4 | Does raising the scheduler time scale keep physics identical? | Trace at 4× time scale equals trace at 1× | M2 (optional) |
| S-L5 | Can the playtest start point be set without creating a start position? | Yes/no with mechanism | M2 (optional) |
| S-L6 | Where are music guidelines stored, and can they be written with undo? | Read and write round-trip on a real level | M4 (`set_guidelines` only) |
| S-L7 | Song length, file path, offset sign/units for official and custom songs | Values for 2 official + 1 custom song match the editor | M4 |
| S-L8 | `createObjectsFromString` inside a transaction: undo behaviour, object limit, uid reporting | 100 triggers created and reverted with one undo (**passed 2026-12-06**, §12.6) | M9 |
| S-L9 | Per-id grid snap offsets (slabs, small spikes, orbs) as applied by the editor's own placement | Offsets for the built-in legend ids recorded in `roles.json` | M1 (for `=`/`-`/`,` only) |
| S-L10 | Revision counter: does every mutation path (user edit, undo, redo, paste, mod) increment it? | Counter changes in each of the 6 cases | M0 |

---

# 21. Milestones

Each milestone ends with the tests listed, the evals listed passing at the stated rate, and a
`SPEC.md` changelog entry. They are ordered by dependency. M10 can run in parallel from M1
onwards.

## M0 — Foundations

- Mod: `describe_object_types`, `get_level_objects`, revision counter, `UNSUPPORTED_REQUEST`.
- Sidecar: `design/` package skeleton, `roles.py` + `scripts/dump_roles.py` + committed
  `roles.json`, `level_model.py` with spatial index and caching, `coords.py`.
- `evals/fake_editor.py` with existing requests + the two new ones, schema-validated.
- Tool hiding on `UNSUPPORTED_REQUEST` (LD14).
- **Done when:** snapshot of a 10k-object level loads in < 3 s; role lookups cover 100% of
  ids in the user's test level; fake editor passes the existing tool-loop tests.

## M1 — GridText and schematic

- `grid.py` (parse, emit, legend, placement), `render_grid`, `place_grid` (without `verify`),
  `render_schematic` (without route/windows overlays).
- Prompt: GridText section.
- **Done when:** round-trip property test (`emit(parse(g)) == g` for any valid grid; read →
  write → read stable on fixture levels); live test: the model rebuilds a hand-made 30-column
  section from its own `render_grid` output with no diff.

## M2 — Cube simulator, replay, calibration

- Mod: `run_replay`. Sidecar: `sim/` Sim-1 scope, `scripts/calibrate.py`, golden traces,
  `verify_section`, `simulate_inputs`, `playtest_verify`, `place_grid.verify`, schematic
  `route`/`windows` overlays.
- **Done when:** all golden traces match (§6.10); 20 hand-made cube sections (10 possible,
  10 impossible, built by the user) classified correctly by the solver; perf budget met.

## M3 — Evaluation harness v1

- `evals/` runner, report, 12 cases, scripted-provider CI job.
- **Done when:** a baseline report exists for the current supported model, and it is
  checked in as `evals/BASELINE.md` (scores only).

## M4 — Timeline, music, plan

- `timeline.py`, `get_level_music`, `beat_grid`, `plan.py` + tools + prompt block,
  `set_guidelines` (if S-L6 resolved), `snap_to_beats` report.
- **Done when:** timeline matches replay-measured `(x, ms)` at 5 speed portals within 1 tick;
  eval "cube section on the beat" passes beat alignment ≥ 0.75 in 2/3 seeds.

## M5 — Full simulator

- Sim-2 and Sim-3 scopes, their probes and golden traces, difficulty bands data.
- **Done when:** golden traces for every mode match; mode-specific evals added and baseline
  recorded.

## M6 — Patterns

- `patterns.py`, tools, 60 seed patterns, CI re-verification.
- **Done when:** every seed pattern verifies at each committed speed; eval "build a 20 s
  section from patterns" passes hard checks in 3/3 seeds.

## M7 — Critique

- `critique.py`, all codes in §14.2 (camera-dependent ones gated on calibration), schematic
  violation markers.
- **Done when:** each violation code has a fixture that triggers it and one that does not;
  eval "fix this section" (fixture with 4 seeded violations) clears all errors in 2/3 seeds.

## M8 — Style and decoration

- `style.py`, `decorate.py`, tools, invariant.
- **Done when:** the invariant holds across 1000 randomised decorate runs on fixtures
  (property test); eval "decorate like the first section" produces `STYLE_DRIFT`-free output
  and no new errors.

## M9 — Effects

- Mod: `create_objects_from_strings`, `allocate_ids`. Sidecar: `effects.py` macros with
  save-string fixtures, tools.
- **Done when:** every macro's compiled string matches its in-game fixture; a
  `pulse_on_beats` over 16 bars creates and reverts with one undo.

**M9 is done (2026-12-06):** all eight fixtures match, and the 16-bar `pulse_on_beats`
(64 triggers) and S-L8's 100 triggers were each created and reverted with one revert in
the game (§12.6).

## M10 — Knowledge base and prompt split (parallel track)

- `knowledge.py`, tools, initial entries, prompt restructuring.
- **Done when:** core prompt ≤ 2.5k tokens; evals show no regression versus the M3 baseline.

**M10 is done (2026-12-06):** the core prompt is about 1.5k tokens, the knowledge base has
20 entries, and the M3 cases pass every hard assertion with fewer tokens (§16.3).

## M11 — Moving objects (DRAFT, 2026-12-06)

- Mod: `run_replay.track`. Sidecar: `sim/motion.py`, a time-dependent `World`, schematic
  motion overlay, `INVISIBLE_GAMEPLAY` from simulated state, `probe_motion.py`, a
  `moving-gameplay` knowledge entry.
- **Done when:** as §6.12.7.

---

# 22. Risks and open questions

| # | Risk / question | Mitigation / decision owner |
| --- | --- | --- |
| R1 | Simulator diverges from the game in edge cases (orb buffering, landing snap), producing confident wrong verdicts | Golden traces; `playtest_verify` for final checks; any new mismatch becomes a probe + trace |
| R2 | Python solver too slow for long ship/wave sections | Budgets and `inconclusive` (never a false "impossible"); hot path can move to a compiled extension without API change |
| R3 | Role table wrong for some ids (game enum lumps things) | Curated `variant` table with provenance; heuristic roles make spans unverifiable |
| R4 | Model ignores verification results and claims success | Prompt rule P1; agent loop adds a system note when a turn ends with a section touched but no `verify_section` call since the last mutation in it; eval assertion |
| R5 | Plan and level drift (user edits by hand) | Revision-based staleness (§9.3); hand-edit note already exists |
| R6 | Decoration density overwhelms object caps or performance | Caps checked before mutation; `density_scale`; split across turns |
| R7 | Trigger macros produce subtly wrong save strings | Fixture per macro captured from the game (§12.1) |
| Q1 | Level key stability across renames (inherits `SPEC.md` §15 Q1) | Owner decision; until then the plan warns on name mismatch |
| Q2 | Should `playtest_verify` run automatically at the end of a build turn? | DEFAULT no (user-visible, takes real time); revisit after M2 usage |
| Q3 | Incremental snapshots for very large levels (50k+ objects) | Deferred; only needed if full reloads exceed 5 s in practice |
| Q4 | Whether to add a second, cheaper model for sub-tasks (pattern search, critique summaries) | Deferred until eval data shows where the tokens go |
