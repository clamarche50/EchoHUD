import asyncio
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from langchain_core.messages import AIMessage

from echo_backend import calendar_accounts
from echo_backend.agent.graph import ConfirmationGate, run_turn
from echo_backend.agent.memory import Notes, checkpoints
from echo_backend.calendar_accounts import Account
from echo_backend.calendar_display import calendar_row
from echo_backend.config import Agent
from echo_backend.protocol import ConfirmationEvent
from echo_backend.tools.registry import build_registry
from echo_backend.tools.system_tools import Timers
from tests.test_agent_tools import ScriptedModel


def test_video_meeting_uses_local_wall_clock(monkeypatch):
    from datetime import date

    from echo_backend.agent import graph

    monkeypatch.setattr(graph, "get_localzone", lambda: ZoneInfo("America/Toronto"))
    prompt = "Schedule a Teams review tomorrow from 2 PM to 2:30 PM and invite sam@example.org"
    result = graph.local_meeting_range(prompt, date(2026, 12, 3))
    assert result and [t.isoformat() for t in result] == [
        "2026-12-04T14:00:00-05:00",
        "2026-12-04T14:30:00-05:00",
    ]
    assert (
        graph.local_meeting_range(prompt.replace("and invite", "UTC and invite"), date.today())
        is None
    )


@pytest.mark.parametrize(
    ("zone", "stamp", "expected"),
    [
        ("America/Toronto", "2026-12-03T19:00:00.000Z", "2:00 PM Eastern Time"),
        ("America/Los_Angeles", "2026-12-03T19:00:00.000Z", "11:00 AM Pacific Time"),
        ("America/Toronto", "2026-07-03T18:00:00Z", "2:00 PM Eastern Time"),
        ("Asia/Kathmandu", "2026-12-03T19:00:00Z", "December 4, 2026 at 12:45 AM Nepal Time"),
        ("America/Toronto", "2026-11-01T05:30:00Z", "1:30 AM Eastern Daylight Time"),
        ("America/Toronto", "2026-11-01T06:30:00Z", "1:30 AM Eastern Standard Time"),
        ("America/Vancouver", "2026-12-03", "December 3, 2026 (all day)"),
    ],
)
def test_calendar_list_display(
    monkeypatch: pytest.MonkeyPatch, zone: str, stamp: str, expected: str
) -> None:
    monkeypatch.setattr("echo_backend.calendar_display.get_localzone", lambda: ZoneInfo(zone))
    assert calendar_row(f"{stamp} Team meeting").endswith(f"{expected} Team meeting")


@pytest.mark.parametrize("decision", ["approve", "deny", "changed", "partial"])
async def test_cloud_calendar_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, decision: str
) -> None:
    monkeypatch.setattr(
        "echo_backend.calendar_display.get_localzone", lambda: ZoneInfo("America/Toronto")
    )
    monkeypatch.setattr("echo_backend.tools.calendar_tools.DATA_DIR", tmp_path)
    linked = [
        Account("google", "one", "Google Calendar: personal"),
        Account("outlook", "two", "Outlook: Work"),
    ]
    monkeypatch.setattr(calendar_accounts, "accounts", lambda: tuple(linked))
    calls = []

    async def remote(account: Account, payload: dict[str, str]) -> str:
        calls.append((account.provider, payload.copy()))
        if decision == "partial" and account.provider == "outlook":
            raise TimeoutError
        return "provider-receipt"

    monkeypatch.setattr(calendar_accounts, "request", remote)

    async def alert(message: str) -> None:
        pytest.fail(message)

    registry = await build_registry(Notes(tmp_path), Timers(alert), tmp_path / "mcp.json")
    args = {
        "title": "Dentist",
        "start": "2026-12-03T14:00:00-05:00",
        "end": "2026-12-03T15:00:00-05:00",
    }
    model = ScriptedModel(
        responses=[
            AIMessage(
                content="", tool_calls=[{"name": "calendar_create", "id": "book", "args": args}]
            )
        ]
    )
    requests: asyncio.Queue[ConfirmationEvent] = asyncio.Queue()
    gate = ConfirmationGate(requests.put_nowait)
    async with checkpoints(tmp_path) as saver:
        task = asyncio.create_task(
            run_turn(
                "Book my dentist appointment",
                Agent(),
                registry,
                saver,
                gate,
                lambda event: None,
                lambda token: None,
                model,
            )
        )
        preview = await asyncio.wait_for(requests.get(), 5)
        assert not calls and not task.done()
        for label in (
            "Dentist",
            "2026",
            "From Thursday, December 3, 2026 at 2:00 PM Eastern Time",
            "Until Thursday, December 3, 2026 at 3:00 PM Eastern Time",
            "Google Calendar: personal",
            "Outlook: Work",
        ):
            assert label in preview.summary
        if decision == "changed":
            linked.pop()
        assert gate.resolve(preview.action_id, decision != "deny")
        text = await asyncio.wait_for(task, 5)
        snapshot = await saver.aget_tuple({"configurable": {"thread_id": "desktop"}})
        assert snapshot is not None
        tool = next(
            m for m in snapshot.checkpoint["channel_values"]["messages"] if m.type == "tool"
        )
        assert tool.status == ("success" if decision == "approve" else "error")
        assert (
            tool.additional_kwargs["outcome"]
            == {
                "approve": "success",
                "partial": "uncertain",
                "deny": "denied",
                "changed": "failed",
            }[decision]
        )
    if decision in ("approve", "partial"):
        assert [p for p, _ in calls] == ["google", "outlook"]
        assert calls[0][1]["start"] == args["start"] and calls[0][1]["end"] == args["end"]
        assert "Saved to Google" in text
        assert "2:00 PM Eastern Time" in text
        assert ("unconfirmed for Outlook" if decision == "partial" else "Saved to Outlook") in text
    else:
        assert not calls
        assert ("declined" if decision == "deny" else "changed") in text


