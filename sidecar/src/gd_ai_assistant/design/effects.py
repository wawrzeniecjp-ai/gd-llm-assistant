"""Effects: trigger macros compiled to save strings (LEVEL-DESIGN-SPEC.md 12).

A macro is a declarative recipe. It compiles to one or more triggers, each a set of
*named* save-string properties (names from `data/properties.json`, never key numbers in
the macro table), and each trigger becomes one save string for
`create_objects_from_strings`. Every macro has a fixture: a trigger made by hand in the
game with known settings, read back with `get_save_properties`, which the macro must
reproduce (`tests/fixtures/effects/`, `tests/test_effects.py`).

Placement (12.2): a trigger fires when the player passes its x, which is the activation
x of the requested time on the timeline. Triggers go in a lane from row
`plan.trigger_lane_row` (20) up, one row higher for each trigger already near the same x.

What this module does not do: talk to the game. The agent allocates ids, creates the
strings and reports; `compile_effect` and `describe_triggers` are pure.
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from ..properties_table import load_table
from .coords import CELL
from .music import MusicError, beat_times, ms_of_beat
from .roles import Role
from .sim.world import GROUP_GAMEPLAY_TRIGGERS
from .timeline import Timeline

# -- the trigger vocabulary ---------------------------------------------------------

#: Object ids of the triggers the macros make.
TRIGGER_IDS: dict[str, int] = {
    "color": 899, "move": 901, "pulse": 1006, "alpha": 1007, "toggle": 1049, "shake": 1520,
}
_KIND_BY_ID = {v: k for k, v in TRIGGER_IDS.items()}


#: Keys the bindings do not annotate (the colour is serialised from a ccColor3B), named
#: here and confirmed by the colour and pulse fixtures.
_UNNAMED_KEYS = {"red": 7, "green": 8, "blue": 9, "isTrigger": 36}

#: What the editor writes on every trigger it makes (all eight fixtures, 2026-12-06):
#: key 36 (unannotated; set on triggers only) and the main colour key index.
_EVERY_TRIGGER = {"isTrigger": True, "mainColorKeyIndex": 1}
#: Per kind, what the editor writes whatever the settings: a colour trigger's opacity,
#: and a pulse's legacy-HSV flag.
_KIND_DEFAULTS: dict[str, dict[str, Any]] = {"color": {"opacity": 1},
                                              "pulse": {"legacyHSV": True}}

#: Move offsets in the save string per grid cell. MEASURED by the move fixture
#: (2026-12-06): the editor's Move X 30 / Move Y -10 (3 cells right, 1 down) saves as
#: 90 / -30.
MOVE_UNITS_PER_CELL = 30.0

#: The game's easing list, in save-string order (key 30).
EASINGS = ("none", "ease_in_out", "ease_in", "ease_out", "elastic_in_out", "elastic_in",
           "elastic_out", "bounce_in_out", "bounce_in", "bounce_out", "exponential_in_out",
           "exponential_in", "exponential_out", "sine_in_out", "sine_in", "sine_out",
           "back_in_out", "back_in", "back_out")

DEFAULT_LANE_ROW = 20
#: Two triggers closer than this in x would overlap in the editor: the later one stacks.
_STACK_DX = CELL
#: The most triggers one macro call may make.
MAX_TRIGGERS = 400


class EffectError(ValueError):
    """A macro call that cannot be compiled; the message is for the model."""


@lru_cache(maxsize=1)
def _keys_by_name() -> dict[str, int]:
    table = load_table()
    names = {name: int(key) for key, name in table._keys.items()}  # noqa: SLF001
    names.update(_UNNAMED_KEYS)
    return names


def key(name: str) -> int:
    """The save-string key of a named property."""
    try:
        return _keys_by_name()[name]
    except KeyError:
        raise KeyError(f"no save-string key named {name!r} in properties.json") from None


def name_for(key_number: int) -> str | None:
    if key_number in _UNNAMED_KEYS.values():
        return next(n for n, k in _UNNAMED_KEYS.items() if k == key_number)
    return load_table().name_for_key(key_number)


# -- one trigger ----------------------------------------------------------------------


@dataclass
class Trigger:
    """One trigger to create: its kind, activation x, and named properties."""

    kind: str
    x: float
    props: dict[str, Any]
    y: float = 0.0
    row: int = DEFAULT_LANE_ROW

    def keys(self) -> dict[int, str]:
        out = {1: str(TRIGGER_IDS[self.kind]), 2: _fmt(self.x), 3: _fmt(self.y)}
        props = {**_EVERY_TRIGGER, **_KIND_DEFAULTS.get(self.kind, {}), **self.props}
        for name, value in props.items():
            if value is None:
                continue
            out[key(name)] = _fmt(value)
        return out

    def save_string(self) -> str:
        pairs = self.keys()
        head = [1, 2, 3]
        order = head + sorted(k for k in pairs if k not in head)
        return ",".join(f"{k},{pairs[k]}" for k in order)


def _fmt(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    number = round(float(value), 4)
    if number.is_integer():
        return str(int(number))
    return f"{number:.4f}".rstrip("0").rstrip(".")


# -- where and when -------------------------------------------------------------------


@dataclass
class Context:
    """What compiling needs from the level: the timeline and the plan's music."""

    timeline: Timeline | None = None
    music: Mapping[str, Any] | None = None
    #: Ids the agent allocated for this call, by kind ("group": [...]).
    ids: dict[str, list[int]] = field(default_factory=dict)

    def resolve_at(self, at: Any, what: str = "at") -> float:
        """`{ms}` (level time), `{x}` or `{beat: [bar, beat, sub], subdivision?}` -> x."""
        if isinstance(at, int | float) and not isinstance(at, bool):
            at = {"x": at}
        if not isinstance(at, Mapping) or len({"ms", "x", "beat"} & set(at)) != 1:
            raise EffectError(f"`{what}` must be one of {{\"ms\": ...}}, {{\"x\": ...}} or "
                              "{\"beat\": [bar, beat, sub]}")
        if "x" in at:
            x = float(at["x"])
        elif "ms" in at:
            x = self._timeline().x_at(float(at["ms"]))
        else:
            x = self._timeline().x_at_song_ms(self.beat_ms(at["beat"],
                                                           int(at.get("subdivision", 2))))
        if not math.isfinite(x) or x < 0:
            raise EffectError(f"`{what}` resolves to x {x:g}, before the level start")
        return x

    def beat_ms(self, beat: Any, subdivision: int = 2) -> float:
        """Song ms of `[bar, beat, sub]` (1-based bar and beat; sub of `subdivision`)."""
        music = self._music()
        if not isinstance(beat, list | tuple) or not 2 <= len(beat) <= 3:
            raise EffectError("`beat` is [bar, beat] or [bar, beat, sub], counted from 1 "
                              "(sub from 0)")
        per_bar = int(music.get("beats_per_bar") or 4)
        bar, in_bar = int(beat[0]), int(beat[1])
        sub = int(beat[2]) if len(beat) == 3 else 0
        if bar < 1 or not 1 <= in_bar <= per_bar or not 0 <= sub < max(1, subdivision):
            raise EffectError(f"no beat {list(beat)} in {per_bar}/4 with subdivision "
                              f"{subdivision}")
        n = (bar - 1) * per_bar + (in_bar - 1) + sub / max(1, subdivision)
        return ms_of_beat(music, n)

    def _timeline(self) -> Timeline:
        if self.timeline is None:
            raise EffectError("the timeline is not available (constants uncalibrated); "
                              "give `at` as {\"x\": ...}")
        return self.timeline

    def _music(self) -> Mapping[str, Any]:
        if not self.music or not self.music.get("bpm"):
            raise EffectError("the plan has no bpm: ask the user for it, then set it with "
                              "update_level_plan set_music")
        return self.music


