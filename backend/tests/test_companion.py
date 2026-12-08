import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from echo_backend import main
from echo_backend.companion import APPROVALS, DENIALS, Companion, spoken_answer
from echo_backend.config import Config
from echo_backend.protocol import AssistantState, PrivacyStatus
from echo_backend.tools.cards import Cards
from echo_backend.tools.undo import Inverse


class FakeLock:
    def __init__(self, enrolled: bool = False, accept: bool = True) -> None:
        self.vector = np.ones(4, dtype=np.float32) if enrolled else None
        self.accept = accept
        self.encoder = Mock()
        self.verified: list[float] = []

    def owner(self) -> Any:
        return self.vector

    def verify(self, pcm: Any, threshold: float) -> tuple[bool, float]:
        self.verified.append(threshold)
        return self.accept, 0.6 if self.accept else 0.2

    def forget(self) -> None:
        self.vector = None

    def enrol(self, enrollment: Any) -> None:
        self.vector = enrollment.voice_print()


def companion(tmp_path: Path, lock: FakeLock | None = None) -> tuple[Companion, Cards, list[Any]]:
    shown: list[Any] = []
    cards = Cards(shown.append)
    statuses: list[Any] = []
    made = Companion(
        Config(),
        lambda: cards,
        statuses.append,
        data=tmp_path / "data",
        config_dir=tmp_path / "config",
        lock=lock or FakeLock(),  # type: ignore[arg-type]
    )
    return made, cards, statuses


def test_spoken_answers() -> None:
    assert spoken_answer("Yes, confirm.") in APPROVALS
    assert spoken_answer(" Oui, je confirme ! ") in APPROVALS
    assert spoken_answer("No.") in DENIALS
    assert spoken_answer("yes I think so") not in APPROVALS


async def test_privacy_switches_persist_and_drive_background_loops(tmp_path: Path) -> None:
    made, _, _ = companion(tmp_path)
    assert made.follow_up_sec == Config().voice.follow_up_sec
    assert await made.change({"recall": True, "recall_days": 3}) == "Saved."
    assert made.recall is not None and made.recall.retention_days == 3
    assert "recall" in made.loops and not made.loops["recall"].done()
    with pytest.raises(ValueError, match="Record your voice"):
        await made.change({"owner_lock": True})
    with pytest.raises(ValueError):
        await made.change({"recall_days": 90})
    assert await made.change({"paused": True}) == "Paused."
    await asyncio.sleep(0)
    assert made.bus.paused and made.follow_up_sec == 0
    assert made.loops["recall"].cancelled() or made.loops["recall"].done()
    stored = json.loads((tmp_path / "data" / "privacy.json").read_text("utf-8"))
    assert stored["recall"] and stored["paused"] and stored["recall_days"] == 3
    again, _, _ = companion(tmp_path)
    assert again.settings.paused and again.settings.recall_days == 3
    for task in made.loops.values():
        task.cancel()


async def test_memory_commands_and_suggestion_card(tmp_path: Path) -> None:
    made, cards, statuses = companion(tmp_path)
    reply = await made.memory_command("Remember that the staging server is blue-7")
    assert reply == "I'll remember that the staging server is blue-7."
    assert [f.text for f in made.facts.facts()] == ["the staging server is blue-7"]
    assert isinstance(statuses[-1], PrivacyStatus) and statuses[-1].facts
    assert "blue-7" in (await made.memory_command("What do you remember about me?") or "")
    assert await made.memory_command("Open Chrome") is None
    forgotten = await made.memory_command("Forget that the staging server is blue-7")
    assert forgotten == "Forgotten: the staging server is blue-7."
    assert made.facts.facts() == []

    await made.offer_fact("Dana is my manager. Draft her a short note.")
    (key,) = [k for k, e in cards.events.items() if e.title == "Remember this?"]
    assert cards.events[key].body == "Dana is my manager"
    assert await cards.choose(key, "Remember", "Dana is my manager") == (
        "Remembered: Dana is my manager"
    )
    await made.offer_fact("Dana is my manager.")  # Already known: no second card.
    assert [e.title for e in cards.events.values()].count("Remember this?") == 0


