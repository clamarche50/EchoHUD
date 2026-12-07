"""Ownership of one foreground response, shared with its async and worker-thread adapters."""

from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event
from uuid import uuid4


class Superseded(ValueError):
    """The user took the floor or held the proposed effect."""


@dataclass(eq=False)
class Generation:
    task_id: str
    turn_id: str = field(default_factory=lambda: uuid4().hex)
    generation_id: str = field(default_factory=lambda: uuid4().hex)
    superseded: Event = field(default_factory=Event)
    held: Event = field(default_factory=Event)
    language: str = ""
    silent: bool = False
    dispatched: int = 0
    returned: int = 0

    def revoke(self) -> None:
        self.silent = True
        self.held.set()
        self.superseded.set()

    def cancellation_detail(self) -> str:
        if self.dispatched > self.returned:
            return "Task cancelled. An operation was in progress. Its outcome is unknown."
        if self.returned:
            return "Remaining work cancelled. Earlier operations may already have taken effect."
        return "Task cancelled before tool execution."


action_id: ContextVar[str] = ContextVar("action_id", default="")
foreground: ContextVar[Generation | None] = ContextVar("foreground", default=None)


def check_effect() -> None:
    owner = foreground.get()
    if owner and (owner.superseded.is_set() or owner.held.is_set()):
        raise Superseded("Operation held. Give a fresh instruction to continue.")