@pytest.mark.parametrize("choice,provider", [("Google Meet", "google"), ("Teams", "outlook")])
async def test_meeting_missing_platform_clarifies_before_approval(
    tmp_path, monkeypatch, choice, provider
):
    accounts = tuple(Account(p, p, p, "oauth") for p in ("google", "outlook"))
    monkeypatch.setattr(calendar_accounts, "accounts", lambda: accounts)

    async def alert(message):
        pytest.fail(message)

    registry = await build_registry(Notes(tmp_path), Timers(alert), tmp_path / "mcp.json")
    previews = []

    def decline(event):
        previews.append(event)
        asyncio.get_running_loop().call_soon(gate.resolve, event.action_id, False)

    gate = ConfirmationGate(decline)
    args = dict(title="Review", start="2027-01-04T13:00:00Z", end="2027-01-04T14:00:00Z")
    async with checkpoints(tmp_path) as saver:
        for prompt in ("Schedule a meeting", choice):
            model = ScriptedModel(
                responses=[
                    AIMessage(
                        content="",
                        tool_calls=[{"name": "calendar_create", "id": prompt, "args": args}],
                    )
                ]
            )
            result = await run_turn(
                prompt, Agent(), registry, saver, gate, lambda _: None, lambda _: None, model
            )
            if prompt != choice:
                assert not previews and "Teams, Google Meet, or in person?" in result
    assert len(previews) == 1 and previews[0].attendees == []
    assert f"Add to {provider}" in previews[0].summary


@pytest.mark.parametrize("present", [True, False])
async def test_partial_write_retry_requires_reconciliation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, present: bool
) -> None:
    from datetime import UTC, datetime, timedelta

    from echo_backend.tools import calendar_tools

    monkeypatch.setattr(calendar_tools, "DATA_DIR", tmp_path)
    destinations = (Account("google", "1", "Personal"), Account("outlook", "2", "Work"))
    calls = []

    async def remote(account: Account, payload: dict[str, str]) -> str:
        calls.append((account.label, payload["id"]))
        if len(calls) == 2:
            raise TimeoutError
        return "receipt"

    monkeypatch.setattr(calendar_accounts, "request", remote)
    start = datetime.now(UTC)
    args = destinations, "Meeting", start, start + timedelta(hours=1)
    for _ in range(2):
        with pytest.raises(calendar_tools.CalendarWriteError, match="unconfirmed for Work"):
            await calendar_tools.linked_create(*args)
    assert [label for label, _ in calls] == ["Personal", "Work"]
    calendar_tools.reconcile_write(calls[-1][1], present)
    await calendar_tools.linked_create(*args)
    assert [label for label, _ in calls] == (
        ["Personal", "Work"] if present else ["Personal", "Work", "Work"]
    )
