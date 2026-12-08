import asyncio
import json
import logging
import re
import sqlite3
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from functools import partial
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

import anyio
import httpx
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from langchain_core.messages import BaseMessage
from langchain_core.tools import StructuredTool
from langsmith import tracing_context
from ollama import ResponseError
from pydantic import ValidationError

from echo_backend import calendar_accounts, calendar_oauth
from echo_backend.agent.deixis import ReferenceSources, Referent
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.audio.capture import PCM, SpectrumAnalyzer, microphone
from echo_backend.audio.vad_wake import VoiceDetector
from echo_backend.bookmarks import Bookmarks
from echo_backend.companion import APPROVALS, DENIALS, Companion, spoken_answer, thread_history
from echo_backend.config import (
    CONFIG_DIR,
    DATA_DIR,
    RECOGNIZERS,
    Config,
    load_config,
    save_recognizer,
)
from echo_backend.delivery import Outbox, SlowClient
from echo_backend.dictation import DEFAULT_STOP, Dictation, dictation_request, stop_phrase
from echo_backend.foreground import Generation, foreground
from echo_backend.protocol import (
    ActivityEvent,
    AgentStateEvent,
    AssistantState,
    AudioControlState,
    BookmarkDraft,
    CalendarStatus,
    CardEvent,
    ConfirmationEvent,
    ControlCommand,
    MeetingContacts,
    ReferenceEvent,
    ServerEvent,
    SpectrumEvent,
    StateEvent,
    TaskWorkRequest,
    TranscriptEvent,
    WorkspaceAck,
    WorkspaceSnapshot,
)
from echo_backend.recall import RecallTools
from echo_backend.speech.stt import Transcriber, task_vocabulary
from echo_backend.speech.tts import Speaker
from echo_backend.tools import calendar_tools
from echo_backend.tools.browser import blank_chrome_request, open_chrome
from echo_backend.tools.cards import copy_text
from echo_backend.tools.desktop import InvocationSource
from echo_backend.tools.groceries import GroceryRequest
from echo_backend.tools.registry import Entry, build_registry
from echo_backend.tools.reversals import Reversals
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.undo import undo_request
from echo_backend.tools.workbench import Workbench
from echo_backend.voice_routines import RoutineStep, VoiceRoutine
from echo_backend.voice_routines import forget_request as forget_routine_request
from echo_backend.voice_routines import save_request as save_routine_request
from echo_backend.watchers.sources import foreground_window
from echo_backend.workspace import Workspace

log = logging.getLogger(__name__)
ORIGINS = {
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
}


