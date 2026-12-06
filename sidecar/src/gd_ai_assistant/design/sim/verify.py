"""`verify_section` (LEVEL-DESIGN-SPEC.md 6.9): can a stretch of the level be played?"""

from __future__ import annotations

import time
from typing import Any

from ..bands import judge
from ..constants import SPEEDS, PhysicsConstants, load_constants
from ..level_model import LevelModel
from .cube import GROUND_MODES, MODES, Cube, CubeParams, UncalibratedError, half_of, simulate
from .solver import describe_forgiving, input_events, solve
from .world import World, world_from_model

#: Most unsupported objects listed in a result; the rest are counted.
_MAX_LISTED = 20


def _start_state(args: dict[str, Any], x0: float,
                 params: CubeParams) -> tuple[Cube | None, float, str | None]:
    """(cube, start x, reason it cannot be simulated).

    An explicit start may be any simulated mode, upside down or mini, the same ones a mode
    portal may enter (until 2026-11-27 only the upright cube was allowed, a leftover from
    Sim-1: a robot section placed with `place_grid`'s check was reported unverifiable).
    A mode with a band starts with it on the ground, or at `band_floor`."""
    start_from = args.get("start_from", "level_start")
    if start_from in ("level_start", "auto"):
        # The level's own start speed, which the agent reads from the level settings
        # (LEVEL-DESIGN-SPEC.md 8.1); 1x when the mod does not report it.
        speed = args.get("_level_start_speed") or "1x"
        if speed not in SPEEDS:
            speed = "1x"
        return Cube(speed=speed), 0.0, None
    if start_from != "explicit":
        return None, 0.0, f"unknown start_from {start_from!r}"
    start = args.get("start") or {}
    mode = start.get("mode", "cube")
    if mode not in MODES:
        return None, x0, f"unknown mode {mode!r}"
    fp = params.flight
    if mode != "cube" and (fp is None or mode not in fp.entry
                           or (mode == "robot" and params.robot is None)
                           or (mode == "spider" and params.spider is None)):
        return None, x0, f"the {mode} is not calibrated"
    gravity = int(start.get("gravity", 1))
    if gravity not in (1, -1):
        return None, x0, f"gravity must be 1 or -1, not {gravity}"
    mini = bool(start.get("mini", False))
    if (gravity != 1 or mini) and fp is None:
        return None, x0, "flipped gravity and mini size are not calibrated"
    speed = start.get("speed", "1x")
    if speed not in SPEEDS:
        return None, x0, f"unknown speed {speed!r}"
    row = int(start.get("row", 0))
    vy = float(start.get("vy", 0.0))
    cube = Cube(x=x0, vy=vy, speed=speed, mode=mode, gravity=gravity, mini=mini)
    if fp is not None and mode in fp.bounds:
        floor = float(start.get("band_floor", 0.0))
        cube.bounds = (floor, floor + fp.bounds[mode])
    cube.y = half_of(cube, params) + 30.0 * row
    cube.grounded = (mode in GROUND_MODES and gravity == 1 and row == 0 and vy == 0.0)
    cube.was_grounded = cube.grounded
    return cube, x0, None


def _add_landings(world: World, params: CubeParams, start: Cube, solved: Any,
                  route: list[dict[str, Any]], x_end: float) -> None:
    """Each press's `lands_x`: where the player is next grounded, or next presses,
    whichever comes first (LEVEL-DESIGN-SPEC.md 14.2, what `BLIND_INPUT` judges). Absent
    when neither happens before the range ends."""
    if not route:
        return
    run = simulate(world, params, input_events(solved.route, solved.releases or None),
                   max_ticks=(solved.end_tick or 0) + 2, until_x=x_end, start=start,
                   start_tick=0)
    ticks, xs, grounded = run.trace["tick"], run.trace["x"], run.trace["grounded"]
    index = {t: i for i, t in enumerate(ticks)}
    presses = sorted(item["tick"] for item in route if item.get("action", "press") in
                     ("press", "hold"))
    for item in route:
        t = item["tick"]
        later = [p for p in presses if p > t]
        stop = later[0] if later else None
        i = index.get(t + 1)
        if i is None:
            continue
        airborne = False
        lands = None
        while i < len(ticks):
            if stop is not None and ticks[i] >= stop:
                lands = xs[i]
                break
            if not grounded[i]:
                airborne = True
            elif airborne:
                lands = xs[i]
                break
            i += 1
        if lands is not None:
            item["lands_x"] = round(lands, 1)


