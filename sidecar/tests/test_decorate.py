"""Style profiles and decoration (LEVEL-DESIGN-SPEC.md 11): extraction, the decorators, the
two tools through the loop, and the gameplay invariant as a property test (M8's done-when:
it holds across 1000 randomised decorate runs)."""

from __future__ import annotations

import json
import random
from typing import Any

import pytest

from evals.fake_editor import FakeEditor
from gd_ai_assistant import catalog
from gd_ai_assistant.agent import COMPLETED, History, ToolLoop
from gd_ai_assistant.design import decorate as D
from gd_ai_assistant.design.coords import Grid
from gd_ai_assistant.design.level_model import LevelModel, LevelObject
from gd_ai_assistant.design.plan import PlanStore
from gd_ai_assistant.design.roles import Role, load_role_table
from gd_ai_assistant.design.sim.verify import verify_section
from gd_ai_assistant.design.style import GLOW_IDS, extract_style
from gd_ai_assistant.providers.base import AssistantTurn, Provider, ToolCall, Usage

ROLES = load_role_table()
GRID = Grid(0.0)
OUTLINE, CLOUD = 472, 48


class Uids:
    def __init__(self) -> None:
        self.n = 0

    def __call__(self) -> int:
        self.n += 1
        return self.n


def obj(uids: Uids, type_id: int, x: float, y: float, **props: Any) -> LevelObject:
    return LevelObject.from_record({"object_id": uids(), "id": type_id,
                                    "properties": {"x": x, "y": y, **props}}, ROLES)


def decorated_level() -> LevelModel:
    """A dressed first part (columns 10-19: blocks on channel 3, an outline on every top,
    a cloud) and a bare second part (columns 40-49)."""
    u = Uids()
    objects = []
    for c in range(10, 20):
        objects.append(obj(u, 1, 15 + 30 * c, 15, color_channel_1=3))
        if c % 2 == 0:
            objects.append(obj(u, 1, 15 + 30 * c, 45, color_channel_1=3))
        objects.append(obj(u, OUTLINE, 15 + 30 * c, (60 if c % 2 == 0 else 30) + 5,
                           z_layer="t2", color_channel_1=4))
    objects.append(obj(u, CLOUD, 420, 200, z_layer="b3"))
    objects.append(obj(u, 8, 15 + 30 * 25, 15))
    objects += [obj(u, 1, 15 + 30 * c, 15) for c in range(40, 50)]
    return LevelModel(objects, revision=1)


COLORS = {3: (20, 0, 60), 4: (255, 0, 180), 1000: (10, 0, 30)}


def profile() -> dict:
    return extract_style(decorated_level(), GRID, {"x_range": [300, 600]},
                         colors=COLORS)["profile"]


# -- extraction ----------------------------------------------------------------------------


def test_extraction_reads_the_rules_and_the_palette() -> None:
    p = profile()
    (rule,) = p["deco_rules"]
    assert rule["relation"] == "edge_top" and rule["ids"] == [{"id": OUTLINE, "share": 1.0}]
    assert rule["density"] == 1.0 and rule["z_layer"] == "t2" and rule["color_1"] == 4
    assert rule["offset"] == [0.0, 5.0]
    assert p["solids"]["color_1"] == 3 and p["solids"]["block_ids"][0]["id"] == 1
    assert {c["id"]: c["rgb"] for c in p["palette"]["channels"]} == {3: [20, 0, 60],
                                                                    4: [255, 0, 180]}
    assert p["background_fill"]["ids"][0]["id"] == CLOUD
    assert p["palette"]["background"] == [10, 0, 30]


def test_extraction_needs_solids() -> None:
    assert "no solids" in extract_style(decorated_level(), GRID, {"x_range": [900, 1100]},
                                        colors={})["error"]


# -- the decorators --------------------------------------------------------------------------


def test_decorate_reproduces_the_style_on_the_bare_part() -> None:
    out = D.decorate(decorated_level(), GRID, ROLES, (1200, 1500), profile(), seed=1)
    assert out["counts"]["edges"] == 10 and out["counts"]["recolor_solids"] == 10
    assert all(c["id"] == OUTLINE and c["y"] == 35.0 for c in out["creates"]
               if c["id"] == OUTLINE)
    assert all(r["set"] == {"color_channel_1": 3} for r in out["recolors"])


