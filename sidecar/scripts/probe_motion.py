"""M11's probes: how moving objects behave in the game (LEVEL-DESIGN-SPEC.md 6.12.6).

Each run builds blocks and spikes in groups plus the triggers that move, hide or toggle
them, replays scripted inputs through `run_replay` with those objects tracked
(`track`: their position and state on every sample), and reverts the transaction.

- PM1  when an x-activated move starts, against the player's x (1x and 3x)
- PM2  each easing's curve at rate 1, 2 and 3 (a 1 s move of 3 cells)
- PM3  two moves on one group at once: do they add?
- PM4  a grounded cube on a platform moving up, up then down, and sideways
- PM5  blocks and spikes moving into the cube, or out of its way
- PM6  alpha 0 and toggle-off on a wall, and on a step the cube lands on
- PM7  spawn triggers with delays 0, 0.1, 0.5 and 1 s firing a move
- PM8  a block rising into the cube's landing, swept a tick at a time
- PM9  riding: fast and slow drops, jumping off a rising platform, a moving edge
- DASH dash orbs at an angle (P24 B sent the rotation where the game ignored it)

Run from `sidecar/`, with `start-sidecar.bat` closed, the game restarted (the mod must
have `track`) and an EMPTY level open in the editor. Do not touch the game while it
plays; about 120 short runs, 8 to 10 minutes.

    uv run python scripts/probe_motion.py            # everything
    uv run python scripts/probe_motion.py PM4 PM9    # only some
    uv run python scripts/probe_motion.py --rebuild  # fixture and report from the raw file

Writes `tests/fixtures/replays/cal_motion.json` (compact golden traces, tracked objects
included), `build/calibration-raw/PM.json` (every sample) and `build/motion-report.json`
(per run: when each tracked object started and stopped moving, the outcome).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from _harness import ok, run
from calibrate import P24_COL, P24_ORBS, Runner, _p24_span, cell, press

from gd_ai_assistant.design import calibration as cal
from gd_ai_assistant.design import effects
from gd_ai_assistant.design.constants import load_constants
from gd_ai_assistant.design.level_model import load_level_model
from gd_ai_assistant.design.roles import load_role_table
from gd_ai_assistant.design.sim.cube import CubeParams, simulate
from gd_ai_assistant.design.sim.world import world_from_objects
from gd_ai_assistant.server import SidecarServer

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "sidecar" / "tests" / "fixtures" / "replays" / "cal_motion.json"
RAW = ROOT / "build" / "calibration-raw" / "PM.json"
REPORT = ROOT / "build" / "motion-report.json"
TODAY = datetime.date.today().isoformat()
ONLY = {arg.upper() for arg in sys.argv[1:]}
CLEAR_X = 2400                       # the probes use the first 80 columns

BLOCK, SPIKE = 1, 8
MOVE, ALPHA, TOGGLE, SPAWN = 901, 1007, 1049, 1268
SPEED_3X = 203
SPAWN_DELAY_KEY = 63
TRIGGER_ROW = 20                     # triggers sit out of the way, high up
UNITS = effects.MOVE_UNITS_PER_CELL  # move offsets are saved in units: 30 per cell
#: The player at 1x moves about 1.3 units a tick (P1); used only to size max_ticks.
DX_1X = 1.3

Run = tuple[str, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int,
            dict[str, Any]]
"""(label, objects, triggers, inputs, max_ticks, meta); `objects[i]["track"]` marks the
ones to track."""


# -- building blocks ------------------------------------------------------------------


def block(col: int, row: int, group: int | None = None, *, track: bool = False,
          object_id: int = BLOCK) -> dict[str, Any]:
    x, y = cell(col, row)
    obj: dict[str, Any] = {"id": object_id, "x": x, "y": y}
    if group is not None:
        obj["properties"] = {"groups": [group]}
    if track:
        obj["track"] = True
    return obj


def trigger(type_id: int, x: float, keys: dict[int, Any] | None = None,
            **props: Any) -> dict[str, Any]:
    """A trigger as a save string (create_objects_from_strings), x-activated at `x`.
    `keys` sets save keys by number, for names the table maps elsewhere (the spawn
    trigger's delay is key 63; the name `spawnDelay` resolves to 557)."""
    pairs: dict[int, str] = {1: str(type_id), 2: effects._fmt(x),          # noqa: SLF001
                             3: effects._fmt(cell(0, TRIGGER_ROW)[1])}      # noqa: SLF001
    for name, value in {**effects._EVERY_TRIGGER, **props}.items():         # noqa: SLF001
        if value is None:
            continue
        pairs[effects.key(name)] = effects._fmt(value)                      # noqa: SLF001
    for number, value in (keys or {}).items():
        if value is not None:
            pairs[number] = effects._fmt(value)                             # noqa: SLF001
    order = [1, 2, 3, *sorted(k for k in pairs if k not in (1, 2, 3))]
    return {"save": ",".join(f"{k},{pairs[k]}" for k in order), "type": type_id, "x": x,
            "props": props}


def move(x: float, group: int, dx: float = 0.0, dy: float = 0.0, seconds: float = 0.0,
         easing: str = "none", rate: float | None = None, **extra: Any) -> dict[str, Any]:
    """A move trigger; dx, dy in cells (up is +)."""
    index = effects.EASINGS.index(easing)
    return trigger(MOVE, x, targetGroupID=group, moveOffsetX=dx * UNITS or None,
                   moveOffsetY=dy * UNITS or None, duration=seconds or None,
                   easingType=index or None, easingRate=rate if index else None, **extra)


def ticks_to(col: float, margin: int = 120) -> int:
    return int(30 * col / DX_1X) + margin


@contextlib.asynccontextmanager
async def motion_level(server: SidecarServer, label: str, objects: list[dict[str, Any]],
                       triggers: list[dict[str, Any]]) -> AsyncIterator[list[int]]:
    """Create a run's objects and triggers in one transaction; yield the objects' uids
    (in order), revert afterwards."""
    txn = (await ok(server, "begin_transaction", {"label": f"probe_motion {label}"}))["txn_id"]
    uids: list[int] = []
    failure: Exception | None = None
    try:
        if objects:
            payload = [{k: v for k, v in o.items() if k != "track"} for o in objects]
            created = await ok(server, "create_objects", {"objects": payload})
            uids = [int(u) for u in created.get("created", [])]
            if len(uids) != len(objects):
                raise RuntimeError(f"{label}: made {len(uids)} of {len(objects)} objects")
        if triggers:
            made = await ok(server, "create_objects_from_strings",
                            {"objects": [{"save": t["save"]} for t in triggers]})
            if made.get("failed") or len(made.get("created") or []) != len(triggers):
                raise RuntimeError(f"{label}: triggers failed: {made.get('failed')}")
    except Exception as exc:                     # noqa: BLE001 - re-raised after revert
        failure = exc
    finally:
        # Ended either way, so a failed build is reverted below like a finished run.
        await ok(server, "end_transaction", {"txn_id": txn})
    try:
        if failure is not None:
            raise failure
        yield uids
    finally:
        reverted = await server.request("revert_transaction", {"txn_id": txn})
        if not reverted.ok:
            raise RuntimeError(f"{label}: could not revert ({reverted.error}); "
                               "undo it in the editor before running again")


# -- the cube landing on a step, from the simulator ---------------------------------------

PARAMS = CubeParams.from_constants(load_constants())
ROLES = load_role_table()


def landing_press(objects: list[dict[str, Any]], top: float, past_col: int) -> int:
    """The middle of the press ticks for which the simulated cube lands on a platform
    whose top is at `top` and is still on it at column `past_col`."""
    world = world_from_objects([{k: v for k, v in o.items() if k != "track"}
                                for o in objects], ROLES)
    end_x = 30 * past_col
    good = []
    for tick in range(0, 400):
        result = simulate(world, PARAMS, press(tick), max_ticks=ticks_to(past_col, 60))
        tr = result.trace
        if result.outcome == "death":
            continue
        rows = [i for i, x in enumerate(tr["x"]) if x >= end_x]
        if rows and abs(tr["y"][rows[0]] - (top + 15)) < 0.5 and tr["grounded"][rows[0]]:
            good.append(tick)
    if not good:
        raise RuntimeError("the simulator found no press that lands on the platform")
    return good[len(good) // 2]


def tick_at_x(x: float) -> int:
    """The tick the simulated cube, running on the floor, reaches `x` (at 1x)."""
    tr = simulate(world_from_objects([], ROLES), PARAMS, [], max_ticks=ticks_to(x / 30, 60)).trace
    return next(t for t, px in zip(tr["tick"], tr["x"], strict=True) if px >= x)


def platform(first: int, last: int, row: int, group: int,
             tracked: tuple[int, ...] = ()) -> list[dict[str, Any]]:
    return [block(c, row, group, track=c in tracked) for c in range(first, last + 1)]


# -- the plans ---------------------------------------------------------------------------


def pm1_plan() -> list[Run]:
    """A tracked block high up (group 1) moved 3 cells right by a trigger at a sweep of
    x; instant and over 0.5 s; at 1x and 3x (portal in column 3)."""
    runs: list[Run] = []
    for speed in ("1x", "3x"):
        base = [block(40, 6, 1, track=True)]
        if speed == "3x":
            base.append({"id": SPEED_3X, "x": cell(3, 0)[0], "y": cell(3, 0)[1]})
        for tx in (300.0, 300.65, 301.3, 315.0, 329.9):
            for seconds in (0.0, 0.5):
                runs.append((f"PM1 {speed} trigger x {tx} {seconds}s", base,
                             [move(tx, 1, dx=3, seconds=seconds)], [], ticks_to(14),
                             {"probe": "PM1", "speed": speed, "trigger_x": tx,
                              "seconds": seconds}))
    return runs


def pm2_plan() -> list[Run]:
    runs: list[Run] = []
    for easing in effects.EASINGS:
        for rate in ((None,) if easing == "none" else (1.0, 2.0, 3.0)):
            runs.append((f"PM2 {easing} rate {rate}", [block(20, 6, 1, track=True)],
                         [move(150.0, 1, dy=3, seconds=1.0, easing=easing, rate=rate)], [],
                         ticks_to(5) + 300,
                         {"probe": "PM2", "easing": easing, "rate": rate, "trigger_x": 150.0,
                          "dy_cells": 3, "seconds": 1.0}))
    return runs


def pm3_plan() -> list[Run]:
    obj = [block(20, 6, 1, track=True)]
    return [
        ("PM3 x and y together", obj,
         [move(150.0, 1, dx=3, seconds=1.0), move(150.0, 1, dy=2, seconds=0.5,
                                                  easing="ease_in_out", rate=2.0)],
         [], ticks_to(5) + 300, {"probe": "PM3", "case": "x and y"}),
        ("PM3 same axis overlapping", obj,
         [move(150.0, 1, dy=3, seconds=1.0), move(228.0, 1, dy=-1, seconds=0.5,
                                                  easing="ease_in", rate=2.0)],
         [], ticks_to(8) + 300, {"probe": "PM3", "case": "same axis"}),
        ("PM3 same trigger x, instant", obj,
         [move(150.0, 1, dy=2), move(150.0, 1, dy=1)],
         [], ticks_to(8), {"probe": "PM3", "case": "two instant"}),
    ]


def _step_platform(group: int, first: int = 10, last: int = 45) -> list[dict[str, Any]]:
    """A one-block step from column `first`: the cube jumps onto it (top at y 30)."""
    return platform(first, last, 0, group, tracked=(first, (first + last) // 2))


def pm4_plan() -> list[Run]:
    plat = _step_platform(2)
    tick = landing_press(plat, 30.0, 14)
    cases = {
        "up 2 in 0.5s": [move(30 * 18, 2, dy=2, seconds=0.5)],
        "up 2 then down 2": [move(30 * 18, 2, dy=2, seconds=0.5),
                             move(30 * 28, 2, dy=-2, seconds=0.5)],
        "sideways +2": [move(30 * 18, 2, dx=2, seconds=0.5)],
        "sideways -2": [move(30 * 18, 2, dx=-2, seconds=0.5)],
        "up 2 instant": [move(30 * 18, 2, dy=2)],
    }
    return [(f"PM4 {name}", plat, trig, press(tick), ticks_to(42),
             {"probe": "PM4", "case": name, "press_tick": tick})
            for name, trig in cases.items()]


def pm5_plan() -> list[Run]:
    runs: list[Run] = []
    # A block 3 rows up dropping 3 cells in 0.25 s (60 ticks) onto the cube's path at
    # column 20; the cube covers about 78 units in that time.
    for lead in (40, 60, 78, 96, 120):
        tx = cell(20, 0)[0] - lead
        runs.append((f"PM5 block drops, lead {lead}", [block(20, 3, 3, track=True)],
                     [move(tx, 3, dy=-3, seconds=0.25)], [], ticks_to(26),
                     {"probe": "PM5", "case": "block drops", "lead": lead,
                      "trigger_x": tx}))
    runs.append(("PM5 spike drops into the path", [block(25, 2, 4, track=True,
                                                         object_id=SPIKE)],
                 [move(30 * 15, 4, dy=-2, seconds=0.25)], [], ticks_to(30),
                 {"probe": "PM5", "case": "spike in"}))
    runs.append(("PM5 spike rises out of the path", [block(25, 0, 4, track=True,
                                                           object_id=SPIKE)],
                 [move(30 * 15, 4, dy=2, seconds=0.25)], [], ticks_to(30),
                 {"probe": "PM5", "case": "spike out"}))
    runs.append(("PM5 block slides into the cube", [block(30, 0, 5, track=True)],
                 [move(30 * 12, 5, dx=-12, seconds=1.0)], [], ticks_to(32),
                 {"probe": "PM5", "case": "block slides in"}))
    return runs


def pm6_plan() -> list[Run]:
    wall = [block(20, r, 6, track=r == 0) for r in range(3)]
    step = _step_platform(6, 14, 30)
    tick = landing_press(step, 30.0, 18)
    hides = {"none": [],
             "alpha 0": [trigger(ALPHA, 30 * 8, targetGroupID=6, opacity=0)],
             "alpha 0 over 0.5s": [trigger(ALPHA, 30 * 8, targetGroupID=6, opacity=0,
                                           duration=0.5)],
             "toggle off": [trigger(TOGGLE, 30 * 8, targetGroupID=6)]}
    runs: list[Run] = []
    for name, trig in hides.items():
        runs.append((f"PM6 wall, {name}", wall, trig, [], ticks_to(26),
                     {"probe": "PM6", "case": "wall", "hide": name}))
        runs.append((f"PM6 step, {name}", step, trig, press(tick), ticks_to(32),
                     {"probe": "PM6", "case": "step", "hide": name, "press_tick": tick}))
    return runs


def pm7_plan() -> list[Run]:
    runs: list[Run] = []
    for delay in (0.0, 0.1, 0.5, 1.0):
        trig = [trigger(SPAWN, 150.0, keys={SPAWN_DELAY_KEY: delay or None}, targetGroupID=7),
                move(30 * 30, 8, dy=2, groups=7, isSpawnTriggered=True)]
        runs.append((f"PM7 spawn delay {delay}", [block(20, 6, 8, track=True)], trig, [],
                     ticks_to(5) + 360,
                     {"probe": "PM7", "delay": delay, "trigger_x": 150.0}))
    return runs


def pm8_plan() -> list[Run]:
    """A flat jump; a block under the landing spot rises one row (instantly) as the cube
    comes down. The trigger x is swept a tick (1.3 units) at a time around the x that
    fires it a few ticks before the landing, so some runs rise before, some at, some
    after the landing."""
    flat = simulate(world_from_objects([], ROLES), PARAMS, press(60), max_ticks=400)
    tr = flat.trace
    landing = next(i for i in range(1, len(tr["tick"]))
                   if tr["grounded"][i] and not tr["grounded"][i - 1])
    land_x = tr["x"][landing]
    col = int(land_x // 30)                        # the block under the landing
    runs: list[Run] = []
    # Two ticks a step, from 14 ticks before to 8 after the landing x: wide enough for
    # an activation anywhere across the cube's width. PM1 maps trigger x to the tick.
    for k in range(-14, 9, 2):
        tx = round(land_x + k * DX_1X, 2)
        runs.append((f"PM8 rise, trigger x {tx}", [block(col, -1, 9, track=True)],
                     [move(tx, 9, dy=1)], press(60), 400,
                     {"probe": "PM8", "trigger_x": tx, "landing_tick": tr["tick"][landing],
                      "landing_x": round(land_x, 3), "block_col": col}))
    return runs


def pm9_plan() -> list[Run]:
    plat = _step_platform(10)
    tick = landing_press(plat, 30.0, 14)
    up = move(30 * 16, 10, dy=3, seconds=1.0)
    runs: list[Run] = []
    for seconds in (0.1, 1.0):
        runs.append((f"PM9 up 3, then down 3 in {seconds}s", plat,
                     [up, move(30 * 30, 10, dy=-3, seconds=seconds)], press(tick),
                     ticks_to(42), {"probe": "PM9", "case": "drop", "seconds": seconds,
                                    "press_tick": tick}))
    for seconds in (1.0, 0.25):
        rise = move(30 * 16, 10, dy=3, seconds=seconds)
        # Press while it rises: about a third of the way into the move.
        rise_start = tick_at_x(30 * 16)
        jump = rise_start + int(240 * seconds / 3)
        runs.append((f"PM9 jump while rising 3 in {seconds}s", plat, [rise],
                     press(tick) + press(jump), ticks_to(42),
                     {"probe": "PM9", "case": "jump rising", "seconds": seconds,
                      "press_tick": tick, "jump_tick": jump}))
    short = _step_platform(11, 10, 16)
    s_tick = landing_press(short, 30.0, 12)
    for dx in (4, -2):
        runs.append((f"PM9 short platform moving {dx:+d}", short,
                     [move(30 * 12, 11, dx=dx, seconds=1.0)], press(s_tick), ticks_to(28),
                     {"probe": "PM9", "case": "moving edge", "dx_cells": dx,
                      "press_tick": s_tick}))
    return runs


def dash_plan() -> list[Run]:
    """P24 B's angled dashes, with the rotation in `properties` this time."""
    span = _p24_span(P24_COL)
    assert span is not None
    middle = (span[0] + span[1]) // 2
    ox, oy = cell(P24_COL, 0)
    runs: list[Run] = []
    for color, rotation in (("dash", -45), ("dash", -20), ("dash", 45), ("dash", 90),
                            ("gravity_dash", -45), ("gravity_dash", 45)):
        obj = [{"id": P24_ORBS[color], "x": ox, "y": oy,
                "properties": {"rotation": rotation}}]
        runs.append((f"DASH {color} rotated {rotation}", obj, [], press(middle, hold=60),
                     600, {"probe": "DASH", "color": color, "rotation": rotation,
                           "hold": 60, "press_tick": middle, "touch": list(span)}))
    return runs


PLANS = {"PM1": pm1_plan, "PM2": pm2_plan, "PM3": pm3_plan, "PM4": pm4_plan,
         "PM5": pm5_plan, "PM6": pm6_plan, "PM7": pm7_plan, "PM8": pm8_plan,
         "PM9": pm9_plan, "DASH": dash_plan}


# -- reading a run -----------------------------------------------------------------------


def on_flags(t: dict[str, Any]) -> list[int]:
    """Whether a tracked object has collision, per sample: not group-disabled and not
    disabled. Not the mod's `on` as first recorded (2026-12-07), which also needed
    `visible`, false whenever the game culls the object off screen (6.12.8)."""
    if "group_disabled" in t:
        groups = t["group_disabled"]
        disabled = t.get("disabled") or [0] * len(groups)
        return [int(not g and not d) for g, d in zip(groups, disabled, strict=True)]
    return list(t.get("on") or [])


def motion_of(trace: dict[str, Any], uid: str) -> dict[str, Any]:
    """When a tracked object first moved and last moved, where it ended, and when it was
    first off; with the player's x at the first move."""
    t = (trace.get("tracked") or {}).get(uid) or {}
    ticks, xs, ys = trace.get("tick") or [], t.get("x") or [], t.get("y") or []
    if not xs:
        return {}
    moved = [i for i in range(1, len(xs))
             if abs(xs[i] - xs[i - 1]) > 1e-3 or abs(ys[i] - ys[i - 1]) > 1e-3]
    off = [i for i, on in enumerate(on_flags(t)) if not on]
    node_differs = any(abs(a - b) > 0.01 for a, b in zip(xs, t.get("node_x") or xs,
                                                          strict=False))
    out: dict[str, Any] = {"start": [round(xs[0], 3), round(ys[0], 3)],
                           "end": [round(xs[-1], 3), round(ys[-1], 3)],
                           "node_differs": node_differs}
    if moved:
        first, last = moved[0], moved[-1]
        out.update({"first_move_tick": ticks[first], "last_move_tick": ticks[last],
                    "player_x_at_first_move": round(trace["x"][first], 3),
                    "player_x_before_first_move": round(trace["x"][first - 1], 3)})
    if off:
        out.update({"first_off_tick": ticks[off[0]],
                    "player_x_at_first_off": round(trace["x"][off[0]], 3)})
    opacity = t.get("opacity") or []
    if opacity and min(opacity) < max(opacity):
        out["opacity_range"] = [min(opacity), max(opacity)]
    return out


def compact(trace: dict[str, Any]) -> dict[str, Any]:
    """The golden form: `cal.compact_trace`, plus every tracked object's columns at the
    kept ticks and at every tick where it moved or switched."""
    tracked = trace.get("tracked") or {}
    ticks = trace.get("tick") or []
    keep_ticks = set(cal.compact_trace(trace, moded=True)["tick"])
    for t in tracked.values():
        xs, ys, on = t.get("x") or [], t.get("y") or [], on_flags(t)
        for i in range(1, len(xs)):
            if xs[i] != xs[i - 1] or ys[i] != ys[i - 1] or on[i] != on[i - 1]:
                keep_ticks.update({ticks[i - 1], ticks[i]})
    rows = [i for i, tick in enumerate(ticks) if tick in keep_ticks]
    out: dict[str, Any] = {k: [trace[k][i] for i in rows]
                           for k in ("tick", "x", "y", "vy", "grounded", "gravity", "mode")
                           if k in trace}
    out["x"] = [round(v, 3) for v in out["x"]]
    out["y"] = [round(v, 3) for v in out["y"]]
    out["vy"] = [round(v, 4) for v in out["vy"]]
    out["tracked"] = {}
    for uid, t in tracked.items():
        on = on_flags(t)
        out["tracked"][uid] = {"id": t.get("id"), "x": [t["x"][i] for i in rows],
                               "y": [t["y"][i] for i in rows], "on": [on[i] for i in rows]}
    return out


# -- running --------------------------------------------------------------------------


async def record(r: Runner, runs: list, raw: list, report: list, plan: Run) -> None:
    label, objects, triggers, inputs, max_ticks, meta = plan
    async with motion_level(r.server, label, objects, triggers) as uids:
        track = [uid for uid, obj in zip(uids, objects, strict=False) if obj.get("track")]
        result = await r.replay(inputs, max_ticks, track=track)
    trace = result.get("trace") or {}
    tracked_uids = {str(uid): i for i, (uid, obj) in enumerate(zip(uids, objects,
                                                                   strict=False))
                    if obj.get("track")}
    motions = {f"object {i}": motion_of(trace, uid) for uid, i in tracked_uids.items()}
    plain_objects = [{k: v for k, v in o.items() if k != "track"} for o in objects]
    tracked_index = {uid: i for uid, i in tracked_uids.items()}
    entry = {"variant": label, **meta, "inputs": inputs, "objects": plain_objects,
             "triggers": [t["save"] for t in triggers], "tracked_objects": tracked_index,
             "outcome": result.get("outcome"), "ticks": result.get("ticks"),
             "death": result.get("death"), "motion": motions}
    if "error" in result:
        entry["error"] = result["error"]
    runs.append({**entry, "trace": compact(trace) if trace else {}})
    raw.append({**entry, "trace": trace})
    report.append(entry)
    death = result.get("death") or {}
    first = next(iter(motions.values()), {})
    print(f"    {label:42}: {result.get('outcome')} at {result.get('ticks')}"
          + (f" (x {death.get('x', 0):.1f}, y {death.get('y', 0):.1f}, "
             f"cause {death.get('cause_id')})" if death else "")
          + (f"; moved {first.get('first_move_tick')}..{first.get('last_move_tick')}"
             f" (player x {first.get('player_x_at_first_move')})"
             if "first_move_tick" in first else "")
          + (f"; off at {first.get('first_off_tick')}" if "first_off_tick" in first else ""))


def save(runs: list, raw: list, report: list, recorded: str = TODAY) -> None:
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps({
        "probe": "M11 P-M1..P-M9 moving objects, and angled dash orbs",
        "game_version": "2.2091", "recorded": recorded, "objects": [], "runs": runs,
    }) + "\n", encoding="utf-8")
    RAW.parent.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps({"recorded": recorded, "runs": raw}) + "\n", encoding="utf-8")
    REPORT.write_text(json.dumps({"date": recorded, "runs": report}, indent=1) + "\n",
                      encoding="utf-8")


async def routine(server: SidecarServer) -> dict[str, Any]:
    model = await load_level_model(server, load_role_table())
    if any(o.x < CLEAR_X for o in model):
        print(f"\nThe first {CLEAR_X // 30} columns hold objects. Open an empty level.")
        return {"error": "level not empty"}
    r = Runner(server)
    runs: list[dict] = []
    raw: list[dict] = []
    report: list[dict] = []
    try:
        for code, plan in PLANS.items():
            if ONLY and code not in ONLY:
                continue
            print(f"\n[{code}]")
            for one in plan():
                await record(r, runs, raw, report, one)
    finally:
        if runs:
            save(runs, raw, report)
    print(f"\n{len(runs)} runs. Fixture {FIXTURE}\nReport {REPORT}")
    return {"runs": len(runs)}


def rebuild() -> None:
    """Rewrite the fixture and the report from the raw recording, without the game."""
    data = json.loads(RAW.read_text(encoding="utf-8"))
    raw = data["runs"]
    runs, report = [], []
    for entry in raw:
        trace = entry.get("trace") or {}
        meta = {k: v for k, v in entry.items() if k not in ("trace", "motion")}
        motions = {f"object {i}": motion_of(trace, uid)
                   for uid, i in (entry.get("tracked_objects") or {}).items()}
        report.append({**meta, "motion": motions})
        runs.append({**meta, "motion": motions, "trace": compact(trace) if trace else {}})
    save(runs, raw, report, data.get("recorded", TODAY))
    print(f"{len(runs)} runs rebuilt from {RAW}")


def main() -> None:
    if "--REBUILD" in ONLY:
        rebuild()
        return
    run(routine)


if __name__ == "__main__":
    main()
