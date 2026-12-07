"""Per-connection HUD delivery with replaceable samples and bounded reliable updates."""

import asyncio
from collections import deque

from echo_backend.foreground import Generation, foreground
from echo_backend.protocol import (
    AgentStateEvent,
    AudioControlState,
    ServerEvent,
    SpectrumEvent,
    TranscriptEvent,
    WorkspaceAck,
    WorkspaceSnapshot,
)


class SlowClient(Exception):
    """A snapshot is required after reliable updates exceed the connection budget."""


class Outbox:
    def __init__(
        self, *, phases: bool, audio: bool, workspace: bool = False, capacity: int = 128
    ) -> None:
        self.phases = phases
        self.audio = audio
        self.workspace = workspace
        self.capacity = capacity
        self.pending: deque[tuple[ServerEvent, Generation | None, str]] = deque()
        self.ready = asyncio.Event()
        self.overflow = False

    def put_nowait(self, event: ServerEvent) -> None:
        if self.overflow or (isinstance(event, AgentStateEvent) and not self.phases):
            return
        if isinstance(event, AudioControlState) and not self.audio:
            return
        if isinstance(event, (WorkspaceSnapshot, WorkspaceAck)) and not self.workspace:
            return
        key = ""
        if isinstance(event, SpectrumEvent):
            key = event.source
        elif isinstance(event, AgentStateEvent) and event.state == "tool_progress":
            key = "progress-" + (event.run_id or event.tool or "")
        elif isinstance(event, TranscriptEvent):
            key = "partial-" + event.role
        if key:
            self.pending = deque(item for item in self.pending if item[2] != key)
        if isinstance(event, TranscriptEvent) and event.is_final:
            key = ""
        if len(self.pending) >= self.capacity:
            if key:
                return
            self.pending = deque(item for item in self.pending if not item[2])
            if len(self.pending) >= self.capacity:
                self.overflow = True
                self.ready.set()
                return
        self.pending.append((event, foreground.get(), key))
        self.ready.set()

    async def get(self) -> ServerEvent:
        while True:
            if self.overflow:
                raise SlowClient
            while self.pending:
                event, owner, _ = self.pending.popleft()
                if owner and owner.superseded.is_set():
                    if isinstance(event, (SpectrumEvent, AgentStateEvent, AudioControlState)):
                        continue
                    if isinstance(event, TranscriptEvent) and not event.is_final:
                        continue
                if (
                    owner
                    and owner.silent
                    and isinstance(event, SpectrumEvent)
                    and event.source == "tts"
                ):
                    continue
                return event
            self.ready.clear()
            await self.ready.wait()
