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


def _with_system(base: Snapshot, **values: object) -> Snapshot:
    return replace(base, system=replace(base.system, **values))


def test_feature_changes_are_device_events() -> None:
    """Loop prevention, jumbo frame and its size report on port 0."""
    base = _with_system(
        make_snapshot(), loop_prevention=True, jumbo_enabled=True, jumbo_mtu_kb=9
    )
    changed = _with_system(
        base, loop_prevention=False, jumbo_enabled=False, jumbo_mtu_kb=None
    )
    assert diff_snapshots(base, changed) == [
        PortEvent(0, "loop_prevention_disabled", "enabled", "disabled"),
        PortEvent(0, "jumbo_frame_disabled", "enabled", "disabled"),
    ]
    assert diff_snapshots(changed, base) == [
        PortEvent(0, "loop_prevention_enabled", "disabled", "enabled"),
        PortEvent(0, "jumbo_frame_enabled", "disabled", "enabled"),
    ]
    resized = _with_system(base, jumbo_mtu_kb=15)
    assert diff_snapshots(base, resized) == [
        PortEvent(0, "jumbo_mtu_changed", "9", "15")
    ]


def test_unknown_features_never_report_a_change() -> None:
    """A page that was not read yet (None) on either side fires nothing."""
    unknown = make_snapshot()
    known = _with_system(
        unknown, loop_prevention=True, jumbo_enabled=True, jumbo_mtu_kb=9
    )
    assert diff_snapshots(unknown, known) == []
    assert diff_snapshots(known, unknown) == []


def test_eee_change_is_a_port_event() -> None:
    """EEE reports per port and needs a known state on both sides."""
    on = make_snapshot(eee=(True,) * 5)
    ports = list(on.ports)
    ports[1] = replace(ports[1], eee_enabled=False)
    off = replace(on, ports=tuple(ports))
    assert diff_snapshots(on, off) == [
        PortEvent(2, "port_eee_disabled", "enabled", "disabled")
    ]
    assert diff_snapshots(off, on) == [
        PortEvent(2, "port_eee_enabled", "disabled", "enabled")
    ]
    assert diff_snapshots(make_snapshot(), on) == []
