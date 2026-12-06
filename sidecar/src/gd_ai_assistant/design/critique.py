"""`critique` (LEVEL-DESIGN-SPEC.md 14): a section's metrics, targets and violations.

Pure: the level snapshot, the plan section (if any), the colour channels the agent read,
and the song. Every code of 14.2 is either checked or listed in `not_checked` with why:

- from verification: `IMPOSSIBLE`, `UNVERIFIABLE`, and against the difficulty band
  (`bands.py`) `FRAME_PERFECT`, `TIGHT_WINDOW`, `TOO_DENSE`, `TOO_SPARSE`;
- from the song: `OFF_BEAT`, `LOW_ALIGNMENT` (when the plan has a bpm);
- from the objects: `OCCLUDED_HAZARD`, `LOW_CONTRAST`, `INVISIBLE_GAMEPLAY`,
  `EMPTY_STRETCH` (when the section's deco is built);
- from the plan: `MISSING_TRANSITION`;
- from the style the plan section names: `STYLE_DRIFT` (info);
- from the camera, once calibrated: `BLIND_INPUT` (a press landing off screen).

Limits of v1, also reported: colour triggers are ignored (static colours only, as 14.2
allows); a colour channel's opacity is not read (the mod reports colour only), so deco is
taken as opaque; a group switched off by a spawned or touch toggle trigger is not
followed.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from .bands import TICK_MS, parse_difficulty
from .constants import PhysicsConstants, load_constants
from .level_model import LevelModel, LevelObject
from .roles import Role

#: DEFAULT thresholds (14.2).
OCCLUSION_LIMIT = 0.30          # of a hazard's hitbox area
OCCLUDING_OPACITY = 0.5
CONTRAST_LIMIT = 2.0
EMPTY_STRETCH_S = 2.0
BEAT_ALIGNMENT_TARGET = 0.75
#: The channels a hazard and the background use when the object names none.
DEFAULT_OBJECT_CHANNEL = 1004
BACKGROUND_CHANNEL = 1000
#: Toggle trigger and the save-string keys it is read by.
TOGGLE_TRIGGER = 1049
COLOR_TRIGGER = 899
_KEY_TARGET_GROUP, _KEY_ACTIVATE, _KEY_TOUCH, _KEY_SPAWN, _KEY_HIDE = 51, 56, 11, 62, 135
#: Draw order of the z layers, back to front; integers are the game's `ZLayer` values.
_LAYER_RANK = {"b5": 0, "b4": 1, "b3": 2, "b2": 3, "b1": 4, "portal_back": 4.5, "t1": 5,
               "t2": 6, "t3": 7, "t4": 8}
_LAYER_BY_VALUE = {-5: "b5", -3: "b4", -1: "b3", 1: "b2", 3: "b1", 5: "t1", 7: "t2",
                   9: "t3", 11: "t4"}
#: Most violations listed per code; the rest are counted.
MAX_LISTED = 8
#: Samples per side when measuring how much of a hazard a deco object covers.
_SAMPLES = 8


def _v(code: str, severity: str, detail: str, *, x: float | None = None,
       uids: Iterable[int] = ()) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "severity": severity, "detail": detail}
    if x is not None:
        out["x"] = round(x, 1)
    ids = list(uids)
    if ids:
        out["uids"] = ids
    return out


# -- geometry and colour ---------------------------------------------------------------------


def _box(obj: LevelObject, *, visual: bool) -> tuple[float, float, float, float] | None:
    from .render import _corners

    corners = _corners(obj, visual=visual)
    if not corners:
        return None
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _rank(obj: LevelObject) -> tuple[float, int]:
    """Where an object is drawn: its layer, then its z order."""
    layer: Any = obj.z_layer
    if isinstance(layer, int):
        layer = _LAYER_BY_VALUE.get(layer, "default")
    if layer in (None, "default", 0):
        value = obj.role_entry.default_z_layer
        layer = _LAYER_BY_VALUE.get(int(value), "t1") if value is not None else "t1"
    return _LAYER_RANK.get(str(layer).lower(), 5.0), obj.z_order


def _coverage(target: tuple[float, float, float, float],
              covers: list[tuple[float, float, float, float]]) -> float:
    """The fraction of `target` covered by the union of `covers`, by sampling."""
    x0, y0, x1, y1 = target
    hit = 0
    for i in range(_SAMPLES):
        for j in range(_SAMPLES):
            x = x0 + (i + 0.5) * (x1 - x0) / _SAMPLES
            y = y0 + (j + 0.5) * (y1 - y0) / _SAMPLES
            if any(a <= x <= c and b <= y <= d for a, b, c, d in covers):
                hit += 1
    return hit / (_SAMPLES * _SAMPLES)


def _luminance(rgb: tuple[int, int, int]) -> float:
    """WCAG relative luminance."""
    def channel(value: int) -> float:
        c = value / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# -- checks ----------------------------------------------------------------------------------


def _verification(model: LevelModel, x0: float, x1: float, start_speed: str,
                  difficulty: int | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from .sim.verify import verify_section

    args: dict[str, Any] = {"x_range": [x0, x1], "_level_start_speed": start_speed,
                            "budget_s": 15.0}
    if difficulty is not None:
        args["difficulty"] = difficulty
    result = verify_section(model, args)
    out: list[dict[str, Any]] = []
    kind = result.get("result")
    if kind == "impossible":
        out.append(_v("IMPOSSIBLE", "error",
                      f"no route gets through; the furthest reaches x={result.get('furthest_x')}",
                      x=result.get("furthest_x"), uids=result.get("frontier_causes") or ()))
    elif kind in ("unverifiable", "inconclusive"):
        reasons = [u.get("reason") for u in result.get("unverifiable") or []] \
            or [result.get("reason") or kind]
        out.append(_v("UNVERIFIABLE", "warn",
                      f"could not be checked: {'; '.join(str(r) for r in reasons[:3])}",
                      x=(result.get("unverifiable") or [{}])[0].get("x")))
    elif kind == "possible":
        if "violations" in result:
            out += [dict(v) for v in result["violations"]]
        else:
            # No difficulty to judge against; a frame-perfect input is a flaw anyway.
            for item in result.get("route") or []:
                for what, window, x in (("press", item.get("window_ms"), item.get("x")),
                                        ("release", item.get("release_window_ms"),
                                         item.get("release_x"))):
                    if window is not None and window <= TICK_MS + 0.05:
                        out.append(_v("FRAME_PERFECT", "error",
                                      f"{what.capitalize()} at x={x} has a one-tick window",
                                      x=x))
    return result, out


def _missing_transition(model: LevelModel, x0: float, start_speed: str,
                        section: Mapping[str, Any]) -> list[dict[str, Any]]:
    from .sim.verify import verify_section

    wanted = {k: section[k] for k in ("mode", "speed", "gravity", "mini") if k in section}
    if not wanted:
        return []
    if x0 <= 0:
        state: Mapping[str, Any] = {"mode": "cube", "speed": start_speed, "gravity": 1,
                                    "mini": False}
    else:
        approach = verify_section(model, {"x_range": [0.0, x0],
                                          "_level_start_speed": start_speed})
        if approach.get("result") != "possible":
            return []        # reported by the section's own verification, or upstream
        state = approach["exit"]
    differs = {k: (v, state.get(k)) for k, v in wanted.items() if state.get(k) != v}
    if not differs:
        return []
    detail = ", ".join(f"{k} is {got} at the section's start, the plan says {want}"
                       for k, (want, got) in differs.items())
    return [_v("MISSING_TRANSITION", "warn", detail, x=x0)]


def _beats(music: Mapping[str, Any], timeline: Any, route: list[dict[str, Any]],
           tolerance_ms: float) -> tuple[float | None, list[dict[str, Any]]]:
    from .music import alignment, press_windows_ms, window_offset_ms

    windows = press_windows_ms(timeline, route)
    if not windows:
        return None, []
    aligned = alignment(dict(music), windows, tolerance_ms=tolerance_ms)
    out = []
    for item, (lo, hi) in zip(route, windows, strict=False):
        offset, _inside = window_offset_ms(dict(music), lo, hi, 2)
        if abs(offset) > tolerance_ms:
            out.append(_v("OFF_BEAT", "warn",
                          f"the press at x={item.get('x')} is {offset:+.0f} ms from the "
                          f"nearest half beat (more than {tolerance_ms:g})", x=item.get("x")))
    fraction = aligned["fraction"]
    if fraction is not None and fraction < BEAT_ALIGNMENT_TARGET:
        out.append(_v("LOW_ALIGNMENT", "warn",
                      f"{aligned['on_beat']} of {aligned['presses']} presses can be made on "
                      f"the beat ({fraction:.0%}); the target is "
                      f"{BEAT_ALIGNMENT_TARGET:.0%}"))
    return fraction, out


def _occlusion(hazards: list[LevelObject], deco: list[LevelObject]
               ) -> tuple[int, list[dict[str, Any]]]:
    out = []
    for hazard in hazards:
        box = _box(hazard, visual=False)
        if box is None:
            continue
        rank = _rank(hazard)
        covers = []
        culprits = []
        for d in deco:
            if _rank(d) <= rank:
                continue
            dbox = _box(d, visual=True)
            if dbox is None:
                continue
            if dbox[0] < box[2] and box[0] < dbox[2] and dbox[1] < box[3] and box[1] < dbox[3]:
                covers.append(dbox)
                culprits.append(d.uid)
        if not covers:
            continue
        share = _coverage(box, covers)
        if share > OCCLUSION_LIMIT:
            out.append(_v("OCCLUDED_HAZARD", "error",
                          f"{share:.0%} of the hazard (object {hazard.uid}) is drawn over by "
                          f"deco in front of it", x=hazard.x, uids=[hazard.uid, *culprits]))
    return len(out), out


def _contrast(hazards: list[LevelObject], colors: Mapping[int, tuple[int, int, int]]
              ) -> tuple[float | None, list[dict[str, Any]], list[str]]:
    """Only channels the level set are judged (`colors` holds those): one it never set
    shows the game's default for it, which is not measured, so it is not guessed."""
    background = colors.get(BACKGROUND_CHANNEL)
    if background is None:
        return None, [], [f"contrast not checked: the background channel "
                          f"({BACKGROUND_CHANNEL}) was never set, so its colour is the "
                          "game's default, which is not known here"]
    lowest = None
    out = []
    unknown: set[int] = set()
    for hazard in hazards:
        channel = hazard.color_1 or DEFAULT_OBJECT_CHANNEL
        rgb = colors.get(channel)
        if rgb is None:
            unknown.add(channel)
            continue
        ratio = contrast_ratio(rgb, background)
        lowest = ratio if lowest is None else min(lowest, ratio)
        if ratio < CONTRAST_LIMIT:
            out.append(_v("LOW_CONTRAST", "warn",
                          f"the hazard (object {hazard.uid}, channel {channel}) has contrast "
                          f"{ratio:.2f} against the background (under {CONTRAST_LIMIT:g})",
                          x=hazard.x, uids=[hazard.uid]))
    notes = []
    if unknown:
        channels = ", ".join(str(c) for c in sorted(unknown))
        notes.append(f"contrast not checked for hazards on channel(s) {channels}: never "
                     "set in the level")
    return (round(lowest, 2) if lowest is not None else None), out, notes