# -- parameter helpers ----------------------------------------------------------------


def _int(params: Mapping[str, Any], name: str, lo: int, hi: int) -> int:
    value = params.get(name)
    if isinstance(value, bool) or not isinstance(value, int | float) \
            or int(value) != value or not lo <= value <= hi:
        raise EffectError(f"`{name}` must be an integer from {lo} to {hi}")
    return int(value)


def _num(params: Mapping[str, Any], name: str, lo: float, hi: float,
         default: float | None = None) -> float:
    value = params.get(name, default)
    if isinstance(value, bool) or not isinstance(value, int | float) \
            or not math.isfinite(value) or not lo <= value <= hi:
        raise EffectError(f"`{name}` must be a number from {lo:g} to {hi:g}")
    return float(value)


def _rgb(params: Mapping[str, Any]) -> dict[str, int]:
    value = params.get("rgb")
    if isinstance(value, str):
        text = value.lstrip("#")
        if len(text) == 6:
            with contextlib.suppress(ValueError):
                value = [int(text[i:i + 2], 16) for i in (0, 2, 4)]
    if not isinstance(value, list | tuple) or len(value) != 3 \
            or not all(isinstance(c, int) and 0 <= c <= 255 for c in value):
        raise EffectError("`rgb` must be [r, g, b] (0-255) or \"#rrggbb\"")
    return {"red": value[0], "green": value[1], "blue": value[2]}


