from datetime import datetime, timedelta

from echo_backend.watchers import (
    EventBus,
    FocusChanged,
    MeetingSoon,
    PowerChanged,
    Sources,
    UserReturned,
)


def test_bus_filters_by_type_and_drops_oldest() -> None:
    bus = EventBus()
    assert not bus.wants(FocusChanged)
    focus = bus.subscribe(FocusChanged, size=2)
    assert bus.wants(FocusChanged) and not bus.wants(PowerChanged)
    for index in range(3):
        bus.publish(FocusChanged(app="code.exe", title=str(index)))
    bus.publish(PowerChanged(percent=50, plugged=True))
    titles = []
    while not focus.queue.empty():
        event = focus.queue.get_nowait()
        assert isinstance(event, FocusChanged)
        titles.append(event.title)
    assert titles == ["1", "2"]
    focus.close()
    assert not bus.wants(FocusChanged)


def test_paused_bus_publishes_nothing() -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    bus.paused = True
    assert not bus.wants(FocusChanged)
    bus.publish(FocusChanged(app="a", title="b"))
    assert subscription.queue.empty()


async def test_focus_publishes_only_on_change() -> None:
    bus = EventBus()
    subscription = bus.subscribe(FocusChanged)
    windows = iter([("code", "a.py"), ("code", "a.py"), None, ("chrome", "Docs")])
    sources = Sources(bus, focus=lambda: next(windows))
    for _ in range(4):
        await sources.sample_focus()
    events = [subscription.queue.get_nowait() for _ in range(subscription.queue.qsize())]
    assert [(e.app, e.title) for e in events] == [("code", "a.py"), ("chrome", "Docs")]


async def test_return_after_long_idle() -> None:
    bus = EventBus()
    subscription = bus.subscribe(UserReturned)
    readings = iter([5.0, 900.0, 2400.0, 2.0, 3.0, 30.0, 1.0])
    sources = Sources(bus, idle=lambda: next(readings), away_after_sec=1800)
    for _ in range(7):
        await sources.sample_presence()
    events = [subscription.queue.get_nowait() for _ in range(subscription.queue.qsize())]
    assert len(events) == 1
    assert isinstance(events[0], UserReturned) and events[0].away_sec == 2400.0


async def test_meeting_soon_is_announced_once() -> None:
    bus = EventBus()
    subscription = bus.subscribe(MeetingSoon)
    now = datetime.now().astimezone()

    async def meetings(_: datetime) -> list[tuple[datetime, str, str]]:
        return [
            (now + timedelta(minutes=2), "Design review", "https://meet.google.com/abc-defg-hij"),
            (now + timedelta(hours=2), "Later", ""),
        ]

    sources = Sources(bus, meetings=meetings)
    await sources.sample_meetings()
    await sources.sample_meetings()
    events = [subscription.queue.get_nowait() for _ in range(subscription.queue.qsize())]
    assert len(events) == 1
    assert isinstance(events[0], MeetingSoon)
    assert events[0].title == "Design review"
    assert events[0].link == "https://meet.google.com/abc-defg-hij"