def _invisible(model: LevelModel, gameplay: list[LevelObject]
               ) -> tuple[list[dict[str, Any]], list[str]]:
    out, notes = [], []
    toggles = [o for o in model if o.type_id == TOGGLE_TRIGGER]
    for obj in gameplay:
        if obj.raw.get(_KEY_HIDE) == "1":
            out.append(_v("INVISIBLE_GAMEPLAY", "error",
                          f"object {obj.uid} is hidden (Hide is on)", x=obj.x, uids=[obj.uid]))
            continue
        for group in obj.groups:
            # The last toggle of this group the player passes before the object decides.
            passed = sorted((t for t in toggles
                             if t.raw.get(_KEY_TARGET_GROUP) == str(group) and t.x <= obj.x),
                            key=lambda t: t.x)
            followed = [t for t in passed if t.raw.get(_KEY_TOUCH) != "1"
                        and t.raw.get(_KEY_SPAWN) != "1"]
            if len(followed) != len(passed):
                notes.append(f"group {group} is also toggled by spawned or touch triggers, "
                             "which are not followed")
            if followed and followed[-1].raw.get(_KEY_ACTIVATE, "0") != "1":
                out.append(_v("INVISIBLE_GAMEPLAY", "error",
                              f"object {obj.uid} is in group {group}, switched off by the "
                              f"toggle trigger at x={followed[-1].x:g}", x=obj.x,
                              uids=[obj.uid, followed[-1].uid]))
                break
    return out, sorted(set(notes))


