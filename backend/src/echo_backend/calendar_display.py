"""Render appointment times in the computer's local time zone."""

from datetime import date, datetime
from zoneinfo import ZoneInfoNotFoundError

from babel.dates import format_datetime, get_timezone_name
from tzlocal import get_localzone


def calendar_time(value: date) -> str:
    if not isinstance(value, datetime):
        return f"{value:%A, %B} {value.day}, {value.year} (all day)"
    try:
        local = value.astimezone(get_localzone())
    except ZoneInfoNotFoundError:
        local = value.astimezone()
    if local.tzname() in {"UTC", "GMT"} or getattr(local.tzinfo, "key", "").startswith("Etc/"):
        name = f"UTC{local.isoformat()[-6:]}" if local.utcoffset() else "UTC"
    elif local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
        # Distinguish the two occurrences of the same wall time when clocks fall back.
        name = get_timezone_name(local, locale="en_US")
    else:
        name = get_timezone_name(local.tzinfo, locale="en_US")
    when = format_datetime(local, "EEEE, MMMM d, y 'at' h:mm a", locale="en_US")
    return f"{when} {name}"


def calendar_row(row: str) -> str:
    stamp, space, title = row.partition(" ")
    if not space:
        return row
    try:
        value = datetime.fromisoformat(stamp) if "T" in stamp else date.fromisoformat(stamp)
    except ValueError:
        return row
    return f"{calendar_time(value)} {title}"
