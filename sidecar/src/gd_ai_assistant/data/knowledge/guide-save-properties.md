---
id: guide-save-properties
title: "Guide: save-string properties (everything without a name)"
tags: [guide, properties, triggers, tools]
sources:
  - "Authored from the sidecar's property table (properties.json) and tools"
  - "Rebuild-on-write behaviour observed in the game, 2026-10"
---
The named properties are a small set. Every object carries many more, reachable only by
save-string key: a move trigger's easing, a pulse's target, a portal's settings.

## Finding a property

`search_properties` with `query` (a name fragment: `duration`, `ease`, `target`) finds the
key; with `key` it says what a number means. Names are C++ fields, so search the meaningful
part (`duration`, not `m_duration`). `describe_class` lists everything a class has,
inherited properties included (`GameObject`, `EffectGameObject`, `RingObject`).

## Reading and writing

`get_save_properties` reads an object's whole set, named. `set_save_property` writes one,
by `property` name or `key`, plus a value. Read first if unsure of the shape.

Values use the game's text format: booleans `1`/`0`, group lists dot-separated, HSV
`a`-separated.

## Two things to tell the user

- The object is rebuilt and its unique id changes. Use `new_id` from the result from then on.
- Position and type cannot be written this way: use `modify_objects`.

## Triggers

For colour changes, pulses, moves, fades, toggles and shakes, use `add_effect`; do not
build triggers key by key (see guide-effects).
