"""The remaining orbs and pads (P24, LEVEL-DESIGN-SPEC.md 6.10.3), rule by rule. The
golden traces (`cal_remaining_orbs.json`) check every run against the game; these name
each rule, so a change that breaks one says which."""

from __future__ import annotations

import pytest

from gd_ai_assistant.design.constants import load_constants
from gd_ai_assistant.design.level_model import LevelModel, LevelObject
from gd_ai_assistant.design.roles import load_role_table
from gd_ai_assistant.design.sim.cube import CubeParams, simulate
from gd_ai_assistant.design.sim.verify import verify_section
from gd_ai_assistant.design.sim.world import world_from_objects

ROLES = load_role_table()
PARAMS = CubeParams.from_constants(load_constants())
RED_ORB, RED_PAD, GREEN, BLACK, DASH, PINK_DASH, SPIDER_ORB = (
    1333, 1332, 1022, 1330, 1704, 1751, 3004)
#: The P24 layout: the orb in column 14 on the floor, pressed mid-touch.
ORB = {"x": 435.0, "y": 15.0}
PRESS = 336


def cell(col: int, row: int) -> tuple[float, float]:
    return 30 * col + 15, 15 + 30 * row


def run(objects, inputs=(), ticks: int = 600):
    return simulate(world_from_objects(list(objects), ROLES), PARAMS, list(inputs),
                    max_ticks=ticks)


def tap(tick: int, hold: int = 1):
    return [{"tick": tick, "action": "press"}, {"tick": tick + hold, "action": "release"}]


def at(result, tick: int, key: str):
    return result.trace[key][result.trace["tick"].index(tick)]


def test_a_red_orb_pressed_on_the_floor_fires_instead_of_the_jump() -> None:
    r = run([{"id": RED_ORB, **ORB}], tap(PRESS))
    assert at(r, PRESS + 1, "vy") == pytest.approx(15.428)


def test_the_mini_cubes_red_orb_is_point_eight_of_the_cubes() -> None:
    mini = {"id": 101, "x": cell(4, 1)[0], "y": cell(4, 1)[1]}
    r = run([mini, {"id": RED_ORB, **ORB}], tap(PRESS))
    assert at(r, PRESS + 1, "vy") == pytest.approx(0.8 * 15.428)


def test_green_flips_gravity_and_pushes_against_the_new_one() -> None:
    r = run([{"id": GREEN, **ORB}], tap(PRESS))
    assert at(r, PRESS + 1, "gravity") == -1 and at(r, PRESS + 1, "vy") == pytest.approx(-11.18)
    assert r.outcome == "max_ticks"            # already on the ground: it stays there


def test_upside_down_falling_onto_the_ground_kills() -> None:
    """P24 D: a green orb fired in the air; the cube fell onto the ground upside down."""
    ox, oy = cell(12, 2)
    r = run([{"id": GREEN, "x": ox, "y": oy}], [*tap(224), *tap(290)])
    assert r.outcome == "death" and r.final.gravity == -1


def test_a_green_orb_on_a_block_is_unverifiable() -> None:
    gx, gy = cell(9, 1)
    roof = [{"id": 1, "x": cell(c, 7)[0], "y": cell(c, 7)[1]} for c in range(4, 40)]
    ox, oy = cell(20, 6)
    r = run([{"id": 11, "x": gx, "y": gy}, *roof, {"id": GREEN, "x": ox, "y": oy}], tap(475))
    assert r.outcome == "unverifiable" and "green orb" in r.death.reason


@pytest.mark.parametrize(("mode_portal", "rebounds"), [(None, True), (745, False)])
def test_a_black_orb_on_the_ground(mode_portal, rebounds) -> None:
    """The cube jumps on the next move (its press still held); the robot does not."""
    portal = [{"id": mode_portal, "x": cell(6, 1)[0], "y": cell(6, 1)[1]}] if mode_portal else []
    r = run([*portal, {"id": BLACK, **ORB}], tap(PRESS))
    assert at(r, PRESS + 1, "vy") == pytest.approx(-15.0)
    assert (at(r, PRESS + 2, "vy") > 10) is rebounds


