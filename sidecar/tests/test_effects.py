"""Effects: trigger macros, their in-game fixtures, and the tools (LEVEL-DESIGN-SPEC.md 12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_decorate import _run

from evals.fake_editor import FakeEditor
from gd_ai_assistant.design import effects as E
from gd_ai_assistant.design.constants import load_constants
from gd_ai_assistant.design.level_model import parse_save_string
from gd_ai_assistant.design.plan import PlanStore, new_plan
from gd_ai_assistant.design.roles import Role, load_role_table
from gd_ai_assistant.design.sim.cube import CubeParams
from gd_ai_assistant.design.sim.verify import verify_section
from gd_ai_assistant.design.timeline import Timeline

FIXTURES = Path(__file__).parent / "fixtures" / "effects"
MUSIC = {"bpm": 120, "offset_ms": 0, "beats_per_bar": 4}
REFERENCE_NAMES = {"color_change", "color_pulse_channel", "color_pulse_group", "move_group",
                   "alpha_fade", "toggle_on", "toggle_off", "shake"}


def _timeline() -> Timeline:
    return Timeline.build([], CubeParams.from_constants(load_constants()))


def _ctx() -> E.Context:
    return E.Context(_timeline(), MUSIC)


# -- fixtures: every macro reproduces a trigger made by hand in the game --------------------


def _fixtures() -> list[Path]:
    return sorted(FIXTURES.glob("*.json"))


def test_every_reference_trigger_was_captured() -> None:
    assert {p.stem for p in _fixtures()} == REFERENCE_NAMES
    macros = {json.loads(p.read_text(encoding="utf-8"))["macro"] for p in _fixtures()}
    assert macros == {m for m, spec in E.MACROS.items() if spec.compile is not None} - {
        "pulse_on_beats", "move_loop"}   # made of the pulse and move triggers


@pytest.mark.parametrize("path", _fixtures(), ids=lambda p: p.stem)
def test_a_macro_compiles_to_its_in_game_fixture(path: Path) -> None:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    captured = parse_save_string(fixture["save"])
    trigger = E.compile_effect(fixture["macro"], {**fixture["params"],
                                                  "at": {"x": fixture["x"]}}, E.Context())[0]
    assert E.TRIGGER_IDS[trigger.kind] == fixture["id"]
    assert E.compare_save(trigger.keys(), captured) == []


@pytest.mark.parametrize("path", _fixtures(), ids=lambda p: p.stem)
def test_a_fixture_reads_back_as_its_macro(path: Path) -> None:
    fixture = json.loads(path.read_text(encoding="utf-8"))
    described = E.describe_trigger(fixture["id"], parse_save_string(fixture["save"]))
    assert described["macro"] == fixture["macro"]
    for name, value in fixture["params"].items():
        if name in ("easing_rate", "blending") and value in (None, False):
            continue
        if name == "easing_rate":
            continue
        got = described.get(name)
        if name == "on" and value is False:
            assert got is False
        else:
            assert got == pytest.approx(value) if isinstance(value, float) else got == value


# -- compiling -----------------------------------------------------------------------------


def test_save_strings_lead_with_id_and_position() -> None:
    trigger = E.compile_effect("color_change", {"channel": 5, "rgb": "#ff8000",
                                                "at": {"x": 300}, "duration_ms": 250},
                               E.Context())[0]
    E.place_in_lane([trigger], [], 0.0)
    assert trigger.save_string() == ("1,899,2,300,3,615,7,255,8,128,9,0,10,0.25,23,5,"
                                      "35,1,36,1,155,1")


def test_keys_come_from_the_property_table() -> None:
    assert E.key("targetGroupID") == 51 and E.key("activateGroup") == 56
    assert E.key("fadeOutDuration") == 47 and E.key("red") == 7
    with pytest.raises(KeyError):
        E.key("noSuchProperty")


def test_at_resolves_ms_x_and_beats() -> None:
    ctx = _ctx()
    ups = _timeline().units_per_second(0)
    assert ctx.resolve_at({"x": 450}) == 450
    assert ctx.resolve_at({"ms": 1000}) == pytest.approx(ups)
    # Bar 2, beat 1 at 120 bpm in 4/4: 2 s in.
    assert ctx.resolve_at({"beat": [2, 1]}) == pytest.approx(2 * ups)
    assert ctx.resolve_at({"beat": [1, 2, 1]}) == pytest.approx(0.75 * ups)
    with pytest.raises(E.EffectError, match="beat"):
        ctx.resolve_at({"beat": [1, 5]})
    with pytest.raises(E.EffectError, match="bpm"):
        E.Context(_timeline(), None).resolve_at({"beat": [1, 1]})


def test_pulse_on_beats_over_sixteen_bars() -> None:
    """M9's bar: 16 bars, every beat, is 64 pulses (the range ends before bar 17)."""
    tl = _timeline()
    x1 = tl.x_at_song_ms(16 * 4 * 500 - 1)
    pulses = E.compile_effect("pulse_on_beats", {"channel": 5, "rgb": [255, 255, 255],
                                                 "x_range": [0, x1]}, _ctx())
    assert len(pulses) == 64
    gaps = {round(b.x - a.x, 3) for a, b in zip(pulses, pulses[1:], strict=False)}
    assert gaps == {round(tl.units_per_second(0) / 2, 3)}
    # Half the gap to the next pulse, by default.
    assert pulses[0].props["fadeOutDuration"] == 0.25
    bars = E.compile_effect("pulse_on_beats", {"channel": 5, "rgb": [255, 255, 255],
                                               "x_range": [0, x1], "every": 4}, _ctx())
    assert len(bars) == 16


