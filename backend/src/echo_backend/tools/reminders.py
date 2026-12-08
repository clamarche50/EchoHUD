import asyncio
import sqlite3
from collections.abc import Callable, Coroutine
from contextlib import closing
from datetime import datetime
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from echo_backend.calendar_display import calendar_time
from echo_backend.foreground import action_id, check_effect
from echo_backend.tools.cards import Cards


class Reminders:
    def __init__(self, directory: Path, cards: Cards) -> None:
        self.path = directory / "reminders.db"
        self.cards = cards
        self.presentations: dict[str, str] = {}
        directory.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS reminders (id TEXT PRIMARY KEY, due REAL, title TEXT)"
            )

    async def set_reminder(self, title: str, when: str) -> str:
        """Save a persistent reminder at an ISO 8601 date/time with explicit UTC offset."""
        due = datetime.fromisoformat(when)
        if not title.strip() or due.tzinfo is None or due.timestamp() <= time():
            return "Choose a reminder title and a future local date and time with a timezone."
        with closing(sqlite3.connect(self.path)) as db, db:
            check_effect()
            db.execute(
                "INSERT OR IGNORE INTO reminders VALUES (?,?,?)",
                (action_id.get() or uuid4().hex, due.timestamp(), title),
            )
        return f"Reminder saved for {calendar_time(due)}: {title}"

    def delete(self, key: str) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            check_effect()
            removed = db.execute("DELETE FROM reminders WHERE id=?", (key,)).rowcount > 0
        if card := self.presentations.pop(key, None):
            self.cards.dismiss(card)
        return removed

    def due_within(self, seconds: float) -> list[tuple[float, str]]:
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT due,title FROM reminders WHERE due<=? ORDER BY due", (time() + seconds,)
            ).fetchall()

    async def list_reminders(self) -> str:
        """List pending reminders, including snoozed and overdue items."""
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT due,title FROM reminders ORDER BY due").fetchall()
        return (
            "\n".join(
                f"{calendar_time(datetime.fromtimestamp(due).astimezone())} {title}"
                for due, title in rows
            )
            or "No pending reminders."
        )

    def present(self, key: str, due: float, title: str) -> None:
        async def done(_: str) -> str:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("DELETE FROM reminders WHERE id=?", (key,))
            self.presentations.pop(key, None)
            return "Reminder completed."

        async def snooze(_: str) -> str:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE reminders SET due=? WHERE id=?", (time() + 600, key))
            self.presentations.pop(key, None)
            return "Reminder snoozed for ten minutes."

        self.presentations[key] = self.cards.show(
            "Reminder",
            f"{title}\n{calendar_time(datetime.fromtimestamp(due).astimezone())}",
            {"Done": done, "Snooze 10 min": snooze},
            dismiss=False,
        )

    def deliver_due(self) -> list[tuple[str, str]]:
        new = []
        with closing(sqlite3.connect(self.path)) as db:
            for key, due, title in db.execute(
                "SELECT id,due,title FROM reminders WHERE due<=? ORDER BY due", (time(),)
            ):
                if len(self.cards.events) >= 60:
                    break
                if self.presentations.get(key) in self.cards.events:
                    continue
                self.present(key, due, title)
                new.append((self.presentations[key], title))
        return new

    async def watch(self, announce: Callable[[str, str], Coroutine[Any, Any, None]]) -> None:
        async with asyncio.TaskGroup() as group:
            while True:
                for key, title in self.deliver_due():
                    group.create_task(announce(key, title))
                await asyncio.sleep(2)
