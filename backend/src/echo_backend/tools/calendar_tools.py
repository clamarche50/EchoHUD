import asyncio
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import httpx
from defusedxml import ElementTree
from filelock import FileLock
from icalendar import Calendar, Event

from echo_backend import calendar_accounts
from echo_backend.calendar_display import calendar_row, calendar_time
from echo_backend.config import DATA_DIR

approved_accounts: ContextVar[tuple[calendar_accounts.Account, ...] | None] = ContextVar(
    "approved_calendar_accounts", default=None
)


def preview(
    title: str, start: str, end: str, accounts: tuple[calendar_accounts.Account, ...]
) -> str:
    begin, finish = event_times(start, end)
    target = ", ".join(a.label for a in accounts) or (
        "Configured CalDAV calendar" if os.environ.get("ECHOHUD_CALDAV_URL") else str(local_file())
    )
    return f"{title}\nFrom {calendar_time(begin)}\nUntil {calendar_time(finish)}\nAdd to {target}"


def event_times(start: str, end: str) -> tuple[datetime, datetime]:
    begin, finish = datetime.fromisoformat(start), datetime.fromisoformat(end)
    if not begin.tzinfo or not finish.tzinfo or finish <= begin:
        raise ValueError("Supply time zones and an end after the start")
    return begin, finish


def new_calendar() -> Calendar:
    calendar = Calendar()
    calendar.add("prodid", "-//EchoHUD//Calendar//EN")
    calendar.add("version", "2.0")
    return calendar


def local_file() -> Path:
    path = Path(os.environ.get("ECHOHUD_ICS_FILE", str(DATA_DIR / "calendar.ics"))).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def load_local(path: Path) -> Calendar:
    return Calendar.from_ical(path.read_bytes()) if path.exists() else new_calendar()


def append_local(event: Event) -> None:
    path = local_file()
    with FileLock(str(path) + ".lock", timeout=5):
        calendar = load_local(path)
        calendar.add_component(event)
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(calendar.to_ical())
        try:
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def client() -> httpx.AsyncClient:
    user = os.environ.get("ECHOHUD_CALDAV_USER")
    auth = (user, os.environ.get("ECHOHUD_CALDAV_PASSWORD", "")) if user else None
    return httpx.AsyncClient(auth=auth, timeout=15)


async def calendar_list() -> str:
    """Read events from connected Google/Outlook calendars, or the local ICS/CalDAV calendar."""
    linked = calendar_accounts.accounts()
    if linked:
        rows = []
        for account in linked:
            try:
                events = await calendar_accounts.request(account, {"action": "list"})
                events = "\n".join(calendar_row(row) for row in events.splitlines())
            except Exception:
                events = "Could not read this calendar."
            rows.append(f"{account.label}: {events or 'No calendar events.'}")
        return "\n".join(rows)
    calendars = await stored_calendars()
    rows = [
        f"{e.decoded('DTSTART').isoformat()} {e.get('SUMMARY', '')}"
        for cal in calendars
        for e in cal.walk("VEVENT")
        if "DTSTART" in e
    ]
    return "\n".join(calendar_row(row) for row in sorted(rows)[:100]) or "No calendar events."


async def stored_calendars() -> list[Calendar]:
    url = os.environ.get("ECHOHUD_CALDAV_URL")
    if url:
        body = (
            '<c:calendar-query xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:d="DAV:">'
            '<d:prop><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
            '<c:comp-filter name="VEVENT"/></c:comp-filter></c:filter></c:calendar-query>'
        )
        async with client() as session:
            response = await session.request(
                "REPORT",
                url,
                content=body,
                headers={"Depth": "1", "Content-Type": "application/xml"},
            )
            response.raise_for_status()
        root = ElementTree.fromstring(response.content)
        calendars = [
            Calendar.from_ical(node.text)
            for node in root.iter("{urn:ietf:params:xml:ns:caldav}calendar-data")
            if node.text
        ]
    else:
        calendars = [await asyncio.to_thread(load_local, local_file())]
    return calendars


class CalendarWriteError(Exception):
    """A declined or uncertain calendar write with a user-facing outcome."""