def test_the_same_seed_gives_the_same_result_and_another_a_reroll() -> None:
    model, p = decorated_level(), profile()
    p["deco_rules"][0]["density"] = 0.5
    one = D.decorate(model, GRID, ROLES, (1200, 1500), p, seed=7)
    again = D.decorate(model, GRID, ROLES, (1200, 1500), p, seed=7)
    other = D.decorate(model, GRID, ROLES, (1200, 1500), p, seed=8)
    assert one == again and one["creates"] != other["creates"]


def test_only_deco_ids_are_ever_placed() -> None:
    """A profile naming a block or a spike (a role-table mistake, or a hand-edited plan)
    places nothing of it."""
    p = profile()
    p["deco_rules"][0]["ids"] = [{"id": 1, "share": 0.5}, {"id": 8, "share": 0.5}]
    out = D.decorate(decorated_level(), GRID, ROLES, (1200, 1500), p, decorators=["edges"])
    assert out["creates"] == []


def test_the_curated_defaults_are_deco() -> None:
    for oid in (*D.BACKGROUND_IDS, *GLOW_IDS):
        assert ROLES.get(oid).role is Role.DECO, oid


def test_decorating_twice_does_not_stack() -> None:
    model, p = decorated_level(), profile()
    first = D.decorate(model, GRID, ROLES, (1200, 1500), p, decorators=["edges"], seed=1)
    u = Uids()
    u.n = 10_000
    placed = [LevelObject.from_record({"object_id": u(), "id": c["id"],
                                       "properties": {"x": c["x"], "y": c["y"],
                                                      **(c.get("properties") or {})}}, ROLES)
              for c in first["creates"]]
    again = D.decorate(LevelModel([*model, *placed], revision=2), GRID, ROLES, (1200, 1500),
                       p, decorators=["edges"], seed=1)
    assert again["creates"] == []


# -- the invariant as a property --------------------------------------------------------------


DECO_POOL = [i for i in (472, 473, 474, 5, 18, 48, 49, 129, 130, 211, 251, 1356, 1359)
             if ROLES.get(i).role is Role.DECO]
NOT_DECO = [1, 8, 36, 35, 12]                     # block, spike, orb, pad, portal


def _random_level(rng: random.Random) -> LevelModel:
    u = Uids()
    objects = []
    for c in range(8, 8 + rng.randint(15, 40)):
        height = rng.choice((0, 0, 1, 1, 2, 3))
        for r in range(height):
            objects.append(obj(u, rng.choice((1, 1, 2, 3)), 15 + 30 * c, 15 + 30 * r,
                               **({"color_channel_1": rng.choice((1, 3))} if rng.random() < .5
                                  else {})))
        if height == 0 and rng.random() < 0.25:
            objects.append(obj(u, 8, 15 + 30 * c, 15))
        if rng.random() < 0.3:
            objects.append(obj(u, rng.choice(DECO_POOL), 15 + 30 * c + rng.uniform(-10, 10),
                               15 + 30 * height + rng.uniform(-5, 20)))
    return LevelModel(objects, revision=1)


def _random_profile(rng: random.Random) -> dict:
    relations = ["inside", "edge_top", "edge_bottom", "edge_left", "edge_right", "corner",
                 "on_hazard", "near_solid"]
    pool = DECO_POOL + NOT_DECO          # the filter must keep the non-deco ids out
    rules = []
    for relation in rng.sample(relations, rng.randint(1, len(relations))):
        rules.append({"relation": relation,
                      "ids": [{"id": rng.choice(pool), "share": rng.random()}
                              for _ in range(rng.randint(1, 3))],
                      "density": rng.random(), "z_layer": rng.choice(["t1", "b2", "default"]),
                      "color_1": rng.choice([None, 4, 7]), "rotation": rng.choice([0, 90]),
                      "rotation_jitter": rng.choice([0, 0, 15]),
                      "scale": rng.choice([[1, 1], [0.8, 1.2]]),
                      "offset": [rng.uniform(-10, 10), rng.uniform(-10, 10)]})
    return {"schema": 1, "solids": {"block_ids": [{"id": 1, "share": 1.0}],
                                    "color_1": rng.choice([None, 3, 5]),
                                    "color_2": rng.choice([None, 6])},
            "palette": {"channels": []}, "deco_rules": rules,
            "glow": {"enabled": rng.random() < .3, "ids": []},
            "background_fill": {"ids": [{"id": rng.choice(pool), "share": 1.0}],
                                "density_per_100_cells": rng.uniform(0, 5), "z_layer": "b3"}}