def test_move_loop_ends_where_it_started() -> None:
    legs = E.compile_effect("move_loop", {"group": 3, "dx": 2, "period_beats": 2,
                                          "x_range": [0, 3000]}, _ctx())
    assert len(legs) % 2 == 0 and len(legs) >= 4
    assert sum(t.props["moveOffsetX"] for t in legs) == 0
    assert legs[0].props["easingType"] == E.EASINGS.index("sine_in_out")


@pytest.mark.parametrize(("macro", "params", "message"), [
    ("color_change", {"channel": 0, "rgb": [0, 0, 0], "at": {"x": 0}}, "channel"),
    ("color_change", {"channel": 1, "rgb": [0, 0], "at": {"x": 0}}, "rgb"),
    ("color_pulse", {"channel": 1, "group": 2, "rgb": [0, 0, 0], "at": [{"x": 0}]},
     "exactly one"),
    ("move_group", {"group": 1, "dx": 1, "at": {"x": 0}, "easing": "wobbly"}, "easing"),
    ("toggle_group", {"group": 1, "on": "yes", "at": {"x": 0}}, "on"),
    ("shake", {"at": {"x": -10}}, "before the level"),
    ("nope", {}, "no trigger macro"),
])
def test_bad_params_are_explained(macro, params, message) -> None:
    with pytest.raises(E.EffectError, match=message):
        E.compile_effect(macro, params, _ctx())


def test_triggers_stack_up_the_lane() -> None:
    triggers = [E.Trigger("shake", x, {}) for x in (300, 310, 400)]
    E.place_in_lane(triggers, [(305, 20 * 30 + 15)], 0.0)
    assert [t.row for t in triggers] == [21, 22, 20]
    assert triggers[0].y == 21 * 30 + 15


# -- gameplay-affecting triggers -----------------------------------------------------------


def _model(objects):
    from gd_ai_assistant.design.level_model import LevelModel, LevelObject

    roles = load_role_table()
    out = []
    for uid, (type_id, x, y, groups, raw) in enumerate(objects, start=1):
        record = {"object_id": uid, "id": type_id,
                  "properties": {"x": x, "y": y, "groups": groups},
                  "save": ",".join(f"{k},{v}" for k, v in raw.items())}
        out.append(LevelObject.from_record(record, roles))
    return LevelModel(out, revision=1)


