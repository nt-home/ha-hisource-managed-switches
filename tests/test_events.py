"""Tests for domain.events.diff_snapshots."""

from __future__ import annotations

from dataclasses import replace

from custom_components.ha_hisource_smart_switches.domain.events import diff_snapshots
from custom_components.ha_hisource_smart_switches.domain.models import (
    PortEvent,
    Snapshot,
)

from .conftest import IDENTITY, make_snapshot


def test_no_change_yields_no_events() -> None:
    """Identical snapshots produce nothing."""
    assert diff_snapshots(make_snapshot(), make_snapshot()) == []


def test_link_transitions() -> None:
    """Link changes map to link_up and link_down."""
    before = make_snapshot()
    after = make_snapshot(link=(0, 1, 1, 1, 1))
    assert diff_snapshots(before, after) == [
        PortEvent(1, "link_down", "up", "down"),
        PortEvent(4, "link_up", "down", "up"),
    ]


def test_admin_transitions() -> None:
    """Admin changes map to port_enabled and port_disabled."""
    before = make_snapshot()
    after = make_snapshot(admin=(0, 1, 1, 1, 1))
    assert diff_snapshots(before, after) == [
        PortEvent(1, "port_disabled", "enabled", "disabled"),
        PortEvent(4, "port_enabled", "disabled", "enabled"),
    ]


def test_link_and_admin_on_one_port() -> None:
    """Both kinds of change on one port yield two events, link first."""
    after = make_snapshot(link=(0, 1, 1, 0, 1), admin=(0, 1, 1, 0, 1))
    assert diff_snapshots(make_snapshot(), after) == [
        PortEvent(1, "link_down", "up", "down"),
        PortEvent(1, "port_disabled", "enabled", "disabled"),
    ]


def test_new_ports_are_ignored() -> None:
    """Ports absent from the previous snapshot create no events."""
    full = make_snapshot()
    smaller = Snapshot(identity=IDENTITY, ports=full.ports[:3])
    assert diff_snapshots(smaller, full) == []
    assert diff_snapshots(full, replace(full, ports=())) == []
