"""The knowledge base: design notes and tool guides the model looks up (LEVEL-DESIGN-SPEC.md 16).

Entries are Markdown files in `data/knowledge/<id>.md` with a small front matter block
(`id`, `title`, `tags`, `sources`). They are authored in our own words; each cites where
its facts come from. Search is BM25 over chunks split at the `##` headings, so a query
returns the paragraph that answers it rather than a whole entry. No embeddings: the base
is small, the vocabulary is the game's own, and a lexical ranking is easy to test.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

KNOWLEDGE_DIR = Path(__file__).parent / "data" / "knowledge"

#: BM25 parameters (the usual defaults).
K1 = 1.2
B = 0.75
DEFAULT_LIMIT = 5
MAX_LIMIT = 10

_WORD = re.compile(r"[a-z0-9_]+")
_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
#: Words that carry nothing in a query about level design.
_STOP = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how",
    "i", "if", "in", "is", "it", "its", "me", "my", "of", "on", "or", "so", "that", "the",
    "this", "to", "what", "when", "where", "which", "who", "why", "with", "you", "your",
})


class KnowledgeError(ValueError):
    """A knowledge entry is malformed."""


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    tags: tuple[str, ...]
    sources: tuple[str, ...]
    body: str


@dataclass(frozen=True)
class Chunk:
    entry: Entry
    heading: str
    text: str
    terms: Counter[str] = field(compare=False, hash=False)


def _stem(word: str) -> str:
    """A light stemmer: enough that 'spikes' finds 'spike' and 'colours' finds 'colour'."""
    if word.startswith(("color", "colour")) and word.rstrip("s") in ("color", "colour"):
        return "colour"
    for suffix in ("ings", "ing", "ies", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix) and not word.endswith("ss"):
            word = word[: -len(suffix)] + ("y" if suffix == "ies" else "")
            break
    # A final 'e' goes too, so 'spike', 'spikes', 'placed' and 'placing' meet.
    return word[:-1] if len(word) > 3 and word.endswith("e") else word


def terms(text: str) -> list[str]:
    """Search terms of a text: lowercased words, stop words dropped, lightly stemmed.

    Snake-case names are kept whole and also split, so `verify_section` matches both
    the tool name and a query for 'verify'."""
    out = []
    for word in _WORD.findall(text.lower()):
        if word in _STOP:
            continue
        out.append(_stem(word))
        if "_" in word:
            out.extend(_stem(p) for p in word.split("_") if p and p not in _STOP)
    return out


# -- loading -------------------------------------------------------------------------------


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def parse_entry(text: str, where: str = "entry") -> Entry:
    """Parse one entry: `---` front matter (id, title, tags, sources), then the body."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise KnowledgeError(f"{where}: must start with a '---' front matter block")
    try:
        end = lines.index("---", 1)
    except ValueError as exc:
        raise KnowledgeError(f"{where}: front matter is not closed with '---'") from exc
    meta: dict[str, Any] = {}
    current: str | None = None
    for line in lines[1:end]:
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and line.strip().startswith("- "):
            if current is None or not isinstance(meta.get(current), list):
                raise KnowledgeError(f"{where}: list item outside a list: {line.strip()!r}")
            meta[current].append(_unquote(line.strip()[2:]))
            continue
        name, sep, value = line.partition(":")
        if not sep:
            raise KnowledgeError(f"{where}: front matter line has no ':': {line!r}")
        current = name.strip()
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            meta[current] = [_unquote(v) for v in value[1:-1].split(",") if v.strip()]
        elif value:
            meta[current] = _unquote(value)
        else:
            meta[current] = []
    missing = [k for k in ("id", "title", "tags", "sources") if not meta.get(k)]
    if missing:
        raise KnowledgeError(f"{where}: front matter is missing {', '.join(missing)}")
    if not isinstance(meta["id"], str) or not _ID.match(meta["id"]):
        raise KnowledgeError(f"{where}: id must be lowercase words joined by '-'")
    for name in ("tags", "sources"):
        if not isinstance(meta[name], list):
            raise KnowledgeError(f"{where}: {name} must be a list")
    body = "\n".join(lines[end + 1:]).strip()
    if not body:
        raise KnowledgeError(f"{where}: the body is empty")
    return Entry(id=meta["id"], title=str(meta["title"]), tags=tuple(meta["tags"]),
                 sources=tuple(meta["sources"]), body=body)


def split_chunks(entry: Entry) -> list[Chunk]:
    """Split an entry at its `##` headings. Text before the first heading is its own chunk,
    under the entry's title. Every chunk is searched with the entry's title and tags too."""
    pieces: list[tuple[str, list[str]]] = [(entry.title, [])]
    for line in entry.body.split("\n"):
        if line.startswith("## "):
            pieces.append((line[3:].strip(), []))
        else:
            pieces[-1][1].append(line)
    chunks = []
    context = terms(entry.title + " " + " ".join(entry.tags))
    for heading, body in pieces:
        text = "\n".join(body).strip()
        if not text:
            continue
        counted = Counter(terms(heading + " " + text))
        counted.update(context)
        chunks.append(Chunk(entry=entry, heading=heading, text=text, terms=counted))
    return chunks


