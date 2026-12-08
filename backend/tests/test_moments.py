from datetime import datetime, timedelta
from pathlib import Path

from echo_backend.moments import (
    ChecksFailed,
    MeetingStarting,
    Moment,
    MomentCard,
    Moments,
    PlugIn,
    WhereWasI,
)
from echo_backend.protocol import CardEvent
from echo_backend.tools.cards import Cards
from echo_backend.watchers import (
    CommandFailed,
    DesktopEvent,
    EventBus,
    FocusChanged,
    MeetingSoon,
    PowerChanged,
    UserReturned,
)


class Always(Moment):
    name, label = "always", "Test cards"
    triggers = (PowerChanged,)
    cooldown = 0.0

    async def card(self, event: DesktopEvent) -> MomentCard | None:
        return MomentCard("Hello", "body")


def engine(
    tmp_path: Path, moments: list[Moment], clock: list[float]
) -> tuple[Moments, list[CardEvent]]:
    shown: list[CardEvent] = []
    cards = Cards(shown.append)
    return Moments(
        EventBus(), lambda: cards, moments, tmp_path / "moments.json", clock=lambda: clock[0]
    ), shown


async def test_hourly_cap_and_less_like_this(tmp_path: Path) -> None:
    clock = [10_000.0]
    moments, shown = engine(tmp_path, [Always()], clock)
    for _ in range(5):
        await moments.handle(PowerChanged(percent=50, plugged=True))
    assert len(shown) == 3  # At most three cards an hour.
    clock[0] += 3601
    key = await moments.handle(PowerChanged(percent=50, plugged=True))
    assert key is not None and shown[-1].choices == ["Less like this", "Cancel"]
    reply = await moments.cards().choose(key, "Less like this", "")
    assert reply == "I'll show test cards less often."
    assert Moments(EventBus(), moments.cards, [Always()], tmp_path / "moments.json").scale == {
        "always": 2.0
    }


async def test_cooldown_and_disable(tmp_path: Path) -> None:
    clock = [0.0]

    class Slow(Always):
        cooldown = 600.0

    moments, shown = engine(tmp_path, [Slow()], clock)
    await moments.handle(PowerChanged(percent=1, plugged=True))
    await moments.handle(PowerChanged(percent=1, plugged=True))
    assert len(shown) == 1
    clock[0] = 601
    moments.enabled = False
    await moments.handle(PowerChanged(percent=1, plugged=True))
    assert len(shown) == 1


async def test_meeting_card_has_join_and_notes(tmp_path: Path) -> None:
    async def notes(title: str) -> str:
        return f"Agenda for {title}"

    moments, shown = engine(tmp_path, [MeetingStarting(notes)], [0.0])
    start = datetime.now().astimezone() + timedelta(minutes=3)
    await moments.handle(
        MeetingSoon(title="Design review", start=start, link="https://zoom.us/j/1")
    )
    assert shown[0].title == "Design review"
    assert "Agenda for Design review" in shown[0].body
    assert shown[0].choices[:2] == ["Join", "Less like this"]


async def test_failed_checks_offer_an_explanation(tmp_path: Path) -> None:
    asked: list[str] = []

    async def explain(prompt: str) -> str:
        asked.append(prompt)
        return "The import path changed."

    moments, shown = engine(tmp_path, [ChecksFailed(explain)], [0.0])
    key = await moments.handle(
        CommandFailed(project="Website", command="npm test", output="ok\nFAIL src/a.test.ts")
    )
    assert key and shown[0].title == "npm test failed in Website"
    assert await moments.cards().choose(key, "Explain failure", "") == "The import path changed."
    assert "FAIL src/a.test.ts" in asked[0]


async def test_where_was_i_after_a_break(tmp_path: Path) -> None:
    where = WhereWasI(reminders=lambda: [(1_900_000_000.0, "Send the invoice")])
    moments, shown = engine(tmp_path, [where], [0.0])
    await moments.handle(FocusChanged(app="Code.exe", title="graph.py", at=1000))
    await moments.handle(FocusChanged(app="chrome.exe", title="PR #42", at=1100))
    await moments.handle(UserReturned(away_sec=2400, at=3600))
    assert shown[0].title == "Where was I? (away 40 min)"
    assert "PR #42 (chrome.exe)" in shown[0].body and "Send the invoice" in shown[0].body
    assert shown[0].choices[0] == "Back to chrome.exe"


async def test_plug_in_only_before_a_meeting(tmp_path: Path) -> None:
    soon = datetime.now().astimezone() + timedelta(minutes=40)
    moments, shown = engine(tmp_path, [PlugIn(lambda: soon)], [0.0])
    await moments.handle(PowerChanged(percent=50, plugged=False))
    await moments.handle(PowerChanged(percent=15, plugged=True))
    assert shown == []
    await moments.handle(PowerChanged(percent=15, plugged=False))
    assert shown[0].title == "Plug in before your meeting"
