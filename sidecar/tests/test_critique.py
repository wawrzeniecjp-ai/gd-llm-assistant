"""`critique` (LEVEL-DESIGN-SPEC.md 14): every 14.2 code has a fixture that triggers it and
one that does not (M7's done-when). BLIND_INPUT is checked once the camera constants are
measured, and listed in `not_checked` until then; STYLE_DRIFT is listed when the plan names
no style."""

from __future__ import annotations

from typing import Any

import pytest

from gd_ai_assistant.design.constants import load_constants
from gd_ai_assistant.design.critique import contrast_ratio, critique, markers
from gd_ai_assistant.design.level_model import LevelModel, LevelObject
from gd_ai_assistant.design.roles import load_role_table
from gd_ai_assistant.design.sim.cube import CubeParams
from gd_ai_assistant.design.timeline import Timeline

ROLES = load_role_table()
PARAMS = CubeParams.from_constants(load_constants())


def obj(uid: int, type_id: int, x: float, y: float, *, save: str = "",
        **props: Any) -> LevelObject:
    return LevelObject.from_record({"object_id": uid, "id": type_id, "save": save,
                                    "properties": {"x": x, "y": y, **props}}, ROLES)


def level(*objects: LevelObject) -> LevelModel:
    return LevelModel(list(objects), revision=1)


def spike(uid: int, x: float, **kw: Any) -> LevelObject:
    return obj(uid, 8, x, 15, **kw)


def codes(result: dict) -> set[str]:
    return {v["code"] for v in result["violations"]}


SINGLE = level(spike(1, 345))
RANGE = {"x_range": [0, 900]}


def run(model: LevelModel, **kw: Any) -> dict:
    args = {**RANGE, **kw.pop("args", {})}
    return critique(model, args, **kw)


# -- from verification -------------------------------------------------------------------------


def test_impossible() -> None:
    wall = level(*(obj(i, 1, 345, 15 + 30 * i) for i in range(5)))
    result = run(wall)
    assert "IMPOSSIBLE" in codes(result) and result["verdict"] == "needs_fix"
    assert "IMPOSSIBLE" not in codes(run(SINGLE))


def test_unverifiable() -> None:
    teleport = level(obj(1, 3027, 345, 45))
    result = run(teleport)
    assert "UNVERIFIABLE" in codes(result) and result["verdict"] == "unverifiable"
    assert run(SINGLE)["verdict"] == "ok"


def _frame_perfect_pit() -> LevelModel:
    # The orb pit refused from the seed library at 4.2 ms: spikes in columns 13-18 and a
    # yellow orb over column 15, row 2.
    return level(*(spike(i, 15 + 30 * c) for i, c in enumerate(range(13, 19), start=1)),
                 obj(20, 36, 15 + 30 * 15, 75))


def test_frame_perfect() -> None:
    assert "FRAME_PERFECT" in codes(run(_frame_perfect_pit()))
    assert "FRAME_PERFECT" in codes(run(_frame_perfect_pit(), args={"difficulty": 5}))
    assert "FRAME_PERFECT" not in codes(run(SINGLE, args={"difficulty": 5}))


def _stair() -> LevelModel:
    # The two-step stair seed: a 20.8 ms window.
    return level(*(obj(i, 1, 15 + 30 * c, 15) for i, c in enumerate(range(12, 22), 1)),
                 *(obj(100 + i, 1, 15 + 30 * c, 45) for i, c in enumerate(range(16, 22))))


def test_tight_window() -> None:
    assert "TIGHT_WINDOW" in codes(run(_stair(), args={"difficulty": "easy"}))
    assert "TIGHT_WINDOW" not in codes(run(_stair(), args={"difficulty": "harder"}))


def test_too_dense_and_too_sparse() -> None:
    rhythm = level(*(spike(i, 345 + 150 * i) for i in range(8)))
    dense = run(rhythm, args={"x_range": [0, 1600], "difficulty": "auto"})
    assert "TOO_DENSE" in codes(dense)
    assert "TOO_DENSE" not in codes(run(rhythm, args={"x_range": [0, 1600],
                                                      "difficulty": "insane"}))
    assert "TOO_SPARSE" in codes(run(SINGLE, args={"difficulty": "insane"}))
    assert "TOO_SPARSE" not in codes(run(SINGLE, args={"difficulty": "easy"}))


# -- from the song ------------------------------------------------------------------------------


def test_off_beat_and_low_alignment() -> None:
    """At 120 bpm and 1x a half beat is ~78 units: a spike at 354 is pressed on it, one at
    390 between two (found by sweeping the spike's x)."""
    music = {"bpm": 120}
    off = level(spike(1, 390))
    on = level(spike(1, 354))
    late = run(off, music=music, timeline=Timeline.from_model(off, PARAMS))
    assert {"OFF_BEAT", "LOW_ALIGNMENT"} <= codes(late)
    good = run(on, music=music, timeline=Timeline.from_model(on, PARAMS))
    assert not {"OFF_BEAT", "LOW_ALIGNMENT"} & codes(good)
    assert good["metrics"]["beat_alignment"] == 1.0
    # Without a bpm they are not checked, and say why.
    assert "OFF_BEAT" in run(off)["not_checked"]


