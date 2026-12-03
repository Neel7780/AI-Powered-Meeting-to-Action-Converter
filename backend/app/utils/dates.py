from __future__ import annotations

import importlib.util
import re
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from datetime import time as dtime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_MISSING_TZDATA_FALLBACKS: dict[str, tzinfo] = {
    "Asia/Kolkata": timezone(timedelta(hours=5, minutes=30), name="IST"),
    "Asia/Calcutta": timezone(timedelta(hours=5, minutes=30), name="IST"),
}

_DEADLINE_CLOCK = re.compile(
    r"(?<![\d:])(?:(?P<hour>1[0-2]|0?[1-9])(?::(?P<minute>[0-5]\d))?\s*(?P<period>[ap])\.?\s*m\b\.?"
    r"|(?P<clock>(?:[01]?\d|2[0-3]):[0-5]\d)(?![\d:]))",
    re.IGNORECASE,
)


def explicit_deadline_time(phrase: str | None) -> str | None:
    """Read a single stated clock time independently of the model's normalization."""
    times = set()
    for match in _DEADLINE_CLOCK.finditer(phrase or ""):
        if match["period"]:
            hour = int(match["hour"]) % 12 + (12 if match["period"].lower() == "p" else 0)
            times.add(f"{hour:02}:{match['minute'] or '00'}")
        else:
            hour, minute = match["clock"].split(":")
            times.add(f"{int(hour):02}:{minute}")
    return next(iter(times)) if len(times) == 1 else None


def _load_zone(tz_name: str) -> tzinfo:
    key = tz_name.strip()
    try:
        return ZoneInfo(key)
    except ZoneInfoNotFoundError:
        if key in _MISSING_TZDATA_FALLBACKS and importlib.util.find_spec("tzdata") is None:
            return _MISSING_TZDATA_FALLBACKS[key]
        raise


def is_valid_timezone(tz: str) -> bool:
    """
    Validates whether the provided timezone name is recognized by zoneinfo.
    Returns True for valid timezones, False otherwise.
    Never raises an exception.
    """
    if not isinstance(tz, str) or not tz.strip():
        return False
    try:
        _load_zone(tz)
        return True
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return False


def to_utc(date: str | None, time: str | None, tz: str) -> datetime | None:
    """
    Converts a local meeting date and optional time in a given timezone to UTC datetime.
    - If date only is provided (time is None or empty), assumes end-of-day: 23:59:59 local time.
    - If time is provided, parses 'HH:MM' or 'HH:MM:SS'.
    - Bad date, time, or timezone returns None.
    - Never raises an exception.

    Example:
    >>> to_utc("2026-10-02", None, "Asia/Kolkata")
    datetime.datetime(2026, 10, 2, 18, 29, 59, tzinfo=datetime.timezone.utc)
    >>> to_utc("2026-10-02", "14:30", "Asia/Kolkata")
    datetime.datetime(2026, 10, 2, 9, 0, tzinfo=datetime.timezone.utc)
    """
    if not date or not isinstance(date, str) or not tz or not isinstance(tz, str):
        return None

    if not is_valid_timezone(tz):
        return None

    # Parse date (format YYYY-MM-DD)
    try:
        parsed_date = datetime.strptime(date.strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None

    # Parse time
    parsed_time: dtime
    if time is None or not str(time).strip():
        parsed_time = dtime(hour=23, minute=59, second=59)
    else:
        time_str = str(time).strip()
        parsed_time_val = None
        for fmt in ("%H:%M", "%H:%M:%S"):
            try:
                parsed_time_val = datetime.strptime(time_str, fmt).time()
                break
            except ValueError:
                continue
        if parsed_time_val is None:
            return None
        parsed_time = parsed_time_val

    try:
        zone = _load_zone(tz)
        local_dt = datetime.combine(parsed_date, parsed_time, tzinfo=zone)
        return local_dt.astimezone(UTC)
    except (ZoneInfoNotFoundError, ValueError, TypeError, OverflowError):
        return None