class Runtime:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.state = AssistantState.IDLE
        self.detail: str | None = None
        self.muted = False
        self.detector: VoiceDetector | None = None
        self.dictation: Dictation | None = None
        self.clients: set[Outbox] = set()
        self.turn: asyncio.Task[None] | None = None
        self.voice_answer: asyncio.Task[None] | None = None
        self.agent_state: AgentStateEvent | None = AgentStateEvent(state="idle", label="Standby")
        self.gate = ConfirmationGate(self.confirmation)
        self.workspace = Workspace(DATA_DIR)
        self.bookmarks = Bookmarks(self.workspace, config)
        self.task_id = self.workspace.active
        self.owner: Generation | None = None
        self.card_generation: Generation | None = None
        self.floor_lock = asyncio.Lock()
        self.stop_check: asyncio.Task[None] | None = None
        self.pending_playback: tuple[PCM, asyncio.Task[None]] | None = None
        self.timers = Timers(self.alert)
        self.workbench = Workbench(
            config,
            self.workspace.task_directory(self.task_id),
            self.publish,
            reminder_directory=DATA_DIR,
        )
        self.job_scopes = {self.task_id: self.workbench.projects.jobs}
        self.workbench.cards.restore(self.workspace.restored_cards(self.task_id))
        self.registry: dict[str, Entry] | None = None
        self.transcriber = Transcriber(config.speech)
        self.speaker = Speaker(config, self.publish)
        self.speaker.voice_notice = self.voice_notice
        self.question: CardEvent | None = None
        self.calendar_task: asyncio.Task[None] | None = None
        last = self.workspace.answer(self.task_id)
        self.last_transcript = TranscriptEvent(role="assistant", text=last) if last else None
        self.last_spectrum = 0.0
        self.audio_error: str | None = None
        self.follow_up = False
        self.replied = False
        self.companion = Companion(
            config,
            lambda: self.workbench.cards,
            self.publish,
            data=DATA_DIR,
            config_dir=CONFIG_DIR,
        )
        self.companion.on_routine = self.triggered_routine
        self.companion.explain = self.explain_in_turn
        self.bind_companion()

    def bind_companion(self) -> None:
        """Point the companion's callbacks at the active task's workbench."""
        bench = self.workbench
        notes = Notes(self.workspace.task_directory(self.task_id))

        async def search(title: str) -> str:
            return await asyncio.to_thread(notes.search_notes, title)

        self.companion.search_notes = search
        self.companion.due_reminders = partial(bench.reminders.due_within, 900)
        bench.projects.jobs.on_failed = self.companion.command_failed

    def audio_controls(self) -> AudioControlState:
        g = self.owner
        return AudioControlState(
            task_id=self.task_id,
            turn_id=g.turn_id if g else None,
            generation_id=g.generation_id if g else None,
            can_listen=self.detector is not None and not self.muted and not self.audio_error,
            audio_enabled=g is not None and not g.silent,
            effects_held=g is not None and g.held.is_set(),
            source_label=self.workbench.desktop.source_label,
            input_mode=(
                "muted"
                if self.muted
                else "unavailable"
                if self.detector is None
                else "listening"
                if self.state == AssistantState.LISTENING
                else "approval"
                if self.gate.pending
                else "busy"
                if g
                else "standby"
            ),
            playback=(
                "stopped" if g and g.silent else "playing" if self.speaker.playing else "quiet"
            ),
        )

    def start_turn(self, run: Callable[[], Awaitable[None]]) -> asyncio.Task[None]:
        owner = Generation(self.task_id)
        self.owner = owner
        self.publish(self.audio_controls())

        async def owned() -> None:
            mark = foreground.set(owner)
            try:
                await run()
            finally:
                foreground.reset(mark)
                if self.owner is owner:
                    self.owner = None
                    self.publish(self.audio_controls())

        self.turn = asyncio.create_task(owned())
        return self.turn

    def snapshot(self) -> StateEvent:
        return StateEvent(
            state=self.state,
            detail=self.detail,
            muted=self.muted,
            recognizer=next(
                (
                    mode
                    for mode, pair in RECOGNIZERS.items()
                    if pair == (self.config.speech.stt_model, self.config.speech.stt_language)
                ),
                "custom",
            ),
            wake_threshold=self.config.wake_word.threshold,
            llm_model=self.config.agent.llm_model,
        )

    def publish(self, event: ServerEvent) -> None:
        owner = foreground.get()
        if owner and (owner.superseded.is_set() or owner not in (self.owner, self.card_generation)):
            return
        if owner and owner.silent and isinstance(event, SpectrumEvent) and event.source == "tts":
            return
        if isinstance(event, TranscriptEvent):
            self.last_transcript = event
            if event.is_final and event.role == "assistant":
                self.workspace.save_answer(self.task_id, event.text)
        durable_card = isinstance(event, CardEvent) and self.workspace.record_card(
            self.task_id, event
        )
        if isinstance(event, SpectrumEvent):
            now = monotonic()
            if now - self.last_spectrum < 1 / 60:
                return
            self.last_spectrum = now
        updated = (
            self.workspace_snapshot()
            if durable_card and any(q.workspace for q in self.clients)
            else None
        )
        for queue in self.clients:
            queue.put_nowait(updated if queue.workspace and updated is not None else event)

    def transition(self, state: AssistantState, detail: str | None = None) -> None:
        owner = foreground.get()
        if owner and (owner.superseded.is_set() or owner is not self.owner):
            return
        if state == AssistantState.SPEAKING and owner and owner.silent:
            return
        previous = self.state
        self.state, self.detail = state, detail
        self.publish(self.snapshot())
        self.publish(self.audio_controls())
        if state == AssistantState.IDLE:
            self.phase(AgentStateEvent(state="idle", label=detail or "Standby"))
        elif state == AssistantState.LISTENING:
            self.phase(AgentStateEvent(state="listening", label=detail or "Listening..."))
        elif state == AssistantState.SPEAKING:
            self.phase(AgentStateEvent(state="responding", label="Responding..."))
        elif state in (AssistantState.CONFIRMATION, AssistantState.ERROR):
            self.agent_state = None
        elif state == AssistantState.THINKING and (
            detail or previous in (AssistantState.LISTENING, AssistantState.IDLE)
        ):
            self.phase(AgentStateEvent(state="thinking", label=detail or "Preparing request..."))

    def phase(self, event: AgentStateEvent) -> None:
        owner = foreground.get()
        if owner and owner.superseded.is_set():
            return
        if self.gate.pending or self.state == AssistantState.ERROR:
            return
        if event != self.agent_state:
            self.agent_state = event
            self.publish(event)

    def confirmation(self, request: ConfirmationEvent) -> None:
        request.voice_lock = self.companion.lock_active
        if self.detector:
            self.detector.reset()
        self.transition(AssistantState.CONFIRMATION)
        self.publish(request)

    def activity(self, event: ActivityEvent) -> None:
        if not self.gate.pending and self.state != AssistantState.SPEAKING:
            state = (
                AssistantState.TOOL_CALL if event.step.node == "tools" else AssistantState.THINKING
            )
            if self.state != state:
                self.transition(state)
        self.publish(event)

    async def confirm_voice(self, pcm: PCM, action_id: str) -> None:
        try:
            answer = spoken_answer(await self.transcriber.transcribe(pcm))
            if answer in DENIALS:
                # Anyone may cancel; only approvals are tied to the owner's voice.
                self.resolve_confirmation(action_id, False)
            elif answer in APPROVALS:
                if await self.companion.verify_owner(pcm):
                    self.resolve_confirmation(action_id, True)
                else:
                    self.workbench.cards.show(
                        "Voice not recognized",
                        "Voice lock is on and that approval did not match your voice print. "
                        "Click Approve in the HUD, or say “yes, confirm” again.",
                        {},
                        transient=True,
                    )
        except Exception:
            log.exception("Voice confirmation failed")

    def resolve_confirmation(self, action_id: str, approved: bool) -> None:
        self.gate.resolve(action_id, approved)

    async def stop_audio(self, owner: Generation, *, hold: bool) -> None:
        if owner is not self.owner:
            return
        owner.silent = True
        if hold:
            owner.held.set()
            if self.gate.pending:
                self.gate.resolve(self.gate.pending.action_id, False)
        await self.speaker.interrupt()
        if self.owner is owner:
            if self.state == AssistantState.SPEAKING:
                self.transition(AssistantState.THINKING, "Audio stopped")
            self.publish(self.audio_controls())

    async def playback_commands(self) -> None:
        while self.pending_playback:
            pcm, turn = self.pending_playback
            self.pending_playback = None
            if self.turn is turn and not turn.done():
                await self.check_stop(pcm, turn)

    async def check_stop(self, pcm: PCM, turn: asyncio.Task[None]) -> None:
        try:
            spoken = (
                (await self.transcriber.transcribe(pcm)).casefold().strip().rstrip(".!").strip()
            )
            # One short lead-in can share a VAD segment with an explicit playback command.
            # Reject reported speech, negation and questions before considering that suffix.
            tokens = re.findall(r"[\w’']+", spoken)
            suffix = re.fullmatch(
                r"(?:[\w’']+ ){0,2}(?:stop talking|arrête de parler)(?: please)?",
                " ".join(tokens),
            )
            indirect = re.search(
                r"\b(?:never|not|no|ne|pas|why|when|if|should|would|could|can|say|says|said|"
                r"means?|phrase|word|dit|dis|dire|pourquoi|sans)\b|n['’]t\b|n['’]arrête",
                spoken,
            )
            explicit = spoken in {"stop", "arrête"} or (
                suffix and not indirect and "?" not in spoken
            )
            if (
                not explicit
                or self.state != AssistantState.SPEAKING
                or self.muted
                or self.turn is not turn
                or turn.done()
                or self.gate.pending
            ):
                return
            if self.owner:
                await self.stop_audio(self.owner, hold=spoken in {"stop", "arrête"})
        except Exception:
            log.exception("Playback stop recognition failed")

    async def announce_reminder(self, key: str, title: str) -> None:
        await self.alert("Reminder: " + title, reminder_id=key)

    async def alert(
        self, message: str, *, reminder_id: str | None = None, watch_task: str | None = None
    ) -> None:
        if watch_task is not None and (
            self.task_id != watch_task or self.muted or self.state != AssistantState.IDLE
            or self.turn and not self.turn.done()
        ):
            return
        while self.state not in (AssistantState.IDLE, AssistantState.ERROR) or (
            self.turn and not self.turn.done()
        ):
            if reminder_id and reminder_id not in self.workbench.cards.events:
                return
            await asyncio.sleep(0.25)
        if reminder_id and reminder_id not in self.workbench.cards.events:
            return

        async def text() -> AsyncIterator[str]:
            yield message

        async def play() -> None:
            try:
                if watch_task is None:
                    self.publish(TranscriptEvent(role="assistant", text=message))
                elif self.task_id != watch_task or self.muted:
                    return
                await self.speaker.speak(text(), lambda: self.transition(AssistantState.SPEAKING))
            except Exception:
                log.exception("Timer playback failed")
            finally:
                self.transition(AssistantState.IDLE)

        turn = self.start_turn(play)
        with suppress(asyncio.CancelledError):
            await turn

    def finish_dictation(self) -> None:
        session = self.dictation
        if session and not session.closing:
            pcm = self.detector.finish_segment() if self.detector else None
            if pcm is not None:
                session.enqueue(pcm)
            session.finish(session.notice)

    async def dictate(self, phrase: str) -> None:
        if self.muted or self.detector is None or self.audio_error:
            self.publish(
                TranscriptEvent(role="assistant", text="Enable the microphone to dictate.")
            )
            return
        session = Dictation(phrase)
        self.detector.reset()
        self.dictation = session
        self.transition(AssistantState.LISTENING, f"Dictating · Say “{session.phrase}” to finish")
        try:
            while not session.closing or not session.audio.empty():
                pcm = await session.audio.get()
                if pcm is None:
                    break
                if session.append(await self.transcriber.transcribe(pcm)):
                    break
                self.publish(TranscriptEvent(role="assistant", text=session.text, is_final=False))
        except Exception:
            log.exception("Dictation recognition failed")
            session.notice = "Recognition stopped. Review the captured text."
        finally:
            self.dictation = None
            self.detector.reset()
        self.publish(TranscriptEvent(role="assistant", text=session.text or "No speech captured."))
        if session.text:
            self.workbench.cards.show(
                "Transcription", session.text, {"Copy": copy_text}, editable=True
            )
        if session.notice:
            self.workbench.cards.show("Dictation", session.notice, {})

    async def respond(
        self,
        prompt: str,
        *,
        clarification: bool = False,
        grocery_request: GroceryRequest | None = None,
        routine: list[RoutineStep] | None = None,
    ) -> None:
        if not grocery_request and not clarification and routine is None:
            phrase = dictation_request(prompt)
            if phrase:
                await self.dictate(phrase)
                return
            window = blank_chrome_request(prompt)
            if window is not None:
                try:
                    result = await asyncio.to_thread(open_chrome, "", window)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    result = f"Could not open Google Chrome: {exc}"
                self.publish(TranscriptEvent(role="assistant", text=result))
                return
        self.transition(AssistantState.THINKING, "Preparing request...")
        if self.registry is None:
            notes = Notes(self.workspace.task_directory(self.task_id))
            bench = self.workbench
            reversals = Reversals(
                self.companion.journal,
                notes=notes,
                timers=self.timers,
                reminders=bench.reminders,
                desktop=bench.desktop,
                files=bench.files,
                projects=bench.projects,
            )
            reversals.journal_file_moves(self.task_id)
            self.registry = await build_registry(
                notes,
                self.timers,
                CONFIG_DIR / "mcp_servers.json",
                bench,
                reversals,
            )
        if prompt.casefold().strip(" .!?") in {
            "repeat the last sentence",
            "repeat that sentence",
            "répète la dernière phrase",
        }:
            last = self.speaker.last_completed
            if last:

                async def sentence() -> AsyncIterator[str]:
                    yield last.text

                await self.speaker.speak(
                    sentence(), lambda: self.transition(AssistantState.SPEAKING)
                )
            else:
                self.workbench.cards.show(
                    "Repeat sentence", "No completed sentence in this session.", {}
                )
            return
        if routine is None and not grocery_request:
            reply = await self.companion_command(prompt)
            if reply is not None:
                await self.say(reply)
                return
            matched = self.companion.routines.match_phrase(prompt)
            if matched:
                routine = matched[0].calls(matched[1])
        pending: CardEvent | None = None

        async def ask_clarification(question: str, choices: list[str] | None = None) -> str:
            """Ask one focused question when the request is ambiguous or speech may be misheard.
            Offer up to four short answers when useful. The user can always reply freely."""
            nonlocal pending
            title = question.strip()
            if not title or len(title) > 500:
                raise ValueError("Use a brief clarification question.")
            options = list(
                dict.fromkeys(c.strip() for c in choices or [] if 0 < len(c.strip()) <= 100)
            )
            pending = CardEvent(
                card_id=uuid4().hex,
                title=title,
                clarification=True,
                editable=True,
                choices=options[:4],
            )
            return title

        registry = {
            **self.registry,
            "ask_clarification": Entry(
                StructuredTool.from_function(coroutine=ask_clarification), False
            ),
        }
        requested_phrase: str | None = None

        async def start_dictation(stop_words: str = DEFAULT_STOP) -> str:
            """Begin live microphone dictation of the user's upcoming speech. Use their chosen
            stop phrase when supplied. Do not use for an existing file or quoted passage."""
            nonlocal requested_phrase
            requested_phrase = stop_phrase(stop_words)
            return f"Dictation will listen until you say {requested_phrase}."

        if re.search(r"dictat|transcri|dictée|write down|take down|speech to text", prompt, re.I):
            registry["start_dictation"] = Entry(
                StructuredTool.from_function(coroutine=start_dictation), False
            )

        async def work_bookmark(
            action: Literal["list", "capture", "resume", "edit"], name: str = ""
        ) -> str:
            """Save, list, revise or resume a local work bookmark in this task. The user selects
            resources and the next step in the HUD. Resuming only reviews their current state."""
            rows = [
                item for item in self.workspace_snapshot().bookmarks if item.task_id == self.task_id
            ]
            if action == "list":
                return "Work bookmarks: " + (
                    ", ".join(item.title for item in rows) or "none in this task."
                )
            match = [item for item in rows if item.title.casefold() == name.strip().casefold()]
            if action != "capture" and len(match) != 1:
                return "Choose the bookmark by name and task in the HUD's Work bookmarks section."
            if action == "resume":
                await self.bookmarks.review(match[0].bookmark_id, match[0].revision, self.workbench)
                return "The next step and resource checks are in the HUD. Choose what to reopen."
            self.workbench.cards.show(
                "Work bookmark",
                "Choose the resources and next step in Work bookmarks.",
                {},
                transient=True,
                bookmark_editor="new" if action == "capture" else match[0].bookmark_id,
            )
            return "The bookmark form is ready in the HUD."

        registry["work_bookmark"] = Entry(
            StructuredTool.from_function(coroutine=work_bookmark), False
        )
        if self.companion.recall is not None and not self.companion.settings.paused:
            recall = RecallTools(
                lambda: self.companion.recall, self.workbench.cards, self.find_file
            )
            registry["recall_search"] = Entry(
                StructuredTool.from_function(coroutine=recall.recall_search), False
            )
        references = await self.reference_sources(registry)
        memory = None if self.companion.settings.paused else self.companion.facts.relevant
        calls = [(s.tool, s.args) for s in routine] if routine is not None else None
        available = asyncio.Event()
        speech_buffer = ""
        speech_finished = False
        speech_overflow = False
        partial: list[str] = []
        owner = foreground.get()

        def token(value: str) -> None:
            if owner and owner.superseded.is_set():
                return
            if not partial:
                self.phase(AgentStateEvent(state="responding", label="Responding..."))
            partial.append(value)
            self.publish(TranscriptEvent(role="assistant", text="".join(partial), is_final=False))

        def speak_text(value: str) -> None:
            nonlocal speech_buffer, speech_overflow
            if (owner and owner.silent) or speech_overflow:
                return
            if len(speech_buffer) + len(value) > 16000:
                speech_buffer += " Further details are in the HUD."
                speech_overflow = True
            else:
                speech_buffer += value
            available.set()

        async def tokens() -> AsyncIterator[str]:
            nonlocal speech_buffer
            while True:
                await available.wait()
                available.clear()
                batch, speech_buffer = speech_buffer, ""
                if batch and not (owner and owner.silent):
                    yield batch
                if speech_finished and not speech_buffer:
                    return

        async with checkpoints(DATA_DIR) as saver, asyncio.TaskGroup() as tasks:

            def speaking() -> None:
                if self.gate.pending is None:
                    self.transition(AssistantState.SPEAKING)

            playback = tasks.create_task(self.speaker.speak(tokens(), speaking))
            try:
                with tracing_context(enabled=False):
                    answer = await run_turn(
                        prompt,
                        self.config.agent,
                        registry,
                        saver,
                        self.gate,
                        self.activity,
                        token,
                        phase=self.phase,
                        clarification=clarification,
                        grocery_request=grocery_request,
                        thread_id=self.task_id,
                        spoken=speak_text,
                        source_metadata={"application": self.workbench.desktop.source_label}
                        if self.workbench.desktop.source_label
                        else {},
                        journal=self.companion.journal,
                        embedder=self.companion.embedder,
                        memory=memory,
                        references=references,
                        routine=calls,
                        require_approval=routine is not None,
                    )
                self.publish(TranscriptEvent(role="assistant", text=answer))
                self.replied = True
            finally:
                speech_finished = True
                available.set()
                if owner and owner.silent:
                    playback.cancel()

        if requested_phrase is not None:
            await self.dictate(requested_phrase)
            return
        if pending is None and answer.rstrip().endswith("?"):
            # Some models ask in ordinary prose even when offered a clarification tool.
            question = re.split(r"(?<=[.!?])\s+|\n+", answer.strip())[-1]
            await ask_clarification(question[-500:])
        if pending:
            self.question = pending
            self.publish(pending)
        elif routine is None and not grocery_request:
            await self.companion.offer_fact(prompt)

    async def say(self, text: str) -> None:
        """Show and speak a reply produced without the model."""
        self.publish(TranscriptEvent(role="assistant", text=text))
        self.replied = True
        owner = foreground.get()
        if owner and owner.silent:
            return

        async def line() -> AsyncIterator[str]:
            yield text

        await self.speaker.speak(line(), lambda: self.transition(AssistantState.SPEAKING))

    async def companion_command(self, prompt: str) -> str | None:
        """Undo, memory and routine-editing requests answered without the model."""
        if undo_request(prompt):

            async def ask(summary: str) -> bool:
                return await self.gate.ask("undo", {}, summary=summary)

            return await self.companion.undo(self.task_id, ask)
        reply = await self.companion.memory_command(prompt)
        if reply is not None:
            return reply
        if save_routine_request(prompt) is None and forget_routine_request(prompt) is None:
            return None
        async with checkpoints(DATA_DIR) as saver:
            thread = self.task_id

            async def history() -> list[BaseMessage]:
                return await thread_history(saver, thread)

            return await self.companion.routine_command(prompt, history, set(self.registry or {}))

    async def reference_sources(self, registry: dict[str, Entry]) -> ReferenceSources:
        """What "this" could mean right now. Reads titles only, never window contents."""
        desktop, cards = self.workbench.desktop, self.workbench.cards
        focused = await asyncio.to_thread(foreground_window)
        card = cards.latest()

        def announce(referent: Referent) -> None:
            self.publish(ReferenceEvent(kind=referent.kind, label=referent.label[:200]))

        return ReferenceSources(
            selection_app=(desktop.source_label or "the active app") if desktop.editor else None,
            window_title=focused[1] if focused else "",
            window_app=focused[0] if focused else "",
            last_card=(card.title, card.body, cards.shown_at[card.card_id]) if card else None,
            vision="capture_screen_context" in registry,
            announce=announce,
        )

    async def find_file(self, name: str) -> str:
        files = self.workbench.files
        for folder in ("Documents", "Downloads", "Desktop"):
            found = await files.find_files(name=name, folder=folder)
            if getattr(found, "resources", None):
                return f"Matches for {name} are in the HUD."
        return f"I couldn't find {name} in Documents, Downloads or Desktop. It may have moved."

    def idle(self) -> bool:
        return (
            self.state == AssistantState.IDLE
            and not self.muted
            and not self.gate.pending
            and self.question is None
            and self.dictation is None
            and self.card_generation is None
            and (self.turn is None or self.turn.done())
        )

    async def triggered_routine(self, routine: VoiceRoutine) -> None:
        """A time, app, monitor or Wi-Fi trigger fired: propose the plan, never approve it."""
        if not self.idle():
            log.info("Routine %s skipped: EchoHUD is busy", routine.name)
            return
        self.transition(AssistantState.THINKING, f"Routine: {routine.name}")
        self.start_turn(partial(self.routine_turn, routine))

    async def routine_turn(self, routine: VoiceRoutine) -> None:
        try:
            self.publish(TranscriptEvent(role="user", text=f"Routine: {routine.name}"))
            await self.respond(routine.phrases[0], routine=routine.calls())
            self.transition(AssistantState.IDLE)
        except Exception as exc:
            log.exception("Routine failed")
            self.transition(AssistantState.ERROR, self.failure_detail(exc, "Routine failed."))

    async def explain_in_turn(self, prompt: str) -> str:
        if not self.idle():
            return "Finish the current request first, then choose Explain failure again."
        self.transition(AssistantState.THINKING, "Preparing request...")
        self.start_turn(lambda: self.typed_turn(prompt))
        return "Looking into the failure."

    def clear_question(self) -> None:
        if self.question:
            self.publish(CardEvent(card_id=self.question.card_id, removed=True))
            self.question = None

    def model_server_down(self, error: BaseException) -> bool:
        if isinstance(error, httpx.ConnectError):
            with suppress(RuntimeError):  # No request attached.
                base = self.config.agent.ollama_base_url.rstrip("/")
                return str(error.request.url).startswith(base)
            return False
        # The Ollama client converts its own connection failures to this message.
        return isinstance(error, ConnectionError) and "Ollama" in str(error)

    def failure_detail(self, exc: BaseException, fallback: str) -> str:
        """Name an absent model server or model instead of a generic failure."""
        pending: list[BaseException] = [exc]
        seen: set[int] = set()
        while pending:
            error = pending.pop()
            if id(error) in seen:
                continue
            seen.add(id(error))
            pending.extend(e for e in (error.__cause__, error.__context__) if e is not None)
            if isinstance(error, BaseExceptionGroup):
                pending.extend(error.exceptions)
            elif self.model_server_down(error):
                return "The local model server isn't running. Start Ollama, then try again."
            elif isinstance(error, ResponseError) and error.status_code == 404:
                model = self.config.agent.llm_model
                return f"The model {model} isn't installed. Run: ollama pull {model}"
        return f"{fallback} Check backend logs."

    async def typed_turn(self, text: str, *, grocery_request: GroceryRequest | None = None) -> None:
        try:
            self.publish(TranscriptEvent(role="user", text=text))
            if grocery_request:
                await self.respond(
                    "Compare nearby grocery prices.", grocery_request=grocery_request
                )
            else:
                await self.respond(text, clarification=True)
            self.transition(AssistantState.IDLE)
        except Exception as exc:
            log.exception("Typed turn failed")
            self.transition(AssistantState.ERROR, self.failure_detail(exc, "Reply failed."))

    async def on_utterance(self, pcm: PCM | None) -> None:
        self.follow_up = self.replied = False
        if pcm is not None and self.companion.enrollment is not None:
            if await self.companion.enrol(pcm) and self.detector:
                self.detector.listen_without_wake(15)
                self.transition(AssistantState.LISTENING, "Recording your voice · keep reading")
                return
            self.transition(AssistantState.IDLE)
            return
        if pcm is not None:
            if self.detail != "Transcribing..." or self.state != AssistantState.THINKING:
                self.transition(AssistantState.THINKING, "Transcribing...")
            try:
                hints=await asyncio.to_thread(self.workbench.documents.preferences,"vocabulary")
                token=task_vocabulary.set(tuple(hints))
                try:
                    text = await self.transcriber.transcribe(pcm)
                finally:
                    task_vocabulary.reset(token)
                if self.owner:
                    self.owner.language = self.transcriber.last_language
                if text:
                    clarification = self.question is not None
                    self.clear_question()
                    self.publish(TranscriptEvent(role="user", text=text))
                    await self.respond(text, clarification=clarification)
                    if self.listen_for_follow_up():
                        return
            except Exception as exc:
                log.exception("Voice turn failed")
                self.transition(
                    AssistantState.ERROR, self.failure_detail(exc, "Voice turn failed.")
                )
                return
        self.transition(AssistantState.IDLE)

    def listen_for_follow_up(self) -> bool:
        """After a spoken reply, keep the microphone open briefly without the wake word."""
        seconds = self.companion.follow_up_sec
        owner = foreground.get()
        if (
            seconds <= 0
            or not self.replied
            or self.detector is None
            or self.muted
            or self.audio_error
            or self.dictation is not None
            or self.gate.pending
            or self.state == AssistantState.ERROR
            or (owner is not None and (owner.silent or owner.superseded.is_set()))
        ):
            return False
        self.detector.listen_without_wake(seconds)
        self.follow_up = True
        self.transition(AssistantState.LISTENING, "Listening for a follow-up...")
        return True

    async def interrupt(self) -> None:
        if self.card_generation:
            self.card_generation.revoke()
        owner = self.owner
        if owner:
            owner.revoke()
        if self.gate.pending:
            self.gate.resolve(self.gate.pending.action_id, False)
        if self.voice_answer and not self.voice_answer.done():
            self.voice_answer.cancel()
            with suppress(asyncio.CancelledError):
                await self.voice_answer
        if self.turn and not self.turn.done():
            self.turn.cancel()
            with suppress(asyncio.CancelledError):
                await self.turn
        await self.speaker.interrupt()
        if self.owner is owner:
            self.owner = None

    def voice_notice(self, detail: str) -> None:
        self.workbench.cards.show("Speech unavailable",detail,{})

    async def watch_sources(self) -> None:
        while True:
            await asyncio.sleep(60)
            bench = self.workbench
            if not (bench.desktop.data / "selected-work.db").exists():
                continue
            try:
                notices = await asyncio.to_thread(bench.documents.poll_watches)
                if notices and bench is self.workbench:
                    bench.cards.show("Selected sources", "\n".join(n.message for n in notices), {})
                    if any(n.announce for n in notices):
                        await self.alert(
                            "Your watched files have an update.", watch_task=self.task_id
                        )
            except (ValueError, OSError, sqlite3.Error):
                log.info("Source watch deferred")

    async def capture(self) -> None:
        analyzer = SpectrumAnalyzer()
        try:
            async with microphone(self.config.audio) as frames:
                self.detector = await asyncio.to_thread(VoiceDetector, self.config)
                self.publish(self.audio_controls())
                while True:
                    frame = await frames.get()
                    if self.muted:
                        continue
                    event = analyzer.analyze(frame)
                    if self.state != AssistantState.SPEAKING:
                        self.publish(event)
                    echo = (
                        self.state in (AssistantState.SPEAKING, AssistantState.CONFIRMATION)
                        or (self.follow_up and self.state == AssistantState.LISTENING)
                    ) and self.speaker.matches_output(frame)
                    if echo and self.state == AssistantState.CONFIRMATION:
                        continue
                    detection = self.detector.process(frame, self.state, event.rms, echo=echo)
                    if self.dictation is not None:
                        if detection and detection.pcm is not None:
                            self.dictation.enqueue(detection.pcm)
                        continue
                    if detection and detection.kind == "playback_command":
                        if (
                            detection.pcm is not None
                            and self.turn
                            and not self.turn.done()
                        ):
                            self.pending_playback = (detection.pcm, self.turn)
                            if self.stop_check is None or self.stop_check.done():
                                self.stop_check = asyncio.create_task(self.playback_commands())
                    elif detection and detection.kind == "start":
                        self.follow_up = False
                        self.workbench.desktop.use_source(self.workbench.desktop.sample_source())
                        await self.interrupt()
                        self.transition(AssistantState.LISTENING)
                    elif detection and self.state == AssistantState.CONFIRMATION:
                        request = self.gate.pending
                        if (
                            request
                            and detection.pcm is not None
                            and (self.voice_answer is None or self.voice_answer.done())
                        ):
                            self.voice_answer = asyncio.create_task(
                                self.confirm_voice(detection.pcm, request.action_id)
                            )
                    elif detection and detection.pcm is None:
                        self.follow_up = False
                        if self.companion.enrollment is not None:
                            self.companion.cancel_enrolment()
                        self.transition(AssistantState.IDLE)
                    elif detection:
                        self.transition(AssistantState.THINKING, "Transcribing...")
                        self.start_turn(partial(self.on_utterance, detection.pcm))
        except Exception as exc:
            log.exception("Microphone or wake-word initialization failed")
            if self.dictation:
                self.dictation.finish("Microphone unavailable. Review the captured text.")
            self.audio_error = str(exc)
            self.transition(AssistantState.ERROR, self.audio_error)

    def calendar_status(self, detail: str = "") -> CalendarStatus:
        return CalendarStatus(
            linked={a.provider: a.label for a in calendar_accounts.accounts()},
            busy=self.calendar_task is not None,
            detail=detail,
        )

    async def manage_calendar(self, provider: str, action: str) -> None:
        detail = ""
        try:
            if action == "connect":
                label, settings = await calendar_oauth.authorize(provider)
                await asyncio.to_thread(
                    calendar_accounts.store_connection, provider, label, settings
                )
                detail = "Connected " + label
            else:
                await asyncio.to_thread(calendar_accounts.disconnect, provider)
                detail = "Calendar disconnected."
        except ValueError as exc:
            detail = str(exc) if type(exc) is ValueError else "Calendar sign-in could not finish."
        except Exception:
            detail = (
                "Calendar connection failed. Check network access and the OS keyring, then retry."
            )
        finally:
            self.calendar_task = None
            self.publish(self.calendar_status(detail))

    async def control(
        self, command: ControlCommand, *, source: InvocationSource | None = None
    ) -> None:
        if command.action in ("meeting_contacts", "meeting_guests", "confirm_action"):
            pending = self.gate.pending
            organizer = self.gate.organizer
            if not pending or pending.action_id != command.payload.get("action_id"):
                return
            if organizer and self.gate.answer and not self.gate.answer.done():
                if command.action == "meeting_contacts":
                    try:
                        cursor = self.gate.contact_cursor if command.payload.get("more") else ""
                        page = json.loads(
                            await calendar_accounts.request(
                                organizer, {"action": "contacts", "cursor": cursor}
                            )
                        )
                        if self.gate.pending is pending:
                            self.gate.contact_cursor = page["cursor"]
                            self.publish(
                                MeetingContacts(
                                    action_id=pending.action_id,
                                    contacts=page["contacts"],
                                    more=bool(page["cursor"]),
                                )
                            )
                    except Exception:
                        self.publish(
                            MeetingContacts(
                                action_id=pending.action_id,
                                detail="Contacts unavailable. Check the connection or reconnect "
                                "with contacts access. For Google, enable the People API.",
                            )
                        )
                    return
                if "attendees" in command.payload:
                    raw = command.payload["attendees"]
                    try:
                        if not isinstance(raw, list):
                            raise calendar_tools.CalendarWriteError(
                                "Supply a list of email addresses."
                            )
                        _, emails = calendar_tools.meeting_target(
                            (organizer,),
                            "teams" if organizer.provider == "outlook" else "google_meet",
                            raw,
                        )
                    except calendar_tools.CalendarWriteError as exc:
                        self.publish(MeetingContacts(action_id=pending.action_id, detail=str(exc)))
                        return
                    pending.attendees = list(emails)
                    if command.action == "meeting_guests":
                        self.publish(pending)
            if command.action != "confirm_action":
                return
        if command.action == "calendar_account":
            action = command.payload.get("action")
            provider = command.payload.get("provider")
            if action == "status":
                self.publish(self.calendar_status())
            elif (
                provider in ("google", "outlook")
                and action in ("connect", "disconnect")
                and self.calendar_task is None
            ):
                self.calendar_task = asyncio.create_task(self.manage_calendar(provider, action))
                self.publish(
                    self.calendar_status(
                        "Opening browser…" if action == "connect" else "Disconnecting…"
                    )
                )
            return
        if command.action == "card_choice":
            key, choice, text = (command.payload.get(k, "") for k in ("card_id", "choice", "text"))
            if isinstance(key, str) and isinstance(choice, str) and isinstance(text, str):
                if self.question and key == self.question.card_id:
                    if choice == "Cancel":
                        self.clear_question()
                    elif (
                        choice == "Listen"
                        and not self.muted
                        and self.detector
                        and self.state == AssistantState.IDLE
                        and not self.gate.pending
                        and (self.turn is None or self.turn.done())
                    ):
                        self.detector.reset()
                        self.transition(AssistantState.LISTENING)
                    elif (
                        choice == "Send"
                        and 0 < len(text.strip()) <= 2000
                        and not self.gate.pending
                        and (self.turn is None or self.turn.done())
                        and self.state
                        in (AssistantState.IDLE, AssistantState.ERROR, AssistantState.LISTENING)
                    ):
                        self.clear_question()
                        if self.detector:
                            self.detector.reset()
                        self.transition(AssistantState.THINKING, "Preparing request...")
                        self.start_turn(lambda: self.typed_turn(text.strip()))
                    return
                if self.card_generation or key not in self.workbench.cards.events:
                    return
                self.card_generation = Generation(self.task_id)
                mark = foreground.set(self.card_generation)
                try:
                    reply = await self.workbench.cards.choose(key, choice, text)
                    if reply:
                        self.publish(TranscriptEvent(role="assistant", text=reply))
                finally:
                    foreground.reset(mark)
                    self.card_generation = None
            return
        if command.action == "toggle_mute":
            self.muted = not self.muted
            if self.muted and self.dictation:
                self.finish_dictation()
        elif command.action == "confirm_action":
            approved = command.payload.get("approved")
            action_id = command.payload.get("action_id")
            steps = command.payload.get("steps")
            stepwise = command.payload.get("stepwise", False)
            if (
                isinstance(action_id, str)
                and isinstance(approved, bool)
                and isinstance(stepwise, bool)
                and (
                    steps is None
                    or (isinstance(steps, list) and all(type(i) is int for i in steps))
                )
            ):
                self.gate.resolve(action_id, approved, steps, stepwise)
            return
        elif command.action in ("privacy", "memory", "voice_enrollment"):
            await self.companion_control(command)
            return
        elif command.action == "update_config":
            # Validate both fields before publishing either change.
            wake, agent = self.config.wake_word.model_copy(), self.config.agent.model_copy()
            if "wake_threshold" in command.payload:
                wake.threshold = command.payload["wake_threshold"]
            if "llm_model" in command.payload:
                agent.llm_model = command.payload["llm_model"]
            if "recognizer" in command.payload:
                mode = command.payload["recognizer"]
                if not isinstance(mode, str) or mode not in RECOGNIZERS:
                    raise ValueError("Invalid recognizer")
                speech = self.config.speech.model_copy()
                speech.stt_model, speech.stt_language = RECOGNIZERS[mode]
                try:
                    save_recognizer(mode)
                except OSError as exc:
                    raise ValueError("Could not save recognizer") from exc
                if speech != self.config.speech:
                    self.config.speech = speech
                    self.transcriber = Transcriber(speech)
            self.config.wake_word, self.config.agent = wake, agent
        elif command.action in (
            "trigger_listen",
            "interrupt",
            "take_floor",
            "stop_audio",
            "cancel_task",
        ):
            async with self.floor_lock:
                await self.floor_control(command, source)
            return
        if self.muted and self.detector:
            self.detector.reset()
        self.publish(self.snapshot())
        self.publish(self.audio_controls())

    async def companion_control(self, command: ControlCommand) -> None:
        data, companion = command.payload, self.companion
        operation = data.get("operation", "status")
        detail = ""
        try:
            if command.action == "privacy":
                if operation != "status":
                    detail = await companion.change(data)
                    if companion.settings.paused and self.follow_up and self.detector:
                        self.follow_up = False
                        self.detector.reset()
                        self.transition(AssistantState.IDLE)
            elif command.action == "memory":
                fact_id, text = str(data.get("fact_id", "")), str(data.get("text", ""))
                if operation == "add":
                    await asyncio.to_thread(companion.facts.add, text, "typed")
                elif operation == "edit":
                    await asyncio.to_thread(companion.facts.edit, fact_id, text)
                elif operation == "delete":
                    await asyncio.to_thread(companion.facts.delete, fact_id)
                elif operation == "forget_all":
                    await asyncio.to_thread(companion.facts.forget_all)
                elif operation == "delete_routine":
                    await asyncio.to_thread(companion.routines.remove, str(data.get("name", "")))
                    companion.apply()
                elif operation != "status":
                    raise ValueError("Unknown memory change.")
            elif operation == "start":
                if self.detector is None or self.muted or self.audio_error:
                    raise ValueError("Turn on the microphone to record your voice.")
                if not self.idle():
                    raise ValueError("Finish the current request first.")
                companion.start_enrolment()
                self.detector.listen_without_wake(15)
                self.transition(AssistantState.LISTENING, "Recording your voice · read the text")
                return
            elif operation == "cancel":
                companion.cancel_enrolment()
                if self.state == AssistantState.LISTENING and self.detector:
                    self.detector.reset()
                    self.transition(AssistantState.IDLE)
                return
            elif operation == "forget":
                await companion.forget_voice()
                return
        except ValidationError:
            detail = "Check the value and try again."
        except ValueError as exc:
            detail = str(exc)
        self.publish(companion.status(detail))

    async def floor_control(
        self, command: ControlCommand, source: InvocationSource | None = None
    ) -> None:
        owner = self.owner
        if command.action in {"stop_audio", "cancel_task", "take_floor"} and (
            command.payload.get("task_id") != self.task_id
            or command.payload.get("generation_id") != (owner.generation_id if owner else None)
        ):
            return
        if command.action in ("stop_audio", "interrupt"):
            if self.dictation:
                self.finish_dictation()
                return
            if self.card_generation:
                self.card_generation.held.set()
            if owner:
                await self.stop_audio(owner, hold=True)
            return
        if command.action == "cancel_task" and not owner:
            return
        if command.action in ("trigger_listen", "take_floor") and (self.muted or self.audio_error):
            return
        detail = owner.cancellation_detail() if owner and command.action == "cancel_task" else None
        if command.action != "cancel_task":
            self.workbench.desktop.use_source(source or InvocationSource())
        await self.interrupt()
        if self.detector:
            self.detector.reset()
        self.transition(
            AssistantState.IDLE if command.action == "cancel_task" else AssistantState.LISTENING,
            detail,
        )

    def workspace_snapshot(self) -> WorkspaceSnapshot:
        cards = list(self.workbench.cards.events.values())
        if self.question:
            cards.append(self.question)
        return self.workspace.snapshot(cards)

    async def bookmark_control(self, command: ControlCommand) -> WorkspaceAck:
        data = command.payload
        command_id = str(data.get("command_id", ""))[:64]
        try:
            if (
                str(UUID(command_id)) != command_id
                or data.get("epoch") != self.workspace.epoch
                or data.get("expected_task") != self.task_id
            ):
                raise ValueError("Refresh this task before changing a bookmark.")
            if data.get("operation") == "task_work":
                service = self.workbench.documents
                if service.lock.locked() or self.gate.pending:
                    raise ValueError("A task review is already in progress.")
                async with service.lock:
                    req = TaskWorkRequest.model_validate(data.get("request"))
                    if req.action == "history":
                        files = self.workbench.files
                        if files.journal.exists():
                            await files.file_outcomes()
                        jobs = self.workbench.projects.jobs
                        if jobs.db.exists():
                            self.workbench.cards.show("Project job receipts",
                                await self.workbench.projects.project_job("status"), {})
                    detail = await service.control(req)
                return WorkspaceAck(command_id=command_id,accepted=True,detail=detail)
            key, rev = data.get("bookmark_id", ""), data.get("revision", 0)
            if not isinstance(key, str) or type(rev) is not int or rev < 0:
                raise ValueError("Invalid bookmark revision.")
            if data.get("operation") == "resume_bookmark":
                task, _, _ = self.bookmarks.read(key, rev)
                switch = ControlCommand(
                    action="workspace", payload={**data, "operation": "switch", "task_id": task}
                )
                ack = self.workspace_control(switch)
                if not ack.accepted:
                    return ack
                await self.bookmarks.review(key, rev, self.workbench)
            else:
                draft = (
                    BookmarkDraft.model_validate(data.get("draft"))
                    if data.get("operation") == "save_bookmark"
                    else None
                )
                await asyncio.to_thread(
                    self.bookmarks.change, command_id, self.task_id, key, rev, draft
                )
                if key:
                    self.bookmarks.dismiss(key, self.workbench)
                self.publish(self.workspace_snapshot())
            return WorkspaceAck(command_id=command_id, accepted=True)
        except ValidationError:
            detail = "Check the bookmark name, next step, notes and selected resources."
        except (OSError, subprocess.SubprocessError, sqlite3.Error):
            detail = "A selected resource could not be verified. Check its path and permissions."
        except ValueError as exc:
            detail = str(exc)
        return WorkspaceAck(command_id=command_id, accepted=False, detail=detail)

    def workspace_control(self, command: ControlCommand) -> WorkspaceAck:
        data = command.payload
        key = data.get("command_id")
        if not isinstance(key, str) or len(key) != 36:
            raise ValueError("Missing workspace command identity.")
        try:
            valid = str(UUID(key)) == key
        except ValueError:
            valid = False
        if not valid or data.get("epoch") != self.workspace.epoch:
            return WorkspaceAck(command_id=key, accepted=False, detail="Refresh the workspace.")
        if data.get("operation") == "grocery_search":
            if data.get("expected_task") != self.task_id:
                return WorkspaceAck(command_id=key, accepted=False, detail="Refresh this task.")
            if (
                self.owner
                or self.gate.pending
                or self.question
                or self.card_generation
                or self.state not in {AssistantState.IDLE, AssistantState.ERROR}
            ):
                return WorkspaceAck(
                    command_id=key,
                    accepted=False,
                    detail="Finish or cancel the current turn first.",
                )
            try:
                request = GroceryRequest.model_validate(data.get("request"))
            except ValidationError:
                return WorkspaceAck(
                    command_id=key,
                    accepted=False,
                    detail="Enter 1–20 items, each up to 80 characters.",
                )
            self.transition(AssistantState.THINKING, "Preparing grocery search…")
            self.start_turn(
                partial(
                    self.typed_turn,
                    "Grocery list: " + ", ".join(request.items),
                    grocery_request=request,
                )
            )
            return WorkspaceAck(
                command_id=key, accepted=True, detail="Review the search in the HUD."
            )
        if data.get("operation") == "save_draft":
            if data.get("expected_task") != self.task_id:
                return WorkspaceAck(
                    command_id=key, accepted=False, detail="Switch back to this task."
                )
            card_id, rev, body = (data.get(k) for k in ("card_id", "revision", "body"))
            if not isinstance(card_id, str) or type(rev) is not int or not isinstance(body, str):
                return WorkspaceAck(command_id=key, accepted=False, detail="Invalid draft.")
            try:
                draft = self.workspace.save_draft(self.task_id, card_id, rev, body, key)
            except ValueError as exc:
                return WorkspaceAck(command_id=key, accepted=False, detail=str(exc))
            if draft:
                cards = self.workbench.cards
                cards.actions.pop(card_id, None)
                cards.owners.pop(card_id, None)
                cards.events.pop(card_id, None)
                cards.events[draft.card_id] = draft
                cards.actions[draft.card_id] = {}
                for queue in self.clients:
                    if not queue.workspace:
                        queue.put_nowait(CardEvent(card_id=card_id, removed=True))
                        queue.put_nowait(draft)
                self.publish(self.workspace_snapshot())
            return WorkspaceAck(command_id=key, accepted=True)
        operation = data.get("operation")
        if (
            operation not in ("create", "switch")
            or (operation == "create" and (not data.get("title") or data.get("task_id")))
            or (operation == "switch" and (not data.get("task_id") or data.get("title")))
        ):
            return WorkspaceAck(command_id=key, accepted=False, detail="Invalid task command.")
        if (
            self.owner
            or self.card_generation
            or self.workbench.documents.lock.locked()
            or self.gate.pending
            or self.state == AssistantState.LISTENING
        ):
            return WorkspaceAck(
                command_id=key, accepted=False, detail="Finish or cancel this turn first."
            )
        fields = [data.get(k, "") for k in ("epoch", "expected_task", "task_id", "title")]
        if not all(isinstance(f, str) for f in fields):
            return WorkspaceAck(command_id=key, accepted=False, detail="Invalid task.")
        try:
            task = self.workspace.switch(
                key, fields[0], fields[1], task_id=fields[2], title=fields[3]
            )
        except ValueError as exc:
            return WorkspaceAck(command_id=key, accepted=False, detail=str(exc))
        if task != self.task_id:
            old = list(self.workbench.cards.events)
            self.clear_question()
            self.task_id = task
            self.registry = None
            self.workbench = Workbench(
                self.config,
                self.workspace.task_directory(task),
                self.publish,
                reminders=self.workbench.reminders,
            )
            self.workbench.projects.jobs = self.job_scopes.setdefault(
                task, self.workbench.projects.jobs
            )
            self.speaker.last_completed = None
            self.bind_companion()
            self.workbench.cards.restore(self.workspace.restored_cards(task))
            last = self.workspace.answer(task)
            self.last_transcript = TranscriptEvent(role="assistant", text=last)
            for queue in self.clients:
                if not queue.workspace:
                    for card_id in old:
                        queue.put_nowait(CardEvent(card_id=card_id, removed=True))
                    for card in self.workbench.cards.events.values():
                        queue.put_nowait(card)
                queue.put_nowait(self.last_transcript)
            self.publish(self.audio_controls())
        self.publish(self.workspace_snapshot())
        return WorkspaceAck(command_id=key, accepted=True)


