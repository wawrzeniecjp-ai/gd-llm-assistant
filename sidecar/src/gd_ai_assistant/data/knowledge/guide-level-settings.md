---
id: guide-level-settings
title: "Guide: level settings (patterns, gamemode, song, flags)"
tags: [guide, settings, song, tools]
sources:
  - "Authored from the mod's level-settings requests (SPEC.md 7.5) and tool schemas"
---
`get_level_settings` and `set_level_settings` cover the background and ground patterns, the
starting gamemode, the song, and the flags that change play: `platformer`, `two_player`,
`mirror`, `reverse`, `start_mini`, `start_dual`. Read first, then pass only what changes.
These are ordinary edits: no more caution than any other change.

## Indices, not names

Patterns and gamemodes are numbers: `background: 3` is the fourth background the game has.
There is no name to search for. If the user names one, read the current value and step
through, or ask for the number.

## The song

`song_type` says which catalogue the song comes from (0 = the normal one) and cannot be
changed here. `audio_track` is the index within it, and is writable. If the level uses a
custom song, `audio_track` is refused: say so rather than trying numbers.

## When to set them

Settle the starting gamemode and speed first when building: spacing, hazards and decoration
all depend on them.
