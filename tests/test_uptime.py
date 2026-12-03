"""Tests for the online-for text."""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.ha_hisource_managed_switches.domain.uptime import (
    format_online_for,
)


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (timedelta(seconds=0), "less than a minute"),
        (timedelta(seconds=59), "less than a minute"),
        (timedelta(seconds=-30), "less than a minute"),
        (timedelta(minutes=1), "1 minute"),
        (timedelta(hours=2, minutes=30), "2 hours, 30 minutes"),
        (timedelta(days=1), "1 day"),
        (timedelta(days=7), "1 week"),
        (timedelta(days=30), "1 month"),
        (timedelta(days=365), "1 year"),
        (
            timedelta(days=365 + 60 + 7 + 3, hours=4, minutes=5, seconds=59),
            "1 year, 2 months, 1 week, 3 days, 4 hours, 5 minutes",
        ),
        (timedelta(days=730), "2 years"),
    ],
)
def test_format_online_for(elapsed: timedelta, expected: str) -> None:
    """Parts are largest first, zero parts are dropped, plurals are right."""
    assert format_online_for(elapsed) == expected
