"""Next-generation assistant features owned by the runtime, behind one privacy switchboard.

The `Companion` holds the undo journal, the fact ledger, voice routines, Desktop Recall,
Moments, the background event bus and the owner voice lock. Each background feature runs only
while its privacy switch is on and nothing is paused, so an idle EchoHUD samples nothing.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from langchain_core.messages import BaseMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, Field, ValidationError

from echo_backend.agent.embeddings import Embedder
from echo_backend.agent.facts import (
    FactLedger,
    explicit_fact,
    forget_request,
    noticed_fact,
    recall_request,
)
from echo_backend.audio.capture import PCM
from echo_backend.audio.speaker_id import (
    ENROLMENT_SCRIPT,
    Enrollment,
    OwnerLock,
)
from echo_backend.config import Config
from echo_backend.moments import (
    ChecksFailed,
    MeetingStarting,
    Moment,
    Moments,
    PlugIn,
    WhereWasI,
    short_command,
)
from echo_backend.protocol import FactItem, PrivacyStatus
from echo_backend.recall import Recall
from echo_backend.tools.cards import Cards, Choice
from echo_backend.tools.meetings import upcoming_meetings
from echo_backend.tools.undo import UndoJournal, describe
from echo_backend.voice_routines import (
    RoutineStore,
    VoiceRoutine,
    draft,
    parse,
    recent_calls,
)
from echo_backend.voice_routines import forget_request as forget_routine_request
from echo_backend.voice_routines import save_request as save_routine_request
from echo_backend.watchers import CommandFailed, EventBus, FocusChanged, Sources

log = logging.getLogger(__name__)
APPROVALS = frozenset(
    {
        "yes",
        "confirm",
        "do it",
        "yes confirm",
        "yes do it",
        "i approve",
        "approved",
        "oui",
        "confirme",
        "je confirme",
        "oui je confirme",
        "j'approuve",
        "j’approuve",
    }
)
DENIALS = frozenset({"no", "cancel", "stop", "non", "annule", "annuler", "no thanks"})


def spoken_answer(text: str) -> str:
    """Normalize a short spoken yes/no: case, commas and closing punctuation."""
    return " ".join(text.casefold().replace(",", " ").strip().rstrip(".!?").split())


class PrivacySettings(BaseModel):
    paused: bool = False
    recall: bool = False
    recall_days: int = Field(default=7, ge=1, le=30)
    moments: bool = True
    suggest_facts: bool = True
    follow_up: bool = True
    owner_lock: bool = False


class Companion:
    def __init__(
        self,
        config: Config,
        cards: Callable[[], Cards],
        publish_status: Callable[[PrivacyStatus], None],
        *,
        data: Path,
        config_dir: Path,
        lock: OwnerLock | None = None,
    ) -> None:
        self.config = config
        self.cards = cards
        self.publish_status = publish_status
        self.data = data
        self.settings_path = data / "privacy.json"
        self.settings = self.load_settings()
        self.embedder = Embedder(config.agent)
        self.journal = UndoJournal(data / "actions.db")
        self.facts = FactLedger(data / "facts.db", self.embedder)
        self.routines = RoutineStore(config_dir / "routines.yaml")
        self.bus = EventBus()
        self.bus.paused = self.settings.paused
        self.lock = lock or OwnerLock()
        self.enrollment: Enrollment | None = None
        self.recall: Recall | None = None
        self.moments: Moments | None = None
        self.loops: dict[str, asyncio.Task[None]] = {}
        self.next_meeting: datetime | None = None
        # Bound by the runtime to the active task's workbench.
        self.on_routine: Callable[[VoiceRoutine], Awaitable[None]] | None = None
        self.explain: Callable[[str], Awaitable[str]] | None = None
        self.search_notes: Callable[[str], Awaitable[str]] | None = None
        self.due_reminders: Callable[[], list[tuple[float, str]]] = list
        self.next_step: Callable[[], str] = str

    # Settings -------------------------------------------------------------------------------

    def load_settings(self) -> PrivacySettings:
        defaults = PrivacySettings(
            owner_lock=self.config.voice.owner_lock, follow_up=self.config.voice.follow_up_sec > 0
        )
        if not self.settings_path.is_file():
            return defaults
        try:
            stored = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return PrivacySettings.model_validate({**defaults.model_dump(), **stored})
        except (OSError, ValueError, ValidationError):
            log.warning("Ignoring unreadable privacy settings")
            return defaults

    def save_settings(self) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            "w", dir=self.data, delete=False, encoding="utf-8", suffix=".tmp"
        ) as out:
            out.write(self.settings.model_dump_json(indent=2))
        Path(out.name).replace(self.settings_path)

    @property
    def lock_active(self) -> bool:
        return self.settings.owner_lock and self.lock.owner() is not None

    @property
    def follow_up_sec(self) -> float:
        if not self.settings.follow_up or self.settings.paused:
            return 0.0
        return self.config.voice.follow_up_sec

    def status(self, detail: str = "") -> PrivacyStatus:
        try:
            routines = [r.name for r in self.routines.load()]
        except (OSError, ValueError):
            routines = []
            detail = detail or "routines.yaml could not be read. Fix or delete it."
        return PrivacyStatus(
            **self.settings.model_dump(),
            enrolled=self.lock.owner() is not None,
            enrolling=self.enrollment is not None,
            enrolment_script=ENROLMENT_SCRIPT if self.enrollment else "",
            facts=[
                FactItem(fact_id=f.fact_id, text=f.text, source=f.source, created=f.created)
                for f in self.facts.facts()
            ],
            routines=routines,
            detail=detail,
        )

    async def change(self, payload: dict[str, Any]) -> str:
        """Apply a Privacy-tab change. Returns a short confirmation for the panel."""
        operation = payload.get("operation")
        if operation == "delete_all":
            await self.delete_everything()
            return (
                "Deleted Recall history, remembered facts, routines' undo history and voice print."
            )
        if operation == "delete_recall":
            if self.recall:
                await asyncio.to_thread(self.recall.forget_all)
            else:
                await asyncio.to_thread(Recall(self.data / "recall.db").forget_all)
            return "Recall history deleted."
        fields = {k: v for k, v in payload.items() if k in PrivacySettings.model_fields}
        if not fields:
            raise ValueError("Unknown privacy change.")
        updated = PrivacySettings.model_validate({**self.settings.model_dump(), **fields})
        if updated.owner_lock and self.lock.owner() is None:
            raise ValueError("Record your voice before turning on the voice lock.")
        self.settings = updated
        await asyncio.to_thread(self.save_settings)
        self.apply()
        return "Paused." if updated.paused else "Saved."

    async def delete_everything(self) -> None:
        await asyncio.to_thread(Recall(self.data / "recall.db").forget_all)
        await asyncio.to_thread(self.facts.forget_all)
        await asyncio.to_thread(self.journal.forget_all)
        await asyncio.to_thread(self.lock.forget)
        self.recall = None
        self.settings.owner_lock = False
        await asyncio.to_thread(self.save_settings)
        self.apply()

    # Background loops ------------------------------------------------------------------------

    def apply(self) -> None:
        """Start or stop background loops to match the switches."""
        self.bus.paused = self.settings.paused
        active = not self.settings.paused
        if active and self.settings.recall:
            if self.recall is None or self.recall.retention_days != self.settings.recall_days:
                self.recall = Recall(
                    self.data / "recall.db",
                    retention_days=self.settings.recall_days,
                    embedder=self.embedder,
                )
        elif not self.settings.recall:
            self.recall = None
        if self.moments:
            self.moments.enabled = active and self.settings.moments
        self.toggle("recall", active and self.settings.recall, self.record_focus)
        self.toggle("moments", active and self.settings.moments, self.run_moments)
        try:
            triggers = bool(self.routines.trigger_kinds())
        except (OSError, ValueError):
            triggers = False
        self.toggle("routines", active and triggers, self.watch_triggers, restart=True)

    def toggle(
        self,
        name: str,
        wanted: bool,
        loop: Callable[[], Coroutine[Any, Any, None]],
        restart: bool = False,
    ) -> None:
        task = self.loops.get(name)
        running = task is not None and not task.done()
        if running and (not wanted or restart):
            assert task is not None
            task.cancel()
            running = False
        if wanted and not running:
            self.loops[name] = asyncio.create_task(loop())

    async def run(self) -> None:
        """Owns the probes for as long as the backend runs."""

        async def meetings(now: datetime) -> list[tuple[datetime, str, str]]:
            found = (await upcoming_meetings(now))[0]
            self.next_meeting = min((start for start, _, _ in found), default=None)
            return found

        moments: list[Moment] = [
            MeetingStarting(self.notes_for),
            ChecksFailed(self.explain_failure),
            WhereWasI(lambda: self.due_reminders(), lambda: self.next_step()),
            PlugIn(lambda: self.next_meeting),
        ]
        self.moments = Moments(self.bus, self.cards, moments, self.data / "moments.json")
        self.apply()
        try:
            await Sources(self.bus, meetings=meetings).run()
        finally:
            for task in self.loops.values():
                task.cancel()
            await asyncio.gather(*self.loops.values(), return_exceptions=True)

    async def notes_for(self, title: str) -> str:
        return await self.search_notes(title) if self.search_notes else ""

    async def explain_failure(self, prompt: str) -> str:
        if self.explain is None:
            return "Ask me about the failure to get an explanation."
        return await self.explain(prompt)

    async def run_moments(self) -> None:
        if self.moments:
            await self.moments.run()

    async def record_focus(self) -> None:
        async for event in self.bus.subscribe(FocusChanged):
            recall = self.recall
            if recall and isinstance(event, FocusChanged):
                try:
                    await asyncio.to_thread(recall.record, event)
                except Exception:
                    log.exception("Recall could not record a window")

    async def watch_triggers(self) -> None:
        kinds = tuple(self.routines.trigger_kinds())
        if not kinds:
            return
        async for event in self.bus.subscribe(*kinds):
            for routine in self.routines.triggered_by(event):
                if self.on_routine:
                    await self.on_routine(routine)

    def command_failed(self, root: Path, argv: list[str], output: str) -> None:
        self.bus.publish(
            CommandFailed(project=root.name, command=short_command(argv), output=output)
        )

    # Spoken commands -------------------------------------------------------------------------

    async def undo(
        self,
        task: str,
        ask: Callable[[str], Awaitable[bool]],
    ) -> str:
        rows = await asyncio.to_thread(self.journal.last_batch, task)
        if not rows:
            return "There is nothing I can undo from the last 24 hours in this task."
        if not await ask("Undo the last request:\n" + describe(rows)):
            return "Nothing was undone."
        return "\n".join(await self.journal.undo(rows))

    async def memory_command(self, prompt: str) -> str | None:
        """Remember, forget and "what do you remember" requests, handled without the model."""
        fact = explicit_fact(prompt)
        if fact:
            stored = await asyncio.to_thread(self.facts.add, fact, "said: " + prompt[:200])
            self.publish_status(self.status())
            return f"I'll remember that {stored.text[:1].lower()}{stored.text[1:]}."
        phrase = forget_request(prompt)
        if phrase:
            removed = await self.facts.forget(phrase)
            self.publish_status(self.status())
            if not removed:
                return "I don't have anything like that remembered."
            return "Forgotten: " + "; ".join(f.text for f in removed) + "."
        topic = recall_request(prompt)
        if topic is not None:
            facts = (
                await self.facts.relevant(topic, limit=10)
                if topic
                else [f.text for f in self.facts.facts()[:10]]
            )
            if not facts:
                return "I haven't been asked to remember anything yet."
            self.cards().show("Remembered", "\n".join(f"• {f}" for f in facts), {})
            return "Here is what I remember: " + "; ".join(facts[:5]) + "."
        return None

    async def offer_fact(self, prompt: str) -> None:
        """After a turn, offer to remember a durable fact the user mentioned in passing."""
        if not self.settings.suggest_facts or self.settings.paused:
            return
        fact = noticed_fact(prompt)
        if not fact:
            return
        known = {f.text.casefold() for f in self.facts.facts()}
        if fact.casefold() in known:
            return

        async def remember(text: str) -> str:
            value = text.strip() or fact
            stored = await asyncio.to_thread(self.facts.add, value, "suggested: " + prompt[:200])
            self.publish_status(self.status())
            return f"Remembered: {stored.text}"

        async def never(_: str) -> str:
            self.settings.suggest_facts = False
            await asyncio.to_thread(self.save_settings)
            self.publish_status(self.status())
            return "I won't suggest facts to remember. Turn this back on under Privacy."

        self.cards().show(
            "Remember this?",
            fact,
            {"Remember": remember, "Don't suggest": never},
            editable=True,
        )

    async def routine_command(
        self,
        prompt: str,
        history: Callable[[], Awaitable[Sequence[BaseMessage]]],
        tools: set[str],
    ) -> str | None:
        name = save_routine_request(prompt)
        if name:
            steps = recent_calls(await history(), tools)
            if not steps:
                return "I haven't done anything in this conversation that I can save as a routine."
            self.routine_card(draft(name, steps), tools)
            return f"Review the routine “{name}” in the HUD, then choose Save routine."
        name = forget_routine_request(prompt)
        if name:
            removed = await asyncio.to_thread(self.routines.remove, name)
            self.apply()
            self.publish_status(self.status())
            return f"Deleted the routine “{name}”." if removed else f"I have no routine “{name}”."
        return None

    def routine_card(self, text: str, tools: set[str]) -> str:
        return self.cards().show(
            "New routine", text, {"Save routine": self.save_routine_action(tools)}, editable=True
        )

    def save_routine_action(self, tools: set[str]) -> Choice:
        async def save(text: str) -> str:
            try:
                routine = parse(text)
                missing = sorted({s.tool for s in routine.steps} - tools)
                if missing:
                    raise ValueError("these tools are unavailable: " + ", ".join(missing))
                await asyncio.to_thread(self.routines.put, routine)
            except (OSError, ValueError) as exc:
                # Keep the user's edits so they can correct the draft.
                self.routine_card(text, tools)
                return f"Not saved: {exc}"
            self.apply()
            self.publish_status(self.status())
            return f"Saved. Say “{routine.phrases[0]}” to run it; I'll show the plan first."

        return save

    # Voice lock ------------------------------------------------------------------------------

    async def verify_owner(self, pcm: PCM) -> bool:
        if not self.lock_active:
            return True
        accepted, score = await asyncio.to_thread(
            self.lock.verify, pcm, self.config.voice.owner_threshold
        )
        log.info("Voice lock %s (score %.2f)", "accepted" if accepted else "rejected", score)
        return accepted

    def start_enrolment(self) -> None:
        self.enrollment = Enrollment()
        self.publish_status(self.status("Read the text aloud. Pause between sentences."))

    def cancel_enrolment(self) -> None:
        self.enrollment = None
        self.publish_status(self.status("Voice recording cancelled."))

    async def enrol(self, pcm: PCM) -> bool:
        """Add one utterance. Returns True when enrolment needs more speech."""
        session = self.enrollment
        if session is None:
            return False
        try:
            embedding = await asyncio.to_thread(self.lock.encoder.embed, pcm)
        except Exception as exc:
            log.exception("Voice enrolment failed")
            self.enrollment = None
            self.publish_status(self.status(f"Voice recording failed: {exc}"))
            return False
        session.add(embedding, pcm)
        if not session.complete:
            left = max(0.0, 20.0 - session.seconds)
            self.publish_status(self.status(f"Got it. Keep reading (about {left:.0f}s more)."))
            return True
        await asyncio.to_thread(self.lock.enrol, session)
        self.enrollment = None
        self.publish_status(self.status("Voice print saved. You can turn on the voice lock."))
        return False

    async def forget_voice(self) -> None:
        await asyncio.to_thread(self.lock.forget)
        self.settings.owner_lock = False
        await asyncio.to_thread(self.save_settings)
        self.publish_status(self.status("Voice print deleted."))


async def thread_history(saver: BaseCheckpointSaver[Any], thread_id: str) -> list[BaseMessage]:
    """The stored conversation of one task thread."""
    with suppress(Exception):
        found = await saver.aget_tuple({"configurable": {"thread_id": thread_id}})
        if found:
            messages = found.checkpoint["channel_values"].get("messages", [])
            return [m for m in messages if isinstance(m, BaseMessage)]
    return []