def test_a_move_on_a_gameplay_group_is_unverifiable() -> None:
    model = _model([(1, 615, 15, [4], {}), (1, 645, 15, [], {}),
                    (901, 400, 615, [], {51: "4", 28: "30"})])
    spans = E.gameplay_spans([E.Trigger("move", 400, {"targetGroupID": 4})], model)
    assert spans == [{"group": 4, "trigger_x": 400, "x_range": [400, 615],
                      "gameplay_objects": 1}]
    result = verify_section(model, {"x_range": [0, 900]})
    assert result["result"] == "unverifiable"
    assert any("group 4" in u["reason"] for u in result["unverifiable"])


def test_a_colour_pulse_changes_no_gameplay() -> None:
    model = _model([(1, 615, 15, [4], {}), (1006, 400, 615, [], {51: "4", 52: "1"})])
    assert verify_section(model, {"x_range": [0, 900]})["result"] != "unverifiable"
    assert E.gameplay_spans([E.Trigger("pulse", 400, {"targetGroupID": 4})], model) == []


# -- the tools ---------------------------------------------------------------------------------


def _with_music(tmp_path) -> None:
    plan = new_plan("level", "Level")
    plan["music"].update(MUSIC)
    PlanStore(tmp_path).save(plan)


async def test_add_effect_creates_the_triggers_in_one_transaction(tmp_path) -> None:
    editor = FakeEditor()
    editor.add(1, 615, 15)
    _with_music(tmp_path)
    x1 = _timeline().x_at_song_ms(16 * 4 * 500 - 1)
    provider = await _run(editor, tmp_path, [
        ("list_effects", {}),
        ("add_effect", {"macro": "pulse_on_beats", "preview": True,
                        "params": {"channel": 5, "rgb": [255, 255, 255],
                                   "x_range": [0, x1]}}),
        ("add_effect", {"macro": "pulse_on_beats",
                        "params": {"channel": 5, "rgb": [255, 255, 255],
                                   "x_range": [0, x1]}}),
        ("list_effects_in_range", {"cols": [0, 3]}),
    ])
    listed, preview, done, read = provider.results
    assert "pulse_on_beats" in {m["name"] for m in listed["macros"]}
    assert preview["preview"] and preview["triggers"] == 64
    assert preview["first"]["macro"] == "color_pulse"
    assert done["count"] == 64 and done["lane_rows"] == [20]
    assert len(editor.objects) == 65
    assert read["triggers"][0]["macro"] == "color_pulse" and read["triggers"][0]["channel"] == 5
    # One transaction for the whole turn: one revert takes every pulse away.
    txn = editor._last_txn.txn_id  # noqa: SLF001
    assert (await editor.request("revert_transaction", {"txn_id": txn})).ok
    assert len(editor.objects) == 1


async def test_assign_group_then_move_it_reports_the_unverifiable_span(tmp_path) -> None:
    editor = FakeEditor()
    block = editor.add(1, 615, 15)
    provider = await _run(editor, tmp_path, [
        ("add_effect", {"macro": "assign_group", "params": {"uids": [block]}}),
        ("add_effect", {"macro": "move_group",
                        "params": {"group": 1, "dx": 0, "dy": 2, "at": {"x": 300},
                                   "duration_ms": 500}}),
    ])
    assigned, moved = provider.results
    assert assigned["allocated"] and assigned["group"] == 1 and "gameplay" in assigned["note"]
    assert moved["count"] == 1 and moved["unverifiable"][0]["x_range"] == [300, 615]
    trigger = next(o for o in editor.objects.values() if o.type_id == 901)
    assert trigger.extra[E.key("moveOffsetY")] == "60" or trigger.extra[
        E.key("moveOffsetY")] == E._fmt(2 * E.MOVE_UNITS_PER_CELL)  # noqa: SLF001


async def test_add_effect_needs_the_bpm_for_beats(tmp_path) -> None:
    editor = FakeEditor()
    provider = await _run(editor, tmp_path, [
        ("add_effect", {"macro": "toggle_group",
                        "params": {"group": 2, "on": True, "at": {"beat": [1, 1]}}}),
    ])
    assert "bpm" in provider.results[0]["error"]
    assert not editor.objects


def test_trigger_roles_are_triggers() -> None:
    roles = load_role_table()
    assert all(roles.get(i).role is Role.TRIGGER for i in E.TRIGGER_IDS.values())