def _target(params: Mapping[str, Any]) -> dict[str, Any]:
    """A pulse's target: a colour channel, or a group (12.4)."""
    if ("channel" in params) == ("group" in params):
        raise EffectError("give exactly one of `channel` (1-999) or `group` (1-9999)")
    if "channel" in params:
        # A pulse keeps its target channel in the target-group key (pulse fixture): the
        # target type (52) says which it is.
        return {"targetGroupID": _int(params, "channel", 1, 999), "pulseTargetType": None}
    return {"targetGroupID": _int(params, "group", 1, 9999), "pulseTargetType": 1}


def _easing(params: Mapping[str, Any]) -> int:
    value = params.get("easing", "none")
    if value not in EASINGS:
        raise EffectError(f"`easing` must be one of {', '.join(EASINGS)}")
    return EASINGS.index(value)


def _seconds(ms: float) -> float:
    return round(ms / 1000.0, 4)


# -- the macros ---------------------------------------------------------------------------


def _color_change(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    props = {"targetColor": _int(p, "channel", 1, 999), **_rgb(p),
             "duration": _seconds(_num(p, "duration_ms", 0, 60000, 0)),
             "usesBlending": True if p.get("blending") else None}
    return [Trigger("color", ctx.resolve_at(p.get("at")), props)]


def _pulse(target: dict[str, Any], rgb: dict[str, int], fade_in: float, hold: float,
           fade_out: float, x: float) -> Trigger:
    return Trigger("pulse", x, {**target, **rgb,
                                "fadeInDuration": _seconds(fade_in) or None,
                                "holdDuration": _seconds(hold) or None,
                                "fadeOutDuration": _seconds(fade_out) or None})


def _color_pulse(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    target, rgb = _target(p), _rgb(p)
    fade_in = _num(p, "fade_in_ms", 0, 60000, 0)
    hold = _num(p, "hold_ms", 0, 60000, 0)
    fade_out = _num(p, "fade_out_ms", 0, 60000, 0)
    ats = p.get("at")
    if isinstance(ats, Mapping):
        ats = [ats]
    if not isinstance(ats, list) or not ats:
        raise EffectError("`at` is a list of times, each {ms}, {x} or {beat}")
    return [_pulse(target, rgb, fade_in, hold, fade_out, ctx.resolve_at(a, f"at[{i}]"))
            for i, a in enumerate(ats)]


def _x_range(p: Mapping[str, Any]) -> tuple[float, float]:
    value = p.get("x_range")
    if not isinstance(value, list | tuple) or len(value) != 2:
        raise EffectError("give `x_range` as [start, end] in level units")
    x0, x1 = sorted(float(v) for v in value)
    if x0 < 0:
        raise EffectError("`x_range` starts before the level")
    return x0, x1


def _beats_in(ctx: Context, x0: float, x1: float, every: float
              ) -> list[tuple[float, float]]:
    """(x, beat number) of every `every`-th beat from the grid in the range."""
    music, timeline = ctx._music(), ctx._timeline()  # noqa: SLF001
    sub = 1 if every >= 1 else round(1 / every)
    if every < 1 and not math.isclose(sub * every, 1.0):
        raise EffectError("`every` below 1 must be 1/2, 1/3 or 1/4 of a beat")
    out = []
    for ms, n in beat_times(dict(music), timeline.song_ms_at(x0), timeline.song_ms_at(x1),
                            sub):
        if every >= 1 and not math.isclose(n / every, round(n / every), abs_tol=1e-6):
            continue
        out.append((timeline.x_at_song_ms(ms), n))
    return out


def _pulse_on_beats(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    x0, x1 = _x_range(p)
    every = _num(p, "every", 0.25, 16, 1)
    strength = _num(p, "strength", 0.05, 1, 0.5)
    target, rgb = _target(p), _rgb(p)
    beats = _beats_in(ctx, x0, x1, every)
    if not beats:
        raise EffectError("no beat falls in that range")
    beat_ms = 60000.0 / float(ctx._music()["bpm"])  # noqa: SLF001
    # A flash, then a fade over `strength` of the gap to the next pulse.
    fade_out = max(round(strength * every * beat_ms), 1)
    return [_pulse(target, rgb, 0, 0, fade_out, x) for x, _ in beats]


def _move_props(group: int, dx: float, dy: float, ms: float, easing: int,
                rate: float | None) -> dict[str, Any]:
    return {"targetGroupID": group,
            "moveOffsetX": round(dx * MOVE_UNITS_PER_CELL, 4) or None,
            "moveOffsetY": round(dy * MOVE_UNITS_PER_CELL, 4) or None,
            "duration": _seconds(ms),
            "easingType": easing or None,
            "easingRate": rate if easing else None}


def _move_group(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    easing = _easing(p)
    rate = _num(p, "easing_rate", 0.1, 20, 2) if easing else None
    props = _move_props(_int(p, "group", 1, 9999), _num(p, "dx", -1000, 1000, 0),
                        _num(p, "dy", -1000, 1000, 0), _num(p, "duration_ms", 0, 60000, 0),
                        easing, rate)
    return [Trigger("move", ctx.resolve_at(p.get("at")), props)]


def _move_loop(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    """There and back, one leg per half period, in whole periods so the group ends home."""
    group = _int(p, "group", 1, 9999)
    dx, dy = _num(p, "dx", -1000, 1000, 0), _num(p, "dy", -1000, 1000, 0)
    if not dx and not dy:
        raise EffectError("give `dx` or `dy` (cells)")
    period = _num(p, "period_beats", 0.5, 64)
    easing = _easing({"easing": p.get("easing", "sine_in_out")})
    rate = _num(p, "easing_rate", 0.1, 20, 2) if easing else None
    x0, x1 = _x_range(p)
    legs = _beats_in(ctx, x0, x1, period / 2)
    legs = legs[: len(legs) - len(legs) % 2]
    if not legs:
        raise EffectError("the range holds less than one whole period")
    leg_ms = period / 2 * 60000.0 / float(ctx._music()["bpm"])  # noqa: SLF001
    return [Trigger("move", x, _move_props(group, dx if i % 2 == 0 else -dx,
                                           dy if i % 2 == 0 else -dy, leg_ms, easing, rate))
            for i, (x, _) in enumerate(legs)]


def _alpha_fade(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    props = {"targetGroupID": _int(p, "group", 1, 9999),
             "opacity": _num(p, "to_opacity", 0, 1),
             "duration": _seconds(_num(p, "duration_ms", 0, 60000, 0))}
    return [Trigger("alpha", ctx.resolve_at(p.get("at")), props)]


def _toggle_group(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    on = p.get("on")
    if not isinstance(on, bool):
        raise EffectError("`on` must be true (show and enable the group) or false")
    props = {"targetGroupID": _int(p, "group", 1, 9999), "activateGroup": True if on else None}
    return [Trigger("toggle", ctx.resolve_at(p.get("at")), props)]


def _shake(p: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    props = {"shakeStrength": _num(p, "strength", 0, 10, 1),
             "shakeInterval": _num(p, "interval", 0, 1, 0),
             "duration": _seconds(_num(p, "duration_ms", 0, 60000, 500))}
    return [Trigger("shake", ctx.resolve_at(p.get("at")), props)]


@dataclass(frozen=True)
class Macro:
    name: str
    params: str
    description: str
    compile: Any = None


MACROS: dict[str, Macro] = {m.name: m for m in (
    Macro("color_change", "channel, rgb, at, duration_ms?, blending?",
          "Fade a colour channel to a new colour.", _color_change),
    Macro("color_pulse", "channel | group, rgb, at[], fade_in_ms?, hold_ms?, fade_out_ms?",
          "Flash a channel or group to a colour and back, once per `at`.", _color_pulse),
    Macro("pulse_on_beats", "channel | group, rgb, x_range, every? (beats, 1), "
          "strength? (0-1, 0.5)",
          "A pulse on every `every`-th beat of the beat grid in the range (needs the "
          "plan's bpm); `strength` is how much of the gap to the next pulse the fade "
          "fills.", _pulse_on_beats),
    Macro("move_group", "group, dx, dy (cells), at, duration_ms, easing?, easing_rate?",
          "Move a group by whole or part cells.", _move_group),
    Macro("move_loop", "group, dx, dy (cells), period_beats, x_range, easing? "
          "(sine_in_out)",
          "Move a group there and back once per period, on the beat, in whole periods "
          "so it ends where it started.", _move_loop),
    Macro("alpha_fade", "group, to_opacity (0-1), at, duration_ms?",
          "Fade a group's opacity.", _alpha_fade),
    Macro("toggle_group", "group, on (bool), at",
          "Enable (on) or disable a group: disabled objects vanish and stop colliding.",
          _toggle_group),
    Macro("shake", "strength?, interval?, at, duration_ms?", "Shake the camera.", _shake),
    Macro("assign_group", "uids, group? (allocated if absent)",
          "Add a group to existing objects so triggers can target them (no trigger)."),
)}


def list_effects() -> dict[str, Any]:
    return {"macros": [{"name": m.name, "params": m.params, "description": m.description}
                       for m in MACROS.values()],
            "at": "`at` is {\"ms\": level time}, {\"x\": level x} or "
                  "{\"beat\": [bar, beat, sub], \"subdivision\"?: 2} (needs the plan's bpm)",
            "easings": list(EASINGS)}


def compile_effect(macro: str, params: Mapping[str, Any], ctx: Context) -> list[Trigger]:
    """The triggers a macro call makes, not yet placed in the lane."""
    spec = MACROS.get(macro)
    if spec is None or spec.compile is None:
        raise EffectError(f"no trigger macro {macro!r}; see list_effects")
    try:
        triggers = spec.compile(params, ctx)
    except MusicError as exc:
        raise EffectError(str(exc)) from None
    if len(triggers) > MAX_TRIGGERS:
        raise EffectError(f"{len(triggers)} triggers, over the {MAX_TRIGGERS} a call may "
                          "make; narrow the range or pulse less often")
    return triggers


# -- placement ------------------------------------------------------------------------------


def place_in_lane(triggers: list[Trigger], existing: Iterable[tuple[float, float]],
                  ground_top_y: float, lane_row: int = DEFAULT_LANE_ROW) -> None:
    """Give each trigger a lane row: the lowest from `lane_row` up with nothing within
    a cell of its x. `existing` is (x, y) of triggers already in the level."""
    taken: dict[int, list[float]] = {}
    for x, y in existing:
        row = math.floor((y - ground_top_y) / CELL)
        if row >= lane_row:
            taken.setdefault(row, []).append(x)
    for trigger in sorted(triggers, key=lambda t: t.x):
        row = lane_row
        while any(abs(trigger.x - other) < _STACK_DX for other in taken.get(row, ())):
            row += 1
        taken.setdefault(row, []).append(trigger.x)
        trigger.row = row
        trigger.y = ground_top_y + row * CELL + CELL / 2


def gameplay_spans(triggers: Iterable[Trigger], model: Iterable[Any]
                   ) -> list[dict[str, Any]]:
    """The x-spans a gameplay-affecting trigger makes unverifiable (12.4): from the
    trigger to the furthest gameplay object of its group (the simulator reads the same
    from the level: `sim.world.triggered_gameplay`)."""
    members: dict[int, list[float]] = {}
    for obj in model:
        if obj.is_gameplay and obj.role is not Role.START_POS:
            for group in obj.groups:
                members.setdefault(group, []).append(obj.x)
    spans = []
    for trigger in triggers:
        if TRIGGER_IDS[trigger.kind] not in GROUP_GAMEPLAY_TRIGGERS:
            continue
        group = trigger.props.get("targetGroupID")
        xs = members.get(group or -1)
        if xs:
            spans.append({"group": group, "trigger_x": round(trigger.x, 1),
                          "x_range": [round(min(xs + [trigger.x]), 1),
                                      round(max(xs + [trigger.x]), 1)],
                          "gameplay_objects": len(xs)})
    return spans


# -- reading triggers back --------------------------------------------------------------------


def _number(raw: Mapping[int, str], name: str, default: float = 0.0) -> float:
    try:
        return float(raw.get(key(name), default))
    except ValueError:
        return default


def describe_trigger(type_id: int, raw: Mapping[int, str]) -> dict[str, Any]:
    """A trigger as the macro that would make it, or its named raw properties."""
    kind = _KIND_BY_ID.get(type_id)

    def rgb() -> list[int]:
        return [int(_number(raw, c)) for c in ("red", "green", "blue")]

    def target() -> dict[str, int]:
        if int(_number(raw, "pulseTargetType")) == 1:
            return {"group": int(_number(raw, "targetGroupID"))}
        return {"channel": int(_number(raw, "targetGroupID"))}

    def ms(name: str) -> int:
        return round(_number(raw, name) * 1000)

    if kind == "color":
        out = {"macro": "color_change", "channel": int(_number(raw, "targetColor")),
               "rgb": rgb(), "duration_ms": ms("duration")}
        if _number(raw, "usesBlending"):
            out["blending"] = True
        return out
    if kind == "pulse":
        return {"macro": "color_pulse", **target(), "rgb": rgb(),
                "fade_in_ms": ms("fadeInDuration"), "hold_ms": ms("holdDuration"),
                "fade_out_ms": ms("fadeOutDuration")}
    if kind == "move":
        easing = int(_number(raw, "easingType"))
        return {"macro": "move_group", "group": int(_number(raw, "targetGroupID")),
                "dx": round(_number(raw, "moveOffsetX") / MOVE_UNITS_PER_CELL, 3),
                "dy": round(_number(raw, "moveOffsetY") / MOVE_UNITS_PER_CELL, 3),
                "duration_ms": ms("duration"),
                "easing": EASINGS[easing] if 0 <= easing < len(EASINGS) else easing}
    if kind == "alpha":
        return {"macro": "alpha_fade", "group": int(_number(raw, "targetGroupID")),
                "to_opacity": _number(raw, "opacity", 1.0), "duration_ms": ms("duration")}
    if kind == "toggle":
        return {"macro": "toggle_group", "group": int(_number(raw, "targetGroupID")),
                "on": bool(_number(raw, "activateGroup"))}
    if kind == "shake":
        return {"macro": "shake", "strength": _number(raw, "shakeStrength"),
                "interval": _number(raw, "shakeInterval"), "duration_ms": ms("duration")}
    named = {}
    for k, v in raw.items():
        if k in (1, 2, 3):
            continue
        named[name_for(k) or str(k)] = v
    return {"macro": None, "properties": dict(list(named.items())[:40])}


def list_effects_in_range(model: Iterable[Any], x_range: tuple[float, float],
                          timeline: Timeline | None = None, limit: int = 200
                          ) -> dict[str, Any]:
    x0, x1 = sorted(x_range)
    found = []
    for obj in model:
        if obj.role is not Role.TRIGGER or not x0 <= obj.x <= x1:
            continue
        entry = {"uid": obj.uid, "id": obj.type_id, "x": round(obj.x, 1),
                 "y": round(obj.y, 1), **describe_trigger(obj.type_id, obj.raw)}
        if timeline is not None:
            entry["ms"] = round(timeline.ms_at(obj.x))
        found.append(entry)
    found.sort(key=lambda e: (e["x"], e["y"]))
    result: dict[str, Any] = {"triggers": found[:limit], "count": len(found)}
    if len(found) > limit:
        result["note"] = f"only the first {limit}; narrow x_range"
    return result


# -- fixtures -----------------------------------------------------------------------------

#: Keys a hand-made trigger carries that say where it is, not what it does: y (the lane
#: puts it elsewhere) and the editor layers.
INCIDENTAL_KEYS = frozenset({3, 20, 61})


def _same(a: str, b: str) -> bool:
    try:
        return math.isclose(float(a), float(b), abs_tol=1e-3)
    except ValueError:
        return a == b


def compare_save(compiled: Mapping[int, str], captured: Mapping[int, str],
                 ignore: Iterable[int] = INCIDENTAL_KEYS) -> list[str]:
    """Differences between a compiled trigger and one made by hand, both ways: a key one
    sets and the other lacks is a difference unless it holds the game's default (0)."""
    skip = set(ignore)
    problems = []
    for k in sorted((set(compiled) | set(captured)) - skip):
        a, b = compiled.get(k), captured.get(k)
        if a is not None and b is not None:
            if not _same(a, b):
                problems.append(f"key {k} ({name_for(k)}): compiled {a}, in game {b}")
        elif not _same(a or b or "0", "0"):
            side = "only compiled" if b is None else "only in game"
            problems.append(f"key {k} ({name_for(k)}) = {a or b}: {side}")
    return problems
