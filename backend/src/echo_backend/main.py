import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from langsmith import tracing_context
from pydantic import ValidationError

from echo_backend import calendar_accounts, calendar_oauth
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.audio.capture import PCM, SpectrumAnalyzer, microphone
from echo_backend.audio.vad_wake import VoiceDetector
from echo_backend.config import CONFIG_DIR, DATA_DIR, Config, load_config
from echo_backend.protocol import (
    ActivityEvent,
    AssistantState,
    CalendarStatus,
    ConfirmationEvent,
    ControlCommand,
    ServerEvent,
    SpectrumEvent,
    StateEvent,
    TranscriptEvent,
)
from echo_backend.speech.stt import Transcriber
from echo_backend.speech.tts import Speaker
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
        self.gate = ConfirmationGate(self.confirmation)
        self.timers = Timers(self.alert)
        self.workbench = Workbench(config, DATA_DIR, self.publish)
        self.registry: dict[str, Entry] | None = None
        self.transcriber = Transcriber(config.speech)
        self.speaker = Speaker(config, self.publish)
        self.calendar_task: asyncio.Task[None] | None = None
        self.last_spectrum = 0.0
        self.audio_error: str | None = None

    def snapshot(self) -> StateEvent:
        return StateEvent(
            state=self.state,
            detail=self.detail,
            muted=self.muted,
            wake_threshold=self.config.wake_word.threshold,
            llm_model=self.config.agent.llm_model,
        )

    def publish(self, event: ServerEvent) -> None:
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
        self.state, self.detail = state, detail
        self.publish(self.snapshot())

    def confirmation(self, request: ConfirmationEvent) -> None:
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
        if self.gate.pending is None and self.state != AssistantState.SPEAKING:
            state = (
                AssistantState.TOOL_CALL if event.step.node == "tools" else AssistantState.THINKING
            )
            if self.state != state:
                self.transition(state)
        self.publish(event)

    async def confirm_voice(self, pcm: PCM, action_id: str) -> None:
        try:
            answer = (await self.transcriber.transcribe(pcm)).strip().casefold().rstrip(".!?")
            if answer in {"yes", "confirm", "no", "cancel"}:
                self.gate.resolve(action_id, answer in {"yes", "confirm"})
        except Exception:
            log.exception("Voice confirmation failed")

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

    async def respond(self, prompt: str) -> None:
        if self.registry is None:
            self.registry = await build_registry(
                Notes(DATA_DIR), self.timers, CONFIG_DIR / "mcp_servers.json", self.workbench
            )
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        partial: list[str] = []

        def token(value: str) -> None:
            partial.append(value)
            self.publish(TranscriptEvent(role="assistant", text="".join(partial), is_final=False))
            queue.put_nowait(value)

        async def tokens() -> AsyncIterator[str]:
            while (value := await queue.get()) is not None:
                yield value

        async with checkpoints(DATA_DIR) as saver, asyncio.TaskGroup() as tasks:
            tasks.create_task(
                self.speaker.speak(tokens(), lambda: self.transition(AssistantState.SPEAKING))
            )
            with tracing_context(enabled=False):
                answer = await run_turn(
                    prompt, self.config.agent, self.registry, saver, self.gate, self.activity, token
                )
            queue.put_nowait(None)
            self.publish(TranscriptEvent(role="assistant", text=answer))

    async def on_utterance(self, pcm: PCM | None) -> None:
        if pcm is not None:
            self.transition(AssistantState.THINKING)
            try:
                text = await self.transcriber.transcribe(pcm)
                if text:
                    self.publish(TranscriptEvent(role="user", text=text))
                    await self.respond(text)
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
                    echo = self.state == AssistantState.SPEAKING and self.speaker.matches_output(
                        frame
                    )
                    detection = self.detector.process(frame, self.state, event.rms, echo=echo)
                    if detection and detection.kind == "start":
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
                        self.transition(AssistantState.IDLE)
                    elif detection:
                        self.transition(AssistantState.THINKING)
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
                self.gate.resolve(action_id, approved)
            return
        elif command.action == "update_config":
            # Validate both fields before publishing either change.
            wake, agent = self.config.wake_word.model_copy(), self.config.agent.model_copy()
            if "wake_threshold" in command.payload:
                wake.threshold = command.payload["wake_threshold"]
            if "llm_model" in command.payload:
                agent.llm_model = command.payload["llm_model"]
            self.config.wake_word, self.config.agent = wake, agent
        elif command.action in ("trigger_listen", "interrupt"):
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
        for card in runtime.workbench.cards.events.values():
            queue.put_nowait(card)
        if runtime.gate.pending:
            queue.put_nowait(runtime.gate.pending)

        async def send() -> None:
            while True:
                event = await queue.get()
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