def verify(world: World, params: CubeParams, args: dict[str, Any]) -> dict[str, Any]:
    began = time.perf_counter()
    x_range = args.get("x_range")
    if not x_range or len(x_range) != 2:
        return {"error": "give `x_range` as [start, end] in level units"}
    x0, x1 = sorted(float(v) for v in x_range)
    cube, sx, reason = _start_state(args, x0, params)
    base: dict[str, Any] = {
        "constants": "calibrated" if params.calibrated else "uncalibrated",
        "start": {"x": sx, "from": args.get("start_from", "level_start")},
    }
    if cube is None:
        return {**base, "result": "unverifiable", "unverifiable": [{"reason": reason}]}

    blocked = world.unsupported_between(sx - 60, x1)
    if blocked:
        return {
            **base, "result": "unverifiable",
            "unverifiable": blocked[:_MAX_LISTED],
            "unverifiable_count": len(blocked),
            "note": "The simulator plays every game mode with solids, hazards, yellow, "
                    "pink and blue orbs and pads (the spider's own too), and speed, "
                    "gravity, size and mode portals. A mini cube's or robot's orbs, a "
                    "mini cube squeezed under a low block, a flying player meeting a "
                    "block from below deeper than measured, and green, black, red, dash "
                    "and teleport orbs are not calibrated yet and stop it.",
        }

    idle = simulate(world, params, [], max_ticks=10**6, until_x=x1, start=cube,
                    start_tick=0, record=False)
    deaths_without_input = []
    if idle.death is not None and idle.death.cause != "unverifiable":
        deaths_without_input.append({"x": round(idle.death.x, 1),
                                     "cause_uid": idle.death.cause_uid})

    solved = solve(world, params, cube, x1, budget_s=float(args.get("budget_s", 10.0)))
    result: dict[str, Any] = {**base, "result": solved.result,
                              "deaths_without_input": deaths_without_input}
    if solved.result == "possible":
        # A tight ship or wave route is compared with one that keeps its distance: the
        # windows a player flying it would have.
        # From the level start, only the presses inside the asked-for range matter to
        # the caller, and only they are measured; the approach is counted.
        from_x = None if args.get("start_from", "level_start") == "explicit" else x0
        solved, described = describe_forgiving(world, params, cube, solved, x1, from_x)
        _add_landings(world, params, cube, solved, described.get("route") or [], x1)
        result.update(described)
        judged = judge(described, args.get("difficulty"))
        if judged is not None:
            result.update(judged)
        final = solved.final
        assert final is not None
        result["exit"] = {"x": round(final.x, 1), "y": round(final.y, 2),
                          "vy": round(final.vy, 3), "mode": final.mode, "speed": final.speed,
                          "gravity": final.gravity, "mini": final.mini,
                          "grounded": final.grounded}
    elif solved.result == "unverifiable":
        first = solved.frontier_deaths[0] if solved.frontier_deaths else None
        result["unverifiable"] = [{"reason": solved.reason or "not simulated",
                                   **({"x": round(first.x, 1)} if first else {})}]
        result["furthest_x"] = round(solved.furthest_x, 1)
    else:
        result["furthest_x"] = round(solved.furthest_x, 1)
        causes = sorted({d.cause_uid for d in solved.frontier_deaths if d.cause_uid})
        result["frontier_causes"] = causes[:_MAX_LISTED]
        if solved.reason:
            result["reason"] = solved.reason
    result["elapsed_ms"] = round((time.perf_counter() - began) * 1000)
    return result


