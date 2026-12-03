"""Derive port events by comparing two snapshots."""

from __future__ import annotations

from .models import SPEEDS, PortEvent, Snapshot

# Loop state code of the switch for "loop detected".
LOOP = 2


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
        if before.link_up and port.link_up and before.speed_code != port.speed_code:
            events.append(
                PortEvent(
                    port.number,
                    "port_speed_changed",
                    SPEEDS.get(before.speed_code, str(before.speed_code)),
                    SPEEDS.get(port.speed_code, str(port.speed_code)),
                )
            )
        loop_before, loop_now = before.loop_state, port.loop_state
        if loop_before is not None and loop_now is not None:
            if loop_before != LOOP and loop_now == LOOP:
                events.append(
                    PortEvent(port.number, "port_loop_detected", "ok", "loop")
                )
            elif loop_before == LOOP and loop_now != LOOP:
                events.append(PortEvent(port.number, "port_loop_cleared", "loop", "ok"))
    # Device level change (port 0), the same way ha-linksys-velop reports firmware.
    old_fw, new_fw = previous.identity.firmware, current.identity.firmware
    if old_fw and new_fw and old_fw != new_fw:
        events.append(PortEvent(0, "node_firmware_updated", old_fw, new_fw))
    return events
