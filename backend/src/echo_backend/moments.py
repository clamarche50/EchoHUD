"""Moments: quiet proactivity. Desktop events may produce a silent HUD card, never speech.

Each Moment declares the events it reacts to, a cooldown and how to build its card. The
engine allows at most three cards an hour in total, and every card carries "Less like this",
which doubles that Moment's cooldown (persisted). Reminders keep their own spoken alerts.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import webbrowser
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from time import time

from echo_backend.tools.cards import Cards, Choice
from echo_backend.watchers.bus import (
    CommandFailed,
    DesktopEvent,
    EventBus,
    FocusChanged,
    MeetingSoon,
    PowerChanged,
    UserReturned,
)

log = logging.getLogger(__name__)
HOURLY_LIMIT = 3


@dataclass
class MomentCard:
    title: str
    body: str
    actions: dict[str, Choice] = field(default_factory=dict)


class Moment:
    name = "moment"
    label = "Moment"
    triggers: tuple[type[DesktopEvent], ...] = ()
    cooldown = 3600.0

    def observe(self, event: DesktopEvent) -> None:
        """Track context from events that never produce a card themselves."""

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        raise NotImplementedError


class MeetingStarting(Moment):
    name, label = "meeting", "Meeting reminders"
    triggers = (MeetingSoon,)
    cooldown = 60.0

    def __init__(self, notes: Callable[[str], Awaitable[str]] | None = None) -> None:
        self.notes = notes

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        assert isinstance(event, MeetingSoon)
        minutes = max(0, round((event.start - datetime.now().astimezone()).total_seconds() / 60))
        lines = [f"Starts in {minutes} min, at {event.start:%H:%M}."]
        if self.notes:
            found = await self.notes(event.title)
            if found and found != "No matching notes.":
                lines.append("Notes:\n" + found[:800])
        actions: dict[str, Choice] = {}
        if event.link:
            link = event.link

            async def join(_: str) -> str:
                await asyncio.to_thread(webbrowser.open, link)
                return "Opened the meeting link."

            actions["Join"] = join
        return MomentCard(event.title[:120], "\n".join(lines), actions)


class ChecksFailed(Moment):
    name, label = "checks", "Failed project checks"
    triggers = (CommandFailed,)
    cooldown = 600.0

    def __init__(self, explain: Callable[[str], Awaitable[str]] | None = None) -> None:
        self.explain = explain

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        assert isinstance(event, CommandFailed)
        tail = "\n".join(event.output.strip().splitlines()[-12:])[-1200:]
        actions: dict[str, Choice] = {}
        if self.explain:
            explain, output = self.explain, tail

            async def ask(_: str) -> str:
                return await explain(
                    f"Explain this failure from `{event.command}` in {event.project}, its likely "
                    f"cause and one check to confirm it:\n{output}"
                )

            actions["Explain failure"] = ask
        return MomentCard(
            f"{event.command} failed in {event.project}", tail or "No output.", actions
        )


class WhereWasI(Moment):
    name, label = "return", "“Where was I?” after a break"
    triggers = (UserReturned,)
    cooldown = 1800.0

    def __init__(
        self,
        reminders: Callable[[], list[tuple[float, str]]] | None = None,
        next_step: Callable[[], str] | None = None,
    ) -> None:
        self.recent: deque[FocusChanged] = deque(maxlen=12)
        self.reminders = reminders
        self.next_step = next_step

    def observe(self, event: DesktopEvent) -> None:
        if isinstance(event, FocusChanged):
            self.recent.append(event)

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        assert isinstance(event, UserReturned)
        before = [e for e in self.recent if e.at <= event.at - event.away_sec + 60]
        lines = []
        windows = list(dict.fromkeys(f"{e.title} ({e.app})" for e in reversed(before)))[:3]
        if windows:
            lines.append("You were in:\n" + "\n".join(f"• {w}" for w in windows))
        if self.next_step and (step := self.next_step()):
            lines.append("Next step: " + step)
        if self.reminders and (due := self.reminders()):
            lines.append(
                "Due soon:\n"
                + "\n".join(
                    f"• {datetime.fromtimestamp(at).astimezone():%H:%M} {t}" for at, t in due[:3]
                )
            )
        if not lines:
            return None
        actions: dict[str, Choice] = {}
        last = next((e for e in reversed(before)), None)
        if last:
            from echo_backend.recall import RecallTools

            actions["Back to " + last.app[:30]] = RecallTools.focus_action(last.title)
        away = round(event.away_sec / 60)
        return MomentCard(f"Where was I? (away {away} min)", "\n".join(lines), actions)


class PlugIn(Moment):
    name, label = "battery", "Low battery before a meeting"
    triggers = (PowerChanged, MeetingSoon)
    cooldown = 3 * 3600.0

    def __init__(self, next_meeting: Callable[[], datetime | None] | None = None) -> None:
        self.next_meeting = next_meeting

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        if not isinstance(event, PowerChanged) or event.plugged or event.percent is None:
            return None
        if event.percent >= 20 or not self.next_meeting:
            return None
        start = self.next_meeting()
        now = datetime.now().astimezone()
        if start is None or not 0 <= (start - now).total_seconds() <= 3600:
            return None
        return MomentCard(
            "Plug in before your meeting",
            f"Battery at {event.percent:.0f}%. Your next meeting starts at {start:%H:%M}.",
        )


class Moments:
    def __init__(
        self,
        bus: EventBus,
        cards: Callable[[], Cards],
        moments: list[Moment],
        preferences: Path,
        *,
        clock: Callable[[], float] = time,
    ) -> None:
        self.bus, self.cards, self.moments = bus, cards, moments
        self.preferences = preferences
        self.clock = clock
        self.shown: deque[float] = deque()
        self.last: dict[str, float] = {}
        self.enabled = True
        self.scale: dict[str, float] = {}
        if preferences.is_file():
            try:
                self.scale = {
                    k: float(v) for k, v in json.loads(preferences.read_text("utf-8")).items()
                }
            except (ValueError, OSError):
                log.warning("Ignoring unreadable Moment preferences")

    def cooldown(self, moment: Moment) -> float:
        return moment.cooldown * self.scale.get(moment.name, 1.0)

    def less_like_this(self, moment: Moment) -> None:
        self.scale[moment.name] = min(self.scale.get(moment.name, 1.0) * 2, 64.0)
        self.preferences.parent.mkdir(parents=True, exist_ok=True)
        self.preferences.write_text(json.dumps(self.scale), encoding="utf-8")

    async def handle(self, event: DesktopEvent) -> str | None:
        """Show at most one card for the event. Returns the card id when one was shown."""
        for moment in self.moments:
            moment.observe(event)
        if not self.enabled:
            return None
        now = self.clock()
        while self.shown and now - self.shown[0] >= 3600:
            self.shown.popleft()
        for moment in self.moments:
            if not isinstance(event, moment.triggers):
                continue
            if len(self.shown) >= HOURLY_LIMIT:
                return None
            if now - self.last.get(moment.name, -1e12) < self.cooldown(moment):
                continue
            card = await moment.card(event)
            if card is None:
                continue
            self.last[moment.name] = now
            self.shown.append(now)

            async def less(_: str, target: Moment = moment) -> str:
                self.less_like_this(target)
                return f"I'll show {target.label.lower()} less often."

            return self.cards().show(
                card.title, card.body, {**card.actions, "Less like this": less}
            )
        return None

    async def run(self) -> None:
        kinds = tuple({k for m in self.moments for k in m.triggers} | {FocusChanged})
        async for event in self.bus.subscribe(*kinds):
            try:
                await self.handle(event)
            except Exception:
                log.exception("Moment failed for %s", type(event).__name__)


def short_command(argv: list[str]) -> str:
    return re.sub(r"\s+", " ", " ".join(argv))[:60]
