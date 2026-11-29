"""Style profiles (LEVEL-DESIGN-SPEC.md 11.1): how a region is decorated, as statistics.

`extract_style` reads a region the user points at: which blocks its solids use and in
which colours, and for each deco object its relation to the nearest solid (11.1.1). Each
relation becomes a rule: the ids used (with shares), the density (objects over the
candidate sites of that relation), and how they are placed (layer, colour, rotation,
scale, and their offset from the site, which `decorate` reproduces). Pure: the snapshot
and the colour channels the agent read, nothing else.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .coords import CELL, Grid
from .level_model import LevelModel, LevelObject
from .roles import Role

SCHEMA = 1
HALF = CELL / 2
#: Relations in order of precedence (11.1.1).
RELATIONS = ("inside", "edge_top", "edge_bottom", "edge_left", "edge_right", "corner",
             "on_hazard", "near_solid", "free")
EDGES = ("edge_top", "edge_bottom", "edge_left", "edge_right")
#: `near_solid`: within this many cells of a solid.
NEAR_CELLS = 3
#: The glow objects the curated table knows (11.5): the game's light squares.
GLOW_IDS = (211, 251, 259, 266)
BACKGROUND_CHANNEL, GROUND_CHANNEL = 1000, 1001


@dataclass(frozen=True)
class Solids:
    """The solid cells of a region, for faces and corners."""

    cells: frozenset[tuple[int, int]]

    def exposed(self, cell: tuple[int, int], side: str) -> bool:
        c, r = cell
        neighbour = {"edge_top": (c, r + 1), "edge_bottom": (c, r - 1),
                     "edge_left": (c - 1, r), "edge_right": (c + 1, r)}[side]
        if side == "edge_bottom" and r == 0:
            return False  # the bottom of row 0 sits on the ground
        return neighbour not in self.cells

    def faces(self, side: str) -> list[tuple[int, int]]:
        return sorted(cell for cell in self.cells if self.exposed(cell, side))

    def corners(self) -> list[tuple[float, float, int, int]]:
        """Exposed convex corners as (x, y, dx, dy): the point and the way it faces."""
        out = []
        for c, r in sorted(self.cells):
            for dx, dy, h, v in ((-1, 1, "edge_left", "edge_top"),
                                 (1, 1, "edge_right", "edge_top"),
                                 (-1, -1, "edge_left", "edge_bottom"),
                                 (1, -1, "edge_right", "edge_bottom")):
                if self.exposed((c, r), h) and self.exposed((c, r), v):
                    out.append((c * CELL + (CELL if dx > 0 else 0),
                                r * CELL + (CELL if dy > 0 else 0), dx, dy))
        return out


def solid_cells(objects: Iterable[LevelObject], grid: Grid) -> Solids:
    """The cells solids cover: each solid's hitbox, cell by cell (a 30-unit block is one)."""
    cells: set[tuple[int, int]] = set()
    for o in objects:
        if o.role is not Role.SOLID:
            continue
        box = o.role_entry.hitbox
        w = (box.w if box else CELL) * abs(o.scale_x or 1.0)
        h = (box.h if box else CELL) * abs(o.scale_y or 1.0)
        if round(o.rotation) % 180 == 90:
            w, h = h, w
        x0, x1 = o.x - w / 2, o.x + w / 2
        y0, y1 = o.y - grid.ground_top_y - h / 2, o.y - grid.ground_top_y + h / 2
        for c in range(math.floor(x0 / CELL + 1e-6), math.ceil(x1 / CELL - 1e-6)):
            for r in range(math.floor(y0 / CELL + 1e-6), math.ceil(y1 / CELL - 1e-6)):
                cells.add((c, r))
    return Solids(frozenset(cells))


def _face_anchor(cell: tuple[int, int], side: str) -> tuple[float, float]:
    """The middle of a cell's face, in level units above the ground."""
    c, r = cell
    x, y = c * CELL + HALF, r * CELL + HALF
    return {"edge_top": (x, y + HALF), "edge_bottom": (x, y - HALF),
            "edge_left": (x - HALF, y), "edge_right": (x + HALF, y)}[side]