def verify_section(model: LevelModel, args: dict[str, Any],
                   constants: PhysicsConstants | None = None) -> dict[str, Any]:
    """The tool: the level snapshot, the calibrated cube, and `verify`."""
    try:
        params = CubeParams.from_constants(constants or load_constants())
    except UncalibratedError as exc:
        return {"result": "unverifiable",
                "unverifiable": [{"reason": f"constants not calibrated for cube: {exc}"}]}
    return verify(world_from_model(model), params, args)


#: Columns of existing level verified either side of a placed block (LEVEL-DESIGN-SPEC.md 5.4).
CONTEXT_COLS = 10


def verify_placement(model: LevelModel, creates: list[dict[str, Any]], deletes: list[int],
                     block_x: tuple[float, float], spec: dict[str, Any],
                     constants: PhysicsConstants | None = None) -> dict[str, Any]:
    """`place_grid`'s `verify`: the block as it would stand in the level, plus context.

    Works before anything is placed (preview) because the world is built from the
    snapshot minus the deletions plus the planned objects.
    """
    from dataclasses import replace

    from ..roles import load_role_table
    from .world import world_from_objects

    try:
        params = CubeParams.from_constants(constants or load_constants())
    except UncalibratedError as exc:
        return {"result": "unverifiable",
                "unverifiable": [{"reason": f"constants not calibrated for cube: {exc}"}]}
    removed = set(deletes)
    current = world_from_model(model)
    planned = world_from_objects(creates, load_role_table())
    world = World(
        [b for b in current.bodies if b.uid not in removed]
        + [replace(b, uid=-b.uid) for b in planned.bodies],
        [u for u in current.unsupported if u["uid"] not in removed] + planned.unsupported,
    )
    x0 = block_x[0] - CONTEXT_COLS * 30
    x1 = block_x[1] + CONTEXT_COLS * 30
    args = {
        "x_range": [x0, x1],
        "start_from": "explicit",
        "start": {"mode": spec.get("gamemode", "cube"), "speed": spec.get("speed", "1x"),
                  "row": int(spec.get("entry_row", 0)),
                  **{k: spec[k] for k in ("gravity", "mini", "band_floor") if k in spec}},
    }
    result = verify(world, params, args)
    result["note"] = ("Planned objects have negative uids in this result. The start is "
                      f"assumed: {args['start']} at x={x0:g}.")
    return result


def route_overlay(model: LevelModel, x_end: float,
                  constants: PhysicsConstants | None = None,
                  start_speed: str = "1x") -> dict[str, Any]:
    """The solver's route from the level start to `x_end`, as points to draw: the path,
    each press, and the x span its timing window covers (LEVEL-DESIGN-SPEC.md 13.2)."""
    try:
        params = CubeParams.from_constants(constants or load_constants())
    except UncalibratedError as exc:
        return {"result": "unverifiable", "reason": str(exc)}
    world = world_from_model(model)
    blocked = world.unsupported_between(-60, x_end)
    if blocked:
        return {"result": "unverifiable", "reason": blocked[0]["reason"]}
    start = Cube(speed=start_speed if start_speed in SPEEDS else "1x")
    solved = solve(world, params, start, x_end)
    if solved.result != "possible":
        return {"result": solved.result, "furthest_x": solved.furthest_x}
    solved, described = describe_forgiving(world, params, start, solved, x_end)
    run = simulate(world, params, input_events(solved.route, solved.releases or None),
                   max_ticks=(solved.end_tick or 0) + 2,
                   until_x=x_end, start=start, start_tick=0)
    xs = dict(zip(run.trace["tick"], run.trace["x"], strict=True))
    ys = dict(zip(run.trace["tick"], run.trace["y"], strict=True))
    presses = []
    for item in described["route"]:
        lo, hi = item["window_ticks"]
        presses.append({"x": xs.get(item["tick"] + 1, item["x"]),
                        "y": ys.get(item["tick"] + 1, 15.0),
                        "x_lo": xs.get(lo + 1, item["x"]), "x_hi": xs.get(hi + 1, item["x"]),
                        "ms": item["window_ms"]})
    return {"result": "possible",
            "points": list(zip(run.trace["x"], run.trace["y"], strict=True)),
            "presses": presses}