def _blind(route: list[dict[str, Any]], ahead: float) -> list[dict[str, Any]]:
    """`BLIND_INPUT`: a press whose landing point is past the right edge of the view at the
    moment of the press. The view runs `ahead` units in front of the player's centre."""
    out = []
    for item in route:
        lands = item.get("lands_x")
        x = item.get("x")
        if lands is None or x is None:
            continue
        if lands - x > ahead:
            out.append(_v("BLIND_INPUT", "error",
                          f"The press at x={x:g} lands at x={lands:g}, "
                          f"{lands - x - ahead:.0f} units past the edge of the screen",
                          x=x))
    return out


def _empty(x0: float, x1: float, route: list[dict[str, Any]], deco: list[LevelObject],
           units_per_second: float) -> tuple[int, list[dict[str, Any]]]:
    marks = sorted([x0, x1, *(float(r["x"]) for r in route if "x" in r),
                    *(d.x for d in deco if x0 <= d.x <= x1)])
    out = []
    for a, b in zip(marks, marks[1:], strict=False):
        seconds = (b - a) / units_per_second
        if seconds > EMPTY_STRETCH_S:
            out.append(_v("EMPTY_STRETCH", "warn",
                          f"{seconds:.1f} s from x={a:g} to x={b:g} with no input and no deco",
                          x=a))
    return len(out), out