def classify(obj: LevelObject, solids: Solids, hazards: list[LevelObject], grid: Grid
             ) -> tuple[str, tuple[float, float], tuple[float, float]]:
    """(relation, the site's anchor, the object's offset from it), in units above the
    ground. The anchor is a face's middle, a corner's point, a cell's centre or a hazard's
    centre; `free` and `near_solid` anchor at the object's own cell."""
    x, y = obj.x, obj.y - grid.ground_top_y
    cell = (math.floor(x / CELL), math.floor(y / CELL))
    if cell in solids.cells:
        anchor = (cell[0] * CELL + HALF, cell[1] * CELL + HALF)
        return "inside", anchor, (x - anchor[0], y - anchor[1])
    best: tuple[float, str, tuple[float, float]] | None = None
    for side in EDGES:
        dc, dr = {"edge_top": (0, -1), "edge_bottom": (0, 1), "edge_left": (1, 0),
                  "edge_right": (-1, 0)}[side]
        owner = (cell[0] + dc, cell[1] + dr)
        if owner in solids.cells and solids.exposed(owner, side):
            ax, ay = _face_anchor(owner, side)
            distance = abs(y - ay) if side in ("edge_top", "edge_bottom") else abs(x - ax)
            if distance <= HALF and (best is None or distance < best[0]):
                best = (distance, side, (ax, ay))
    if best is not None:
        _, side, anchor = best
        return side, anchor, (x - anchor[0], y - anchor[1])
    for cx, cy, _dx, _dy in solids.corners():
        if math.hypot(x - cx, y - cy) <= HALF:
            return "corner", (cx, cy), (x - cx, y - cy)
    for h in hazards:
        hy = h.y - grid.ground_top_y
        if abs(x - h.x) <= CELL and abs(y - hy) <= CELL:
            return "on_hazard", (h.x, hy), (x - h.x, y - hy)
    own = (cell[0] * CELL + HALF, cell[1] * CELL + HALF)
    reach = NEAR_CELLS
    near = any((cell[0] + dc, cell[1] + dr) in solids.cells
               for dc in range(-reach, reach + 1) for dr in range(-reach, reach + 1))
    return ("near_solid" if near else "free"), own, (x - own[0], y - own[1])


def candidate_cells(solids: Solids, c0: int, c1: int, r0: int, r1: int
                    ) -> dict[str, int]:
    """How many sites of each relation the region offers: the density's denominator."""
    out = {side: len([f for f in solids.faces(side) if c0 <= f[0] <= c1]) for side in EDGES}
    out["inside"] = len([s for s in solids.cells if c0 <= s[0] <= c1])
    out["corner"] = len([k for k in solids.corners() if c0 * CELL <= k[0] <= (c1 + 1) * CELL])
    near = free = 0
    for c in range(c0, c1 + 1):
        for r in range(max(0, r0), r1 + 1):
            if (c, r) in solids.cells:
                continue
            if any((c + dc, r + dr) in solids.cells for dc in range(-NEAR_CELLS, NEAR_CELLS + 1)
                   for dr in range(-NEAR_CELLS, NEAR_CELLS + 1)):
                near += 1
            else:
                free += 1
    out["near_solid"], out["free"] = near, free
    return out


def _shares(counter: Counter) -> list[dict[str, Any]]:
    total = sum(counter.values()) or 1
    return [{"id": k, "share": round(v / total, 3)} for k, v in counter.most_common()]


def _layer(obj: LevelObject) -> str:
    layer = obj.z_layer
    if layer in (None, 0, "default"):
        return "default"
    return str(layer).lower()