class UnconfirmedWrite(CalendarWriteError):
    """A provider may have completed the write without returning a receipt."""


def write_journal() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATA_DIR / "calendar-writes.db")
    db.execute(
        "CREATE TABLE IF NOT EXISTS writes (intent TEXT PRIMARY KEY, "
        "attempt TEXT UNIQUE NOT NULL, confirmed INTEGER NOT NULL)"
    )
    return db


def reconcile_write(attempt: str, present: bool) -> None:
    """Record a destination check performed by the operator before any retry."""
    with (
        closing(write_journal()) as db,
        FileLock(str(DATA_DIR / "calendar-writes.lock"), timeout=0),
        db,
    ):
        query = (
            "UPDATE writes SET confirmed=1 WHERE attempt=? AND confirmed=0"
            if present
            else "DELETE FROM writes WHERE attempt=? AND confirmed=0"
        )
        if db.execute(query, (attempt,)).rowcount != 1:
            raise ValueError("No unresolved calendar write matches that reference.")


async def linked_create(
    linked: tuple[calendar_accounts.Account, ...], title: str, begin: datetime, finish: datetime
) -> str:
    outcomes = []
    uncertain = False
    with (
        closing(write_journal()) as db,
        FileLock(str(DATA_DIR / "calendar-writes.lock"), timeout=0),
    ):
        for account in linked:
            identity = [
                account.destination or account.key,
                title,
                begin.astimezone(UTC).isoformat(),
                finish.astimezone(UTC).isoformat(),
            ]
            intent = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
            row = db.execute(
                "SELECT attempt,confirmed FROM writes WHERE intent=?", (intent,)
            ).fetchone()
            if row and row[1]:
                outcomes.append(f"Already saved to {account.label}.")
                continue
            if row:
                attempt = row[0]
            else:
                attempt = uuid4().hex
                with db:
                    db.execute("INSERT INTO writes VALUES (?,?,0)", (intent, attempt))
                payload = {
                    "action": "create",
                    "id": attempt,
                    "title": title,
                    "start": begin.isoformat(),
                    "end": finish.isoformat(),
                }
                try:
                    receipt = await calendar_accounts.request(account, payload)
                except Exception:
                    receipt = ""
                if receipt:
                    with db:
                        db.execute("UPDATE writes SET confirmed=1 WHERE intent=?", (intent,))
                    outcomes.append(f"Saved to {account.label}.")
                    continue
            uncertain = True
            outcomes.append(
                f"Save unconfirmed for {account.label}. Check that calendar. "
                f"Reconciliation reference: {attempt}."
            )
    message = f"{title}, {calendar_time(begin)}. " + " ".join(outcomes)
    if uncertain:
        raise UnconfirmedWrite(message)
    return message


async def calendar_create(title: str, start: str, end: str) -> str:
    """Create an event using ISO 8601 start and end times with explicit UTC offsets."""
    begin, finish = event_times(start, end)
    linked = calendar_accounts.accounts()
    approved = approved_accounts.get()
    if (linked or approved is not None) and approved != linked:
        raise CalendarWriteError("Calendar connections changed. Request a new approval.")
    if linked:
        return await linked_create(linked, title, begin, finish)
    uid = str(uuid4())
    event = Event()
    for key, value in (
        ("uid", uid),
        ("summary", title),
        ("dtstart", begin.astimezone(UTC)),
        ("dtend", finish.astimezone(UTC)),
        ("dtstamp", datetime.now(UTC)),
    ):
        event.add(key, value)
    url = os.environ.get("ECHOHUD_CALDAV_URL")
    if url:
        cal = new_calendar()
        cal.add_component(event)
        async with client() as session:
            response = await session.put(
                f"{url.rstrip('/')}/{uid}.ics",
                content=cal.to_ical(),
                headers={"Content-Type": "text/calendar", "If-None-Match": "*"},
            )
            response.raise_for_status()
    else:
        await asyncio.to_thread(append_local, event)
    destination = "your configured CalDAV calendar" if url else "EchoHUD's local calendar.ics file"
    local_start = calendar_time(begin)
    return f"Saved {title} for {local_start} in {destination}."
