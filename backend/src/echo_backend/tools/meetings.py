import asyncio
import html
import json
import re
import webbrowser
from datetime import datetime, timedelta
from functools import partial
from urllib.parse import urlsplit

import recurring_ical_events
from icalendar import Calendar

from echo_backend import calendar_accounts
from echo_backend.agent.memory import Notes
from echo_backend.calendar_display import calendar_time
from echo_backend.tools.calendar_tools import stored_calendars
from echo_backend.tools.cards import Cards, click


def join(url: str) -> str:
    if not webbrowser.open(url):
        raise ValueError("Could not launch the browser.")
    return "Opened the meeting link."


def next_local_meeting(cal: Calendar, now: datetime) -> tuple[datetime, str, str] | None:
    query = recurring_ical_events.of(cal)
    horizon = now + timedelta(days=366)
    start = now
    while start < horizon:
        end = min(start + timedelta(days=1), horizon)
        matches = []
        for event in query.between(start, end):
            when = event.decoded("DTSTART")
            if not isinstance(when, datetime) or event.get("STATUS") == "CANCELLED":
                continue
            local = when.astimezone()
            if now <= local < end:
                info = " ".join(
                    str(event.get(k, "")) for k in ("CONFERENCE", "URL", "LOCATION", "DESCRIPTION")
                )
                matches.append((local, str(event.get("SUMMARY", "Meeting")), info))
        if matches:
            return min(matches)
        start = end
    return None


class Meetings:
    def __init__(self, cards: Cards, notes: Notes) -> None:
        self.cards, self.notes = cards, notes

    async def prepare_meeting(self) -> str:
        """Show the next timed meeting, its join link and local notes matching its title."""
        now = datetime.now().astimezone()
        events: list[tuple[datetime, str, str]] = []
        warnings = []
        links = calendar_accounts.accounts()
        for account in links:
            try:
                data = json.loads(
                    await calendar_accounts.request(account, {"action": "next_meeting"})
                )
                if data:
                    events.append(
                        (
                            datetime.fromisoformat(data["start"]).astimezone(),
                            data["title"],
                            data["location"] + " " + data["description"],
                        )
                    )
            except Exception:
                if account.provider != "google" or account.kind != "legacy":
                    warnings.append(f"Could not check {account.label}.")
                    continue
                # Deployed CalendarApp bridges from earlier releases return timestamps and titles.
                try:
                    rows = await calendar_accounts.request(account, {"action": "list"})
                    for row in rows.splitlines():
                        stamp, _, title = row.partition(" ")
                        if "T" in stamp:
                            events.append((datetime.fromisoformat(stamp).astimezone(), title, ""))
                    warnings.append(
                        "Update the Google Apps Script deployment to include join links."
                    )
                except Exception:
                    warnings.append(f"Could not check {account.label}.")
        if not links:
            for cal in await stored_calendars():
                candidate = await asyncio.to_thread(next_local_meeting, cal, now)
                if candidate:
                    events.append(candidate)
        upcoming = sorted(e for e in events if e[0] >= now)
        if not upcoming:
            return "No upcoming timed meeting found. " + " ".join(warnings)
        start, title, info = upcoming[0]
        urls = re.findall(r"https://[^\s<>\"']+", html.unescape(info))
        # Invitations also contain mail signatures, support pages and cancellation links.
        link = next(
            (
                u.rstrip(").,")
                for u in urls
                if any(
                    (urlsplit(u).hostname or "") == h
                    or (urlsplit(u).hostname or "").endswith("." + h)
                    for h in (
                        "meet.google.com",
                        "zoom.us",
                        "teams.microsoft.com",
                        "teams.live.com",
                        "webex.com",
                        "teams.cloud.microsoft",
                        "meet.jit.si",
                        "whereby.com",
                    )
                )
            ),
            "",
        )
        matches = await asyncio.to_thread(self.notes.search_notes, title)
        body = "\n".join(filter(None, [calendar_time(start), link, matches, *warnings]))
        self.cards.show(
            title, body, {"Open meeting link": click(partial(join, link))} if link else {}
        )
        return (
            f"{title} at {calendar_time(start)}. "
            + ("A meeting link is available. " if link else "")
            + matches
            + " "
            + " ".join(warnings)
        )