def extract_style(model: LevelModel, grid: Grid, args: Mapping[str, Any], *,
                  colors: Mapping[int, tuple[int, int, int]] | None = None) -> dict[str, Any]:
    """`extract_style { x_range, y_range?, name }` (11.2): the profile, and a summary."""
    x_range = args.get("x_range")
    if not x_range or len(x_range) != 2:
        return {"error": "give `x_range` as [start, end] in level units"}
    x0, x1 = sorted(float(v) for v in x_range)
    ylo, yhi = sorted(float(v) for v in args["y_range"]) if args.get("y_range") \
        else (-1e9, 1e9)
    colors = dict(colors or {})
    region = [o for o in model if x0 <= o.x <= x1 and ylo <= o.y <= yhi]
    solids_objs = [o for o in region if o.role is Role.SOLID]
    if not solids_objs:
        return {"error": "the region has no solids: a style is read from how a decorated "
                         "part of the level dresses its blocks"}
    deco = [o for o in region if o.role is Role.DECO]
    hazards = [o for o in region if o.role is Role.HAZARD]
    solids = solid_cells(model.in_rect(x0 - 4 * CELL, -1e9, x1 + 4 * CELL, 1e9), grid)
    c0, c1 = math.floor(x0 / CELL), math.floor(x1 / CELL)
    top = max((math.floor((o.y - grid.ground_top_y) / CELL) for o in region), default=0)
    sites = candidate_cells(solids, c0, c1, 0, top + 2)

    by_relation: dict[str, list[tuple[LevelObject, tuple[float, float]]]] = {}
    glow_ids: Counter = Counter()
    for o in deco:
        if o.type_id in GLOW_IDS:
            glow_ids[o.type_id] += 1
            continue
        relation, _anchor, offset = classify(o, solids, hazards, grid)
        by_relation.setdefault(relation, []).append((o, offset))

    rules = []
    background = None
    for relation in RELATIONS:
        members = by_relation.get(relation) or []
        if not members:
            continue
        objs = [o for o, _ in members]
        offsets = [off for _, off in members]
        ids = Counter(o.type_id for o in objs)
        layer = Counter(_layer(o) for o in objs).most_common(1)[0][0]
        color = Counter(o.color_1 for o in objs).most_common(1)[0][0]
        rotations = [round(o.rotation) % 360 for o in objs]
        common = Counter(rotations).most_common(1)[0][0]
        jitter = max(min(abs(r - common), 360 - abs(r - common)) for r in rotations)
        scales = [o.scale_x or 1.0 for o in objs]
        if relation == "free":
            background = {"ids": _shares(ids),
                          "density_per_100_cells": round(100 * len(objs)
                                                         / max(1, sites["free"]), 2),
                          "z_layer": layer, "color_1": color}
            continue
        offset = (sorted(o[0] for o in offsets)[len(offsets) // 2],
                  sorted(o[1] for o in offsets)[len(offsets) // 2])
        rules.append({"relation": relation, "ids": _shares(ids),
                      "density": round(min(1.0, len(objs) / max(1, sites.get(relation, 1))),
                                       3),
                      "z_layer": layer, "color_1": color, "rotation": common,
                      "rotation_jitter": jitter,
                      "scale": [round(min(scales), 2), round(max(scales), 2)],
                      "offset": [round(offset[0], 1), round(offset[1], 1)],
                      "count": len(objs)})

    block_ids = Counter(o.type_id for o in solids_objs)
    solid_c1 = Counter(o.color_1 for o in solids_objs).most_common(1)[0][0]
    solid_c2 = Counter(o.color_2 for o in solids_objs).most_common(1)[0][0]
    channels: dict[int, str] = {}
    if solid_c1:
        channels[solid_c1] = "block_base"
    if solid_c2:
        channels.setdefault(solid_c2, "block_detail")
    for rule in rules:
        if rule["color_1"]:
            channels.setdefault(rule["color_1"], f"deco_{rule['relation']}")
    if background and background["color_1"]:
        channels.setdefault(background["color_1"], "deco_background")
    profile = {
        "schema": SCHEMA,
        "source_region": {"x_range": [x0, x1],
                          **({"y_range": list(args["y_range"])} if args.get("y_range") else {})},
        "palette": {
            "channels": [{"id": ch, "rgb": list(colors[ch]) if ch in colors else None,
                          "usage": usage} for ch, usage in sorted(channels.items())],
            "background": list(colors[BACKGROUND_CHANNEL])
            if BACKGROUND_CHANNEL in colors else None,
            "ground": list(colors[GROUND_CHANNEL]) if GROUND_CHANNEL in colors else None,
        },
        "solids": {"block_ids": _shares(block_ids), "color_1": solid_c1, "color_2": solid_c2},
        "deco_rules": rules,
        "glow": {"enabled": bool(glow_ids), "ids": _shares(glow_ids)},
        "background_fill": background or {"ids": [], "density_per_100_cells": 0.0,
                                          "z_layer": "b2", "color_1": None},
    }
    summary = {
        "solids": len(solids_objs), "deco": len(deco),
        "rules": {r["relation"]: {"ids": len(r["ids"]), "density": r["density"]}
                  for r in rules},
        "background_objects": sum(1 for _ in by_relation.get("free") or []),
        "glow_objects": sum(glow_ids.values()),
        "block_ids": [b["id"] for b in profile["solids"]["block_ids"]][:6],
        "palette_channels": sorted(channels),
    }
    return {"profile": profile, "summary": summary}
