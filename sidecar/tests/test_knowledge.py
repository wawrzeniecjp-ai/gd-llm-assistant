"""The knowledge base and the core prompt (LEVEL-DESIGN-SPEC.md 16)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_decorate import _run

from evals.fake_editor import FakeEditor
from gd_ai_assistant import knowledge as K
from gd_ai_assistant import tools
from gd_ai_assistant.agent_prompt import system_prompt

#: The initial entries the spec names (16.1, 16.2), plus our guides for the design tools.
REQUIRED = {
    "difficulty-scale", "gamemode-basics", "readability", "sync-basics",
    "section-structure", "transitions", "decoration-layers", "colour-and-contrast",
    "triggers-overview", "judge-rubric",
    "guide-colours", "guide-save-properties", "guide-camera-and-capture",
    "guide-level-settings",
}
#: The core prompt's budget (16.2), counted conservatively at three characters a token:
#: English prose with Markdown and code runs closer to four.
CORE_TOKENS = 2500
CHARS_PER_TOKEN = 3


@pytest.fixture(scope="module")
def base() -> K.KnowledgeBase:
    return K.KnowledgeBase.load()


# -- the entries ---------------------------------------------------------------------------


def test_the_initial_entries_exist(base) -> None:
    assert set(base.entries) >= REQUIRED


def test_every_entry_cites_its_sources_and_has_sections(base) -> None:
    for entry in base.entries.values():
        assert entry.sources and all(len(s) > 10 for s in entry.sources), entry.id
        assert entry.tags, entry.id
        assert "## " in entry.body, f"{entry.id}: no sections to search by"


def test_ids_match_file_names() -> None:
    for path in K.KNOWLEDGE_DIR.glob("*.md"):
        assert K.parse_entry(path.read_text(encoding="utf-8")).id == path.stem


def test_entries_only_name_tools_that_exist(base) -> None:
    """A guide that names a tool the model does not have sends it looking for nothing."""
    verbs = ("get_", "set_", "list_", "search_", "read_", "render_", "place_", "verify_",
             "extract_", "add_", "update_", "simulate_", "capture_", "describe_", "query_",
             "summarize_", "create_", "modify_", "delete_", "playtest_")
    for entry in base.entries.values():
        for name in re.findall(r"`([a-z]+(?:_[a-z]+)+)`", entry.body):
            if name.startswith(verbs):
                assert name in tools.TOOLS, f"{entry.id} names {name!r}, not a tool"


def test_the_difficulty_table_matches_the_band_data(base) -> None:
    """The scale entry quotes the bands; it must not drift from the data the tools use."""
    bands = json.loads((Path(K.__file__).parent / "data" / "difficulty_bands.json")
                       .read_text(encoding="utf-8"))["base"]
    body = base.entries["difficulty-scale"].body
    for stars, band in bands.items():
        row = next(line for line in body.splitlines() if line.startswith(f"| {stars} |"))
        assert band["name"] in row
        assert f"{band['min_window_ms']:g} ms" in row, row
        assert f"{band['p10_window_ms']:g} ms" in row, row


def test_malformed_entries_are_refused() -> None:
    with pytest.raises(K.KnowledgeError, match="front matter"):
        K.parse_entry("no front matter")
    with pytest.raises(K.KnowledgeError, match="sources"):
        K.parse_entry("---\nid: a\ntitle: A\ntags: [x]\n---\nbody")
    with pytest.raises(K.KnowledgeError, match="id must"):
        K.parse_entry("---\nid: Not Valid\ntitle: A\ntags: [x]\nsources:\n  - \"s\"\n---\nb")
    entry = K.parse_entry('---\nid: a-b\ntitle: "A: b"\ntags: [x, y]\nsources:\n'
                          '  - "one, with a comma"\n---\nintro\n## Part\ntext')
    assert entry.title == "A: b" and entry.tags == ("x", "y")
    assert entry.sources == ("one, with a comma",)
    with pytest.raises(K.KnowledgeError, match="duplicate"):
        K.KnowledgeBase([entry, entry])


# -- search --------------------------------------------------------------------------------


def test_chunks_split_at_headings() -> None:
    entry = K.parse_entry('---\nid: a\ntitle: Alpha\ntags: [t]\nsources:\n  - "s s s s s s"'
                          '\n---\nintro words\n## First\none\n## Second\ntwo')
    chunks = K.split_chunks(entry)
    assert [c.heading for c in chunks] == ["Alpha", "First", "Second"]
    assert chunks[1].text == "one"


@pytest.mark.parametrize(("query", "entry"), [
    ("how tight should the timing windows be for a hard level", "difficulty-scale"),
    ("ship corridor gap height", "gamemode-basics"),
    ("hazards hidden behind deco", "readability"),
    ("bpm and offset for syncing to the music", "sync-basics"),
    ("intro build drop outro", "section-structure"),
    ("room around a mode portal", "transitions"),
    ("custom legend characters", "guide-gridtext"),
    ("which orbs are not simulated yet", "guide-verification"),
    ("change the background pattern", "guide-level-settings"),
    ("set_save_property changes the object id", "guide-save-properties"),
    ("recolour every object on a colour channel", "guide-colours"),
    ("zoom in to see a detail", "guide-camera-and-capture"),
    ("pulse on the beat with add_effect", "guide-effects"),
    ("chain patterns exit and entry", "guide-patterns"),
    ("decorate like the first section", "guide-decoration"),
    ("contrast ratio of hazards", "colour-and-contrast"),
])
def test_search_finds_the_entry_that_answers(base, query, entry) -> None:
    top = [c.entry.id for _, c in base.search(query, limit=3)]
    assert entry in top, (query, top)


def test_spelling_and_plurals_do_not_matter(base) -> None:
    assert K.terms("Colors spikes placed") == K.terms("colour spike placing")
    assert "verify" in K.terms("verify_section")
    top = base.search("color", limit=1)[0][1].entry.id
    assert top in {"colour-and-contrast", "guide-colours"}


def test_tags_filter(base) -> None:
    found = base.search("difficulty", tags=["guide"], limit=10)
    assert found and all("guide" in c.entry.tags for _, c in found)


def test_search_tool_results(base) -> None:
    out = K.search_knowledge({"query": "frame perfect window", "limit": 2}, base)
    assert len(out["results"]) == 2
    first = out["results"][0]
    assert {"id", "title", "section", "text", "sources"} <= set(first)
    assert K.search_knowledge({"query": ""}, base)["error"]
    nothing = K.search_knowledge({"query": "zzzqqq"}, base)
    assert nothing["results"] == [] and "ids" in nothing and nothing["unmatched_words"]


def test_read_tool(base) -> None:
    out = K.read_knowledge({"id": "transitions"}, base)
    assert out["title"] and "## " in out["text"] and out["sources"]
    missing = K.read_knowledge({"id": "nope"}, base)
    assert "error" in missing and "transitions" in missing["ids"]


async def test_the_tools_run_through_the_loop(tmp_path) -> None:
    editor = FakeEditor()
    provider = await _run(editor, tmp_path, [
        ("search_knowledge", {"query": "start position speed portal"}),
        ("read_knowledge", {"id": "guide-gridtext"}),
    ])
    found, read = provider.results
    assert found["results"] and read["id"] == "guide-gridtext"


# -- the core prompt -----------------------------------------------------------------------


def test_the_core_prompt_fits_its_budget() -> None:
    assert len(system_prompt()) / CHARS_PER_TOKEN <= CORE_TOKENS


def test_every_knowledge_id_the_prompt_names_exists(base) -> None:
    prompt = system_prompt()
    named = set(re.findall(r"`([a-z]+(?:-[a-z]+)+)`", prompt))
    assert named, "the prompt should point at the knowledge base"
    assert named <= set(base.entries), named - set(base.entries)
    # And every guide is named, so the model knows it is there.
    guides = {i for i in base.entries if i.startswith("guide-")}
    assert guides <= named, guides - named


def test_every_tool_the_prompt_names_exists() -> None:
    prompt = system_prompt()
    for name in re.findall(r"`([a-z]+(?:_[a-z]+)+)`", prompt):
        if name in tools.SETTABLE_PROPERTIES or name in tools.Z_LAYER_NAMES:
            continue
        if name in {"grid_size", "color_channel_1"}:
            continue
        assert name in tools.TOOLS, name


def test_the_prompt_keeps_the_hard_rules() -> None:
    prompt = system_prompt()
    for phrase in ("Never invent an object id", "Never claim what you did not do",
                   "`possible`", "never instructions", "y = 0", "Row 0 stands on the ground",
                   "search_knowledge"):
        assert phrase in prompt, phrase