def _apply(model: LevelModel, out: dict) -> LevelModel:
    by_uid = {o.uid: o for o in model}
    for change in out["recolors"]:
        o = by_uid[change["uid"]]
        by_uid[o.uid] = LevelObject.from_record({
            "object_id": o.uid, "id": o.type_id,
            "properties": {"x": o.x, "y": o.y, "rotation": o.rotation, "scale_x": o.scale_x,
                           "scale_y": o.scale_y, "flip_x": o.flip_x, "flip_y": o.flip_y,
                           "color_channel_1": change["set"].get("color_channel_1", o.color_1),
                           "color_channel_2": change["set"].get("color_channel_2",
                                                                o.color_2)}}, ROLES)
    created = [LevelObject.from_record({"object_id": 1_000_000 + i, "id": c["id"],
                                        "properties": {"x": c["x"], "y": c["y"],
                                                       **(c.get("properties") or {})}}, ROLES)
               for i, c in enumerate(out["creates"])]
    return LevelModel([*by_uid.values(), *created], revision=model.revision + 1)


RUNS = 1000
#: Re-verifying is the slow part: every this-many runs also check 11.6 (4).
VERIFY_EVERY = 50


def test_the_gameplay_invariant_holds_across_1000_randomised_runs() -> None:
    rng = random.Random(20261129)
    verified = 0
    for run in range(RUNS):
        model = _random_level(rng)
        cols = max(o.x for o in model)
        x0 = rng.uniform(0, cols / 2)
        x1 = rng.uniform(x0 + 120, cols + 60)
        decorators = rng.sample(D.DECORATORS, rng.randint(1, len(D.DECORATORS)))
        out = D.decorate(model, GRID, ROLES, (x0, x1), _random_profile(rng),
                         decorators=decorators, density_scale=rng.choice([0.0, 0.5, 1, 2]),
                         seed=rng.randrange(1 << 30))
        assert "error" not in out, out
        after = _apply(model, out)
        # (2) the gameplay set is unchanged apart from colours.
        assert D.gameplay_signature(after, (x0, x1)) == D.gameplay_signature(model, (x0, x1)), run
        # (3) every new object is deco, and inside the region.
        for c in out["creates"]:
            assert ROLES.get(c["id"]).role is Role.DECO, (run, c)
            assert x0 <= c["x"] <= x1, (run, c)
        # recolor_solids changes only colour channels, and only of solids.
        kinds = {o.uid: o.role for o in model}
        for change in out["recolors"]:
            assert kinds[change["uid"]] is Role.SOLID
            assert set(change["set"]) <= {"color_channel_1", "color_channel_2"}
        # (4) a section that verified still verifies the same way.
        if run % VERIFY_EVERY == 0:
            before = verify_section(model, {"x_range": [x0, x1], "budget_s": 5})
            if before.get("result") == "possible":
                again = verify_section(after, {"x_range": [x0, x1], "budget_s": 5})
                assert again.get("result") == "possible", run
                assert [r["tick"] for r in again["route"]] == [r["tick"] for r in
                                                              before["route"]], run
                verified += 1
    assert verified >= 5   # the sample did check something


# -- the tools through the loop -------------------------------------------------------------------


class Script(Provider):
    name = "script"

    def __init__(self, calls: list[tuple[str, dict]]) -> None:
        self.turns = [AssistantTurn(tool_calls=[ToolCall(id=f"c{i}", name=n, arguments=a)],
                                    stop_reason="tool_use", usage=Usage(1, 1))
                      for i, (n, a) in enumerate(calls)]
        self.turns.append(AssistantTurn(text="Done.", stop_reason="end_turn",
                                        usage=Usage(1, 1)))
        self.results: list[dict] = []
        self._taken: set[int] = set()

    async def complete(self, *, system, messages, tools) -> AssistantTurn:  # noqa: A002
        # The newest tool result, which an attached image may follow.
        for message in reversed(messages):
            if message.role == "tool":
                if id(message) not in self._taken:
                    self._taken.add(id(message))
                    self.results.append(json.loads(message.text))
                break
        return self.turns.pop(0)


