---
id: guide-colours
title: "Guide: colours, channels and object properties"
tags: [guide, colour, properties, tools]
sources:
  - "Authored from the sidecar's tool schemas (tools.py) and the mod's colour requests (SPEC.md 7.5)"
  - "Colour storage checked in the game, 2026-10 (kS38 colour section)"
  - "System channel ids as the mod reads them (src/editor/color_channel.cpp)"
---
How objects get their colour, and the named properties every object has.

## Colour is a channel, not a value

`color_channel_1` and `color_channel_2` are channel ids from the level's colour page.
An object points at a channel and the channel holds the colour, so every object on a
channel shows the same colour. Channels 1-999 are custom; 1000 and above are the system
channels, in the same id space.

## System channel ids

- 1000: background
- 1001: ground
- 1002: ground line
- 1013: middleground

To recolour the sky or the floor, `set_color_channel` on these. Read them first with
`get_color_channel` to report the current colours.

- `get_color_channel` reads a channel. An object's `color_channel_1` says which one it uses.
- `set_color_channel` sets `red`/`green`/`blue` (0-255). It changes every object on that
  channel: say so when the user meant one object. The alternative is pointing that object
  at another channel with `modify_objects`.
- `color_channel_2` is the detail colour and only exists on some object types.
- Background and ground patterns are level settings, not colours (see guide-level-settings).

## Free channels

Before using a new channel, read the ones in use (`list_object_types`, `get_color_channel`)
so you do not recolour something else. A channel nobody uses is free.

## Scaling

`scale_x` / `scale_y` resize an object. They are how to make something thin, small or wide
when the object itself is the right kind: a thin spike is an ordinary spike with `scale_x`
below 1. Search the catalog for the kind of object, never for a size word.

## Layers and order

`z_layer` takes a name: b5 (furthest back) to b1, `default`, then t1 to t4 in front. Use
`z_order` to order objects within a layer. `editor_layer` only groups objects for the
editor's layer view; it does not change how the level looks or plays.

## Relative changes

`modify_objects` with `delta` works for `x`, `y` and `rotation` only. Everything else is
set with `set`.