# -- from the objects -----------------------------------------------------------------------------


def test_occluded_hazard() -> None:
    """Deco drawn in front of a spike (layer t3; the spike is t1) hides it; the same deco
    behind it (b3) does not."""
    front = level(spike(1, 345), obj(2, 18, 345, 20, z_layer="t3"))
    behind = level(spike(1, 345), obj(2, 18, 345, 20, z_layer="b3"))
    hidden = run(front)
    assert "OCCLUDED_HAZARD" in codes(hidden) and hidden["verdict"] == "needs_fix"
    assert hidden["metrics"]["occluded_hazards"] == 1
    assert "OCCLUDED_HAZARD" not in codes(run(behind))


def test_low_contrast() -> None:
    dark = {1000: (20, 20, 30), 1004: (40, 40, 50)}
    bright = {1000: (20, 20, 30), 1004: (255, 255, 255)}
    low = run(SINGLE, colors=dark)
    assert "LOW_CONTRAST" in codes(low) and low["metrics"]["hazard_contrast_min"] < 2
    assert "LOW_CONTRAST" not in codes(run(SINGLE, colors=bright))
    # A channel the level never set is not guessed.
    unknown = run(SINGLE, colors={1000: (20, 20, 30)})
    assert "LOW_CONTRAST" not in codes(unknown)
    assert any("never set" in n for n in unknown["notes"])
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)


def test_invisible_gameplay() -> None:
    hidden = level(spike(1, 345, save="135,1"))
    assert "INVISIBLE_GAMEPLAY" in codes(run(hidden))
    toggled_off = level(spike(1, 345, groups=[5]),
                        obj(2, 1049, 120, 105, save="51,5,56,0"))
    assert "INVISIBLE_GAMEPLAY" in codes(run(toggled_off))
    toggled_on = level(spike(1, 345, groups=[5]),
                       obj(2, 1049, 120, 105, save="51,5,56,0"),
                       obj(3, 1049, 200, 105, save="51,5,56,1"))
    assert "INVISIBLE_GAMEPLAY" not in codes(run(toggled_on))
    assert "INVISIBLE_GAMEPLAY" not in codes(run(SINGLE))


def test_empty_stretch() -> None:
    built = {"status": {"deco": "built"}}
    long_gap = level(spike(1, 345))
    result = run(long_gap, args={"x_range": [0, 1800]}, section=built)
    assert "EMPTY_STRETCH" in codes(result) and result["metrics"]["empty_stretches"] >= 1
    filled = level(spike(1, 345), *(obj(10 + i, 5, 300 + 300 * i, 105) for i in range(6)))
    assert "EMPTY_STRETCH" not in codes(run(filled, args={"x_range": [0, 1800]},
                                            section=built))
    # Only once the section's deco is built.
    assert "EMPTY_STRETCH" in run(long_gap, args={"x_range": [0, 1800]})["not_checked"]


# -- from the plan ---------------------------------------------------------------------


def test_missing_transition() -> None:
    planned_ship = {"mode": "ship", "speed": "1x"}
    cube_level = level(spike(1, 945))
    result = run(cube_level, args={"x_range": [600, 1200]}, section=planned_ship)
    assert "MISSING_TRANSITION" in codes(result)
    ship_level = level(obj(1, 13, 195, 45), obj(2, 8, 945, 15))
    assert "MISSING_TRANSITION" not in codes(run(ship_level, args={"x_range": [600, 1200]},
                                                 section=planned_ship))


# -- not checkable yet -----------------------------------------------------------------


def test_blind_input_and_style_drift_say_why_they_are_not_checked() -> None:
    import dataclasses

    uncalibrated = dataclasses.replace(load_constants(), camera={})
    result = run(SINGLE, constants=uncalibrated)
    assert "camera" in result["not_checked"]["BLIND_INPUT"]
    assert "extract_style" in result["not_checked"]["STYLE_DRIFT"]
    assert result["metrics"]["blind_inputs"] is None


def test_the_measured_camera_checks_blind_input() -> None:
    assert load_constants().camera_ahead() == pytest.approx(331, abs=1)
    result = run(SINGLE)
    assert "BLIND_INPUT" not in result["not_checked"]
    assert result["metrics"]["blind_inputs"] == 0


def _with_camera(ahead: float):
    """The constants with a camera that shows `ahead` units in front of the player."""
    import dataclasses

    from gd_ai_assistant.design.constants import Measured

    width = 600.0
    return dataclasses.replace(load_constants(), camera={
        "player_screen_x": Measured(1 - ahead / width, "test", "measured"),
        "visible_width_units": Measured(width, "test", "measured")})