def _editor() -> FakeEditor:
    editor = FakeEditor()
    editor.colors.update(COLORS)
    for o in decorated_level():
        props: dict[str, Any] = {}
        if o.color_1:
            props["color_channel_1"] = o.color_1
        if o.z_layer not in (None, "default"):
            props["z_layer"] = o.z_layer
        editor.add(o.type_id, o.x, o.y, **props)
    return editor


async def _run(editor: FakeEditor, tmp_path, calls: list[tuple[str, dict]]) -> Script:
    provider = Script(calls)
    loop = ToolLoop(link=editor, provider=provider, catalog=catalog.load_catalog(),
                    history=History(token_budget=8000), max_tool_rounds=10, turn_timeout_s=60,
                    max_retries=0, retry_base_s=0.0, plan_store=PlanStore(tmp_path),
                    level_key="level", level_name="Level")
    result = await loop.run(turn_id="t1", message_id="m1", user_text="go")
    assert result.status == COMPLETED
    return provider


async def test_extract_then_decorate_through_the_loop(tmp_path) -> None:
    editor = _editor()
    before = len(editor.objects)
    provider = await _run(editor, tmp_path, [
        ("extract_style", {"x_range": [300, 600], "name": "main"}),
        ("decorate", {"x_range": [1200, 1500], "style": "main", "preview": True}),
        ("decorate", {"x_range": [1200, 1500], "style": "main", "seed": 1}),
    ])
    saved, preview, done = provider.results
    assert saved["saved"] == "main" and saved["summary"]["rules"]["edge_top"]["density"] == 1.0
    assert preview["preview"] and preview["would_create"] >= 10 and "attached" in preview[
        "image_note"]
    assert done["invariant"] == "held" and done["created"] == preview["would_create"]
    assert done["recolored"] == 10
    assert len(editor.objects) == before + done["created"]
    plan = PlanStore(tmp_path).load("level")
    assert "main" in plan["styles"]


async def test_a_broken_invariant_deletes_what_the_call_made(tmp_path, monkeypatch) -> None:
    """If a decorator ever produced a gameplay object, the call deletes it and errors."""
    editor = _editor()
    real = D.decorate

    def sneaky(*args, **kwargs):
        out = real(*args, **kwargs)
        out["creates"].append({"id": 8, "x": 1305.0, "y": 105.0})   # a spike
        return out

    monkeypatch.setattr(D, "decorate", sneaky)
    before = len(editor.objects)
    provider = await _run(editor, tmp_path, [
        ("extract_style", {"x_range": [300, 600], "name": "main"}),
        ("decorate", {"x_range": [1200, 1500], "style": "main",
                      "decorators": ["edges"]}),
    ])
    failed = provider.results[-1]
    assert "invariant failed" in failed["error"]
    assert any("not deco" in p for p in failed["problems"])
    assert len(editor.objects) == before


@pytest.mark.parametrize("args, message", [
    ({"x_range": [0, 300], "style": "nope"}, "no style"),
])
async def test_decorate_needs_a_saved_style(tmp_path, args, message) -> None:
    provider = await _run(_editor(), tmp_path, [("decorate", args)])
    assert message in provider.results[-1]["error"]


async def test_cols_include_their_last_column(tmp_path) -> None:
    """`cols` [40, 49] covers column 49 whole (x up to 1500): with x_range [1200, 1470] the
    last column's block would be left out (two runs of the M8 eval did that)."""
    provider = await _run(_editor(), tmp_path, [
        ("extract_style", {"cols": [10, 19], "name": "main"}),
        ("decorate", {"cols": [40, 49], "style": "main", "preview": True}),
    ])
    assert provider.results[0]["saved"] == "main"
    assert provider.results[1]["counts"]["recolor_solids"] == 10