async def test_undo_asks_then_reverses_the_last_batch(tmp_path: Path) -> None:
    made, _, _ = companion(tmp_path)
    reversed_: list[str] = []

    async def restore(payload: dict[str, Any]) -> str:
        reversed_.append(payload["value"])
        return f"Restored {payload['value']}."

    made.journal.register("clipboard", restore)
    made.journal.record(
        "a1", "b1", "task", "write_clipboard", {}, Inverse("clipboard", {"value": "x"}, "Restore")
    )
    asked: list[str] = []

    async def decline(summary: str) -> bool:
        asked.append(summary)
        return False

    assert await made.undo("task", decline) == "Nothing was undone."
    assert asked == ["Undo the last request:\n1. Restore"] and reversed_ == []
    assert await made.undo("task", AsyncMock(return_value=True)) == "Restored x."
    assert await made.undo("task", decline) == (
        "There is nothing I can undo from the last 24 hours in this task."
    )


async def test_routine_is_drafted_from_history_and_saved_from_the_card(tmp_path: Path) -> None:
    made, cards, _ = companion(tmp_path)
    history: list[BaseMessage] = [
        HumanMessage(content="open the Website project"),
        AIMessage(
            content="",
            tool_calls=[
                {"name": "project_task", "args": {"action": "restore", "project": "Website"},
                 "id": "c1"}  # fmt: skip
            ],
        ),
        ToolMessage(content="ok", tool_call_id="c1", additional_kwargs={"outcome": "success"}),
        AIMessage(content="Done."),
    ]
    reply = await made.routine_command(
        "Save that as Start my day", AsyncMock(return_value=history), {"project_task"}
    )
    assert reply and "Save routine" in reply
    (key,) = cards.events
    text = cards.events[key].body.replace("When: ", "When: time 08:30")
    assert await cards.choose(key, "Save routine", text.replace("project_task", "gone")) == (
        "Not saved: these tools are unavailable: gone"
    )
    (key,) = cards.events
    saved = await cards.choose(key, "Save routine", text)
    assert saved.startswith("Saved. Say “Start my day”")
    assert made.routines.match_phrase("start my day") is not None
    assert "routines" in made.loops  # A time trigger starts the trigger watcher.
    assert await made.routine_command(
        "Delete the routine Start my day", AsyncMock(), {"project_task"}
    ) == "Deleted the routine “Start my day”."
    await asyncio.sleep(0)
    assert made.loops["routines"].done()


async def test_enrolment_collects_speech_until_complete(tmp_path: Path) -> None:
    lock = FakeLock()
    lock.encoder.embed.side_effect = lambda pcm: np.ones(4, dtype=np.float32) / 2
    made, _, statuses = companion(tmp_path, lock)
    made.start_enrolment()
    assert statuses[-1].enrolling and "quick brown fox" in statuses[-1].enrolment_script
    speech = np.zeros(16000 * 7, dtype=np.float32)
    assert await made.enrol(speech) and await made.enrol(speech)
    assert not await made.enrol(speech)
    assert made.enrollment is None and lock.owner() is not None
    assert statuses[-1].enrolled and not statuses[-1].enrolling
    assert await made.change({"owner_lock": True}) == "Saved."
    assert made.lock_active
    await made.forget_voice()
    assert not made.lock_active and not made.settings.owner_lock


def runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lock: FakeLock) -> main.Runtime:
    monkeypatch.setattr(main, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(main, "CONFIG_DIR", tmp_path / "config")
    rt = main.Runtime(Config())
    rt.companion.lock = lock  # type: ignore[assignment]
    return rt


async def test_voice_lock_rejects_other_voices_but_anyone_can_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = FakeLock(enrolled=True, accept=False)
    rt = runtime(tmp_path, monkeypatch, lock)
    rt.companion.settings.owner_lock = True
    sent: list[Any] = []
    rt.gate.notify = lambda event: (sent.append(event), rt.confirmation(event))  # type: ignore[assignment,func-returns-value]
    answer = asyncio.create_task(rt.gate.ask("save_note", {"text": "x"}))
    await asyncio.sleep(0)
    assert rt.gate.pending is not None and sent[0].voice_lock
    action = rt.gate.pending.action_id
    pcm = np.zeros(16000, dtype=np.float32)
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(return_value="Yes, confirm."))
    await rt.confirm_voice(pcm, action)
    assert not answer.done() and lock.verified == [Config().voice.owner_threshold]
    assert any(e.title == "Voice not recognized" for e in rt.workbench.cards.events.values())
    lock.accept = True
    await rt.confirm_voice(pcm, action)
    assert await answer is True

    lock.accept = False
    answer = asyncio.create_task(rt.gate.ask("save_note", {"text": "y"}))
    await asyncio.sleep(0)
    assert rt.gate.pending is not None
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(return_value="Cancel."))
    await rt.confirm_voice(pcm, rt.gate.pending.action_id)
    assert await answer is False


async def test_follow_up_listens_only_after_a_spoken_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rt = runtime(tmp_path, monkeypatch, FakeLock())
    rt.detector = Mock()
    monkeypatch.setattr(rt.transcriber, "transcribe", AsyncMock(return_value="What time is it?"))
    monkeypatch.setattr(rt.workbench.documents, "preferences", lambda _: [])

    async def reply(text: str, **_: Any) -> None:
        rt.replied = True

    monkeypatch.setattr(rt, "respond", reply)
    await rt.on_utterance(np.ones(1600, dtype=np.float32))
    rt.detector.listen_without_wake.assert_called_once_with(Config().voice.follow_up_sec)
    assert rt.state == AssistantState.LISTENING and rt.follow_up

    rt.detector.reset_mock()
    await rt.companion.change({"follow_up": False})
    await rt.on_utterance(np.ones(1600, dtype=np.float32))
    rt.detector.listen_without_wake.assert_not_called()
    assert rt.state == AssistantState.IDLE and not rt.follow_up


def test_privacy_and_memory_over_the_websocket(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)

    async def silent_device(_: main.Runtime) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(main.Runtime, "capture", silent_device)
    monkeypatch.setattr("echo_backend.companion.OwnerLock", FakeLock)
    with (
        TestClient(main.create_app(Config())) as client,
        client.websocket_connect("/ws", headers={"Origin": "tauri://localhost"}) as ws,
    ):
        assert ws.receive_json()["type"] == "state"

        def control(action: str, **payload: Any) -> dict[str, Any]:
            ws.send_json({"type": "control", "action": action, "payload": payload})
            while (event := ws.receive_json())["type"] != "privacy":
                pass
            return event

        assert control("privacy", operation="status")["recall"] is False
        added = control("memory", operation="add", text="My desk is in room 4B")
        (fact,) = added["facts"]
        assert fact["text"] == "My desk is in room 4B"
        edited = control("memory", operation="edit", fact_id=fact["fact_id"], text="Room 5C")
        assert [f["text"] for f in edited["facts"]] == ["Room 5C"]
        paused = control("privacy", operation="set", paused=True)
        assert paused["paused"] and paused["detail"] == "Paused."
        refused = control("privacy", operation="set", owner_lock=True)
        assert not refused["owner_lock"] and "Record your voice" in refused["detail"]
        assert control("privacy", operation="set", recall_days=99)["detail"] == (
            "Check the value and try again."
        )
        assert control("voice_enrollment", operation="start")["detail"] == (
            "Turn on the microphone to record your voice."
        )
        wiped = control("privacy", operation="delete_all")
        assert wiped["facts"] == [] and wiped["detail"].startswith("Deleted")
    assert json.loads((tmp_path / "privacy.json").read_text("utf-8"))["paused"] is True
