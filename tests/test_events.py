"""Tests for domain.events.diff_snapshots."""

from __future__ import annotations

from dataclasses import replace

from custom_components.ha_hisource_managed_switches.domain.events import diff_snapshots
from custom_components.ha_hisource_managed_switches.domain.models import (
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


def test_speed_change_only_while_link_stays_up() -> None:
    """A speed change on a port that stays up yields port_speed_changed."""
    before = make_snapshot()
    ports = (replace(before.ports[0], speed_code=2), *before.ports[1:])
    assert diff_snapshots(before, replace(before, ports=ports)) == [
        PortEvent(1, "port_speed_changed", "1000m", "100m")
    ]
    down = (replace(before.ports[0], speed_code=2, link_up=False), *before.ports[1:])
    assert [
        e.event_type for e in diff_snapshots(before, replace(before, ports=down))
    ] == ["link_down"]


def test_loop_detected_and_cleared() -> None:
    """Loop state changes need a known state on both sides."""
    base = make_snapshot()
    looped = replace(
        base, ports=(replace(base.ports[0], loop_state=2), *base.ports[1:])
    )
    normal = replace(
        base, ports=(replace(base.ports[0], loop_state=0), *base.ports[1:])
    )
    assert diff_snapshots(base, looped) == []
    assert diff_snapshots(normal, looped) == [
        PortEvent(1, "port_loop_detected", "ok", "loop")
    ]
    assert diff_snapshots(looped, normal) == [
        PortEvent(1, "port_loop_cleared", "loop", "ok")
    ]


def test_firmware_update_is_a_device_event() -> None:
    """A changed firmware string yields node_firmware_updated on port 0."""
    before = make_snapshot()
    after = replace(before, identity=replace(before.identity, firmware="V2.0.2"))
    assert diff_snapshots(before, after) == [
        PortEvent(0, "node_firmware_updated", "V2.0.1_20250416", "V2.0.2")
    ]
    blank = replace(before, identity=replace(before.identity, firmware=""))
    assert diff_snapshots(before, blank) == []
