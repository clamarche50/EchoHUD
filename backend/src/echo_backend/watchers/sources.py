"""Change-driven desktop probes feeding the event bus.

Each source samples a cheap OS value only while some feature subscribes to its event type,
and publishes only when the value changes. Probes that a desktop cannot answer return None,
and the feature using them reports "not available on this desktop" instead of guessing.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import re
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import datetime, timedelta
from time import monotonic, time

import psutil

from echo_backend.watchers.bus import (
    AppStarted,
    ClockTick,
    DesktopEvent,
    EventBus,
    FocusChanged,
    MeetingSoon,
    MonitorsChanged,
    NetworkJoined,
    PowerChanged,
    UserReturned,
)

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
Meetings = Callable[[datetime], Awaitable[list[tuple[datetime, str, str]]]]


MAC_TITLE_REFRESH_SEC = 10.0
_mac_title: tuple[str, float, str] | None = None  # app, checked at (monotonic), title


def macos_foreground(max_title_age: float) -> tuple[str, str] | None:
    """Frontmost window from the Quartz window list, without starting a process.

    Without Screen Recording permission the list hides window titles. The title is then read
    through System Events (an `osascript` process), but only when the frontmost app changes
    or the cached title is older than `max_title_age`: a once-a-second AppleScript probe cost
    about 15% of a core on a macOS runner.
    """
    global _mac_title
    import Quartz

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    )
    front = next((w for w in windows or () if w.get("kCGWindowLayer") == 0), None)
    if front is None:
        return None
    app = str(front.get("kCGWindowOwnerName") or "")
    title = str(front.get("kCGWindowName") or "")
    if title:
        return app, title
    now = monotonic()
    cached = _mac_title
    if cached and cached[0] == app and now - cached[1] < max_title_age:
        return app, cached[2]
    import pywinctl

    window = pywinctl.getActiveWindow()
    title = str(window.title) if window else ""
    _mac_title = (app, now, title)
    return app, title


def foreground_window(max_title_age: float = 0.0) -> tuple[str, str] | None:
    """(application, title) of the focused window, excluding the HUD itself.

    `max_title_age` lets background sampling reuse a recent macOS title; requests that act on
    "this" ask for a fresh one.
    """
    try:
        if sys.platform == "darwin":
            found = macos_foreground(max_title_age)
            if found is None:
                return None
            app, title = found
        elif sys.platform == "win32":
            import win32gui
            import win32process

            handle = win32gui.GetForegroundWindow()
            if not handle:
                return None
            title = win32gui.GetWindowText(handle)
            pid = win32process.GetWindowThreadProcessId(handle)[1]
            app = psutil.Process(pid).name()
        else:
            import pywinctl

            window = pywinctl.getActiveWindow()
            if not window:
                return None
            title, app = str(window.title), str(window.getAppName())
    except Exception:
        return None
    if title == "EchoHUD" or "echohud" in app.casefold():
        return None
    return app[:128], title[:256]


def idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input in this session."""
    with suppress(Exception):
        if sys.platform == "win32":

            class LastInput(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LastInput()
            info.cbSize = ctypes.sizeof(info)
            windll = ctypes.windll
            if windll.user32.GetLastInputInfo(ctypes.byref(info)):
                ticks = int(windll.kernel32.GetTickCount()) & 0xFFFFFFFF
                return ((ticks - int(info.dwTime)) & 0xFFFFFFFF) / 1000
        elif sys.platform == "darwin":
            import Quartz

            return float(
                Quartz.CGEventSourceSecondsSinceLastEventType(
                    Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType
                )
            )
        elif shutil.which("xprintidle"):
            out = subprocess.run(["xprintidle"], capture_output=True, text=True, timeout=3)
            return int(out.stdout.strip()) / 1000
    return None


def wifi_network() -> str | None:
    with suppress(Exception):
        if sys.platform == "win32":
            out = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=NO_WINDOW,
            ).stdout
            match = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
            return match[1].strip() if match else None
        elif sys.platform == "darwin":
            out = subprocess.run(
                ["networksetup", "-getairportnetwork", "en0"],
                capture_output=True,
                text=True,
                timeout=5,
            ).stdout
            match = re.search(r"Network:\s*(.+)$", out, re.M)
            return match[1].strip() if match else None
        elif shutil.which("iwgetid"):
            out = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=5)
            return out.stdout.strip() or None
    return None


def monitor_count() -> int | None:
    with suppress(Exception):
        import pymonctl

        return len(pymonctl.getAllMonitors())
    return None


def process_names() -> set[str]:
    names = set()
    for process in psutil.process_iter(["name"]):
        with suppress(psutil.Error):
            if name := process.info.get("name"):
                names.add(str(name))
    return names


