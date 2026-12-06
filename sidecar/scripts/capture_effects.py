"""M9 in the game: capture hand-made triggers as fixtures, then check bulk create and revert.

Part 1 -- fixtures (LEVEL-DESIGN-SPEC.md 12.1). You place eight triggers by hand, left
to right, with the exact settings listed when the script starts, and select them all.
The script reads each one's save string (`get_save_properties`), compiles the matching
macro at the same x, prints any difference, and writes `tests/fixtures/effects/*.json`.

Part 2 -- S-L8 and M9's bar. In one transaction each, it creates 100 colour triggers
from save strings, then a 16-bar `pulse_on_beats` (120 bpm, every beat), checks they
exist, reverts, and checks they are gone. It also asks the game for free ids.

Run from `sidecar/`, with `start-sidecar.bat` closed, the game restarted (so the new mod
is loaded) and a level open in the editor:

    uv run python scripts/capture_effects.py

The report goes to `build/m9-effects-report.json` in the repo.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from _harness import ask, ok, run

from gd_ai_assistant.design import effects
from gd_ai_assistant.design.constants import load_constants
from gd_ai_assistant.design.sim.cube import CubeParams
from gd_ai_assistant.design.timeline import Timeline
from gd_ai_assistant.server import SidecarServer

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "effects"

#: (fixture name, trigger, settings to type in the game, macro, params without `at`).
REFERENCES: list[tuple[str, str, str, str, dict[str, Any]]] = [
    ("color_change", "Color", "Color ID 5; colour R 255 G 0 B 0; Fade Time 0.50; "
     "Blending ON; everything else default",
     "color_change", {"channel": 5, "rgb": [255, 0, 0], "duration_ms": 500,
                      "blending": True}),
    ("color_pulse_channel", "Pulse", "Color mode (not HSV); Channel target, ID 5; "
     "colour R 0 G 255 B 255; Fade In 0.10, Hold 0.20, Fade Out 0.30",
     "color_pulse", {"channel": 5, "rgb": [0, 255, 255], "fade_in_ms": 100,
                     "hold_ms": 200, "fade_out_ms": 300}),
    ("color_pulse_group", "Pulse", "Color mode; Group target, Group ID 7; colour R 255 "
     "G 255 B 0; Fade In 0, Hold 0, Fade Out 0.50",
     "color_pulse", {"group": 7, "rgb": [255, 255, 0], "fade_out_ms": 500}),
    ("move_group", "Move", "Target Group ID 8; Move X 30, Move Y -10 (in the editor's "
     "units: three blocks right, one down; check with the move preview); Move Time 1.00; "
     "Easing: Ease In Out, Rate 2.00",
     "move_group", {"group": 8, "dx": 3, "dy": -1, "duration_ms": 1000,
                    "easing": "ease_in_out", "easing_rate": 2}),
    ("alpha_fade", "Alpha", "Group ID 9; Opacity 0.20; Fade Time 0.50",
     "alpha_fade", {"group": 9, "to_opacity": 0.2, "duration_ms": 500}),
    ("toggle_on", "Toggle", "Group ID 10; Activate Group ticked",
     "toggle_group", {"group": 10, "on": True}),
    ("toggle_off", "Toggle", "Group ID 10; Activate Group NOT ticked",
     "toggle_group", {"group": 10, "on": False}),
    ("shake", "Shake", "Strength 2.00; Interval 0.05; Duration 0.50",
     "shake", {"strength": 2, "interval": 0.05, "duration_ms": 500}),
]


async def selected_triggers(server: SidecarServer) -> list[dict[str, Any]]:
    found = await ok(server, "query_objects", {"filters": {"selected_only": True},
                                               "limit": 500})
    return sorted(found.get("objects") or [], key=lambda o: o["x"])


async def capture(server: SidecarServer, report: dict[str, Any]) -> None:
    print("\nPart 1. Place these triggers LEFT TO RIGHT, a few blocks apart, anywhere in the "
          "level. Leave each trigger's other settings at their defaults (not touch or "
          "spawn triggered, no groups on the trigger itself).\n")
    for i, (_, trigger, settings, _, _) in enumerate(REFERENCES, 1):
        print(f"  {i}. {trigger} trigger: {settings}")
    await ask("\nThen select exactly those eight triggers and press Enter here... ")
    picked = await selected_triggers(server)
    if len(picked) != len(REFERENCES):
        raise SystemExit(f"{len(picked)} objects selected; select exactly the "
                         f"{len(REFERENCES)} triggers and run again")
    FIXTURES.mkdir(parents=True, exist_ok=True)
    results = []
    for obj, (name, _, settings, macro, params) in zip(picked, REFERENCES, strict=True):
        props = await ok(server, "get_save_properties", {"object_id": obj["object_id"]})
        captured = {int(p["key"]): str(p.get("value", "")) for p in props["properties"]}
        save = ",".join(f"{k},{v}" for k, v in captured.items())
        expected_id = effects.TRIGGER_IDS[effects.compile_effect(
            macro, {**params, "at": {"x": 0}}, effects.Context())[0].kind]
        compiled = effects.compile_effect(macro, {**params, "at": {"x": obj["x"]}},
                                          effects.Context())[0]
        problems = ([f"object id {obj['id']}, expected {expected_id}: wrong order?"]
                    if obj["id"] != expected_id else [])
        problems += effects.compare_save(compiled.keys(), captured)
        print(f"\n{name}: {'MATCH' if not problems else 'DIFFERS'}\n  in game:  {save}"
              f"\n  compiled: {compiled.save_string()}")
        for problem in problems:
            print(f"    - {problem}")
        (FIXTURES / f"{name}.json").write_text(json.dumps({
            "name": name, "settings": settings, "macro": macro, "params": params,
            "x": obj["x"], "id": obj["id"], "save": save}, indent=1) + "\n",
            encoding="utf-8")
        results.append({"name": name, "match": not problems, "problems": problems,
                        "save": save})
    report["fixtures"] = results


async def bulk(server: SidecarServer, label: str, strings: list[str]) -> dict[str, Any]:
    """Create the strings in one transaction, check them, revert, check they are gone."""
    txn = (await ok(server, "begin_transaction", {"label": label}))["txn_id"]
    made = await ok(server, "create_objects_from_strings",
                    {"objects": [{"save": s} for s in strings]})
    await ok(server, "end_transaction", {"txn_id": txn})
    uids = list(made.get("created") or [])
    present = await ok(server, "query_objects", {"filters": {"ids": uids[:500]},
                                                 "limit": 500})
    await ask(f"  {label}: {len(uids)} created. Look at the editor if you like, then press "
              "Enter to revert... ")
    reverted = await server.request("revert_transaction", {"txn_id": txn})
    after = await ok(server, "query_objects", {"filters": {"ids": uids[:500]}, "limit": 500})
    out = {"asked": len(strings), "created": len(uids), "failed": made.get("failed", 0),
           "present_after_create": present["total_matches"],
           "reverted": reverted.ok, "revert_error": None if reverted.ok else reverted.error,
           "present_after_revert": after["total_matches"]}
    out["pass"] = (out["created"] == len(strings) == out["present_after_create"]
                   and reverted.ok and out["present_after_revert"] == 0)
    print(f"  {label}: {'PASS' if out['pass'] else 'FAIL'} {out}")
    return out


async def checks(server: SidecarServer, report: dict[str, Any]) -> None:
    print("\nPart 2. Bulk create and revert (you can deselect everything first).")
    base = 3000.0
    hundred = []
    for i in range(100):
        trigger = effects.compile_effect(
            "color_change", {"channel": 5 + i % 3, "rgb": [255, 3 * i % 256, 0],
                             "duration_ms": 100, "at": {"x": base + 30 * i}},
            effects.Context())[0]
        effects.place_in_lane([trigger], [], 0.0)
        hundred.append(trigger.save_string())
    report["s_l8"] = await bulk(server, "S-L8: 100 colour triggers", hundred)

    timeline = Timeline.build([], CubeParams.from_constants(load_constants()))
    music = {"bpm": 120, "offset_ms": 0, "beats_per_bar": 4}
    x0 = timeline.x_at(0)
    x1 = timeline.x_at_song_ms(16 * 4 * 500 - 1)
    pulses = effects.compile_effect(
        "pulse_on_beats", {"channel": 5, "rgb": [255, 255, 255], "x_range": [x0, x1]},
        effects.Context(timeline, music))
    effects.place_in_lane(pulses, [], 0.0)
    report["pulse_on_beats_16_bars"] = await bulk(
        server, f"pulse_on_beats, 16 bars ({len(pulses)} pulses)",
        [t.save_string() for t in pulses])

    ids = {}
    for kind in ("group", "color", "item", "editor_layer"):
        response = await server.request("allocate_ids", {"kind": kind, "count": 3})
        ids[kind] = response.result if response.ok else response.error
    excluded = await server.request("allocate_ids", {
        "kind": "group", "count": 2,
        "exclude": list((ids["group"] or {}).get("ids", [])) if isinstance(
            ids["group"], dict) else []})
    ids["group_excluding_first_three"] = excluded.result if excluded.ok else excluded.error
    print(f"  allocate_ids: {ids}")
    report["allocate_ids"] = ids


async def routine(server: SidecarServer) -> dict[str, Any]:
    report: dict[str, Any] = {}
    await capture(server, report)
    await checks(server, report)
    out = ROOT / "build" / "m9-effects-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    matched = sum(f["match"] for f in report["fixtures"])
    print(f"\nFixtures matching: {matched} of {len(report['fixtures'])}. "
          f"S-L8: {report['s_l8']['pass']}. "
          f"16 bars: {report['pulse_on_beats_16_bars']['pass']}. Report: {out}")
    return report


if __name__ == "__main__":
    run(routine)
