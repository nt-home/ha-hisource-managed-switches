"""Derive port events by comparing two snapshots."""

from __future__ import annotations

from .models import SPEEDS, ClientEntry, ClientEvent, PortEvent, Snapshot

# A client change must hold for this many refreshes before it is reported, so a
# MAC address that flaps in the table never produces a join and leave pair.
CLIENT_DEBOUNCE = 2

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
        eee_before, eee_now = before.eee_enabled, port.eee_enabled
        if eee_before is not None and eee_now is not None and eee_before != eee_now:
            events.append(
                PortEvent(
                    port.number,
                    "port_eee_enabled" if eee_now else "port_eee_disabled",
                    "enabled" if eee_before else "disabled",
                    "enabled" if eee_now else "disabled",
                )
            )
    events.extend(_diff_features(previous, current))
    # Device level change (port 0), the same way ha-linksys-velop reports firmware.
    old_fw, new_fw = previous.identity.firmware, current.identity.firmware
    if old_fw and new_fw and old_fw != new_fw:
        events.append(PortEvent(0, "node_firmware_updated", old_fw, new_fw))
    return events


def _diff_features(previous: Snapshot, current: Snapshot) -> list[PortEvent]:
    """Return device level (port 0) events for the switchable switch features.

    A value that is unknown on either side (its page was not read yet) is skipped,
    so the first read never reports a change. Changes made on the switch's own web
    UI are reported the same way as changes made from Home Assistant.
    """
    old, new = previous.system, current.system
    events: list[PortEvent] = []
    for before, now, name in (
        (old.loop_prevention, new.loop_prevention, "loop_prevention"),
        (old.jumbo_enabled, new.jumbo_enabled, "jumbo_frame"),
    ):
        if before is not None and now is not None and before != now:
            state = "enabled" if now else "disabled"
            events.append(
                PortEvent(
                    0,
                    f"{name}_{state}",
                    "enabled" if before else "disabled",
                    state,
                )
            )
    if (
        old.jumbo_mtu_kb is not None
        and new.jumbo_mtu_kb is not None
        and old.jumbo_mtu_kb != new.jumbo_mtu_kb
    ):
        events.append(
            PortEvent(
                0, "jumbo_mtu_changed", str(old.jumbo_mtu_kb), str(new.jumbo_mtu_kb)
            )
        )
    return events


class ClientTracker:
    """Turn consecutive MAC tables into debounced join and leave events.

    The first table is the baseline and fires nothing, so a reboot never replays
    every client as new. A client that moves to another port leaves the old port
    and joins the new one, like a roaming client in ha-linksys-velop.
    """

    def __init__(self) -> None:
        """Start without a baseline."""
        self._confirmed: dict[str, int] | None = None
        self._pending: dict[str, tuple[int | None, int]] = {}

    def observe(self, clients: tuple[ClientEntry, ...] | None) -> list[ClientEvent]:
        """Return the events confirmed by this table; ``None`` means unknown."""
        if clients is None:
            return []
        seen = {client.mac: client.port for client in clients}
        if self._confirmed is None:
            self._confirmed = seen
            return []
        events: list[ClientEvent] = []
        # A MAC that came and went again is not a pending change any more.
        for mac in [m for m in self._pending if m not in seen]:
            if mac not in self._confirmed:
                del self._pending[mac]
        for mac in sorted(self._confirmed.keys() | seen.keys()):
            before, now = self._confirmed.get(mac), seen.get(mac)
            if before == now:
                self._pending.pop(mac, None)
                continue
            value, count = self._pending.get(mac, (None, 0))
            count = count + 1 if count and value == now else 1
            if count < CLIENT_DEBOUNCE:
                self._pending[mac] = (now, count)
                continue
            self._pending.pop(mac, None)
            if before is not None:
                events.append(ClientEvent("client_left", mac, before))
            if now is None:
                del self._confirmed[mac]
            else:
                self._confirmed[mac] = now
                events.append(ClientEvent("client_joined", mac, now))
        return events


class UplinkTracker:
    """Confirm the uplink port and report a change once it has held.

    The first port found is the baseline and fires nothing. An unknown reading
    (``None``) keeps the confirmed port, so a quiet table never flaps. A different
    port must be seen for ``CLIENT_DEBOUNCE`` refreshes in a row to count.
    """

    def __init__(self) -> None:
        """Start without a baseline."""
        self.port: int | None = None
        self._pending: tuple[int, int] | None = None

    def observe(self, candidate: int | None) -> tuple[int, int] | None:
        """Return ``(previous, new)`` when the uplink moved, else ``None``."""
        if candidate is None or candidate == self.port:
            self._pending = None
            return None
        if self.port is None:
            self.port = candidate
            return None
        count = (
            self._pending[1] + 1
            if self._pending and self._pending[0] == candidate
            else 1
        )
        if count < CLIENT_DEBOUNCE:
            self._pending = (candidate, count)
            return None
        previous, self.port, self._pending = self.port, candidate, None
        return previous, candidate
