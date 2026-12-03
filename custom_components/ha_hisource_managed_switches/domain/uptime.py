"""Format how long a switch has been online."""

from __future__ import annotations

from datetime import timedelta

# Calendar-free units, longest first: a year is 365 days and a month 30 days.
_UNITS: tuple[tuple[str, int], ...] = (
    ("year", 365 * 24 * 3600),
    ("month", 30 * 24 * 3600),
    ("week", 7 * 24 * 3600),
    ("day", 24 * 3600),
    ("hour", 3600),
    ("minute", 60),
)


def format_online_for(elapsed: timedelta) -> str:
    """Return ``elapsed`` as years, months, weeks, days, hours and minutes.

    Zero parts are left out, for example ``1 week, 2 days, 3 hours, 5 minutes``;
    anything under one minute reads ``less than a minute``.
    """
    seconds = max(int(elapsed.total_seconds()), 0)
    parts: list[str] = []
    for name, size in _UNITS:
        amount, seconds = divmod(seconds, size)
        if amount:
            parts.append(f"{amount} {name}{'' if amount == 1 else 's'}")
    return ", ".join(parts) or "less than a minute"
