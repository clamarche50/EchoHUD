"""Typed desktop events and a small in-process publish/subscribe bus.

Publishing never blocks: a slow subscriber loses its oldest events, not the publisher's time.
Sources ask `wants()` before sampling, so nothing is measured unless a feature listens.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from time import time


@dataclass(frozen=True)
class DesktopEvent:
    at: float = field(default_factory=time, kw_only=True)


@dataclass(frozen=True)
class FocusChanged(DesktopEvent):
    app: str
    title: str


@dataclass(frozen=True)
class UserReturned(DesktopEvent):
    """Input resumed after the screen was locked or the user was idle."""

    away_sec: float


@dataclass(frozen=True)
class PowerChanged(DesktopEvent):
    percent: float | None
    plugged: bool | None


@dataclass(frozen=True)
class MeetingSoon(DesktopEvent):
    title: str
    start: datetime
    link: str


@dataclass(frozen=True)
class CommandFailed(DesktopEvent):
    project: str
    command: str
    output: str


@dataclass(frozen=True)
class ClockTick(DesktopEvent):
    """Published at each local minute boundary."""

    local: datetime


@dataclass(frozen=True)
class AppStarted(DesktopEvent):
    app: str


@dataclass(frozen=True)
class MonitorsChanged(DesktopEvent):
    count: int


@dataclass(frozen=True)
class NetworkJoined(DesktopEvent):
    ssid: str


class Subscription:
    def __init__(self, bus: EventBus, kinds: tuple[type[DesktopEvent], ...], size: int) -> None:
        self.bus, self.kinds = bus, kinds
        self.queue: asyncio.Queue[DesktopEvent] = asyncio.Queue(size)

    def offer(self, event: DesktopEvent) -> None:
        if not isinstance(event, self.kinds):
            return
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(event)

    def close(self) -> None:
        if self in self.bus.subscriptions:
            self.bus.subscriptions.remove(self)

    async def __aiter__(self) -> AsyncIterator[DesktopEvent]:
        try:
            while True:
                yield await self.queue.get()
        finally:
            self.close()


class EventBus:
    def __init__(self) -> None:
        self.subscriptions: list[Subscription] = []
        self.paused = False

    def subscribe(self, *kinds: type[DesktopEvent], size: int = 64) -> Subscription:
        subscription = Subscription(self, kinds or (DesktopEvent,), size)
        self.subscriptions.append(subscription)
        return subscription

    def wants(self, kind: type[DesktopEvent]) -> bool:
        return not self.paused and any(issubclass(kind, s.kinds) for s in self.subscriptions)

    def publish(self, event: DesktopEvent) -> None:
        if self.paused:
            return
        for subscription in list(self.subscriptions):
            subscription.offer(event)
