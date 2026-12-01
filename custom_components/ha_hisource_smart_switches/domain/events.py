"""Derive port events by comparing two snapshots."""

from __future__ import annotations

from .models import PortEvent, Snapshot


def diff_snapshots(previous: Snapshot, current: Snapshot) -> list[PortEvent]:
    """Return the events that explain how ``current`` differs from ``previous``."""
    events: list[PortEvent] = []
    for port in current.ports:
        before = previous.port(port.number)
        if before is None:
            continue
        if before.link_up != port.link_up:
            events.append(
                PortEvent(
                    port.number,
                    "link_up" if port.link_up else "link_down",
                    "up" if before.link_up else "down",
                    "up" if port.link_up else "down",
                )
            )
        if before.admin_enabled != port.admin_enabled:
            events.append(
                PortEvent(
                    port.number,
                    "port_enabled" if port.admin_enabled else "port_disabled",
                    "enabled" if before.admin_enabled else "disabled",
                    "enabled" if port.admin_enabled else "disabled",
                )
            )
    return events