def test_every_press_knows_where_it_lands() -> None:
    from gd_ai_assistant.design.sim.verify import verify_section

    route = verify_section(SINGLE, RANGE)["route"]
    assert route and all(r["lands_x"] > r["x"] for r in route)
    # One jump over a spike on flat ground: about 4.5 blocks.
    assert 120 < route[0]["lands_x"] - route[0]["x"] < 150


def test_blind_input() -> None:
    """A jump that lands further ahead than the screen shows; the same with a wider view."""
    narrow = run(SINGLE, constants=_with_camera(100.0))
    assert "BLIND_INPUT" in codes(narrow) and narrow["metrics"]["blind_inputs"] == 1
    assert narrow["verdict"] == "needs_fix" and "BLIND_INPUT" not in narrow["not_checked"]
    wide = run(SINGLE, constants=_with_camera(300.0))
    assert "BLIND_INPUT" not in codes(wide) and wide["metrics"]["blind_inputs"] == 0


def test_markers_are_the_violations_with_a_position() -> None:
    result = run(level(spike(1, 345, save="135,1")))
    marks = markers(result)
    assert marks and marks[0]["code"] == "INVISIBLE_GAMEPLAY" and marks[0]["x"] == 345.0


async def test_the_critique_tool_reads_colours_and_attaches_its_schematic() -> None:
    """Through the tool loop: the agent reads the background's and each hazard's channel
    from the editor, and `image` attaches the schematic with the violations marked."""
    import json

    from evals.fake_editor import FakeEditor
    from gd_ai_assistant import catalog
    from gd_ai_assistant.agent import COMPLETED, History, ToolLoop
    from gd_ai_assistant.providers.base import AssistantTurn, Provider, ToolCall, Usage

    class Script(Provider):
        name = "script"

        def __init__(self) -> None:
            self.result: dict | None = None
            self.images = 0
            self.turns = [
                AssistantTurn(tool_calls=[ToolCall(id="c1", name="critique", arguments={
                    "x_range": [0, 900], "image": True})], stop_reason="tool_use",
                    usage=Usage(1, 1)),
                AssistantTurn(text="Done.", stop_reason="end_turn", usage=Usage(1, 1)),
            ]

        async def complete(self, *, system, messages, tools) -> AssistantTurn:  # noqa: A002
            for message in messages[::-1]:
                if message.role == "tool":
                    self.result = json.loads(message.text)
                    break
            self.images += sum(len(getattr(m, "images", None) or ()) for m in messages)
            return self.turns.pop(0)

    editor = FakeEditor()
    editor.colors.update({1000: (20, 20, 30), 1004: (40, 40, 50)})
    await editor.request("create_objects", {"objects": [{"id": 8, "x": 345, "y": 15}]})
    provider = Script()
    loop = ToolLoop(link=editor, provider=provider, catalog=catalog.load_catalog(),
                    history=History(token_budget=8000), max_tool_rounds=5, turn_timeout_s=30,
                    max_retries=0, retry_base_s=0.0)
    result = await loop.run(turn_id="t1", message_id="m1", user_text="critique it")
    assert result.status == COMPLETED
    assert provider.result is not None
    assert "LOW_CONTRAST" in {v["code"] for v in provider.result["violations"]}
    assert "attached" in provider.result["image_note"]
    requested = [p.get("channel") for t, p in editor.requests if t == "get_color_channel"]
    assert sorted(requested) == [1000, 1004]


def test_style_drift() -> None:
    """A solid the section's style does not use (its block id or a colour channel) is
    STYLE_DRIFT, as info; one it uses is not."""
    style = {"solids": {"block_ids": [{"id": 1, "share": 1.0}]},
             "palette": {"channels": [{"id": 3, "usage": "block_base"}]}}
    fits = level(obj(1, 1, 345, 15, color_channel_1=3))
    drifts = level(obj(1, 2, 345, 15, color_channel_1=7))
    found = [v for v in run(drifts, style=style)["violations"] if v["code"] == "STYLE_DRIFT"]
    assert found and found[0]["severity"] == "info"
    assert "block 2" in found[0]["detail"] and "channel 7" in found[0]["detail"]
    assert "STYLE_DRIFT" not in codes(run(fits, style=style))
    assert run(drifts, style=style)["verdict"] != "needs_fix"   # info is not an error


def test_a_block_left_on_the_default_channel_drifts_from_a_coloured_style() -> None:
    style = {"solids": {"block_ids": [{"id": 1, "share": 1.0}]},
             "palette": {"channels": [{"id": 3, "usage": "block_base"}]}}
    bare = level(obj(1, 1, 345, 15))
    found = [v for v in run(bare, style=style)["violations"] if v["code"] == "STYLE_DRIFT"]
    assert found and "channel 1004" in found[0]["detail"]