def create_app(config: Config | None = None) -> FastAPI:
    runtime = Runtime(config or load_config())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(runtime.capture())
        watches = asyncio.create_task(runtime.watch_sources())
        reminders = asyncio.create_task(
            runtime.workbench.reminders.watch(runtime.announce_reminder)
        )
        companion = asyncio.create_task(runtime.companion.run())
        try:
            yield
        finally:
            companion.cancel()
            await asyncio.gather(companion, return_exceptions=True)
            if runtime.calendar_task:
                task_to_cancel = runtime.calendar_task
                task_to_cancel.cancel()
                await asyncio.gather(task_to_cancel, return_exceptions=True)
            watches.cancel()
            await asyncio.gather(watches,return_exceptions=True)
            for jobs in runtime.job_scopes.values():
                for key in list(jobs.live):
                    await jobs.cancel(key)
            reminders.cancel()
            with suppress(asyncio.CancelledError):
                await reminders
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            if runtime.stop_check:
                runtime.stop_check.cancel()
                with suppress(asyncio.CancelledError):
                    await runtime.stop_check
            await runtime.interrupt()
            await runtime.timers.close()

    app = FastAPI(lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "degraded" if runtime.audio_error else "ok",
            "state": runtime.state,
            "audio_error": runtime.audio_error,
        }

    @app.websocket("/ws")
    async def websocket(ws: WebSocket) -> None:
        if ws.headers.get("origin") not in ORIGINS:
            await ws.close(code=1008)
            return
        await ws.accept()
        phases = ws.query_params.get("agent_state") == "1"
        audio = ws.query_params.get("audio_controls") == "1"
        workspace = ws.query_params.get("workspace") == "1"
        queue = Outbox(phases=phases, audio=audio, workspace=workspace)
        runtime.clients.add(queue)
        queue.put_nowait(runtime.snapshot())
        if audio:
            queue.put_nowait(runtime.audio_controls())
        if workspace:
            queue.put_nowait(runtime.workspace_snapshot())
        if phases and runtime.agent_state:
            queue.put_nowait(runtime.agent_state)
        if runtime.last_transcript:
            queue.put_nowait(runtime.last_transcript)
        if not workspace:
            for card in runtime.workbench.cards.events.values():
                queue.put_nowait(card)
        if runtime.question and not workspace:
            queue.put_nowait(runtime.question)
        request = runtime.gate.pending
        if request:
            queue.put_nowait(request)

        async def send() -> None:
            while True:
                event = await queue.get()
                async with asyncio.timeout(5):
                    await ws.send_text(event.model_dump_json())

        async def receive() -> None:
            prepared: tuple[str, str, float, InvocationSource] | None = None
            bookmark_busy = False

            async def handle_bookmark(cmd: ControlCommand) -> None:
                nonlocal bookmark_busy
                try:
                    queue.put_nowait(await runtime.bookmark_control(cmd))
                finally:
                    bookmark_busy = False

            while True:
                raw = await ws.receive_text()
                try:
                    command = ControlCommand.model_validate_json(raw)
                    if command.action == "pin_source":
                        pin = command.payload.get("pin_id")
                        if workspace and isinstance(pin, str) and len(pin) == 36:
                            prepared = (
                                pin,
                                runtime.task_id,
                                monotonic() + 4,
                                runtime.workbench.desktop.sample_source(),
                            )
                    elif command.action == "workspace":
                        if workspace:
                            if command.payload.get("operation") in (
                                "task_work",
                                "resume_bookmark",
                                "save_bookmark",
                                "delete_bookmark",
                            ):
                                if bookmark_busy:
                                    queue.put_nowait(
                                        WorkspaceAck(
                                            command_id=str(command.payload.get("command_id", "")),
                                            accepted=False,
                                            detail="A bookmark operation is in progress.",
                                        )
                                    )
                                else:
                                    bookmark_busy = True
                                    tasks.start_soon(handle_bookmark, command)
                            else:
                                queue.put_nowait(runtime.workspace_control(command))
                    elif command.action not in {"stop_audio", "cancel_task", "take_floor"} or audio:
                        source = None
                        if command.action in {"take_floor", "trigger_listen"}:
                            if (
                                prepared
                                and prepared[0] == command.payload.get("pin_id")
                                and prepared[1] == runtime.task_id
                                and monotonic() < prepared[2]
                            ):
                                source = prepared[3]
                            prepared = None
                        if source:
                            await runtime.control(command, source=source)
                        else:
                            await runtime.control(command)
                except (ValidationError, ValueError):
                    queue.put_nowait(
                        StateEvent(state=AssistantState.ERROR, detail="Invalid control or setting")
                    )

        try:
            async with anyio.create_task_group() as tasks:

                async def send_until_closed() -> None:
                    try:
                        await send()
                    except (TimeoutError, SlowClient):
                        with suppress(WebSocketDisconnect, RuntimeError):
                            await ws.close(code=1013)
                    except WebSocketDisconnect:
                        log.debug("HUD sender disconnected")
                    finally:
                        tasks.cancel_scope.cancel()

                tasks.start_soon(send_until_closed)
                try:
                    await receive()
                except WebSocketDisconnect:
                    log.debug("HUD receiver disconnected")
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            runtime.clients.discard(queue)

    return app


def local_server(app: FastAPI, config: Config) -> uvicorn.Server:
    return uvicorn.Server(
        uvicorn.Config(
            app, host=config.server.host, port=config.server.port, timeout_graceful_shutdown=5
        )
    )


def main() -> None:
    config = load_config()
    local_server(create_app(config), config).run()


if __name__ == "__main__":
    main()
