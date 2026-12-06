"""The LLM tool loop: one turn, from user message to `turn_finished` (SPEC.md 5.2).

The loop is deliberately transport-agnostic. It talks to the editor through a
narrow `EditorLink` and to the model through a `Provider`, which is what lets the
tests drive a complete turn -- tool calls, transactions, caps, cancellation --
without a WebSocket or a network.

Transaction handling is the part worth reading carefully. SPEC.md 5.2 requires one
transaction per turn, opened *lazily* before the first mutation and ended always.
Lazy matters: a read-only turn that opened one would leave an empty undo entry in
the user's history, so Ctrl+Z would appear to do nothing. "Ended always" matters
more: an abandoned transaction stays open in the mod, and every later turn's
`begin_transaction` then fails with `TRANSACTION_ACTIVE` -- so this is a
correctness requirement, not tidiness. It is enforced in a `finally` and, for
cancellation, through a shielded task, because the cleanup has to survive the
cancellation that triggered it.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import random
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import capture, knowledge, properties_table, save_properties, tools
from . import catalog as catalog_module
from .agent_prompt import system_prompt
from .design import critique as critique_module
from .design import decorate as decorate_module
from .design import effects as effects_module
from .design import grid_tools, pattern_tools
from .design import music as music_module
from .design import plan as plan_module
from .design import render as render_module
from .design import style as style_module
from .design.coords import Grid, GroundUnknownError
from .design.level_model import LevelChangingError, SnapshotCache, SnapshotError
from .design.roles import Role, load_role_table
from .design.sim import inputs as inputs_module
from .design.sim import playtest as playtest_module
from .design.sim import verify as verify_module
from .design.timeline import Timeline
from .providers.base import (
    AssistantTurn,
    Message,
    Provider,
    ProviderError,
    ToolCall,
    Usage,
)

log = logging.getLogger("sidecar")

#: Turn statuses (SPEC.md 7.4). Named constants because they are compared against
#: strings in tests and the UI, and a typo in a literal is silent.
COMPLETED = "completed"
CANCELLED = "cancelled"
FAILED = "failed"
INCOMPLETE = "incomplete"

#: How many object ids to ask for per `list_object_catalog` request.
#: Large enough that the whole table arrives in a handful of round trips, small enough
#: that one frame stays far inside the protocol's 1 MB limit.
_CATALOG_PAGE_SIZE = 500

#: `playtest_verify` runs only when the user asked for an in-game test in their message
#: (LEVEL-DESIGN-SPEC.md 7.3: the game plays by itself while it runs). The words are
#: English only for now; until the plan's `allow_replay` exists (M4), this is the gate.
_ASKED_TO_PLAY = re.compile(r"\b(play|playtest|playtesting|test|testing|try it|run it)\b",
                            re.IGNORECASE)
_MAX_TURN_PLAYTESTS = 2
#: Replays one turn may run in all: each is a real playtest of the section.
_MAX_TURN_REPLAYS = 12

#: Cap on pages fetched in one go. A guard against a mod that never reports the last
#: page, which would otherwise loop until the turn's wall-clock timeout.
_MAX_CATALOG_PAGES = 40


class EditorLink(Protocol):
    """What the loop needs from the connection to the mod."""

    async def request(self, type_name: str, payload: dict[str, Any] | None = None,
                      timeout: float | None = None) -> Any:
        """Send a request and await its response.

        Must return an object with `ok: bool`, `result: dict | None` and
        `error: dict | None` -- the sidecar's `Response` satisfies this. The loop
        is written against the shape rather than the class so tests can supply a
        fake.
        """

    async def send_event(self, type_name: str, payload: dict[str, Any]) -> None:
        """Send an event that expects no reply."""


@dataclass
class ActionRecord:
    """One entry of `turn_finished.actions` (SPEC.md 7.4).

    `kind` is a tool name, not a verb: the schema pins it to the mutating tools.
    """

    kind: str
    count: int
    summary: str

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "count": self.count, "summary": self.summary}


@dataclass
class TurnResult:
    """Everything the caller needs to report the turn."""

    status: str
    text: str = ""
    actions: list[ActionRecord] = field(default_factory=list)
    txn_id: str | None = None
    usage: Usage = field(default_factory=Usage)

    @property
    def actions_json(self) -> list[dict[str, Any]]:
        return [action.to_json() for action in self.actions]


# What the model is told when the level changed behind its back (SPEC.md 6.1.7).
#
# Two notes rather than one, because the useful inference differs. A hand edit means
# "your picture is stale". A revert means "the work you just did is gone" -- a claim
# the model will otherwise contradict, since its own transcript says it succeeded.
HAND_EDIT_NOTE = (
    "[system note] The level changed outside the assistant since the last turn: "
    "objects were added, modified or removed by hand. Do not assume anything you "
    "were told or did earlier is still true. Re-query the editor state before "
    "acting on it."
)

REVERTED_NOTE = (
    "[system note] The user undid your last turn with the Revert action. Those "
    "changes are gone: objects you created no longer exist, and anything you "
    "modified is back to how it was. Do not describe that work as done, and do not "
    "reuse any object ids from it. Re-query the editor state if you need to know "
    "what is there now."
)


class History:
    """Conversation history for one session (SPEC.md 6.2.3).

    Keeps only user and assistant *text*: tool calls and their results are dropped
    once a turn ends. That is the spec's rule and it is also the right one -- a
    stale tool result is a statement about a level state that the user has since
    edited, and feeding it back invites the model to reason from fiction. Anything
    it needs it can re-query.

    The transcript also survives the user editing by hand, which is deliberate:
    closing and reopening a level should not erase the conversation. But the level
    changing underneath it is *not* harmless, so `mark_level_changed` records that
    the assistant's picture of the level is out of date, and the loop tells the
    model so at the start of the next turn.

    Without that, a user who deletes everything and asks "now add a platform above
    the spikes" would be answered against a level that no longer has spikes, and
    the model has no way to notice. Sending a note is cheaper and more reliable
    than expecting it to re-query something it believes it already knows.
    """

    def __init__(self, token_budget: int) -> None:
        self._messages: list[Message] = []
        self._token_budget = token_budget
        self._level_changed: str | None = None

    def __len__(self) -> int:
        return len(self._messages)

    def messages(self) -> list[Message]:
        return list(self._messages)

    def append(self, user_text: str, assistant_text: str) -> None:
        if user_text:
            self._messages.append(Message(role="user", text=user_text))
        if assistant_text:
            self._messages.append(Message(role="assistant", text=assistant_text))
        self._trim()

    def clear(self) -> None:
        self._messages.clear()
        self._level_changed = None

    def mark_level_changed(self, note: str = HAND_EDIT_NOTE) -> None:
        """Record that the level changed outside the assistant.

        The note is what the model will be told, and the two causes are worth
        separating. After a hand edit the level is merely unknown. After a revert it
        is *known to be missing this assistant's work*, and an object id it created no
        longer exists -- which is exactly the kind of fiction that makes a follow-up
        turn fail. Saying only "something changed" makes the model re-query and then
        guess which of its own objects survived.

        A pending revert note is **not** downgraded to a hand-edit note. It would be,
        without the check below: a revert changes the object count, so the mod's own
        change detector reports a `level_changed` a moment after the
        `transaction_reverted`, and "later wins" would then throw away the sharper
        note in favour of the vaguer one.
        """
        if self._level_changed == REVERTED_NOTE and note == HAND_EDIT_NOTE:
            return
        self._level_changed = note

    def take_level_changed(self) -> str | None:
        """The note recorded since the last call, then reset.

        Consumed rather than sticky: the note is about a specific change, and
        repeating it every turn would teach the model to ignore it. The most recent
        reason wins when several arrive in one turn -- it is the only one still true.
        """
        note = self._level_changed
        self._level_changed = None
        return note

    def _trim(self) -> None:
        """Drop the oldest messages until the budget is met.

        Roughly four characters per token, which is enough for a bound that exists
        to stop unbounded growth. Whitespace is not stripped first, so the estimate
        errs high, and an over-eager trim is better than an oversized request.
        """

        def cost(message: Message) -> int:
            return len(message.text) // 4 + 8

        total = sum(cost(message) for message in self._messages)
        while self._messages and total > self._token_budget:
            total -= cost(self._messages.pop(0))


class ToolLoop:
    """Runs one turn: model, tools, transaction, limits, result."""

    def __init__(
        self,
        *,
        link: EditorLink,
        provider: Provider,
        catalog: catalog_module.Catalog,
        history: History,
        max_tool_rounds: int = 10,
        max_objects_per_turn: int = 5000,
        turn_timeout_s: int = 120,
        turn_token_budget: int | None = None,
        max_retries: int = 3,
        retry_base_s: float = 1.0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        plan_store: plan_module.PlanStore | None = None,
        level_key: str | None = None,
        level_name: str | None = None,
    ) -> None:
        self._link = link
        # The level plan (LEVEL-DESIGN-SPEC.md 9): per level, kept by the sidecar.
        self._plans = plan_store
        self._level_key = level_key
        self._level_name = level_name or level_key
        self._settings: dict[str, Any] | None = None
        self._provider = provider
        self._catalog = catalog
        self._history = history
        self._max_tool_rounds = max_tool_rounds
        self._max_objects = max_objects_per_turn
        self._timeout_s = turn_timeout_s
        self._token_budget = turn_token_budget
        self._max_retries = max_retries
        self._retry_base_s = retry_base_s
        self._sleep = sleep

        # Per-turn state, reset by `run`.
        self._turn_id = ""
        self._message_id = ""
        self._actions: list[ActionRecord] = []
        self._usage = Usage()
        self._txn_id: str | None = None
        self._objects_used = 0
        self._text = ""
        self._user_text = ""
        self._stopped_by = ""
        self._playtests = 0

        # Object ids that changed because a save-string write rebuilt the object.
        #
        # Kept for the turn and applied to every later call's ids, because a model that
        # keeps using a stale id gets OBJECT_NOT_FOUND for an object it can see in its
        # own earlier results -- a dead end it cannot diagnose. Never invents an id;
        # only follows one that was reported.
        self._renamed_ids: dict[int, int] = {}

        # Images produced by captures during this turn. Attached to the next model call and
        # then dropped -- see `_with_pending_images` for why they are drained, not kept.
        self._pending_images: list[str] = []

        # Request types the connected mod has said it does not implement. Shared with the
        # link when it offers a set, so the knowledge outlives this turn but not the
        # connection (the server replaces the set when a mod connects).
        shared = getattr(link, "unsupported_requests", None)
        self._unsupported: set[str] = shared if isinstance(shared, set) else set()

        # The level snapshot for design tools (LEVEL-DESIGN-SPEC.md 4.3.3): built on first
        # use, dropped after any mutation and at the end of the turn.
        self._snapshot = SnapshotCache(link, load_role_table())

    # -- public entry point ---------------------------------------------

    async def run(self, *, turn_id: str, message_id: str, user_text: str) -> TurnResult:
        self._reset(turn_id, message_id)

        try:
            async with asyncio.timeout(self._timeout_s):
                return await self._drive(user_text)
        except TimeoutError:
            log.warning("turn %s hit the %ss wall-clock limit", turn_id, self._timeout_s)
            txn_id = await self._end_transaction()
            self._text = self._text or (
                f"Stopped after {self._timeout_s:g}s. Some of the work may not have been done.")
            self._stopped_by = f"the {self._timeout_s:g} s time limit (turn_timeout_s)"
            self._record(INCOMPLETE)
            return self._result(INCOMPLETE, self._text, txn_id=txn_id)
        except asyncio.CancelledError:
            # The cleanup has to survive the cancellation that caused it, so it
            # runs shielded in its own task: without that, the `end_transaction`
            # request would be cancelled mid-flight and the transaction would stay
            # open in the mod, breaking every later turn.
            await self._end_transaction(shielded=True)
            raise
        except ProviderError as exc:
            log.warning("turn %s failed at the provider: %s", turn_id, exc)
            await self._end_transaction()
            return self._result(FAILED, self._failure_text(exc))

    # -- the loop --------------------------------------------------------

    async def _drive(self, user_text: str) -> TurnResult:
        self._user_text = user_text
        messages = self._history.messages()

        # Announce a hand edit *before* the user's message, so the model reads it as
        # context rather than as something the user just said.
        #
        # Only on a changed level, and only as a note: the alternative -- clearing
        # history -- would throw away a conversation the user can still see on
        # screen, which is worse. See `History`.
        change_note = self._history.take_level_changed()
        if change_note is not None:
            messages.append(Message(role="user", text=change_note))

        messages.append(Message(role="user", text=user_text))

        status = COMPLETED
        for _round in range(self._max_tool_rounds):
            turn = await self._complete(messages)
            log.info("turn %s round %d: stop %s, %d chars of text, tools %s, tokens %d in / %d out",
                     self._turn_id, _round + 1, turn.stop_reason, len(turn.text),
                     [c.name for c in turn.tool_calls] or "none", turn.usage.input_tokens,
                     turn.usage.output_tokens)
            self._usage = self._usage + Usage(
                input_tokens=turn.usage.input_tokens,
                output_tokens=turn.usage.output_tokens,
                tool_rounds=1,
            )

            if self._token_budget is not None and self._usage.total_tokens > self._token_budget:
                log.warning("turn %s exceeded the token budget", self._turn_id)
                status = INCOMPLETE
                self._stopped_by = "the token budget (turn_token_budget)"
                break

            if turn.text:
                # Interim text is sent as it arrives and again if it changes, under
                # one message id, so the panel shows a single bubble that fills in
                # rather than a stack of partial ones (SPEC.md 7.4).
                self._text = turn.text
                await self._emit_assistant_text(turn.text)

            if not turn.wants_tools:
                if turn.stop_reason == "max_tokens":
                    # Cut off mid-answer, or mid-thought before acting: not a finished
                    # turn, and the user needs to know which setting to raise.
                    log.warning("turn %s ran out of output tokens", self._turn_id)
                    status = INCOMPLETE
                    self._stopped_by = "the output limit (max_tokens)"
                    cut = ("The model ran out of output space before it finished "
                           "(max_tokens in sidecar/.env). "
                           + ("Edits made before that are kept; review them. "
                              if self._actions else "Nothing was changed. ")
                           + "Raise max_tokens, or ask for a smaller step.")
                    self._text = f"{self._text}\n\n{cut}" if self._text else cut
                    await self._emit_assistant_text(self._text)
                break

            messages.append(
                Message(role="assistant", text=turn.text, tool_calls=list(turn.tool_calls))
            )

            # Tool calls in one round run sequentially. They are not independent:
            # a create followed by a modify of the created objects is a normal
            # pattern, and ordering is the only thing that makes it work.
            stop = False
            for call in turn.tool_calls:
                result, is_error = await self._execute(call)
                log.info("turn %s tool %s(%s) -> %s", self._turn_id, call.name,
                         _short(call.arguments), "error: " + _short(result) if is_error
                         else "ok")
                messages.append(
                    Message(
                        role="tool",
                        text=_dump_result(result),
                        tool_call_id=call.id,
                        is_error=is_error,
                    )
                )
                if result.get("_limit_reached"):
                    status = INCOMPLETE
                    self._stopped_by = "a per-turn limit reported by a tool"
                    stop = True
            if stop:
                break
        else:
            # The `else` on a `for` runs when it completes without `break`, i.e.
            # the round cap was reached with the model still asking for tools.
            log.warning("turn %s hit the %s-round cap", self._turn_id, self._max_tool_rounds)
            status = INCOMPLETE
            self._stopped_by = f"the {self._max_tool_rounds}-round cap (max_tool_rounds)"
            self._text = self._text or (
                f"Stopped after {self._max_tool_rounds} rounds of tool calls. "
                "The level may be partly edited; review it before continuing."
            )

        txn_id = await self._end_transaction()
        if not self._text:
            self._text = self._summarise_silently(status)

        self._record(status)
        return self._result(status, self._text, txn_id=txn_id)

    def _record(self, status: str) -> None:
        """Add this turn to history.

        A stopped turn is recorded too, marked as unfinished. Leaving it out (the
        first rule here) meant that "continue" after a round cap or the time limit
        reached a model with no idea what it was continuing (2026-11-17). Marked, it
        is not mistaken for finished work, and its edits are kept, so "partly edited"
        is the truth; an undo afterwards is announced by `mark_level_changed`.
        A provider failure is still not recorded: nothing ran that a later turn
        could build on, and the user's request is still on screen to resend.
        """
        if status == COMPLETED:
            self._history.append(self._user_text, self._text)
        elif status == INCOMPLETE:
            edits = ("Edits made before the stop were kept; check the level before "
                     "continuing." if self._actions else "Nothing was changed.")
            why = self._stopped_by or "a limit"
            note = f"[This turn stopped before it finished, at {why}. {edits}]"
            self._history.append(self._user_text,
                                 f"{self._text}\n\n{note}" if self._text else note)

    async def _ensure_catalog(self) -> None:
        """Read the game's own object table, once per sidecar process.

        `list_object_catalog` is answered out of `ObjectToolbox`, which is the table
        the game itself uses to map an id to a sprite. That makes every entry real,
        which is the only property that matters here: a guessed id does not fail
        loudly, it places the wrong object in the user's level (SPEC.md 15).

        Failure is not fatal and is not retried forever. An older mod answers with an
        error, and a turn that cannot look up ids is still a usable turn -- what is
        not acceptable is paying a failed round trip at the start of every turn.
        """
        if not self._catalog.fetch_allowed:
            return

        self._catalog.fetch_attempts += 1
        collected: list[dict[str, Any]] = []
        offset = 0

        for _ in range(_MAX_CATALOG_PAGES):
            response = await self._link.request(
                "list_object_catalog", {"offset": offset, "limit": _CATALOG_PAGE_SIZE}
            )
            if not response.ok:
                error = response.error or {}
                log.warning(
                    "catalog: the mod could not list object types (%s); keeping %d entries",
                    error.get("message", "request failed"),
                    self._catalog.size,
                )
                return

            result = response.result if isinstance(response.result, dict) else {}
            collected.extend(
                entry for entry in (result.get("entries") or []) if isinstance(entry, dict)
            )

            next_offset = result.get("next_offset")
            # `not isinstance(..., int)` covers both a null (last page) and a mod that
            # omitted the field; `<= offset` stops a mod that repeats its own offset.
            if not isinstance(next_offset, int) or next_offset <= offset:
                break
            offset = next_offset

        if not collected:
            log.warning("catalog: the mod reported no object types; keeping the seed")
            return

        added = self._catalog.absorb_game_table(collected)
        log.info(
            "catalog: %d object ids from the game (%d new, %d total)",
            len(collected),
            added,
            self._catalog.size,
        )

    async def _complete(self, messages: list[Message]) -> AssistantTurn:
        """Call the provider, retrying a retryable failure (SPEC.md 6.2.3)."""
        attempt = 0
        while True:
            try:
                return await self._provider.complete(
                    system=system_prompt(self._plan_block()),
                    messages=self._with_pending_images(messages),
                    tools=tools.tool_specs(self._unsupported),
                )
            except ProviderError as exc:
                attempt += 1
                if not exc.retryable or attempt > self._max_retries:
                    raise
                # Exponential backoff with jitter. The jitter is what stops a
                # provider that is failing for everything from being hit by every
                # retry at the same instant.
                delay = self._retry_base_s * (2 ** (attempt - 1))
                delay += random.uniform(0, self._retry_base_s)
                log.warning(
                    "provider call failed (attempt %d/%d), retrying in %.2fs: %s",
                    attempt,
                    self._max_retries,
                    delay,
                    exc,
                )
                await self._sleep(delay)

    # -- tool execution --------------------------------------------------

    async def _attach_capture(self, result: dict[str, Any]) -> dict[str, Any]:
        """Queue a captured screenshot as an image on the next model call.

        The image cannot ride in the tool result. Providers accept images in **user**
        messages and reject them in system/assistant ones, and a tool result has a role of
        its own that the documentation does not cover -- so the picture is appended as its
        own user message instead, with a line saying what it shows. That keeps the request
        inside the documented contract rather than depending on how a tool role happens to
        be treated.

        `pending` is drained by `_complete`, so every image produced during a turn is
        attached to the next call and then dropped. Dropping matters: history keeps only
        user and assistant *text*, and a stale screenshot would be a picture of a level
        state that no longer exists -- the same trap as a stale tool result.
        """
        described = capture.describe_capture(result)
        path = result.get("path")
        url, extra = capture.load_capture(path if isinstance(path, str) else "")
        described.update(extra)

        if url is None:
            # Said, not swallowed: a model that is not told the capture failed will describe
            # a level it never saw.
            log.warning("capture failed: %s", described.get("error"))
            described["note"] = (
                "The capture failed, so you have NOT seen the level. Do not describe it. "
                "Tell the user the screenshot did not work."
            )
            return described

        self._pending_images.append(url)
        described["note"] = "The image is attached to your next message."
        return described

    async def _report_progress(self, tool_name: str) -> None:
        """Best-effort: a missing progress event must never break a turn.

        Sending an event is the one place in the loop where a transport failure has
        nothing to do with the work being done. If it fails, the turn continues -- the
        user loses a label, not the edits.
        """
        try:
            await self._link.send_event("tool_call", {"turn_id": self._turn_id, "tool": tool_name})
        except Exception as exc:  # noqa: BLE001 -- deliberately broad, see above
            log.debug("could not report progress for %s: %s", tool_name, exc)

    def _with_pending_images(self, messages: list[Message]) -> list[Message]:
        """Return `messages` with any captured images attached as a user message.

        Drained, not kept: the picture is about the level *now*, and the next turn's history
        holds only text. A retained screenshot would be a picture of a state the user has
        since changed -- the same reason tool results are dropped once a turn ends.
        """
        if not self._pending_images:
            return messages

        images = self._pending_images
        self._pending_images = []
        log.info("attaching %d captured image(s) to the next model call", len(images))

        # Appended rather than merged into the last user message: that message is already
        # part of the conversation the provider has seen, and rewriting it would change
        # history retroactively.
        return [
            *messages,
            Message(
                role="user",
                text=(
                    "Here is the capture you asked for. Judge only what is visible; if "
                    "something is unclear or cut off, say so rather than guessing."
                ),
                images=images,
            ),
        ]

    async def _execute(self, call: ToolCall) -> tuple[dict[str, Any], bool]:
        # Tell the panel what is happening before doing it, not after.
        #
        # A turn can run forty rounds, and the panel shows one indicator heading for all
        # of them, so without this a working turn and a frozen one look identical. Sent
        # before the call so the name appears while the work is in flight -- after would
        # only narrate history.
        await self._report_progress(call.name)

        tool = tools.get(call.name)
        if tool is None:
            # A hallucinated tool name is recoverable information, not a reason to
            # kill the turn (see `tools.unknown_tool_names`).
            return (
                {
                    "error": f"unknown tool {call.name!r}",
                    "available": list(tools.TOOLS),
                },
                True,
            )

        # Repair stale ids before anything looks at them. A save-string write rebuilds the
        # object, so the id the model is holding may no longer exist; following the
        # reported replacement keeps its next call working instead of failing with
        # OBJECT_NOT_FOUND on an object it can see in its own earlier results.
        if self._renamed_ids and isinstance(call.arguments, dict):
            remapped = self._remap_ids(call.arguments)
            if remapped != call.arguments:
                log.info(
                    "remapped stale object ids for %s: %s",
                    call.name,
                    {old: new for old, new in self._renamed_ids.items()},
                )
                call = ToolCall(id=call.id, name=call.name, arguments=remapped)

        if tool.protocol_type is None:
            # Local tools: no editor round trip. Dispatched by name because more than one
            # tool now lives here, and falling through to the catalog for all of them
            # would answer a property query with a list of object ids.
            if tool.spec.name == "search_properties":
                return properties_table.search_properties(call.arguments), False
            if tool.spec.name == "describe_class":
                return properties_table.describe_class(call.arguments), False
            if tool.spec.name == "search_knowledge":
                return knowledge.search_knowledge(call.arguments), False
            if tool.spec.name == "read_knowledge":
                return knowledge.read_knowledge(call.arguments), False
            if tool.spec.name in tools.DESIGN_TOOLS:
                return await self._run_design_tool(tool, call)
            # Lazy, and only here. Reading the game's object table costs a handful of
            # round trips, and most turns never look an id up -- paying for it at the
            # start of every turn would slow down "delete the spikes" for nothing.
            await self._ensure_catalog()
            return catalog_module.search_object_catalog(self._catalog, call.arguments), False

        if tool.mutates_objects:
            wanted = tool.object_count(call.arguments)
            if self._objects_used + wanted > self._max_objects:
                # Refused, and the turn ends: letting the model retry would just
                # have it slice the work into pieces that each pass the check,
                # which defeats the cap rather than enforcing it.
                return (
                    {
                        "error": (
                            f"refused: this call would take the turn to "
                            f"{self._objects_used + wanted} objects, over the "
                            f"{self._max_objects} limit"
                        ),
                        "_limit_reached": True,
                    },
                    True,
                )

        if tool.mutates_objects and self._txn_id is None:
            opened, is_error = await self._begin_transaction()
            if is_error:
                return opened, True

        # Save-property tools need work on this side before the request goes out, and one
        # of them needs post-processing, so they are not a plain pass-through.
        if tool.spec.name == "set_save_property":
            prepared = await self._prepare_set_save_property(call.arguments)
            if "error" in prepared:
                return prepared, True
            call = ToolCall(id=call.id, name=call.name, arguments=prepared["arguments"])
            result, is_error = await self._call_mod(tool, call, prepared)
            return result, is_error

        response = await self._link.request(tool.protocol_type, call.arguments)
        if not response.ok:
            return self._request_failed(tool.protocol_type, response), True

        if tool.mutates_objects:
            self._snapshot.invalidate()

        result = response.result if isinstance(response.result, dict) else {}
        if tool.spec.name == "get_save_properties":
            result = save_properties.describe_save_properties(result)
        if tool.spec.name == "capture_screenshot":
            result = await self._attach_capture(result)
        if tool.mutates_objects:
            self._objects_used += tool.object_count(call.arguments)
        if tool.is_action:
            self._actions.append(_describe(tool.spec.name, call.arguments, result))
        return result, False

    async def _run_design_tool(
        self, tool: tools.Tool, call: ToolCall
    ) -> tuple[dict[str, Any], bool]:
        """GridText and schematic tools: computed here from the level snapshot.

        `place_grid` is the one that edits, and it goes through the same machinery as
        `create_objects`: the per-turn cap (counted before anything is sent), the turn's
        lazy transaction, and plain `delete_objects` / `create_objects` requests, so the
        mod needs nothing new and the result is one undo step with the rest of the turn.
        """
        args = call.arguments if isinstance(call.arguments, dict) else {}
        if tool.spec.name == "search_patterns":
            # The library alone: no level read.
            result = pattern_tools.search_patterns(args)
            return result, "error" in result
        if tool.spec.name == "list_effects":
            return effects_module.list_effects(), False
        try:
            grid = Grid.from_constants()
            model = await self._snapshot.get()
        except GroundUnknownError as exc:
            return {"error": str(exc)}, True
        except LevelChangingError:
            return {"error": "the level kept changing while it was being read; try again "
                    "once the user has stopped editing"}, True
        except SnapshotError as exc:
            if exc.code == "UNSUPPORTED_REQUEST":
                self._unsupported.add("get_level_objects")
            return {"error": f"could not read the level: {exc}"}, True

        name = tool.spec.name
        pattern_info = None
        if name == "place_pattern":
            # A pattern becomes place_grid's arguments, verify filled in from its entry
            # state, and is placed and verified exactly as a grid the model wrote.
            prepared = pattern_tools.prepare_place(args)
            if "error" in prepared:
                return prepared, True
            pattern_info = prepared.pop("_pattern")
            args, name = prepared, "place_grid"
        if name == "extract_pattern":
            settings = await self._level_settings()
            result = pattern_tools.extract_pattern(
                model, grid, self._snapshot.roles, args,
                start_speed=settings.get("start_speed", "1x"))
            return result, "error" in result
        if name == "render_grid":
            result = grid_tools.render_grid(model, grid, args)
            return result, "error" in result

        if name in ("verify_section", "simulate_inputs", "beat_grid", "get_level_plan",
                    "update_level_plan", "render_schematic", "place_grid", "critique",
                    "decorate", "add_effect", "list_effects_in_range"):
            settings = await self._level_settings()
            args = {**args, "_level_start_speed": settings.get("start_speed", "1x")}
        if name == "verify_section":
            result = verify_module.verify_section(model, args)
            return result, "error" in result

        if name == "simulate_inputs":
            result = inputs_module.simulate_inputs(model, args)
            return result, "error" in result

        if name in ("critique", "extract_style", "decorate", "list_effects_in_range") \
                and args.get("cols") \
                and not args.get("x_range"):
            # Inclusive columns: column c spans [30c, 30c + 30), so "to column 70" ends
            # at 2130, not 2100 (two runs of the M8 eval missed column 70 that way).
            c0, c1 = sorted(int(v) for v in args["cols"])
            args = {**args, "x_range": [c0 * 30.0, (c1 + 1) * 30.0]}

        if name == "critique":
            result = await self._critique(model, grid, args)
            return result, "error" in result

        if name == "extract_style":
            result = await self._extract_style(model, grid, args)
            return result, "error" in result

        if name == "decorate":
            result = await self._decorate(model, grid, args)
            return result, "error" in result

        if name == "add_effect":
            result = await self._add_effect(model, grid, args)
            return result, "error" in result

        if name == "list_effects_in_range":
            if not args.get("x_range") or len(args["x_range"]) != 2:
                return {"error": "give `x_range` as [start, end] in level units, or "
                        "`cols`"}, True
            x0, x1 = (float(v) for v in args["x_range"])
            return effects_module.list_effects_in_range(
                model, (x0, x1), self._timeline(model, args)), False

        if name in ("get_level_plan", "update_level_plan", "beat_grid"):
            result = self._plan_tool(name, model, args)
            return result, "error" in result

        if name == "playtest_verify":
            refused = self._playtest_refusal()
            if refused is not None:
                return {"error": refused}, True
            self._playtests += 1
            args = {**args, "max_replays": min(int(args.get("max_replays", 12)),
                                               _MAX_TURN_REPLAYS)}
            result = await playtest_module.playtest_verify(self._link.request, model, args)
            return result, result.get("result") == "error" or "error" in result

        if name == "render_schematic":
            try:
                overlays = set(args.get("overlays") or ())
                route = None
                if overlays & {"route", "windows"} and args.get("x_range"):
                    route = verify_module.route_overlay(
                        model, max(float(v) for v in args["x_range"]),
                        start_speed=args.get("_level_start_speed", "1x"))
                beats, sections, notes = self._schematic_plan_overlays(model, args,
                                                                        overlays)
                schematic = render_module.render_schematic(model, grid, args, route,
                                                           beats, sections)
                schematic.notes.extend(notes)
            except render_module.SchematicError as exc:
                return {"error": str(exc)}, True
            if len(schematic.png) > capture.MAX_FILE_BYTES:
                return {"error": "the schematic is too large; narrow the range"}, True
            encoded = base64.b64encode(schematic.png).decode("ascii")
            self._pending_images.append(f"data:image/png;base64,{encoded}")
            result = schematic.describe(grid)
            result["note"] = "The image is attached to your next message."
            return result, False

        plan = grid_tools.plan_place_grid(model, grid, self._snapshot.roles, args)
        if isinstance(plan, dict):
            if pattern_info is not None:
                plan["pattern"] = pattern_info
            return plan, True
        verification = None
        if plan.verify is not None:
            # Verified against the level as it would stand, so it works for a preview
            # too, and computed before the edit so a failure is reported either way.
            verification = verify_module.verify_placement(
                model, plan.creates, plan.deletes, plan.block_x, plan.verify)
        beats = (self._beat_report(model, args, plan.creates, verification)
                 if args.get("snap_to_beats") else None)
        if plan.preview:
            preview = plan.preview_result()
            if pattern_info is not None:
                preview["pattern"] = pattern_info
            if verification is not None:
                preview["verification"] = verification
            if beats is not None:
                preview["beats"] = beats
            return preview, False
        if not plan.creates and not plan.deletes:
            return {"created": 0, "deleted": 0, "notes": ["the grid is empty"]}, False
        if self._objects_used + plan.object_count > self._max_objects:
            return (
                {
                    "error": (
                        f"refused: this grid would take the turn to "
                        f"{self._objects_used + plan.object_count} objects, over the "
                        f"{self._max_objects} limit"
                    ),
                    "_limit_reached": True,
                },
                True,
            )
        if self._txn_id is None:
            opened, is_error = await self._begin_transaction()
            if is_error:
                return opened, True

        deleted = 0
        if plan.deletes:
            response = await self._link.request("delete_objects", {"targets": plan.deletes})
            self._snapshot.invalidate()
            if not response.ok:
                return self._request_failed("delete_objects", response), True
            delete_result = response.result if isinstance(response.result, dict) else {}
            deleted = int(delete_result.get("deleted_count", len(plan.deletes)) or 0)
            self._objects_used += len(plan.deletes)
            self._actions.append(
                _describe("delete_objects", {"targets": plan.deletes}, delete_result)
            )

        created: list[int] = []
        if plan.creates:
            payload = {"objects": plan.creates}
            response = await self._link.request("create_objects", payload)
            self._snapshot.invalidate()
            if not response.ok:
                failed = self._request_failed("create_objects", response)
                if deleted:
                    failed["note"] = (f"{deleted} objects were already deleted before the "
                                      "create failed; the turn's undo restores them")
                return failed, True
            create_result = response.result if isinstance(response.result, dict) else {}
            created = [int(u) for u in create_result.get("created") or []]
            self._objects_used += len(plan.creates)
            self._actions.append(_describe("create_objects", payload, create_result))

        result: dict[str, Any] = {"created": len(created), "deleted": deleted,
                                  "created_uids": created}
        if pattern_info is not None:
            result["pattern"] = pattern_info
        if verification is not None:
            result["verification"] = verification
        if beats is not None:
            result["beats"] = beats
        if plan.notes:
            result["notes"] = plan.notes
        return result, False

    async def _channel_colors(self, channels: Iterable[int]) -> dict[int, tuple[int, int, int]]:
        """The colours of channels the level has set (a channel it never set is left out:
        its colour is the game's default, which is not known here)."""
        colors: dict[int, tuple[int, int, int]] = {}
        for channel in sorted(set(channels))[:32]:
            response = await self._link.request("get_color_channel", {"channel": channel})
            data = response.result if response.ok and isinstance(response.result, dict) else {}
            if data.get("exists"):
                colors[channel] = (int(data["red"]), int(data["green"]), int(data["blue"]))
        return colors

    async def _extract_style(self, model: Any, grid: Grid, args: dict[str, Any]
                             ) -> dict[str, Any]:
        """`extract_style` (LEVEL-DESIGN-SPEC.md 11.2): the profile, saved into the plan's
        `styles` under `name`."""
        if self._plans is None or not self._level_key:
            return {"error": "no level plan here, so a style cannot be saved"}
        name = str(args.get("name") or "").strip()
        if not name:
            return {"error": "give the style a `name`"}
        x_range = args.get("x_range")
        if not x_range or len(x_range) != 2:
            return {"error": "give `x_range` as [start, end] in level units"}
        x0, x1 = sorted(float(v) for v in x_range)
        channels = {style_module.BACKGROUND_CHANNEL, style_module.GROUND_CHANNEL}
        for obj in model:
            if x0 <= obj.x <= x1 and obj.role in (Role.SOLID, Role.DECO):
                channels.update(c for c in (obj.color_1, obj.color_2) if c)
        colors = await self._channel_colors(channels)
        extracted = style_module.extract_style(model, grid, args, colors=colors)
        if "error" in extracted:
            return extracted
        plan = self._load_plan() or plan_module.new_plan(self._level_key,
                                                         self._level_name or "")
        try:
            updated = plan_module.apply_ops(plan, [{"op": "set_style", "name": name,
                                                    "profile": extracted["profile"]}])
            self._plans.save(updated)
        except (plan_module.PlanError, OSError) as exc:
            return {"error": f"could not save the style: {exc}"}
        return {"saved": name, "summary": extracted["summary"],
                "note": "Saved in the level plan's styles. Use it with decorate, and name "
                        "it in a plan section's `style` to have critique check against it."}

    async def _decorate(self, model: Any, grid: Grid, args: dict[str, Any]) -> dict[str, Any]:
        """`decorate` (LEVEL-DESIGN-SPEC.md 11.4), with the gameplay invariant (11.6) checked
        inside the call: a breach deletes what this call created and is an error."""
        plan = self._load_plan()
        styles = (plan or {}).get("styles") or {}
        name = str(args.get("style") or "")
        profile = styles.get(name)
        if profile is None:
            return {"error": f"no style {name!r} in the level plan; extract one with "
                    "extract_style", "styles": sorted(styles)}
        x_range = args.get("x_range")
        if not x_range or len(x_range) != 2:
            return {"error": "give `x_range` as [start, end] in level units"}
        x0, x1 = sorted(float(v) for v in x_range)
        decorators = args.get("decorators")
        if not decorators:
            # Glow only when the style has it: "decorate like this" adds nothing new.
            decorators = [d for d in decorate_module.DECORATORS
                          if d != "glow" or (profile.get("glow") or {}).get("enabled")]
        planned = decorate_module.decorate(
            model, grid, self._snapshot.roles, (x0, x1), profile, decorators=decorators,
            density_scale=float(args.get("density_scale", 1.0)), seed=args.get("seed"))
        if "error" in planned:
            return planned
        creates, recolors = planned["creates"], planned["recolors"]
        clear = ([o.uid for o in model if x0 <= o.x <= x1 and o.role is Role.DECO]
                 if args.get("clear_existing_deco") else [])
        total = len(creates) + len(recolors) + len(clear)
        summary: dict[str, Any] = {"counts": planned["counts"], "would_create": len(creates),
                                   "would_recolor": len(recolors), "would_delete": len(clear)}
        if planned.get("notes"):
            summary["notes"] = planned["notes"]
        if args.get("preview"):
            self._attach_decorate_preview(model, grid, (x0, x1), creates, summary)
            return {"preview": True, **summary}
        if self._objects_used + total > self._max_objects:
            return {"error": f"refused: this would take the turn to "
                    f"{self._objects_used + total} objects, over the {self._max_objects} "
                    "limit; lower density_scale or split the region", **summary}
        if not total:
            return {"created": 0, "recolored": 0, "deleted": 0, **summary}

        before = decorate_module.gameplay_signature(model, (x0, x1))
        start_speed = args.get("_level_start_speed", "1x")
        verified_before = verify_module.verify_section(
            model, {"x_range": [x0, x1], "_level_start_speed": start_speed})
        if self._txn_id is None:
            opened, is_error = await self._begin_transaction()
            if is_error:
                return opened
        if clear:
            response = await self._link.request("delete_objects", {"targets": clear})
            if not response.ok:
                return self._request_failed("delete_objects", response)
            self._objects_used += len(clear)
            self._actions.append(_describe("delete_objects", {"targets": clear},
                                           response.result or {}))
        created: list[int] = []
        if creates:
            payload = {"objects": creates}
            response = await self._link.request("create_objects", payload)
            if not response.ok:
                return self._request_failed("create_objects", response)
            created = [int(u) for u in (response.result or {}).get("created") or []]
            self._objects_used += len(creates)
            self._actions.append(_describe("create_objects", payload, response.result or {}))
        groups: dict[tuple, list[int]] = {}
        for change in recolors:
            groups.setdefault(tuple(sorted(change["set"].items())), []).append(change["uid"])
        for key, uids in groups.items():
            payload = {"targets": uids, "set": dict(key)}
            response = await self._link.request("modify_objects", payload)
            if not response.ok:
                return self._request_failed("modify_objects", response)
            self._objects_used += len(uids)
            self._actions.append(_describe("modify_objects", payload, response.result or {}))
        self._snapshot.invalidate()
        after_model = await self._snapshot.get()
        problems = self._invariant_problems(after_model, (x0, x1), before, created,
                                            verified_before, start_speed)
        if problems:
            if created:
                await self._link.request("delete_objects", {"targets": created})
                self._snapshot.invalidate()
            return {"error": "the gameplay invariant failed; this call's new objects were "
                    "deleted", "problems": problems, **summary}
        return {"created": len(created), "recolored": len(recolors), "deleted": len(clear),
                "invariant": "held", **summary}

    async def _add_effect(self, model: Any, grid: Grid, args: dict[str, Any]
                          ) -> dict[str, Any]:
        """`add_effect` (LEVEL-DESIGN-SPEC.md 12.5): compile a macro, place its triggers in
        the lane, and create them from save strings in the turn's transaction."""
        macro = str(args.get("macro") or "")
        params = args.get("params") if isinstance(args.get("params"), dict) else {}
        if macro == "assign_group":
            return await self._assign_group(model, params, bool(args.get("preview")))
        plan = self._load_plan() or {}
        music = plan.get("music") or {}
        ctx = effects_module.Context(self._timeline(model, args),
                                     music if music.get("bpm") else None)
        try:
            triggers = effects_module.compile_effect(macro, params, ctx)
        except effects_module.EffectError as exc:
            return {"error": str(exc)}
        lane = int(plan.get("trigger_lane_row") or effects_module.DEFAULT_LANE_ROW)
        existing = [(o.x, o.y) for o in model if o.role is Role.TRIGGER]
        effects_module.place_in_lane(triggers, existing, grid.ground_top_y, lane)
        layer = plan.get("trigger_editor_layer")
        if isinstance(layer, int) and layer > 0:
            for trigger in triggers:
                trigger.props["editorLayer"] = layer
        xs = [t.x for t in triggers]
        summary: dict[str, Any] = {
            "macro": macro, "triggers": len(triggers),
            "x_range": [round(min(xs), 1), round(max(xs), 1)],
            "lane_rows": sorted({t.row for t in triggers}),
        }
        spans = effects_module.gameplay_spans(triggers, model)
        if spans:
            summary["unverifiable"] = spans
            summary["note"] = ("these triggers change gameplay objects: the simulator cannot "
                               "check the listed spans any more; tell the user")
        if args.get("preview"):
            return {"preview": True, **summary,
                    "first": effects_module.describe_trigger(
                        effects_module.TRIGGER_IDS[triggers[0].kind], triggers[0].keys())}
        if self._objects_used + len(triggers) > self._max_objects:
            return {"error": f"refused: this would take the turn to "
                    f"{self._objects_used + len(triggers)} objects, over the "
                    f"{self._max_objects} limit", **summary}
        if self._txn_id is None:
            opened, is_error = await self._begin_transaction()
            if is_error:
                return opened
        payload = {"objects": [{"save": t.save_string()} for t in triggers]}
        response = await self._link.request("create_objects_from_strings", payload)
        self._snapshot.invalidate()
        if not response.ok:
            return self._request_failed("create_objects_from_strings", response)
        result = response.result if isinstance(response.result, dict) else {}
        created = [int(u) for u in result.get("created") or []]
        self._objects_used += len(created)
        self._actions.append(ActionRecord(
            kind="create_objects", count=len(created),
            summary=f"Added {len(created)} trigger(s) ({macro}) at x "
                    f"{summary['x_range'][0]:g}-{summary['x_range'][1]:g}, row {lane} up"))
        out = {"created": created[:50], "count": len(created), **summary}
        if result.get("failed"):
            out["failed"] = result["failed"]
        return out

    async def _assign_group(self, model: Any, params: dict[str, Any], preview: bool
                            ) -> dict[str, Any]:
        """`assign_group`: add a group to existing objects (no trigger). The group is
        allocated by the game when not given (12.3)."""
        uids = params.get("uids")
        if not isinstance(uids, list) or not uids or not all(
                isinstance(u, int) and not isinstance(u, bool) for u in uids):
            return {"error": "`uids` must be a list of object ids"}
        by_uid = {o.uid: o for o in model}
        missing = [u for u in uids if u not in by_uid]
        if missing:
            return {"error": f"no objects {missing[:10]} in the level"}
        group = params.get("group")
        if group is not None and (not isinstance(group, int) or not 1 <= group <= 9999):
            return {"error": "`group` must be an integer from 1 to 9999"}
        full = [u for u in uids if group not in by_uid[u].groups and len(by_uid[u].groups) >= 10]
        if full:
            return {"error": f"objects {full[:10]} already have 10 groups, the game's limit"}
        if preview:
            return {"preview": True, "objects": len(uids),
                    "group": group if group is not None else "allocated when applied"}
        if self._objects_used + len(uids) > self._max_objects:
            return {"error": f"refused: this would take the turn to "
                    f"{self._objects_used + len(uids)} objects, over the "
                    f"{self._max_objects} limit"}
        allocated = False
        if group is None:
            response = await self._link.request("allocate_ids", {"kind": "group", "count": 1})
            if not response.ok:
                return self._request_failed("allocate_ids", response)
            group = int((response.result or {}).get("ids", [0])[0])
            allocated = True
        if self._txn_id is None:
            opened, is_error = await self._begin_transaction()
            if is_error:
                return opened
        batches: dict[tuple[int, ...], list[int]] = {}
        for uid in uids:
            groups = tuple(sorted(set(by_uid[uid].groups) | {group}))
            batches.setdefault(groups, []).append(uid)
        modified = 0
        for groups, targets in batches.items():
            payload = {"targets": targets, "set": {"groups": list(groups)}}
            response = await self._link.request("modify_objects", payload)
            if not response.ok:
                self._snapshot.invalidate()
                return self._request_failed("modify_objects", response)
            modified += int((response.result or {}).get("modified_count", len(targets)))
            self._actions.append(_describe("modify_objects", payload, response.result or {}))
        self._snapshot.invalidate()
        self._objects_used += len(uids)
        out: dict[str, Any] = {"group": group, "allocated": allocated, "modified": modified}
        gameplay = sum(1 for u in uids if by_uid[u].is_gameplay)
        if gameplay:
            out["note"] = (f"{gameplay} of these are gameplay objects: a move, alpha or "
                           "toggle on this group will make their span unverifiable")
        return out

    def _invariant_problems(self, after: Any, x_range: tuple[float, float],
                            before: dict[int, tuple], created: list[int],
                            verified_before: dict[str, Any], start_speed: str) -> list[str]:
        """11.6 (2)-(4): the gameplay set unchanged apart from colours, every new object
        deco, and a section that verified still verifying the same way."""
        problems = []
        after_set = decorate_module.gameplay_signature(after, x_range)
        new = set(created)
        changed = {uid for uid in before if after_set.get(uid) != before[uid]}
        added = {uid for uid in after_set if uid not in before and uid not in new}
        if changed or added:
            problems.append(f"gameplay objects changed: {sorted(changed | added)[:10]}")
        roles_by_uid = {o.uid: o.role for o in after}
        for uid in created:
            role = roles_by_uid.get(uid)
            if role is not None and role is not Role.DECO:
                problems.append(f"object {uid} was created as {role.value}, not deco")
        if verified_before.get("result") == "possible":
            again = verify_module.verify_section(
                after, {"x_range": list(x_range), "_level_start_speed": start_speed})
            same = (again.get("result") == "possible"
                    and [r["tick"] for r in again.get("route", [])]
                    == [r["tick"] for r in verified_before.get("route", [])])
            if not same:
                problems.append(f"the section verified as {verified_before['result']} "
                                f"before and {again.get('result')} after")
        return problems

    def _attach_decorate_preview(self, model: Any, grid: Grid, x_range: tuple[float, float],
                                 creates: list[dict[str, Any]], summary: dict[str, Any]
                                 ) -> None:
        """`decorate`'s preview schematic: the region as it would look."""
        from .design.level_model import LevelModel, LevelObject

        planned = [LevelObject.from_record({"object_id": -(i + 1), "id": c["id"],
                                            "properties": {"x": c["x"], "y": c["y"],
                                                           **(c.get("properties") or {})}},
                                           self._snapshot.roles)
                   for i, c in enumerate(creates)]
        preview = LevelModel([*model, *planned], revision=model.revision)
        try:
            schematic = render_module.render_schematic(
                preview, grid, {"x_range": list(x_range), "layers": ["gameplay", "deco"]})
        except render_module.SchematicError as exc:
            summary["image_note"] = f"no schematic: {exc}"
            return
        if len(schematic.png) <= capture.MAX_FILE_BYTES:
            encoded = base64.b64encode(schematic.png).decode("ascii")
            self._pending_images.append(f"data:image/png;base64,{encoded}")
            summary["image_note"] = "The preview schematic is attached to your next message."

    async def _critique(self, model: Any, grid: Grid, args: dict[str, Any]) -> dict[str, Any]:
        """`critique`: the plan section, the colour channels its hazards and the background
        use, and the song, gathered here; the checks are `critique.critique`."""
        section = None
        if args.get("section_id"):
            plan = self._load_plan()
            section = next((s for s in (plan or {}).get("sections") or []
                            if s.get("id") == args["section_id"]), None)
            if section is None:
                return {"error": f"no plan section {args['section_id']!r}"}
            if not args.get("x_range"):
                span = plan_module.section_x_range(section, self._timeline(model, args))
                if span is None:
                    return {"error": "the plan section has no range yet; give `x_range`"}
                args = {**args, "x_range": list(span)}
        if not args.get("x_range"):
            return {"error": "give `x_range` or a `section_id`"}
        x0, x1 = sorted(float(v) for v in args["x_range"])
        channels = {critique_module.BACKGROUND_CHANNEL}
        for obj in model:
            if obj.role is Role.HAZARD and x0 <= obj.x <= x1:
                channels.add(obj.color_1 or critique_module.DEFAULT_OBJECT_CHANNEL)
        colors = await self._channel_colors(channels)
        styles = (self._load_plan() or {}).get("styles") or {}
        profile = styles.get(str((section or {}).get("style") or ""))
        music, timeline = self.music_context(model, args)
        result = critique_module.critique(model, args, section=section, colors=colors,
                                          music=music, timeline=timeline, style=profile,
                                          start_speed=args.get("_level_start_speed", "1x"))
        if args.get("image") and "error" not in result:
            try:
                schematic = render_module.render_schematic(
                    model, grid, {"x_range": [x0, x1], "overlays": ["grid", "violations"]},
                    violations=critique_module.markers(result))
            except render_module.SchematicError as exc:
                result["image_note"] = f"no schematic: {exc}"
            else:
                if len(schematic.png) <= capture.MAX_FILE_BYTES:
                    encoded = base64.b64encode(schematic.png).decode("ascii")
                    self._pending_images.append(f"data:image/png;base64,{encoded}")
                    result["image_note"] = "The schematic is attached to your next message."
        return result

    def _beat_report(self, model: Any, args: dict[str, Any], creates: list[dict[str, Any]],
                     verification: dict[str, Any] | None) -> dict[str, Any]:
        """`place_grid`'s `snap_to_beats` (LEVEL-DESIGN-SPEC.md 8.4.1): how far each
        input-requiring thing in the block is from the nearest beat. A report only."""
        music, timeline = self.music_context(model, args)
        if music is None or timeline is None:
            return {"error": "no bpm in the level plan, so there is no beat to compare with"}
        spec = args.get("snap_to_beats") if isinstance(args.get("snap_to_beats"), dict) else {}
        subdivision = int(spec.get("subdivision", 2))
        roles = self._snapshot.roles
        tolerance = music_module.BEAT_TOLERANCE_MS
        items: list[dict[str, Any]] = []
        for o in creates:
            if roles.role_of(int(o["id"])).value == "orb":
                off = music_module.nearest_offset_ms(
                    music, timeline.song_ms_at(float(o["x"])), subdivision)
                items.append({"what": "orb", "x": float(o["x"]), "off_beat_ms": round(off, 1),
                              "on_beat": abs(off) <= tolerance})
        route = (verification or {}).get("route") or []
        for r, (lo, hi) in zip(route, music_module.press_windows_ms(timeline, route),
                               strict=True):
            off, inside = music_module.window_offset_ms(music, lo, hi, subdivision)
            items.append({"what": "press", "x": float(r["x"]),
                          "window_song_ms": [round(lo), round(hi)],
                          "off_beat_ms": round(off, 1),
                          "on_beat": inside and abs(off) <= tolerance})
        report: dict[str, Any] = {
            "items": items, "subdivision": subdivision, "tolerance_ms": tolerance,
            "how": "for a press, off_beat_ms is from the centre of its timing window to the "
                   "nearest beat subdivision; on the beat means that beat is inside the "
                   "window and within the tolerance of its centre. Positive: the window is "
                   "late, so move the obstacle left"}
        if any(roles.role_of(int(o["id"])).value == "portal_speed" for o in creates):
            report["note"] = ("the block places a speed portal; times are from the level "
                              "before it, so check again after placing")
        if not route and verification is None:
            report["note"] = ("only orbs are listed: pass `verify` too, to see the route's "
                              "presses")
        return report

    def _request_failed(self, request_type: str, response: Any) -> dict[str, Any]:
        """A failed mod request as a tool result, remembering unsupported requests.

        `UNSUPPORTED_REQUEST` means the connected mod is older than this sidecar. The
        request type is recorded on the link, so every later call for this connection
        -- this turn and the next -- leaves out the tools that depend on it
        (LEVEL-DESIGN-SPEC.md LD14), and the model is told plainly rather than left to
        retry something that cannot work.
        """
        error = response.error or {}
        code = error.get("code", "INTERNAL_ERROR")
        result: dict[str, Any] = {
            "error": error.get("message", "the request failed"),
            "code": code,
        }
        if code == "UNSUPPORTED_REQUEST":
            self._unsupported.add(request_type)
            log.warning("mod does not implement %r; hiding dependent tools", request_type)
            result["note"] = (
                "The connected version of the mod does not support this. The tool has "
                "been removed for this session; tell the user it needs a newer mod."
            )
        return result

    def _playtest_refusal(self) -> str | None:
        """Why `playtest_verify` may not run now, or None (LEVEL-DESIGN-SPEC.md 7.3)."""
        if not _ASKED_TO_PLAY.search(self._user_text or ""):
            return ("refused: playtest_verify runs only when the user asks for a playtest "
                    "or an in-game test in their message; the game plays by itself while "
                    "it runs. Offer it instead.")
        if self._txn_id is not None:
            return ("refused: this turn has already changed the level, and a replay needs "
                    "the edits finished. End the turn and offer to playtest next.")
        if self._playtests >= _MAX_TURN_PLAYTESTS:
            return f"refused: at most {_MAX_TURN_PLAYTESTS} playtest_verify calls per turn"
        return None

    async def _prepare_set_save_property(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Turn a property *name* into a key, and refuse keys the mod will reject.

        Both are done here rather than in the mod because only the sidecar has the
        generated name table (SPEC.md 7.5.3). Catching a reserved key before the request
        is worth the round trip: the mod's refusal would otherwise arrive after the
        object had already been looked up, and the message the model sees would be a
        generic error rather than "use modify_objects instead".
        """
        raw_key = arguments.get("key")
        if raw_key is None:
            key, info = save_properties.resolve_key(arguments.get("property"))
        else:
            key, info = save_properties.resolve_key(raw_key)

        if key is None:
            return {"error": info.get("error", "could not resolve that property name"), **info}

        blocked = save_properties.check_writable(key)
        if blocked is not None:
            return {"error": f"key {key} cannot be written this way: {blocked}"}

        if "value" not in arguments:
            return {"error": "'value' is required"}

        table = properties_table.load_table()
        name = table.name_for_key(key)
        kind = None
        if name:
            for entry in table.all_entries():
                if entry.key == key:
                    kind = entry.type
                    break

        # Rebuild the arguments the mod sees: key resolved, value encoded.
        forwarded = {
            "targets": list(arguments.get("targets") or []),
            "key": key,
            "value": save_properties.encode_value(arguments["value"], kind),
        }
        if not forwarded["targets"]:
            return {"error": "'targets' must be a non-empty list of ids"}

        return {
            "arguments": forwarded,
            "resolved": {"key": key, "name": name, "type": kind, **info},
        }

    async def _call_mod(
        self, tool: tools.Tool, call: ToolCall, prepared: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """Send a prepared save-property request and annotate the result."""
        assert tool.protocol_type is not None
        response = await self._link.request(tool.protocol_type, call.arguments)
        if not response.ok:
            return self._request_failed(tool.protocol_type, response), True

        self._snapshot.invalidate()
        result = dict(response.result) if isinstance(response.result, dict) else {}
        resolved = prepared.get("resolved", {})
        result["property"] = resolved

        # Make the id change impossible to miss. The model has to carry on with the new
        # ids, and a replacement list buried in a result object is easy to skim past --
        # so it is also spelled out, and remembered for the rest of the turn so a later
        # call can be corrected automatically.
        replacements = result.get("replacements") or []
        for item in replacements:
            old_id, new_id = item.get("old_id"), item.get("new_id")
            if isinstance(old_id, int) and isinstance(new_id, int):
                self._renamed_ids[old_id] = new_id
        if replacements:
            result["note"] = (
                "The object(s) were rebuilt, so their ids changed. Use the `new_id` "
                "values from here on; the old ids no longer exist."
            )

        self._objects_used += tool.object_count(call.arguments)
        if tool.is_action:
            self._actions.append(_describe(tool.spec.name, call.arguments, result))
        return result, False

    def _remap_ids(self, arguments: Any) -> Any:
        """Follow object ids that changed because of a save-property write.

        A rebuilt object has a new id, and a model that keeps using the old one gets
        OBJECT_NOT_FOUND for an object it can see in its own earlier results. Remapping
        here turns that dead end into a working call, and is only ever a *repair*: it
        never invents an id, only follows one that was reported.
        """
        if not self._renamed_ids:
            return arguments
        if isinstance(arguments, dict):
            remapped = {}
            for key, value in arguments.items():
                if key in {"targets", "object_id"} and isinstance(value, int):
                    remapped[key] = self._renamed_ids.get(value, value)
                elif key in {"targets", "ids"} and isinstance(value, list):
                    remapped[key] = [
                        self._renamed_ids.get(item, item) if isinstance(item, int) else item
                        for item in value
                    ]
                else:
                    remapped[key] = self._remap_ids(value)
            return remapped
        if isinstance(arguments, list):
            return [self._remap_ids(item) for item in arguments]
        return arguments

    async def _begin_transaction(self) -> tuple[dict[str, Any], bool]:
        response = await self._link.request("begin_transaction", {"label": self._turn_id})
        if not response.ok:
            error = response.error or {}
            # Most often TRANSACTION_ACTIVE, which means a previous turn leaked
            # one. Worth saying plainly: it is a bug, and silently retrying would
            # hide it.
            return (
                {
                    "error": error.get("message", "could not open a transaction"),
                    "code": error.get("code", "INTERNAL_ERROR"),
                },
                True,
            )
        self._txn_id = (response.result or {}).get("txn_id")
        log.info("turn %s opened transaction %s", self._turn_id, self._txn_id)
        return {"txn_id": self._txn_id}, False

    async def _end_transaction(self, *, shielded: bool = False) -> str | None:
        """Close the open transaction, if any. Idempotent.

        Returns the transaction id, or None when there was none -- which is the
        normal case for a read-only turn.
        """
        txn_id = self._txn_id
        self._txn_id = None
        if txn_id is None:
            return None

        async def close() -> None:
            response = await self._link.request("end_transaction", {"txn_id": txn_id})
            if response.ok:
                log.info("turn %s closed transaction %s", self._turn_id, txn_id)
            else:
                # Loud, because an unclosed transaction blocks every later turn.
                log.error(
                    "turn %s could not close transaction %s: %s",
                    self._turn_id,
                    txn_id,
                    (response.error or {}).get("message"),
                )

        if shielded:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                # A short timeout inside the shield: the whole point is to finish
                # this before the task dies, and waiting indefinitely would hang
                # the cancellation instead.
                await asyncio.wait_for(asyncio.shield(asyncio.ensure_future(close())), timeout=5)
        else:
            with contextlib.suppress(Exception):
                await close()

        return txn_id

    # -- helpers ---------------------------------------------------------

    # -- level plan, timeline, beats (LEVEL-DESIGN-SPEC.md 8, 9) ----------------------

    async def _level_settings(self) -> dict[str, Any]:
        """The level settings, read once per turn; {} when the mod cannot say."""
        if self._settings is None:
            self._settings = {}
            try:
                response = await self._link.request("get_level_settings", {})
                if response.ok and isinstance(response.result, dict):
                    self._settings = dict(response.result.get("settings") or {})
            except Exception as exc:  # noqa: BLE001 - settings are an optional input
                log.debug("could not read level settings: %s", exc)
        return self._settings

    def _load_plan(self) -> dict[str, Any] | None:
        if self._plans is None or not self._level_key:
            return None
        try:
            return self._plans.load(self._level_key)
        except (OSError, ValueError) as exc:
            log.warning("could not read the level plan: %s", exc)
            return None

    def _plan_block(self) -> str | None:
        plan = self._load_plan()
        return plan_module.render_block(plan) if plan else None

    def _timeline(self, model: Any, args: dict[str, Any]) -> Timeline | None:
        from .design.constants import load_constants
        from .design.sim.cube import CubeParams, UncalibratedError

        try:
            params = CubeParams.from_constants(load_constants())
        except UncalibratedError:
            return None
        offset = float((self._settings or {}).get("song_offset") or 0.0)
        return Timeline.from_model(model, params, args.get("_level_start_speed", "1x"),
                                   offset)

    def music_context(self, model: Any, args: dict[str, Any]
                      ) -> tuple[dict[str, Any] | None, Timeline | None]:
        """The plan's music (when it has a bpm) and the timeline, for beat reports."""
        plan = self._load_plan()
        music = (plan or {}).get("music") or {}
        if not music.get("bpm"):
            return None, None
        return music, self._timeline(model, args)

    def _schematic_plan_overlays(self, model: Any, args: dict[str, Any], overlays: set[str]
                                 ) -> tuple[list[dict[str, Any]] | None,
                                            list[dict[str, Any]] | None, list[str]]:
        """`render_schematic`'s `beats` and `sections` overlays, from the level plan."""
        beats: list[dict[str, Any]] | None = None
        sections: list[dict[str, Any]] | None = None
        notes: list[str] = []
        if not overlays & {"beats", "sections"} or not args.get("x_range"):
            return beats, sections, notes
        lo, hi = sorted(float(v) for v in args["x_range"])
        if "beats" in overlays:
            music, timeline = self.music_context(model, args)
            if music is None or timeline is None:
                notes.append("no beats drawn: the level plan has no bpm (ask the user)")
            else:
                try:
                    beats = music_module.beat_grid(music, timeline, (lo, hi),
                                                   subdivision=2)["beats"]
                except music_module.MusicError as exc:
                    notes.append(f"no beats drawn: {exc}")
        if "sections" in overlays:
            plan = self._load_plan() if self._plans is not None else None
            timeline = self._timeline(model, args)
            sections = []
            for section in (plan or {}).get("sections") or []:
                span = plan_module.section_x_range(section, timeline)
                if span is not None:
                    sections.append({"id": section.get("id"), "name": section.get("name"),
                                     "x0": span[0], "x1": span[1]})
            if not sections:
                notes.append("no sections drawn: the level plan has none")
        return beats, sections, notes

    def _plan_tool(self, name: str, model: Any, args: dict[str, Any]) -> dict[str, Any]:
        if self._plans is None or not self._level_key:
            return {"error": "no level plan here: the sidecar does not know which level "
                    "this is"}
        plan = self._load_plan()
        timeline = self._timeline(model, args)
        if name == "get_level_plan":
            if plan is None:
                return {"plan": None, "note": "No plan yet. Start one with "
                        "update_level_plan once the user has said what they want."}
            return {"plan": plan_module.with_derived(plan, timeline, model, self._level_name),
                    "timeline": timeline.describe() if timeline else None}
        if name == "update_level_plan":
            base = plan or plan_module.new_plan(self._level_key, self._level_name or "")
            try:
                updated = plan_module.apply_ops(base, args.get("ops") or [])
                for section in updated["sections"]:
                    self._stamp_verified(section, base, timeline, model)
                self._plans.save(updated)
            except plan_module.PlanError as exc:
                return {"error": str(exc)}
            except OSError as exc:
                return {"error": f"could not write the plan: {exc}"}
            return {"ok": True, "note": "Saved. The plan is not part of the level, and "
                    "Revert does not undo it.",
                    "plan": plan_module.with_derived(updated, timeline, model,
                                                     self._level_name)}
        # beat_grid
        if plan is None or not (plan.get("music") or {}).get("bpm"):
            return {"error": "no bpm in the level plan: ask the user for the song's bpm "
                    "(never guess it from the song name), then set it with "
                    "update_level_plan set_music"}
        if timeline is None:
            return {"error": "the timeline needs calibrated physics constants"}
        x_range = args.get("x_range")
        if not x_range or len(x_range) != 2:
            return {"error": "give `x_range` as [start, end] in level units"}
        try:
            return music_module.beat_grid(plan["music"], timeline,
                                          (float(x_range[0]), float(x_range[1])),
                                          int(args.get("subdivision", 1)))
        except music_module.MusicError as exc:
            return {"error": str(exc)}

    @staticmethod
    def _stamp_verified(section: dict[str, Any], before: dict[str, Any],
                        timeline: Timeline | None, model: Any) -> None:
        """A section newly marked verified records its gameplay as it stands (9.3)."""
        old = next((s for s in before.get("sections", []) if s["id"] == section["id"]), {})
        now = (section.get("status") or {}).get("gameplay")
        was = (old.get("status") or {}).get("gameplay")
        if now != "verified" or (was == "verified" and section.get("verified")):
            return
        span = plan_module.section_x_range(section, timeline)
        if span is None:
            return
        section["verified"] = {**(section.get("verified") or {}),
                               "revision": model.revision,
                               "hash": plan_module.gameplay_hash(model, span)}

    def _reset(self, turn_id: str, message_id: str) -> None:
        self._turn_id = turn_id
        self._message_id = message_id
        self._actions = []
        self._usage = Usage()
        self._txn_id = None
        self._objects_used = 0
        self._text = ""
        self._renamed_ids = {}
        self._pending_images = []
        self._playtests = 0
        self._user_text = ""
        self._stopped_by = ""
        self._settings = None
        self._snapshot.invalidate()

    def _result(self, status: str, text: str, *, txn_id: str | None = None) -> TurnResult:
        return TurnResult(
            status=status,
            text=text,
            actions=list(self._actions),
            txn_id=txn_id,
            usage=self._usage,
        )

    async def _emit_assistant_text(self, text: str) -> None:
        await self._link.send_event(
            "assistant_message",
            {"turn_id": self._turn_id, "message_id": self._message_id, "text": text},
        )

    def _failure_text(self, error: ProviderError) -> str:
        prefix = "The assistant could not reach the model."
        if self._actions:
            # Naming what already happened is the difference between "try again"
            # and "check your level", and the user cannot tell from the panel
            # alone whether an edit landed before the failure.
            prefix += " Some edits were already applied; review the level."
        return f"{prefix} {error}"

    def _summarise_silently(self, status: str) -> str:
        """A message for a turn that ended without the model saying anything."""
        if status == CANCELLED:
            return "Stopped."
        if self._actions:
            return f"Finished with {len(self._actions)} action(s)."
        if status == INCOMPLETE:
            return "The turn stopped before finishing. Nothing further was changed."
        return "Done."


def _short(value: Any, limit: int = 160) -> str:
    """`value` as one log-friendly line, cut to `limit` characters."""
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "..."


def _describe(name: str, arguments: dict[str, Any], result: dict[str, Any]) -> ActionRecord:
    """Build the user-facing summary line for one action (SPEC.md 8.9).

    Counts come from the *result* where the mod reports one, because that is what
    actually happened: a create of five objects where two ids were rejected should
    say two, not five.
    """
    if name == "create_objects":
        requested = arguments.get("objects") or []
        count = int(result.get("count", len(requested)) or 0)
        kinds = _object_kinds(requested)
        detail = f" ({kinds})" if kinds else ""
        # Say where they went. Without a position the summary is unactionable: the
        # objects are real and on the level, but the user has no way to find them,
        # which is indistinguishable from the edit having failed.
        where = _first_position(requested)
        return ActionRecord(
            kind=name, count=count, summary=f"Created {count} object(s){detail} at {where}"
        )

    if name == "modify_objects":
        count = int(result.get("modified_count", len(arguments.get("targets") or [])) or 0)
        changed = sorted(set(arguments.get("set") or {}) | set(arguments.get("delta") or {}))
        detail = f" ({', '.join(changed)})" if changed else ""
        return ActionRecord(kind=name, count=count, summary=f"Modified {count} object(s){detail}")

    if name == "delete_objects":
        count = int(result.get("deleted_count", len(arguments.get("targets") or [])) or 0)
        return ActionRecord(kind=name, count=count, summary=f"Deleted {count} object(s)")

    count = int(result.get("selected_count", len(arguments.get("targets") or [])) or 0)
    return ActionRecord(kind=name, count=count, summary=f"Selected {count} object(s)")


def _object_kinds(objects: list[Any]) -> str:
    """A short description of the object types created, e.g. `id 8`."""
    ids = [entry.get("id") for entry in objects if isinstance(entry, dict)]
    unique = sorted({entry for entry in ids if isinstance(entry, int)})
    if not unique:
        return ""
    if len(unique) <= 3:
        return ", ".join(f"id {value}" for value in unique)
    return f"{len(unique)} types"


def _first_position(objects: list[Any]) -> str:
    """Where the batch starts, as `x, y`, in the level's own coordinates.

    Reported because a count alone cannot be acted on: the user needs to know where
    to look, and the assistant cannot see the screen to tell them.
    """
    for entry in objects:
        if isinstance(entry, dict):
            x, y = entry.get("x"), entry.get("y")
            if isinstance(x, (int, float)) and isinstance(y, (int, float)):
                return f"x={x:g}, y={y:g}"
    return "an unknown position"


def _dump_result(result: dict[str, Any]) -> str:
    """Render a tool result for the model.

    JSON rather than prose: the model reads structured data more reliably, and
    every field it needs is already named. `_limit_reached` is stripped -- it is
    a signal to the loop, not information about the level.
    """
    return json.dumps({k: v for k, v in result.items() if not k.startswith("_")}, default=str)
