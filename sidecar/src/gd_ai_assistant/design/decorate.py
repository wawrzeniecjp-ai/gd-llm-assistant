"""Decorators (LEVEL-DESIGN-SPEC.md 11.3): a style profile applied to a region.

Each decorator is a pure function of the snapshot, the region, the profile and a seeded
random generator, returning objects to create (`create_objects` payloads) and, for
`recolor_solids`, colour changes for existing solids. Nothing here touches the editor;
the `decorate` tool writes the result and checks the gameplay invariant (11.6).

Only ids whose role is deco are ever placed (`deco_ids`): an id from the profile that the
role table calls anything else is dropped, so a role-table mistake cannot put a solid or
a hazard into the level. Ids come from the profile, and so from the user's own level,
except the curated `glow` and `background` defaults (11.5).
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping
from typing import Any

from .coords import CELL, Grid
from .level_model import LevelModel
from .roles import Role, RoleTable
from .style import EDGES, GLOW_IDS, NEAR_CELLS, Solids, _face_anchor, solid_cells

DECORATORS = ("recolor_solids", "edges", "fill", "hazard_accent", "near", "background",
              "glow")
#: The curated background defaults (11.5): the game's clouds.
BACKGROUND_IDS = (48, 49, 129, 130)
#: Used when the profile has no background or glow ids and the decorator is asked for.
DEFAULT_BACKGROUND_PER_100_CELLS = 0.6
DEFAULT_GLOW_DENSITY = 0.5
#: Rows of open space above the region's top that background deco may use.
BACKGROUND_ROWS = 8


def default_seed(x_range: Iterable[float]) -> int:
    x0, x1 = sorted(float(v) for v in x_range)
    return (int(x0) * 7919 + int(x1) * 104729) & 0x7FFFFFFF


def deco_ids(choices: Iterable[Mapping[str, Any]], roles: RoleTable) -> list[tuple[int, float]]:
    """(id, share) of the choices whose role is deco; others are dropped (see module)."""
    return [(int(c["id"]), float(c.get("share", 1.0))) for c in choices
            if roles.get(int(c["id"])).role is Role.DECO]


def _pick(rng: random.Random, ids: list[tuple[int, float]]) -> int:
    total = sum(share for _, share in ids)
    roll = rng.uniform(0, total)
    for oid, share in ids:
        roll -= share
        if roll <= 0:
            return oid
    return ids[-1][0]


def _payload(oid: int, x: float, y: float, grid: Grid, rule: Mapping[str, Any],
             rng: random.Random) -> dict[str, Any]:
    props: dict[str, Any] = {}
    layer = rule.get("z_layer")
    if layer and layer != "default":
        props["z_layer"] = layer
    if rule.get("color_1"):
        props["color_channel_1"] = int(rule["color_1"])
    jitter = float(rule.get("rotation_jitter") or 0)
    rotation = float(rule.get("rotation") or 0) + (rng.uniform(-jitter, jitter) if jitter else 0)
    if round(rotation, 2) % 360:
        props["rotation"] = round(rotation, 2)
    lo, hi = (rule.get("scale") or [1.0, 1.0])
    scale = rng.uniform(float(lo), float(hi)) if hi != lo else float(lo)
    if abs(scale - 1.0) > 1e-6:
        props["scale_x"] = props["scale_y"] = round(scale, 3)
    out: dict[str, Any] = {"id": oid, "x": round(x, 2), "y": round(y + grid.ground_top_y, 2)}
    if props:
        out["properties"] = props
    return out


class _Placer:
    """Collects creations, skipping a spot that already holds the same id."""

    def __init__(self, model: LevelModel, x0: float, x1: float) -> None:
        self.x0, self.x1 = x0, x1
        self.taken = {(o.type_id, round(o.x), round(o.y)) for o in model
                      if o.role is Role.DECO and x0 - 60 <= o.x <= x1 + 60}
        self.creates: list[dict[str, Any]] = []

    def add(self, payload: dict[str, Any]) -> bool:
        if not self.x0 <= payload["x"] <= self.x1:
            return False
        key = (payload["id"], round(payload["x"]), round(payload["y"]))
        if key in self.taken:
            return False
        self.taken.add(key)
        self.creates.append(payload)
        return True


def _sites_for(relation: str, solids: Solids, c0: int, c1: int
               ) -> list[tuple[float, float]]:
    if relation in EDGES:
        return [_face_anchor(f, relation) for f in solids.faces(relation) if c0 <= f[0] <= c1]
    if relation == "corner":
        return [(x, y) for x, y, _dx, _dy in solids.corners()
                if c0 * CELL <= x <= (c1 + 1) * CELL]
    if relation == "inside":
        return [(c * CELL + CELL / 2, r * CELL + CELL / 2) for c, r in sorted(solids.cells)
                if c0 <= c <= c1]
    return []


def _near_cells(solids: Solids, c0: int, c1: int, top: int) -> tuple[list, list]:
    near, free = [], []
    for c in range(c0, c1 + 1):
        for r in range(0, top + 1):
            if (c, r) in solids.cells:
                continue
            centre = (c * CELL + CELL / 2, r * CELL + CELL / 2)
            close = any((c + dc, r + dr) in solids.cells
                        for dc in range(-NEAR_CELLS, NEAR_CELLS + 1)
                        for dr in range(-NEAR_CELLS, NEAR_CELLS + 1))
            (near if close else free).append(centre)
    return near, free


def decorate(model: LevelModel, grid: Grid, roles: RoleTable, x_range: Iterable[float],
             profile: Mapping[str, Any], *, decorators: Iterable[str] = DECORATORS,
             density_scale: float = 1.0, seed: int | None = None) -> dict[str, Any]:
    """The decorators' plan for a region: `creates`, `recolors` and `counts`."""
    x0, x1 = sorted(float(v) for v in x_range)
    wanted = list(decorators)
    unknown = [d for d in wanted if d not in DECORATORS]
    if unknown:
        return {"error": f"unknown decorators {unknown}; use {list(DECORATORS)}"}
    rng = random.Random(default_seed((x0, x1)) if seed is None else int(seed))
    scale = max(0.0, float(density_scale))
    region = [o for o in model if x0 <= o.x <= x1]
    solids = solid_cells(model.in_rect(x0 - 4 * CELL, -1e9, x1 + 4 * CELL, 1e9), grid)
    c0, c1 = math.floor(x0 / CELL), math.floor(x1 / CELL)
    top = max((math.floor((o.y - grid.ground_top_y) / CELL) for o in region), default=0)
    placer = _Placer(model, x0, x1)
    counts: dict[str, int] = {}
    notes: list[str] = []
    rules = list(profile.get("deco_rules") or [])

    def run_rules(name: str, relations: Iterable[str],
                  sites_of=lambda rel: _sites_for(rel, solids, c0, c1)) -> None:
        made = 0
        for rule in rules:
            if rule.get("relation") not in relations:
                continue
            ids = deco_ids(rule.get("ids") or [], roles)
            if not ids:
                continue
            dx, dy = (rule.get("offset") or [0.0, 0.0])
            p = min(1.0, float(rule.get("density", 0)) * scale)
            for ax, ay in sites_of(rule["relation"]):
                if rng.random() < p and placer.add(
                        _payload(_pick(rng, ids), ax + dx, ay + dy, grid, rule, rng)):
                    made += 1
        counts[name] = made

    recolors: list[dict[str, Any]] = []
    if "recolor_solids" in wanted:
        solid = profile.get("solids") or {}
        want1, want2 = solid.get("color_1"), solid.get("color_2")
        for o in region:
            if o.role is not Role.SOLID:
                continue
            change: dict[str, Any] = {}
            if want1 and o.color_1 != want1:
                change["color_channel_1"] = int(want1)
            if want2 and o.color_2 != want2:
                change["color_channel_2"] = int(want2)
            if change:
                recolors.append({"uid": o.uid, "set": change})
        counts["recolor_solids"] = len(recolors)
    if "edges" in wanted:
        run_rules("edges", (*EDGES, "corner"))
    if "fill" in wanted:
        run_rules("fill", ("inside",))
    if "hazard_accent" in wanted:
        hazards = [(o.x, o.y - grid.ground_top_y) for o in region if o.role is Role.HAZARD]
        run_rules("hazard_accent", ("on_hazard",), lambda _rel: hazards)
    near_cells, free_cells = _near_cells(solids, c0, c1, top + BACKGROUND_ROWS)
    if "near" in wanted:
        run_rules("near", ("near_solid",), lambda _rel: near_cells)
    if "background" in wanted:
        fill = dict(profile.get("background_fill") or {})
        ids = deco_ids(fill.get("ids") or [], roles)
        per_100 = float(fill.get("density_per_100_cells") or 0)
        if not ids:
            ids = deco_ids(({"id": i} for i in BACKGROUND_IDS), roles)
            per_100 = DEFAULT_BACKGROUND_PER_100_CELLS
            fill.setdefault("z_layer", "b3")
            notes.append("background: the profile has none; the curated clouds are used")
        made = 0
        p = min(1.0, per_100 / 100.0 * scale)
        for ax, ay in free_cells:
            if rng.random() < p and placer.add(_payload(_pick(rng, ids), ax, ay, grid, fill,
                                                        rng)):
                made += 1
        counts["background"] = made
    if "glow" in wanted:
        glow = profile.get("glow") or {}
        ids = deco_ids(glow.get("ids") or [], roles)
        if not ids:
            ids = deco_ids(({"id": i} for i in GLOW_IDS), roles)
            notes.append("glow: the profile has none; the curated light squares are used")
        rule = {"z_layer": "b1", "color_1": None}
        made = 0
        for ax, ay in _sites_for("edge_top", solids, c0, c1):
            if rng.random() < min(1.0, DEFAULT_GLOW_DENSITY * scale) and placer.add(
                    _payload(_pick(rng, ids), ax, ay + CELL / 2, grid, rule, rng)):
                made += 1
        counts["glow"] = made
    out: dict[str, Any] = {"creates": placer.creates, "recolors": recolors, "counts": counts}
    if notes:
        out["notes"] = notes
    return out


def gameplay_signature(model: LevelModel, x_range: Iterable[float]) -> dict[int, tuple]:
    """11.6 (1): every non-deco, non-trigger object of the region, without its colours."""
    x0, x1 = sorted(float(v) for v in x_range)
    return {o.uid: (o.type_id, round(o.x, 3), round(o.y, 3), round(o.rotation, 3),
                    round(o.scale_x, 3), round(o.scale_y, 3), o.flip_x, o.flip_y)
            for o in model if x0 <= o.x <= x1
            and o.role not in (Role.DECO, Role.TRIGGER)}
