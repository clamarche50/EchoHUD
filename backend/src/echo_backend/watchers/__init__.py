"""Background desktop events shared by Recall, Moments and routine triggers."""

from echo_backend.watchers.bus import (
    AppStarted,
    ClockTick,
    CommandFailed,
    DesktopEvent,
    EventBus,
    FocusChanged,
    MeetingSoon,
    MonitorsChanged,
    NetworkJoined,
    PowerChanged,
    Subscription,
    UserReturned,
)
from echo_backend.watchers.sources import Sources

__all__ = [
    "AppStarted",
    "ClockTick",
    "CommandFailed",
    "DesktopEvent",
    "EventBus",
    "FocusChanged",
    "MeetingSoon",
    "MonitorsChanged",
    "NetworkJoined",
    "PowerChanged",
    "Sources",
    "Subscription",
    "UserReturned",
]
