"""Two measurements in one game session: the object catalog, and the gameplay camera.

Part 1 -- the catalog. Pages through `list_object_catalog` (the game's ObjectToolbox: id,
sprite frame, grid size) and writes `evals/fixtures/catalog.json`, so the eval's fake
editor answers catalog searches the way the game does instead of with the two-entry seed.

Part 2 -- the camera (LEVEL-DESIGN-SPEC.md 14.2, `BLIND_INPUT`). Replays runs in the
editor's playtest; every sample carries the rectangle of the level on screen
(`view_x1..view_y2`, added to `run_replay` for this). From that it reports where the
player sits across the screen and how wide the view is, at each speed, after a jump, and
in the ship (whose camera holds still vertically). Each run's objects are created in a
transaction and reverted.

Run from `sidecar/`, with `start-sidecar.bat` closed, the game restarted (the new mod
must be loaded) and an EMPTY level open in the editor. Do not touch the game while the
runs play; the playtest shows on screen.

    uv run python scripts/probe_camera_catalog.py

Writes `evals/fixtures/catalog.json` and `build/camera-report.json`.
"""

from __future__ import annotations

import datetime
import json
import statistics
from pathlib import Path
from typing import Any

from _harness import ok, run
from calibrate import Runner, cell, press, probe_level

from gd_ai_assistant.design.level_model import LevelModel, LevelObject
from gd_ai_assistant.design.roles import load_role_table
from gd_ai_assistant.design.sim.verify import verify_section
from gd_ai_assistant.server import SidecarServer

ROOT = Path(__file__).resolve().parents[2]
CATALOG = Path(__file__).resolve().parents[1] / "evals" / "fixtures" / "catalog.json"
REPORT = ROOT / "build" / "camera-report.json"
TODAY = datetime.date.today().isoformat()

SPEED_PORTALS = [("1x", None), ("0.5x", 200), ("2x", 202), ("3x", 203), ("4x", 1334)]
SHIP_PORTAL = 13


async def dump_catalog(server: SidecarServer) -> dict[str, Any]:
    entries: list[list[Any]] = []
    offset = 0
    while True:
        page = await ok(server, "list_object_catalog", {"offset": offset, "limit": 500})
        for entry in page.get("entries") or []:
            entries.append([entry["id"], entry.get("frame"), entry.get("grid_size")])
        nxt = page.get("next_offset")
        if not isinstance(nxt, int) or nxt <= offset:
            break
        offset = nxt
    entries.sort(key=lambda e: e[0])
    CATALOG.parent.mkdir(parents=True, exist_ok=True)
    CATALOG.write_text(json.dumps({
        "recorded": TODAY,
        "source": "list_object_catalog (ObjectToolbox), scripts/probe_camera_catalog.py",
        "columns": ["id", "frame", "grid_size"],
        "entries": entries,
    }, separators=(",", ":")) + "\n", encoding="utf-8")
    framed = sum(1 for e in entries if e[1])
    sized = sum(1 for e in entries if e[2])
    print(f"catalog: {len(entries)} ids, {framed} with a frame, {sized} with a grid size "
          f"-> {CATALOG}")
    return {"ids": len(entries), "with_frame": framed, "with_grid_size": sized}


def view_stats(trace: dict[str, Any], skip: int = 60) -> dict[str, Any] | None:
    """Where the player sits in the view, from the samples after the first `skip` ticks
    (the camera eases in at the start)."""
    keys = ("tick", "x", "y", "view_x1", "view_x2", "view_y1", "view_y2")
    if not all(trace.get(k) for k in keys):
        return None
    rows = [r for r in zip(*(trace[k] for k in keys), strict=False) if r[0] >= skip]
    if not rows:
        return None
    widths = [r[4] - r[3] for r in rows]
    heights = [r[6] - r[5] for r in rows]
    frac_x = [(r[1] - r[3]) / (r[4] - r[3]) for r in rows if r[4] > r[3]]
    frac_y = [(r[2] - r[5]) / (r[6] - r[5]) for r in rows if r[6] > r[5]]
    ahead = [r[4] - r[1] for r in rows]

    def span(values: list[float]) -> list[float]:
        return [round(min(values), 3), round(statistics.median(values), 3),
                round(max(values), 3)]

    return {"samples": len(rows), "width": span(widths), "height": span(heights),
            "player_screen_x": span(frac_x), "player_screen_y": span(frac_y),
            "units_ahead": span(ahead),
            "view_y1": span([r[5] for r in rows]), "view_y2": span([r[6] for r in rows])}


def climb() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Eight one-block steps, five columns each, and the solver's presses up them (the
    middle of each window), so the run climbs about eight blocks without dying."""
    roles = load_role_table()
    cells = [(c, row) for i, start in enumerate(range(14, 54, 5))
             for c in range(start, start + 5) for row in range(i + 1)]
    objects = [{"id": 1, "x": cell(c, row)[0], "y": cell(c, row)[1]} for c, row in cells]
    model = LevelModel([LevelObject.from_record(
        {"object_id": n + 1, "id": 1, "properties": {"x": o["x"], "y": o["y"]}, "save": ""},
        roles) for n, o in enumerate(objects)], revision=1)
    result = verify_section(model, {"x_range": [0, 30 * 54 + 300]})
    if result["result"] != "possible":
        raise SystemExit(f"the climb does not verify: {result['result']}")
    inputs = [t for step in result["route"]
              for t in press(sum(step["window_ticks"]) // 2)]
    return objects, inputs


async def camera(server: SidecarServer) -> dict[str, Any]:
    r = Runner(server)
    out: dict[str, Any] = {"runs": {}}

    async def one(label: str, objects: list[dict[str, Any]], inputs: list[dict[str, Any]],
                  ticks: int) -> None:
        async with probe_level(server, label, objects):
            result = await r.replay(inputs, ticks)
        trace = result.get("trace") or {}
        stats = view_stats(trace)
        out["runs"][label] = {"stats": stats, "screen": result.get("screen"),
                              "outcome": result.get("outcome"),
                              "trace": {k: trace.get(k) for k in (
                                  "tick", "x", "y", "mode", "view_x1", "view_x2",
                                  "view_y1", "view_y2")}}
        if stats is None:
            print(f"  {label}: no view in the trace -- is the new mod loaded?")
            return
        print(f"  {label}: width {stats['width'][1]:.1f}, player at "
              f"{stats['player_screen_x'][1]:.3f} across ({stats['units_ahead'][1]:.0f} "
              f"units ahead), height {stats['height'][1]:.1f}")
        out.setdefault("screen", result.get("screen"))

    print("\nPart 2: the camera. Runs play in the editor's playtest; do not touch the game.")
    for speed, portal in SPEED_PORTALS:
        objects = []
        if portal is not None:
            x, y = cell(6, 0)
            objects = [{"id": portal, "x": x, "y": y}]
        await one(f"run {speed}", objects, [], 600)
    # A jump from flat ground, and a climb: does the camera follow the player up?
    await one("jump 1x", [], press(120), 300)
    stairs, presses = climb()
    await one("climb 1x", stairs, presses, 1100)
    # The ship: the camera locks to the portal's band.
    x, y = cell(6, 2)
    await one("ship 1x", [{"id": SHIP_PORTAL, "x": x, "y": y}],
              [{"tick": 120, "action": "press"}, {"tick": 160, "action": "release"}], 500)
    return out


async def routine(server: SidecarServer) -> dict[str, Any]:
    report = {"recorded": TODAY, "catalog": await dump_catalog(server)}
    report["camera"] = await camera(server)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(f"\nReport: {REPORT}")
    return report


if __name__ == "__main__":
    run(routine)
