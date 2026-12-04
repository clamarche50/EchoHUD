import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic
from uuid import uuid4

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from langchain_core.tools import StructuredTool
from langsmith import tracing_context
from pydantic import ValidationError

from echo_backend import calendar_accounts, calendar_oauth
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.audio.capture import PCM, SpectrumAnalyzer, microphone
from echo_backend.audio.vad_wake import VoiceDetector
from echo_backend.config import (
    CONFIG_DIR,
    DATA_DIR,
    RECOGNIZERS,
    Config,
    load_config,
    save_recognizer,
)
from echo_backend.protocol import (
    ActivityEvent,
    AgentStateEvent,
    AssistantState,
    CalendarStatus,
    CardEvent,
    ConfirmationEvent,
    ControlCommand,
    MeetingContacts,
    ServerEvent,
    SpectrumEvent,
    StateEvent,
    TranscriptEvent,
)
from echo_backend.speech.stt import Transcriber
from echo_backend.speech.tts import Speaker
from echo_backend.tools import calendar_tools
from echo_backend.tools.registry import Entry, build_registry
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.workbench import Workbench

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
        self.clients: set[asyncio.Queue[ServerEvent]] = set()
        self.turn: asyncio.Task[None] | None = None
        self.voice_answer: asyncio.Task[None] | None = None
        self.agent_state: AgentStateEvent | None = AgentStateEvent(state="idle", label="Standby")
        self.gate = ConfirmationGate(self.confirmation)
        self.stop_gate = ConfirmationGate(self.confirmation)
        self.stop_check: asyncio.Task[None] | None = None
        self.timers = Timers(self.alert)
        self.workbench = Workbench(config, DATA_DIR, self.publish)
        self.registry: dict[str, Entry] | None = None
        self.transcriber = Transcriber(config.speech)
        self.speaker = Speaker(config, self.publish)
        self.question: CardEvent | None = None
        self.calendar_task: asyncio.Task[None] | None = None
        self.last_transcript: TranscriptEvent | None = None
        self.last_spectrum = 0.0
        self.audio_error: str | None = None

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
        if isinstance(event, TranscriptEvent):
            self.last_transcript = event
        if isinstance(event, SpectrumEvent):
            now = monotonic()
            if now - self.last_spectrum < 1 / 60:
                return
            self.last_spectrum = now
        for queue in self.clients:
            if isinstance(event, SpectrumEvent) and queue.qsize() >= 4:
                continue
            queue.put_nowait(event)

    def transition(self, state: AssistantState, detail: str | None = None) -> None:
        if self.stop_gate.pending:
            if state == AssistantState.SPEAKING:
                return
            if state in (AssistantState.IDLE, AssistantState.ERROR):
                self.stop_gate.resolve(self.stop_gate.pending.action_id, False)
        previous = self.state
        self.state, self.detail = state, detail
        self.publish(self.snapshot())
        if state == AssistantState.IDLE:
            self.phase(AgentStateEvent(state="idle", label=detail or "Standby"))
        elif state == AssistantState.LISTENING:
            self.phase(AgentStateEvent(state="listening", label="Listening..."))
        elif state == AssistantState.SPEAKING:
            self.phase(AgentStateEvent(state="responding", label="Responding..."))
        elif state in (AssistantState.CONFIRMATION, AssistantState.ERROR):
            self.agent_state = None
        elif state == AssistantState.THINKING and (
            detail or previous in (AssistantState.LISTENING, AssistantState.IDLE)
        ):
            self.phase(AgentStateEvent(state="thinking", label=detail or "Preparing request..."))

    def phase(self, event: AgentStateEvent) -> None:
        if self.gate.pending or self.stop_gate.pending or self.state == AssistantState.ERROR:
            return
        if event != self.agent_state:
            self.agent_state = event
            self.publish(event)

    def confirmation(self, request: ConfirmationEvent) -> None:
        if self.gate.pending and self.stop_gate.pending:
            self.stop_gate.resolve(self.stop_gate.pending.action_id, False)
        if request.tool_name == "selected_text":
            try:
                self.workbench.desktop.remember_source()
            except Exception:
                self.workbench.desktop.source = None
        if self.detector:
            self.detector.reset()
        self.transition(AssistantState.CONFIRMATION)
        self.publish(request)

    def activity(self, event: ActivityEvent) -> None:
        if (
            not self.gate.pending
            and not self.stop_gate.pending
            and self.state != AssistantState.SPEAKING
        ):
            state = (
                AssistantState.TOOL_CALL if event.step.node == "tools" else AssistantState.THINKING
            )
            if self.state != state:
                self.transition(state)
        self.publish(event)

    async def confirm_voice(self, pcm: PCM, action_id: str) -> None:
        try:
            answer = (
                (await self.transcriber.transcribe(pcm)).strip().casefold().rstrip(".!?").strip()
            )
            approvals = {"yes", "confirm", "do it", "oui", "confirme", "je confirme"}
            if answer in approvals | {"no", "cancel", "stop", "non", "annule", "annuler"}:
                self.resolve_confirmation(action_id, answer in approvals)
        except Exception:
            log.exception("Voice confirmation failed")

    def resolve_confirmation(self, action_id: str, approved: bool) -> None:
        if not self.gate.resolve(action_id, approved):
            self.stop_gate.resolve(action_id, approved)

    async def check_stop(self, pcm: PCM, turn: asyncio.Task[None]) -> None:
        try:
            spoken = (
                (await self.transcriber.transcribe(pcm)).casefold().strip().rstrip(".!?").strip()
            )
            if (
                spoken != "stop"
                or self.state != AssistantState.SPEAKING
                or self.muted
                or self.turn is not turn
                or turn.done()
                or self.gate.pending
            ):
                return
            approved = await self.stop_gate.ask(
                "stop_response", {}, summary="Stop this response and keep the written text?"
            )
            if (
                self.turn is not turn
                or turn.done()
                or self.gate.pending
                or self.snapshot().state != AssistantState.CONFIRMATION
            ):
                return
            if self.detector:
                self.detector.reset()
            if approved:
                await self.interrupt()
                self.transition(AssistantState.IDLE)
            else:
                self.transition(AssistantState.SPEAKING)
        except Exception:
            log.exception("Playback stop recognition failed")

    async def announce_reminder(self, key: str, title: str) -> None:
        await self.alert("Reminder: " + title, reminder_id=key)

    async def alert(self, message: str, *, reminder_id: str | None = None) -> None:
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
                self.publish(TranscriptEvent(role="assistant", text=message))
                await self.speaker.speak(text(), lambda: self.transition(AssistantState.SPEAKING))
            except Exception:
                log.exception("Timer playback failed")
            finally:
                self.transition(AssistantState.IDLE)

        self.turn = asyncio.create_task(play())
        with suppress(asyncio.CancelledError):
            await self.turn

    async def respond(self, prompt: str, *, clarification: bool = False) -> None:
        self.transition(AssistantState.THINKING, "Preparing request...")
        if self.registry is None:
            self.registry = await build_registry(
                Notes(DATA_DIR), self.timers, CONFIG_DIR / "mcp_servers.json", self.workbench
            )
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
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        partial: list[str] = []

        def token(value: str) -> None:
            if not partial:
                self.phase(AgentStateEvent(state="responding", label="Responding..."))
            partial.append(value)
            self.publish(TranscriptEvent(role="assistant", text="".join(partial), is_final=False))
            queue.put_nowait(value)

        async def tokens() -> AsyncIterator[str]:
            while (value := await queue.get()) is not None:
                yield value

        async with checkpoints(DATA_DIR) as saver, asyncio.TaskGroup() as tasks:

            def speaking() -> None:
                if self.gate.pending is None:
                    self.transition(AssistantState.SPEAKING)

            tasks.create_task(self.speaker.speak(tokens(), speaking))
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
                    )
                self.publish(TranscriptEvent(role="assistant", text=answer))
            finally:
                queue.put_nowait(None)

        if pending is None and answer.rstrip().endswith("?"):
            # Some models ask in ordinary prose even when offered a clarification tool.
            question = re.split(r"(?<=[.!?])\s+|\n+", answer.strip())[-1]
            await ask_clarification(question[-500:])
        if pending:
            self.question = pending
            self.publish(pending)

    def clear_question(self) -> None:
        if self.question:
            self.publish(CardEvent(card_id=self.question.card_id, removed=True))
            self.question = None

    async def answer_question(self, text: str) -> None:
        try:
            self.publish(TranscriptEvent(role="user", text=text))
            await self.respond(text, clarification=True)
            self.transition(AssistantState.IDLE)
        except Exception:
            log.exception("Clarification reply failed")
            self.transition(AssistantState.ERROR, "Reply failed. Check backend logs.")

    async def on_utterance(self, pcm: PCM | None) -> None:
        if pcm is not None:
            if self.detail != "Transcribing..." or self.state != AssistantState.THINKING:
                self.transition(AssistantState.THINKING, "Transcribing...")
            try:
                text = await self.transcriber.transcribe(pcm)
                if text:
                    clarification = self.question is not None
                    self.clear_question()
                    self.publish(TranscriptEvent(role="user", text=text))
                    await self.respond(text, clarification=clarification)
            except Exception:
                log.exception("Voice turn failed")
                self.transition(AssistantState.ERROR, "Voice turn failed. Check backend logs.")
                return
        self.transition(AssistantState.IDLE)

    async def interrupt(self) -> None:
        if self.voice_answer and not self.voice_answer.done():
            self.voice_answer.cancel()
            with suppress(asyncio.CancelledError):
                await self.voice_answer
        if self.turn and not self.turn.done():
            self.turn.cancel()
            with suppress(asyncio.CancelledError):
                await self.turn
        await self.speaker.interrupt()

    async def capture(self) -> None:
        analyzer = SpectrumAnalyzer()
        try:
            async with microphone(self.config.audio) as frames:
                self.detector = await asyncio.to_thread(VoiceDetector, self.config)
                while True:
                    frame = await frames.get()
                    if self.muted:
                        continue
                    event = analyzer.analyze(frame)
                    if self.state != AssistantState.SPEAKING:
                        self.publish(event)
                    echo = self.state in (
                        AssistantState.SPEAKING,
                        AssistantState.CONFIRMATION,
                    ) and self.speaker.matches_output(frame)
                    if echo and self.state == AssistantState.CONFIRMATION:
                        continue
                    detection = self.detector.process(frame, self.state, event.rms, echo=echo)
                    if detection and detection.kind == "playback_command":
                        if (
                            detection.pcm is not None
                            and self.turn
                            and not self.turn.done()
                            and (self.stop_check is None or self.stop_check.done())
                        ):
                            self.stop_check = asyncio.create_task(
                                self.check_stop(detection.pcm, self.turn)
                            )
                    elif detection and detection.kind == "start":
                        await self.interrupt()
                        self.transition(AssistantState.LISTENING)
                    elif detection and self.state == AssistantState.CONFIRMATION:
                        request = self.gate.pending or self.stop_gate.pending
                        if (
                            request
                            and detection.pcm is not None
                            and (self.voice_answer is None or self.voice_answer.done())
                        ):
                            self.voice_answer = asyncio.create_task(
                                self.confirm_voice(detection.pcm, request.action_id)
                            )
                    elif detection and detection.pcm is None:
                        self.transition(AssistantState.IDLE)
                    elif detection:
                        self.transition(AssistantState.THINKING, "Transcribing...")
                        self.turn = asyncio.create_task(self.on_utterance(detection.pcm))
        except Exception as exc:
            log.exception("Microphone or wake-word initialization failed")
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

    async def control(self, command: ControlCommand) -> None:
        if command.action in ("meeting_contacts", "meeting_guests", "confirm_action"):
            pending = self.gate.pending
            if command.action == "confirm_action" and pending is None:
                pending = self.stop_gate.pending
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
                        self.turn = asyncio.create_task(self.answer_question(text.strip()))
                    return
                reply = await self.workbench.cards.choose(key, choice, text)
                if reply:
                    self.publish(TranscriptEvent(role="assistant", text=reply))
            return
        if command.action == "toggle_mute":
            self.muted = not self.muted
        elif command.action == "confirm_action":
            approved = command.payload.get("approved")
            action_id = command.payload.get("action_id")
            if isinstance(action_id, str) and isinstance(approved, bool):
                self.resolve_confirmation(action_id, approved)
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
        elif command.action in ("trigger_listen", "interrupt"):
            if self.state == AssistantState.SPEAKING or self.stop_gate.pending:
                return
            await self.interrupt()
            if self.detector:
                self.detector.reset()
            if self.audio_error:
                self.transition(AssistantState.ERROR, self.audio_error)
            elif command.action == "trigger_listen" and not self.muted:
                self.transition(AssistantState.LISTENING)
            else:
                self.transition(AssistantState.IDLE)
            return
        if self.muted and self.detector:
            self.detector.reset()
        self.publish(self.snapshot())