def _style_drift(solids: list[LevelObject], style: Mapping[str, Any]
                 ) -> list[dict[str, Any]]:
    """STYLE_DRIFT (info): solids whose block id, or colour channels, the section's style
    profile does not use (11.1)."""
    profile = style.get("solids") or {}
    ids = {int(b["id"]) for b in profile.get("block_ids") or []}
    channels = {int(c["id"]) for c in (style.get("palette") or {}).get("channels") or []}
    out = []
    for o in solids:
        reasons = []
        if ids and o.type_id not in ids:
            reasons.append(f"block {o.type_id} is not one of the style's {sorted(ids)[:6]}")
        # An unset base channel is the default object channel: a block left on it is not
        # in a palette that colours blocks (the decorate eval passed without recolouring).
        for name, channel in (("base", o.color_1 or DEFAULT_OBJECT_CHANNEL),
                              ("detail", o.color_2)):
            if channel and channels and channel not in channels:
                reasons.append(f"{name} colour channel {channel} is not in its palette")
        if reasons:
            out.append(_v("STYLE_DRIFT", "info", f"object {o.uid}: " + "; ".join(reasons),
                          x=o.x, uids=[o.uid]))
    return out


def critique(model: LevelModel, args: Mapping[str, Any], *,
             section: Mapping[str, Any] | None = None,
             style: Mapping[str, Any] | None = None,
             colors: Mapping[int, tuple[int, int, int]] | None = None,
             music: Mapping[str, Any] | None = None, timeline: Any = None,
             start_speed: str = "1x",
             constants: PhysicsConstants | None = None) -> dict[str, Any]:
    """The `critique` result (14.1)."""
    x_range = args.get("x_range")
    if not x_range or len(x_range) != 2:
        return {"error": "give `x_range` as [start, end] in level units (or a section_id "
                         "whose plan section has one)"}
    x0, x1 = sorted(float(v) for v in x_range)
    constants = constants or load_constants()
    colors = dict(colors or {})
    section = dict(section or {})
    difficulty = parse_difficulty(args.get("difficulty", section.get("difficulty")))
    notes: list[str] = []
    violations: list[dict[str, Any]] = []

    result, found = _verification(model, x0, x1, start_speed, difficulty)
    violations += found
    route = result.get("route") or [] if result.get("result") == "possible" else []
    metrics: dict[str, Any] = {"playable": result.get("result")}
    difficulty_metrics = result.get("difficulty") or {}
    for key in ("min_window_ms", "p10_window_ms", "inputs_per_second"):
        metrics[key] = difficulty_metrics.get(key)
    targets: dict[str, Any] = dict(result.get("targets") or {})

    if section:
        violations += _missing_transition(model, x0, start_speed, section)

    if music and music.get("bpm") and timeline is not None and route:
        fraction, found = _beats(music, timeline, route,
                                 float(args.get("beat_tolerance_ms", 35.0)))
        metrics["beat_alignment"] = fraction
        targets["beat_alignment"] = [BEAT_ALIGNMENT_TARGET, None]
        violations += found
    else:
        metrics["beat_alignment"] = None

    inside = [o for o in model if x0 <= o.x <= x1]
    hazards = [o for o in inside if o.role is Role.HAZARD]
    gameplay = [o for o in inside if o.is_gameplay]
    deco = [o for o in model if o.role is Role.DECO and x0 - 60 <= o.x <= x1 + 60]

    metrics["occluded_hazards"], found = _occlusion(hazards, deco)
    violations += found
    metrics["hazard_contrast_min"], found, contrast_notes = _contrast(hazards, colors)
    violations += found
    notes += contrast_notes
    found, invisible_notes = _invisible(model, gameplay)
    metrics["invisible_gameplay"] = len(found)
    violations += found
    notes += invisible_notes

    status = (section.get("status") or {}) if section else {}
    if status.get("deco") == "built":
        ups = constants.units_per_second.get(start_speed)
        speed = ups.value if ups is not None and ups.value else 311.6
        metrics["empty_stretches"], found = _empty(x0, x1, route, deco, speed)
        violations += found
    else:
        metrics["empty_stretches"] = None

    not_checked: dict[str, str] = {}
    ahead = constants.camera_ahead()
    if ahead is None:
        metrics["blind_inputs"] = None
        not_checked["BLIND_INPUT"] = ("the camera's view is not calibrated yet "
                                      "(camera.player_screen_x, camera.visible_width_units)")
    else:
        found = _blind(route, ahead)
        metrics["blind_inputs"] = len(found)
        violations += found
    if style:
        found = _style_drift([o for o in inside if o.role is Role.SOLID], style)
        metrics["style_drift"] = len(found)
        violations += found
    else:
        not_checked["STYLE_DRIFT"] = ("no style to compare with: name one in the plan "
                                      "section's `style` (extract it with extract_style)")
    if status.get("deco") != "built":
        not_checked["EMPTY_STRETCH"] = "only checked when the plan section's deco is built"
    if not (music and music.get("bpm")):
        not_checked["OFF_BEAT"] = not_checked["LOW_ALIGNMENT"] = (
            "the level plan has no bpm")
    if any(o.type_id == COLOR_TRIGGER for o in model):
        notes.append("colour triggers are ignored: contrast uses the colour channels' "
                      "static colours")
    if deco:
        notes.append("colour channel opacity is not read; deco counts as opaque")

    listed: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for v in violations:
        counts[v["code"]] = counts.get(v["code"], 0) + 1
        if "more" in v or counts[v["code"]] <= MAX_LISTED:
            listed.append(v)
    for code, n in counts.items():
        if n > MAX_LISTED:
            listed.append({"code": code, "more": n - MAX_LISTED})

    errors = [v for v in violations if v.get("severity") == "error"]
    if errors:
        verdict = "needs_fix"
    elif result.get("result") in ("unverifiable", "inconclusive"):
        verdict = "unverifiable"
    else:
        verdict = "ok"
    out: dict[str, Any] = {"verdict": verdict, "metrics": metrics, "targets": targets,
                           "violations": listed,
                           "counts": {k: counts[k] for k in sorted(counts)},
                           "not_checked": not_checked}
    if args.get("section_id"):
        out["section"] = args["section_id"]
    if notes:
        out["notes"] = notes
    return out


def markers(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The violations with a position, for the schematic's `violations` overlay."""
    return [{"x": v["x"], "code": v["code"], "severity": v.get("severity", "warn")}
            for v in result.get("violations", []) if v.get("x") is not None
            and math.isfinite(float(v["x"]))]
