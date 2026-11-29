"""The schematic renderer: `render_schematic` (LEVEL-DESIGN-SPEC.md 13).

A screenshot shows what the player sees; the schematic shows **structure**. It is drawn
from the level snapshot, so it works without the game (previews, evals), and every shape
is a hitbox, not a sprite: what is drawn is what collides.

M1 draws the objects and the `grid` overlay; M2 added `route` and `windows` from the
simulator, M4 `beats` (the plan's music on the timeline) and `sections` (the plan's
sections). The caller computes those and passes them in, so this module only draws what
it is given. `camera` is still to come; asking for it returns a note rather than an
error, so a call written for a later milestone still works.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .coords import CELL, Grid
from .grid import LAYER_ROLES
from .level_model import LevelModel, LevelObject
from .roles import GAMEPLAY_ROLES, Role

MAX_WIDTH = 1600
MAX_HEIGHT = 600
MIN_PX_PER_CELL = 4
DEFAULT_PX_PER_CELL = 12
_HEADROOM_ROWS = 2
_TRIGGER_STRIP = 8  # px at the top of the image for trigger ticks

OVERLAYS_NOW = frozenset({"grid", "route", "windows", "beats", "sections", "violations"})
OVERLAYS_LATER = {
    "camera": "a later milestone (camera simulation)",
}

_BACKGROUND = (250, 250, 248)
#: `critique`'s violation markers: errors and warnings.
_VIOLATION = {"error": (214, 39, 40), "warn": (230, 145, 20), "info": (120, 120, 120)}
_GRID_MINOR = (228, 228, 224)
_GRID_MAJOR = (196, 196, 190)
_GROUND = (214, 200, 176)
_LABEL = (90, 90, 90)

_ROLE_COLOURS: dict[Role, tuple[int, int, int]] = {
    Role.SOLID: (74, 111, 165),
    Role.SLOPE: (110, 140, 185),
    Role.HAZARD: (217, 69, 59),
    Role.PORTAL_MODE: (155, 89, 182),
    Role.PORTAL_SPEED: (230, 126, 34),
    Role.PORTAL_GRAVITY: (59, 143, 217),
    Role.PORTAL_SIZE: (46, 204, 113),
    Role.PORTAL_OTHER: (127, 140, 141),
    Role.START_POS: (39, 174, 96),
    Role.COLLECTIBLE: (241, 196, 15),
    Role.TRIGGER: (136, 136, 136),
    Role.SPECIAL: (200, 0, 200),
    Role.DECO: (150, 150, 150),
}

_VARIANT_COLOURS: dict[str, tuple[int, int, int]] = {
    "yellow": (242, 194, 48),
    "pink": (242, 126, 194),
    "blue": (59, 143, 217),
    "green": (76, 199, 100),
    "red": (224, 69, 59),
    "black": (40, 40, 40),
    "dash": (92, 214, 160),
    "gravity_dash": (180, 92, 214),
    "teleport": (120, 200, 230),
    "custom": (160, 160, 160),
}


class SchematicError(ValueError):
    pass


@dataclass
class Schematic:
    png: bytes
    width: int
    height: int
    px_per_cell: int
    cols: tuple[int, int]
    rows: tuple[int, int]
    notes: list[str] = field(default_factory=list)
    drawn: dict[str, int] = field(default_factory=dict)

    def describe(self, grid: Grid) -> dict[str, Any]:
        c0, c1 = self.cols
        r0, r1 = self.rows
        return {
            "width": self.width,
            "height": self.height,
            "px_per_cell": self.px_per_cell,
            "cols": [c0, c1],
            "rows": [r0, r1],
            "viewport": {
                "x1": c0 * CELL, "x2": (c1 + 1) * CELL,
                "y1": grid.ground_top_y + r0 * CELL, "y2": grid.ground_top_y + (r1 + 1) * CELL,
            },
            "drawn": self.drawn,
            "notes": self.notes,
            "legend": (
                "Shapes are hitboxes. Blue: solid. Red: hazard. Circles: orbs (filled) and "
                "pads (flat). Tall outlined bars: portals, labelled. Grey, faint: deco. "
                "Ticks along the top: triggers. Brown: below the ground. Grid lines every "
                "cell, darker every 10, column numbers along the top."
            ),
        }


def _corners(obj: LevelObject, *, visual: bool = False) -> list[tuple[float, float]] | None:
    """The hitbox's corners (or, with `visual`, the sprite's) in level units, scaled and
    rotated (clockwise) about the centre."""
    box = obj.role_entry.hitbox
    if visual:
        size = obj.role_entry.visual
        if size is None or size[0] <= 0 or size[1] <= 0:
            return None
        bx, by, bw, bh = -size[0] / 2, -size[1] / 2, size[0], size[1]
    elif box is None or box.w <= 0 or box.h <= 0:
        return None
    else:
        bx, by, bw, bh = box.x, box.y, box.w, box.h
    sx, sy = obj.scale_x or 1.0, obj.scale_y or 1.0
    xs = (bx * sx, (bx + bw) * sx)
    ys = (by * sy, (by + bh) * sy)
    theta = math.radians(obj.rotation)
    cos, sin = math.cos(theta), math.sin(theta)
    out = []
    for x, y in ((xs[0], ys[0]), (xs[1], ys[0]), (xs[1], ys[1]), (xs[0], ys[1])):
        if obj.flip_x:
            x = -x
        if obj.flip_y:
            y = -y
        out.append((obj.x + x * cos + y * sin, obj.y - x * sin + y * cos))
    return out


def render_schematic(model: LevelModel, grid: Grid, args: dict[str, Any],
                     route: dict[str, Any] | None = None,
                     beats: list[dict[str, Any]] | None = None,
                     sections: list[dict[str, Any]] | None = None,
                     violations: list[dict[str, Any]] | None = None) -> Schematic:
    """Draw the requested range. Raises `SchematicError` for a range it cannot draw.

    `beats` are `beat_grid` entries (`x`, `strength`); `sections` are `{id, name, x0,
    x1}`. Either may be None when the plan cannot supply them; the caller adds the note.
    """
    layers = args.get("layers") or ["gameplay", "deco"]
    unknown = [layer for layer in layers if layer not in LAYER_ROLES]
    if unknown:
        raise SchematicError(f"unknown layers {unknown}; use {sorted(LAYER_ROLES)}")
    overlays = args.get("overlays") or ["grid"]
    notes = [
        f"overlay '{name}' is not available until {OVERLAYS_LATER[name]}"
        for name in overlays if name in OVERLAYS_LATER
    ]
    bad = [name for name in overlays if name not in OVERLAYS_NOW and name not in OVERLAYS_LATER]
    if bad:
        raise SchematicError(f"unknown overlays {bad}")

    x_range = args.get("x_range")
    if not x_range:
        raise SchematicError("give `x_range` in level units")
    lo, hi = sorted(float(v) for v in x_range)
    c0, c1 = math.floor(lo / CELL), max(math.floor(lo / CELL), math.ceil(hi / CELL) - 1)
    if args.get("y_range"):
        ylo, yhi = sorted(float(v) - grid.ground_top_y for v in args["y_range"])
        r0, r1 = math.floor(ylo / CELL), max(math.floor(ylo / CELL), math.ceil(yhi / CELL) - 1)
    else:
        objs = model.in_rect(c0 * CELL, -1e9, (c1 + 1) * CELL, 1e9, roles=GAMEPLAY_ROLES)
        top = max((grid.row_of(o.y) for o in objs), default=0)
        r0, r1 = -1, max(top, 0) + _HEADROOM_ROWS  # one row of ground for reference
    cols, rows = c1 - c0 + 1, r1 - r0 + 1

    wanted = int(args.get("px_per_cell") or DEFAULT_PX_PER_CELL)
    fit = min(wanted, MAX_WIDTH // cols, (MAX_HEIGHT - _TRIGGER_STRIP) // rows)
    if fit < MIN_PX_PER_CELL:
        raise SchematicError(
            f"{cols}x{rows} cells cannot fit {MAX_WIDTH}x{MAX_HEIGHT} px at the minimum of "
            f"{MIN_PX_PER_CELL} px per cell; narrow the range (at most "
            f"{MAX_WIDTH // MIN_PX_PER_CELL} columns)"
        )
    if fit < wanted:
        notes.append(f"px_per_cell reduced from {wanted} to {fit} to fit the size limit")
    ppc = fit
    width, height = cols * ppc, rows * ppc + _TRIGGER_STRIP

    x0 = c0 * CELL
    y_top = grid.ground_top_y + (r1 + 1) * CELL

    def px(x: float, y: float) -> tuple[float, float]:
        return (x - x0) / CELL * ppc, _TRIGGER_STRIP + (y_top - y) / CELL * ppc

    image = Image.new("RGB", (width, height), _BACKGROUND)
    draw = ImageDraw.Draw(image, "RGBA")
    font = ImageFont.load_default()

    # Ground.
    _, ground_py = px(0, grid.ground_top_y)
    if ground_py < height:
        draw.rectangle((0, max(ground_py, _TRIGGER_STRIP), width, height), fill=_GROUND)

    if "grid" in overlays:
        for i in range(cols + 1):
            colour = _GRID_MAJOR if (c0 + i) % 10 == 0 else _GRID_MINOR
            draw.line((i * ppc, _TRIGGER_STRIP, i * ppc, height), fill=colour)
        for j in range(rows + 1):
            colour = _GRID_MAJOR if (r1 + 1 - j) % 10 == 0 else _GRID_MINOR
            y = _TRIGGER_STRIP + j * ppc
            draw.line((0, y, width, y), fill=colour)
        if ppc >= 6:
            for i in range(cols):
                if (c0 + i) % 10 == 0:
                    draw.text((i * ppc + 2, _TRIGGER_STRIP + 1), str(c0 + i), fill=_LABEL,
                              font=font)

    wanted_roles: set[Role] = set()
    for layer in layers:
        wanted_roles |= LAYER_ROLES[layer]
    # Specials and collectibles are drawn with gameplay: hiding them would hide the very
    # objects the simulator refuses to judge.
    if "gameplay" in layers:
        wanted_roles |= {Role.SPECIAL, Role.COLLECTIBLE}
    margin = 3 * CELL
    objects = model.in_rect(x0 - margin, y_top - (rows + 3) * CELL, (c1 + 1) * CELL + margin,
                            y_top + margin, roles=wanted_roles)
    # Deco first, then gameplay, so structure is never hidden under decoration.
    objects.sort(key=lambda o: (o.role is not Role.DECO, o.role is Role.HAZARD))

    drawn: dict[str, int] = {}
    for obj in objects:
        if obj.role is Role.TRIGGER:
            tx, _ = px(obj.x, 0)
            if 0 <= tx <= width:
                draw.line((tx, 0, tx, _TRIGGER_STRIP - 2), fill=_ROLE_COLOURS[Role.TRIGGER],
                          width=1)
                drawn["trigger"] = drawn.get("trigger", 0) + 1
            continue
        if _draw_object(draw, obj, px, ppc, font):
            drawn[obj.role.value] = drawn.get(obj.role.value, 0) + 1

    if "beats" in overlays and beats:
        _draw_beats(draw, beats, px, height)
        drawn["beats"] = sum(1 for b in beats if x0 <= b["x"] <= (c1 + 1) * CELL)
    if "sections" in overlays and sections:
        drawn["sections"] = _draw_sections(draw, sections, px, width, font)

    if "violations" in overlays and violations:
        drawn["violations"] = _draw_violations(draw, violations, px, height, font)

    if route is not None and route.get("result") == "possible":
        _draw_route(draw, route, px, ppc, overlays, height, font)
        drawn["route_presses"] = len(route.get("presses", []))
    elif route is not None:
        notes.append(f"no route drawn: the section is {route.get('result')}"
                     + (f" ({route['reason']})" if route.get("reason") else ""))

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return Schematic(buffer.getvalue(), width, height, ppc, (c0, c1), (r0, r1), notes, drawn)


def _draw_object(draw: ImageDraw.ImageDraw, obj: LevelObject, px, ppc: int, font) -> bool:
    role = obj.role
    colour = _VARIANT_COLOURS.get(obj.role_entry.variant or "", _ROLE_COLOURS.get(role))
    colour = colour or _ROLE_COLOURS[Role.SPECIAL]
    box = obj.role_entry.hitbox

    if box is not None and box.is_circle:
        cx, cy = px(obj.x, obj.y)
        r = box.radius * max(obj.scale_x, obj.scale_y) / CELL * ppc
        fill = (*_ROLE_COLOURS[Role.HAZARD], 200) if role is Role.HAZARD else (*colour, 200)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)
        return True

    corners = _corners(obj)
    if corners is None:
        cx, cy = px(obj.x, obj.y)
        draw.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=colour)
        return True
    points = [px(x, y) for x, y in corners]

    if role is Role.DECO:
        draw.polygon(points, fill=(*colour, 102))  # 40% alpha
    elif role is Role.HAZARD:
        # The sprite's outline as a faint triangle pointing the way the spike does (base =
        # the box's bottom edge before rotation, apex = the middle of its top edge), and
        # the hitbox inside it solid: a spike's deadly area is far smaller than its art,
        # and the schematic is about what collides.
        sprite = _corners(obj, visual=True)
        if sprite is not None:
            (ax, ay), (bx, by), (cx_, cy_), (dx, dy) = [px(x, y) for x, y in sprite]
            apex = ((cx_ + dx) / 2, (cy_ + dy) / 2)
            draw.polygon([(ax, ay), (bx, by), apex], fill=(*colour, 70))
        draw.polygon(points, fill=(*colour, 255))
    elif role is Role.ORB:
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        draw.ellipse((min(xs), min(ys), max(xs), max(ys)), fill=(*colour, 220),
                     outline=(40, 40, 40, 255))
    elif role is Role.PAD:
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        draw.ellipse((min(xs), min(ys) - 1, max(xs), max(ys) + 1), fill=(*colour, 230))
    elif role in (Role.PORTAL_MODE, Role.PORTAL_SPEED, Role.PORTAL_GRAVITY, Role.PORTAL_SIZE,
                  Role.PORTAL_OTHER):
        draw.polygon(points, outline=(*colour, 255), width=2)
        label = obj.role_entry.variant or role.value.removeprefix("portal_")
        if ppc >= 8:
            xs, ys = [p[0] for p in points], [p[1] for p in points]
            draw.text((min(xs), min(ys) - 10), label, fill=(*colour, 255), font=font)
    elif role is Role.SLOPE:
        draw.polygon(points, fill=(*colour, 140), outline=(*colour, 255))
    elif role is Role.SPECIAL:
        draw.polygon(points, outline=(*colour, 255), width=1)
        a, _, c, _ = points
        draw.line((a, c), fill=(*colour, 255))
    else:
        draw.polygon(points, fill=(*colour, 255))
    return True


_BEAT = (124, 77, 255)
_SECTION_FILLS = ((124, 77, 255), (0, 150, 136))


def _draw_violations(draw: ImageDraw.ImageDraw, violations: list[dict[str, Any]], px,
                     height: int, font) -> int:
    """`critique`'s violations: a line at each one's x, red for an error and amber for a
    warning, labelled with its code, staggered so neighbours do not overwrite."""
    drawn = 0
    for index, v in enumerate(sorted(violations, key=lambda v: v["x"])):
        vx, _ = px(float(v["x"]), 0)
        colour = _VIOLATION.get(v.get("severity", "warn"), _VIOLATION["warn"])
        draw.line((vx, _TRIGGER_STRIP, vx, height), fill=(*colour, 200), width=2)
        draw.text((vx + 3, _TRIGGER_STRIP + 12 + (index % 4) * 11), v["code"],
                  fill=colour, font=font)
        drawn += 1
    return drawn


def _draw_beats(draw: ImageDraw.ImageDraw, beats: list[dict[str, Any]], px,
                height: int) -> None:
    """Bars as thick lines, beats as thin ones, half-beats as short ticks at the bottom."""
    for beat in beats:
        bx, _ = px(beat["x"], 0)
        if beat["strength"] == "bar":
            draw.line((bx, _TRIGGER_STRIP, bx, height), fill=(*_BEAT, 200), width=2)
        elif beat["strength"] == "beat":
            draw.line((bx, _TRIGGER_STRIP, bx, height), fill=(*_BEAT, 110), width=1)
        else:
            draw.line((bx, height - 14, bx, height), fill=(*_BEAT, 110), width=1)


def _draw_sections(draw: ImageDraw.ImageDraw, sections: list[dict[str, Any]], px,
                   width: int, font) -> int:
    """Each section as a tinted band along the top with its name; returns how many show."""
    shown = 0
    top = _TRIGGER_STRIP + 12            # below the column numbers
    for i, section in enumerate(sections):
        a, _ = px(section["x0"], 0)
        b, _ = px(section["x1"], 0)
        if b < 0 or a > width:
            continue
        shown += 1
        colour = _SECTION_FILLS[i % 2]
        draw.rectangle((max(a, 0), top, min(b, width), top + 12), fill=(*colour, 40))
        draw.line((a, top, a, top + 12), fill=(*colour, 255))
        draw.text((max(a, 0) + 3, top + 1), str(section.get("name") or section.get("id")),
                  fill=(*colour, 255), font=font)
    return shown


_ROUTE = (20, 20, 20)
_WINDOW = (46, 160, 67)


def _draw_route(draw: ImageDraw.ImageDraw, route: dict[str, Any], px, ppc: int,
                overlays: list[str], height: int, font) -> None:
    """The solver's path as a line, presses as dots, windows as bars under each press."""
    if "route" in overlays:
        points = [px(x, y) for x, y in route.get("points", [])[::2]]
        if len(points) > 1:
            draw.line(points, fill=(*_ROUTE, 200), width=2)
        for press in route.get("presses", []):
            cx, cy = px(press["x"], press["y"])
            draw.ellipse((cx - 4, cy - 4, cx + 4, cy + 4), fill=(*_ROUTE, 255))
    if "windows" in overlays:
        for press in route.get("presses", []):
            x1, _ = px(press["x_lo"], 0)
            x2, _ = px(press["x_hi"], 0)
            draw.rectangle((x1, height - 6, max(x2, x1 + 2), height - 2),
                           fill=(*_WINDOW, 230))
            if ppc >= 8:
                draw.text((x1, height - 18), f"{press['ms']:.0f}ms",
                          fill=(*_WINDOW, 255), font=font)