def create_app(config: Config | None = None) -> FastAPI:
    runtime = Runtime(config or load_config())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(runtime.capture())
        reminders = asyncio.create_task(
            runtime.workbench.reminders.watch(runtime.announce_reminder)
        )
        try:
            yield
        finally:
            if runtime.calendar_task:
                task_to_cancel = runtime.calendar_task
                task_to_cancel.cancel()
                await asyncio.gather(task_to_cancel, return_exceptions=True)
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
        queue: asyncio.Queue[ServerEvent] = asyncio.Queue()
        runtime.clients.add(queue)
        queue.put_nowait(runtime.snapshot())
        phases = ws.query_params.get("agent_state") == "1"
        if phases and runtime.agent_state:
            queue.put_nowait(runtime.agent_state)
        if runtime.last_transcript:
            queue.put_nowait(runtime.last_transcript)
        for card in runtime.workbench.cards.events.values():
            queue.put_nowait(card)
        if runtime.question:
            queue.put_nowait(runtime.question)
        request = runtime.gate.pending or runtime.stop_gate.pending
        if request:
            queue.put_nowait(request)

        async def send() -> None:
            while True:
                event = await queue.get()
                if isinstance(event, AgentStateEvent) and not phases:
                    continue
                await asyncio.wait_for(ws.send_text(event.model_dump_json()), timeout=5)

        async def receive() -> None:
            while True:
                raw = await ws.receive_text()
                try:
                    await runtime.control(ControlCommand.model_validate_json(raw))
                except (ValidationError, ValueError):
                    queue.put_nowait(
                        StateEvent(state=AssistantState.ERROR, detail="Invalid control or setting")
                    )

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                with suppress(WebSocketDisconnect, TimeoutError):
                    task.result()
        finally:
            runtime.clients.discard(queue)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    return app


def main() -> None:
    config = load_config()
    uvicorn.run(create_app(config), host=config.server.host, port=config.server.port)


if __name__ == "__main__":
    main()