class KnowledgeBase:
    def __init__(self, entries: list[Entry]) -> None:
        ids = [e.id for e in entries]
        duplicates = {i for i in ids if ids.count(i) > 1}
        if duplicates:
            raise KnowledgeError(f"duplicate knowledge ids: {sorted(duplicates)}")
        self.entries = {e.id: e for e in sorted(entries, key=lambda e: e.id)}
        self.chunks = [c for e in self.entries.values() for c in split_chunks(e)]
        self._avg_len = (sum(sum(c.terms.values()) for c in self.chunks)
                         / max(1, len(self.chunks)))
        document_frequency: Counter[str] = Counter()
        for chunk in self.chunks:
            document_frequency.update(set(chunk.terms))
        n = len(self.chunks)
        self._idf = {t: math.log(1 + (n - df + 0.5) / (df + 0.5))
                     for t, df in document_frequency.items()}

    @classmethod
    def load(cls, directory: Path = KNOWLEDGE_DIR) -> KnowledgeBase:
        entries = []
        for path in sorted(directory.glob("*.md")):
            entry = parse_entry(path.read_text(encoding="utf-8"), path.name)
            if entry.id != path.stem:
                raise KnowledgeError(f"{path.name}: id {entry.id!r} must match the file name")
            entries.append(entry)
        return cls(entries)

    def score(self, chunk: Chunk, query: list[str]) -> float:
        length = sum(chunk.terms.values())
        total = 0.0
        for term in query:
            tf = chunk.terms.get(term, 0)
            if not tf:
                continue
            total += self._idf.get(term, 0.0) * tf * (K1 + 1) / (
                tf + K1 * (1 - B + B * length / self._avg_len))
        return total

    def search(self, query: str, tags: list[str] | None = None,
               limit: int = DEFAULT_LIMIT) -> list[tuple[float, Chunk]]:
        wanted = terms(query)
        tag_set = {t.lower() for t in tags or []}
        ranked = []
        for chunk in self.chunks:
            if tag_set and not tag_set & {t.lower() for t in chunk.entry.tags}:
                continue
            score = self.score(chunk, wanted)
            if score > 0:
                ranked.append((score, chunk))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].entry.id, pair[1].heading))
        return ranked[:limit]


@lru_cache(maxsize=1)
def default_base() -> KnowledgeBase:
    return KnowledgeBase.load()


# -- tools ---------------------------------------------------------------------------------


def search_knowledge(args: dict[str, Any], base: KnowledgeBase | None = None) -> dict[str, Any]:
    """`search_knowledge { query, tags?, limit? }` -> the best-matching chunks."""
    base = base or default_base()
    query = str(args.get("query") or "").strip()
    if not query:
        return {"error": "query is required"}
    tags = args.get("tags") or []
    if not isinstance(tags, list):
        return {"error": "tags must be a list of strings"}
    try:
        limit = int(args.get("limit") or DEFAULT_LIMIT)
    except (TypeError, ValueError):
        return {"error": "limit must be a number"}
    limit = max(1, min(MAX_LIMIT, limit))
    found = base.search(query, [str(t) for t in tags], limit)
    out: dict[str, Any] = {
        "results": [
            {"id": c.entry.id, "title": c.entry.title, "section": c.heading,
             "text": c.text, "sources": list(c.entry.sources), "score": round(s, 3)}
            for s, c in found
        ],
    }
    if not found:
        out["note"] = ("nothing matched; try other words, or read_knowledge with one of "
                       "these ids")
        out["ids"] = list(base.entries)
    unknown = sorted(set(terms(query)) - set(base._idf))  # noqa: SLF001
    if unknown:
        out["unmatched_words"] = unknown
    return out


def read_knowledge(args: dict[str, Any], base: KnowledgeBase | None = None) -> dict[str, Any]:
    """`read_knowledge { id }` -> the whole entry."""
    base = base or default_base()
    entry = base.entries.get(str(args.get("id") or ""))
    if entry is None:
        return {"error": f"no knowledge entry {args.get('id')!r}", "ids": list(base.entries)}
    return {"id": entry.id, "title": entry.title, "tags": list(entry.tags),
            "sources": list(entry.sources), "text": entry.body}


def index() -> list[dict[str, Any]]:
    """Every entry's id, title and tags: what the prompt can point at."""
    return [{"id": e.id, "title": e.title, "tags": list(e.tags)}
            for e in default_base().entries.values()]