def background_focus() -> tuple[str, str] | None:
    return foreground_window(max_title_age=MAC_TITLE_REFRESH_SEC)


class Sources:
    """Runs every probe loop. Probes and timing are injectable for tests."""

    def __init__(
        self,
        bus: EventBus,
        *,
        meetings: Meetings | None = None,
        away_after_sec: float = 1800,
        meeting_lead_sec: float = 180,
        focus: Callable[[], tuple[str, str] | None] = background_focus,
        idle: Callable[[], float | None] = idle_seconds,
    ) -> None:
        self.bus = bus
        self.meetings = meetings
        self.away_after = away_after_sec
        self.meeting_lead = meeting_lead_sec
        self.focus_probe = focus
        self.idle_probe = idle
        self.focused: tuple[str, str] | None = None
        self.longest_idle = 0.0
        self.announced: set[tuple[str, datetime]] = set()
        self.next_meetings: list[tuple[datetime, str, str]] = []
        self.meetings_checked = 0.0

    async def run(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self.loop(FocusChanged, 1.0, self.sample_focus))
            group.create_task(self.loop(UserReturned, 5.0, self.sample_presence))
            group.create_task(self.loop(PowerChanged, 60.0, self.sample_power))
            group.create_task(self.loop(MeetingSoon, 30.0, self.sample_meetings))
            group.create_task(self.loop(AppStarted, 10.0, self.sample_apps))
            group.create_task(self.loop(MonitorsChanged, 10.0, self.sample_monitors))
            group.create_task(self.loop(NetworkJoined, 30.0, self.sample_network))
            group.create_task(self.clock())

    async def loop(
        self,
        kind: type[DesktopEvent],
        interval: float,
        sample: Callable[[], Awaitable[None]],
    ) -> None:
        while True:
            if self.bus.wants(kind):
                try:
                    await sample()
                except Exception:
                    log.debug("Desktop probe for %s failed", kind.__name__, exc_info=True)
            await asyncio.sleep(interval)

    async def sample_focus(self) -> None:
        current = await asyncio.to_thread(self.focus_probe)
        if current and current != self.focused:
            self.focused = current
            self.bus.publish(FocusChanged(app=current[0], title=current[1]))

    async def sample_presence(self) -> None:
        idle = await asyncio.to_thread(self.idle_probe)
        if idle is None:
            return
        if idle < 10 and self.longest_idle >= self.away_after:
            self.bus.publish(UserReturned(away_sec=self.longest_idle))
            self.longest_idle = 0.0
        elif idle < 10:
            self.longest_idle = 0.0
        else:
            self.longest_idle = max(self.longest_idle, idle)

    power: tuple[int | None, bool | None] | None = None

    async def sample_power(self) -> None:
        battery = await asyncio.to_thread(psutil.sensors_battery)
        if battery is None:
            return
        key = (int(battery.percent) // 5 * 5, battery.power_plugged)
        if key != self.power:
            self.power = key
            self.bus.publish(PowerChanged(percent=battery.percent, plugged=battery.power_plugged))

    async def sample_meetings(self) -> None:
        if self.meetings is None:
            return
        now = datetime.now().astimezone()
        if monotonic() - self.meetings_checked >= 300 or not self.meetings_checked:
            self.meetings_checked = monotonic()
            self.next_meetings = (await self.meetings(now))[:5]
        for start, title, info in self.next_meetings:
            if now <= start <= now + timedelta(seconds=self.meeting_lead) and (
                (title, start) not in self.announced
            ):
                from echo_backend.tools.meetings import meeting_link

                self.announced.add((title, start))
                self.bus.publish(MeetingSoon(title=title, start=start, link=meeting_link(info)))

    known_apps: set[str] | None = None

    async def sample_apps(self) -> None:
        names = await asyncio.to_thread(process_names)
        if self.known_apps is not None:
            for name in sorted(names - self.known_apps):
                self.bus.publish(AppStarted(app=name))
        self.known_apps = names

    monitors: int | None = None

    async def sample_monitors(self) -> None:
        count = await asyncio.to_thread(monitor_count)
        if count is not None and self.monitors is not None and count != self.monitors:
            self.bus.publish(MonitorsChanged(count=count))
        self.monitors = count if count is not None else self.monitors

    network: str | None = None

    async def sample_network(self) -> None:
        ssid = await asyncio.to_thread(wifi_network)
        if ssid and ssid != self.network:
            self.bus.publish(NetworkJoined(ssid=ssid))
        self.network = ssid

    async def clock(self) -> None:
        while True:
            await asyncio.sleep(60 - time() % 60 + 0.05)
            if self.bus.wants(ClockTick):
                self.bus.publish(ClockTick(local=datetime.now().astimezone()))
