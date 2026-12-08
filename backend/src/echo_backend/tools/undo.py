"""Undo journal: reversible effects record an inverse, and "undo that" replays a batch backwards.

An inverse is data, never code: a handler name registered at startup plus a JSON payload.
A batch is everything one turn (or one approved plan) changed, so a compound request is
reversed as a unit. Rows expire after a day because some payloads (for example the previous
clipboard) are private and only useful shortly after the action.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import time
from typing import Any

RETENTION_SEC = 24 * 3600


@dataclass(frozen=True)
class Inverse:
    """How to reverse one effect: `kind` names a registered handler."""

    kind: str
    payload: dict[str, Any]
    label: str


@dataclass(frozen=True)
class Reversal:
    """Attached to a registry entry.

    `capture` runs before the effect (in a worker thread) to save prior state, such as the
    previous clipboard. `inverse` runs after success with the arguments, the captured state
    and the tool result, and returns the inverse to journal, or None when nothing changed.
    """

    inverse: Callable[[Mapping[str, Any], Any, str], Inverse | None]
    capture: Callable[[Mapping[str, Any]], Any] | None = None


Handler = Callable[[dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True)
class JournalRow:
    action: str
    batch: str
    tool: str
    inverse: Inverse
    created: float


UNDO_REQUEST = re.compile(
    r"(?:please\s+|can you\s+|peux-tu\s+)?"
    r"(?:undo|revert|reverse|roll back|annule|défais|defais|reviens sur)"
    r"(?:\s+(?:that|this|it|everything(?: you (?:just )?did)?|what you (?:just )?did|"
    r"the last (?:action|change|step|plan)s?|"
    r"ça|cela|tout|la dernière action|ce que tu (?:viens de faire|as fait)))?"
    r"(?:\s+please)?[.!]*",
    re.I,
)


def undo_request(prompt: str) -> bool:
    return bool(UNDO_REQUEST.fullmatch(prompt.strip()))


class UndoJournal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.handlers: dict[str, Handler] = {}
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY, batch TEXT, task TEXT, "
                "tool TEXT, args TEXT, kind TEXT, payload TEXT, label TEXT, created REAL, "
                "state TEXT DEFAULT 'done')"
            )
            db.execute("CREATE INDEX IF NOT EXISTS actions_batch ON actions(task, created)")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def register(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    def record(
        self,
        action: str,
        batch: str,
        task: str,
        tool: str,
        args: Mapping[str, Any],
        inverse: Inverse,
    ) -> None:
        if inverse.kind not in self.handlers:
            raise ValueError(f"No undo handler registered for {inverse.kind}")
        with self.connect() as db:
            db.execute("DELETE FROM actions WHERE created<?", (time() - RETENTION_SEC,))
            # Replay of the same approved call keeps its first inverse.
            db.execute(
                "INSERT OR IGNORE INTO actions(id,batch,task,tool,args,kind,payload,label,created)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    action,
                    batch,
                    task,
                    tool,
                    json.dumps(dict(args), default=str)[:4000],
                    inverse.kind,
                    json.dumps(inverse.payload),
                    inverse.label,
                    time(),
                ),
            )

    def last_batch(self, task: str) -> list[JournalRow]:
        with self.connect() as db:
            latest = db.execute(
                "SELECT batch FROM actions WHERE task=? AND state='done' AND created>=? "
                "ORDER BY created DESC, rowid DESC LIMIT 1",
                (task, time() - RETENTION_SEC),
            ).fetchone()
            if not latest:
                return []
            rows = db.execute(
                "SELECT id,batch,tool,kind,payload,label,created FROM actions "
                "WHERE batch=? AND task=? AND state='done' ORDER BY created, rowid",
                (latest[0], task),
            ).fetchall()
        return [
            JournalRow(r[0], r[1], r[2], Inverse(r[3], json.loads(r[4]), r[5]), r[6]) for r in rows
        ]

    def mark(self, action: str, state: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE actions SET state=? WHERE id=?", (state, action))

    async def undo(self, rows: list[JournalRow]) -> list[str]:
        """Reverse newest first. A failed inverse stops the rest so state stays explainable."""
        lines: list[str] = []
        ordered = list(reversed(rows))
        for index, row in enumerate(ordered):
            handler = self.handlers.get(row.inverse.kind)
            try:
                if handler is None:
                    raise ValueError("this action can no longer be reversed")
                detail = await handler(row.inverse.payload)
            except Exception as exc:
                await asyncio.to_thread(self.mark, row.action, "failed")
                label = row.inverse.label
                lines.append(
                    f"Could not {label[:1].lower()}{label[1:]}: "
                    f"{str(exc)[:200] or type(exc).__name__}"
                )
                if left := len(ordered) - index - 1:
                    lines.append(f"Stopped. {left} earlier action(s) were left in place.")
                break
            await asyncio.to_thread(self.mark, row.action, "undone")
            lines.append(detail or row.inverse.label)
        return lines

    def forget_all(self) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM actions")


def describe(rows: list[JournalRow]) -> str:
    return "\n".join(f"{i}. {row.inverse.label}" for i, row in enumerate(reversed(rows), 1))
