from pathlib import Path
from typing import Self
from unittest.mock import AsyncMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage

from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.config import Agent
from echo_backend.tools import reversals as reversals_module
from echo_backend.tools import system_tools
from echo_backend.tools.registry import build_registry
from echo_backend.tools.reversals import Reversals
from echo_backend.tools.system_tools import Timers
from echo_backend.tools.undo import Inverse, UndoJournal, describe, undo_request


class ScriptedModel(FakeMessagesListChatModel):
    def bind_tools(self, tools: object, **kwargs: object) -> Self:
        return self


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Undo that", True),
        ("undo", True),
        ("Please undo everything you just did.", True),
        ("Undo what you just did", True),
        ("annule ça", True),
        ("Revert the last change", True),
        ("Undo the rename", False),
        ("How do I undo a git commit?", False),
    ],
)
def test_undo_requests(prompt: str, expected: bool) -> None:
    assert undo_request(prompt) is expected


async def test_journal_reverses_last_batch_newest_first(tmp_path: Path) -> None:
    journal = UndoJournal(tmp_path / "actions.db")
    calls: list[str] = []

    async def handler(payload: dict[str, object]) -> str:
        calls.append(str(payload["n"]))
        return f"Reversed {payload['n']}"

    journal.register("test", handler)
    journal.record("a0", "old", "task", "tool", {}, Inverse("test", {"n": 0}, "Zero"))
    journal.record("a1", "new", "task", "tool", {}, Inverse("test", {"n": 1}, "One"))
    journal.record("a2", "new", "task", "tool", {}, Inverse("test", {"n": 2}, "Two"))
    journal.record("other", "x", "other-task", "tool", {}, Inverse("test", {"n": 9}, "Nine"))

    rows = journal.last_batch("task")
    assert [r.action for r in rows] == ["a1", "a2"]
    assert describe(rows) == "1. Two\n2. One"
    assert await journal.undo(rows) == ["Reversed 2", "Reversed 1"]
    assert calls == ["2", "1"]
    # The reversed batch is spent; the previous one is next.
    assert [r.action for r in journal.last_batch("task")] == ["a0"]


async def test_failed_inverse_stops_and_reports(tmp_path: Path) -> None:
    journal = UndoJournal(tmp_path / "actions.db")

    async def ok(_: dict[str, object]) -> str:
        return "ok"

    async def broken(_: dict[str, object]) -> str:
        raise ValueError("the note was already removed")

    journal.register("ok", ok)
    journal.register("broken", broken)
    journal.record("a1", "b", "t", "tool", {}, Inverse("ok", {}, "First"))
    journal.record("a2", "b", "t", "tool", {}, Inverse("broken", {}, "Delete the note"))
    lines = await journal.undo(journal.last_batch("t"))
    assert lines == [
        "Could not delete the note: the note was already removed",
        "Stopped. 1 earlier action(s) were left in place.",
    ]


def test_unregistered_inverse_is_refused(tmp_path: Path) -> None:
    journal = UndoJournal(tmp_path / "actions.db")
    with pytest.raises(ValueError, match="No undo handler"):
        journal.record("a", "b", "t", "x", {}, Inverse("missing", {}, "Nope"))


async def test_approved_clipboard_write_is_journaled_and_undone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clipboard = {"text": "previous secret-free text"}
    monkeypatch.setattr(system_tools.pyperclip, "copy", lambda v: clipboard.update(text=v))
    monkeypatch.setattr(system_tools.pyperclip, "paste", lambda: clipboard["text"])
    monkeypatch.setattr(reversals_module.pyperclip, "paste", lambda: clipboard["text"])
    notes = Notes(tmp_path)
    timers = Timers(AsyncMock())
    journal = UndoJournal(tmp_path / "actions.db")
    registry = await build_registry(
        notes,
        timers,
        tmp_path / "missing",
        reversals=Reversals(journal, notes=notes, timers=timers),
    )
    assert registry["write_clipboard"].undo is not None
    assert registry["run_script"].undo is None  # Shown as "not undoable".

    def approve(event: object) -> None:
        gate.resolve(event.action_id, True)  # type: ignore[attr-defined]

    gate = ConfirmationGate(approve)
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"name": "write_clipboard", "args": {"text": "new value"}, "id": "c1"}],
            ),
            AIMessage(content="Copied."),
        ]
    )
    async with checkpoints(tmp_path) as saver:
        await run_turn(
            "copy new value to my clipboard",
            Agent(),
            registry,
            saver,
            gate,
            lambda _: None,
            lambda _: None,
            model,
            thread_id="task-1",
            journal=journal,
            batch_id="turn-1",
        )
    assert clipboard["text"] == "new value"
    rows = journal.last_batch("task-1")
    assert [(r.batch, r.tool, r.inverse.label) for r in rows] == [
        ("turn-1", "write_clipboard", "Restore the previous clipboard")
    ]
    assert await journal.undo(rows) == ["Restored the previous clipboard."]
    assert clipboard["text"] == "previous secret-free text"
    assert journal.last_batch("task-1") == []


async def test_note_and_timer_inverses(tmp_path: Path) -> None:
    from echo_backend.foreground import action_id

    notes = Notes(tmp_path)
    timers = Timers(AsyncMock())
    journal = UndoJournal(tmp_path / "actions.db")
    rev = Reversals(journal, notes=notes, timers=timers)
    note = notes.save_note("Buy milk")
    inverse = rev.for_tool("save_note").inverse({}, None, note)  # type: ignore[union-attr]
    assert inverse == Inverse("note_delete", {"rowid": 1}, "Delete the saved note")
    assert await journal.handlers["note_delete"](inverse.payload) == "Deleted the saved note."
    assert notes.search_notes("milk") == "No matching notes."

    token = action_id.set("timer-1")
    try:
        result = await timers.set_timer(60, "Tea")
        inverse = rev.for_tool("set_timer").inverse({}, None, result)  # type: ignore[union-attr]
    finally:
        action_id.reset(token)
    assert inverse is not None and inverse.payload == {"id": "timer-1"}
    assert await journal.handlers["timer_cancel"](inverse.payload) == "Cancelled the timer."
    await timers.close()