def test_a_dash_holds_y_until_one_move_after_the_release() -> None:
    ox, oy = cell(12, 2)                                # in the air, as P24 D
    r = run([{"id": DASH, "x": ox, "y": oy}], [*tap(224), *tap(290, hold=30)])
    release = 320
    held = {at(r, t, "y") for t in range(292, release + 2)}
    assert len(held) == 1 and all(at(r, t, "vy") == 0.0 for t in range(292, release + 2))
    assert at(r, release + 2, "y") < held.pop()         # gravity again


def test_the_pink_dash_flips_gravity_first() -> None:
    r = run([{"id": PINK_DASH, **ORB}], tap(PRESS, hold=10))
    assert at(r, PRESS + 1, "gravity") == -1
    assert at(r, PRESS + 12, "y") > 15.0                # falls up after the dash


def test_the_swings_own_flip_comes_during_a_dash() -> None:
    swing = {"id": 1933, "x": cell(6, 1)[0], "y": cell(6, 1)[1]}
    r = run([swing, {"id": DASH, **ORB}], tap(PRESS, hold=10))
    assert at(r, PRESS + 1, "gravity") == 1 and at(r, PRESS + 2, "gravity") == -1
    assert at(r, PRESS + 11, "y") == pytest.approx(15.0)


@pytest.mark.parametrize("rotation", [45, 90, -60, 180])
def test_a_dash_orb_pointing_down_or_steep_is_not_simulated(rotation) -> None:
    world = world_from_objects([{"id": DASH, **ORB, "properties": {"rotation": rotation}}],
                               ROLES)
    assert any("dash orb" in u["reason"] for u in world.unsupported)


@pytest.mark.parametrize(("color", "rotation"), [(DASH, -45), (DASH, -20), (PINK_DASH, -45)])
def test_an_upward_dash_climbs_along_its_angle(color, rotation) -> None:
    """6.12.8: x as ever, y + dx * tan(-rotation) a move, on screen whatever the gravity."""
    import math
    r = run([{"id": color, **ORB, "properties": {"rotation": rotation}}],
            tap(PRESS, hold=30))
    climb = at(r, PRESS + 20, "y") - at(r, PRESS + 10, "y")
    dx = at(r, PRESS + 20, "x") - at(r, PRESS + 10, "x")
    assert climb == pytest.approx(dx * math.tan(math.radians(-rotation)), abs=1e-3)


@pytest.mark.parametrize("mode_portal", [13, 111, 47, 1933])
def test_a_spider_orb_teleports_every_mode(mode_portal) -> None:
    portal = {"id": mode_portal, "x": cell(6, 1)[0], "y": cell(6, 1)[1]}
    roof = [{"id": 1, "x": cell(c, 7)[0], "y": cell(c, 7)[1]} for c in range(4, 40)]
    r = run([portal, *roof, {"id": SPIDER_ORB, **ORB}], tap(PRESS))
    assert at(r, PRESS + 1, "y") == pytest.approx(195.0)
    assert at(r, PRESS + 1, "gravity") == -1


def test_a_red_orb_lifts_the_ships_speed_cap() -> None:
    """Yellow's 11.18 is cut to 8 on the next move; red's decays from 11.18."""
    ship = {"id": 13, "x": cell(6, 1)[0], "y": cell(6, 1)[1]}
    red = run([ship, {"id": RED_ORB, **ORB}], tap(PRESS))
    yellow = run([ship, {"id": 36, **ORB}], tap(PRESS))
    assert at(yellow, PRESS + 2, "vy") == pytest.approx(8.0)
    assert at(red, PRESS + 2, "vy") > 11.0
    assert at(red, PRESS + 120, "vy") < 8.0                 # and the cap is back


def _model(objects):
    return LevelModel([LevelObject.from_record(
        {"object_id": n + 1, "id": i, "properties": {"x": x, "y": y}, "save": ""}, ROLES)
        for n, (i, x, y) in enumerate(objects)], revision=1)


def test_the_solver_holds_a_dash_across_a_spike_pit() -> None:
    """Six floor spikes after a dash orb one row up: only a long dash clears them."""
    objects = [(DASH, *cell(12, 1)), *[(8, *cell(c, 0)) for c in range(13, 19)]]
    result = verify_section(_model(objects), {"x_range": [0, 1100]})
    assert result["result"] == "possible"
    held = [(step["tick"], step.get("release_tick")) for step in result["route"]]
    assert any(r is not None and r - t >= 60 for t, r in held), held
