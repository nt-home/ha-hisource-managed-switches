"""Combine the two MAC lists of the switch and find the uplink port."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

    from .models import ClientEntry, PortData

# Most client addresses kept from one MAC table scan, and most presence trackers
# registered per switch.
CLIENT_MAX_ENTRIES = 512


def tracker_unique_id(switch_mac: str | None, client_mac: str) -> str:
    """Return the unique id of a client tracker, scoped to its switch."""
    return f"{switch_mac}_{client_mac}"


def merge_clients(
    learned: tuple[ClientEntry, ...] | None,
    static: tuple[ClientEntry, ...] | None,
    own_mac: str,
) -> tuple[ClientEntry, ...] | None:
    """Return the unique clients of both tables, keyed by MAC address.

    A MAC address in both tables is one client and keeps its learned entry, which
    shows where it really is. Unknown (``None``) when either table has not been
    read yet, because a half table would show a wrong count.
    """
    if learned is None or static is None:
        return None
    merged: dict[str, ClientEntry] = {}
    for entry in (*static, *learned):
        if entry.mac != own_mac and (entry.mac not in merged or not entry.static):
            merged[entry.mac] = entry
    return tuple(merged.values())


def detect_uplink(
    learned: tuple[ClientEntry, ...] | None,
    static: tuple[ClientEntry, ...] | None,
    ports: Collection[PortData],
) -> int | None:
    """Return the port that carries the most learned addresses, if unambiguous.

    Devices behind the uplink are the ones the switch has to learn, while devices
    bound in the MAC configuration sit on the local ports; so only learned
    addresses that are not configured count, and only on ports with a link. A tie
    or an empty table gives ``None`` (unknown), never a guess.
    """
    if learned is None:
        return None
    bound = {entry.mac for entry in (static or ())}
    linked = {port.number for port in ports if port.link_up}
    counts = Counter(
        entry.port
        for entry in learned
        if not entry.static and entry.mac not in bound and entry.port in linked
    )
    top = counts.most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        return None
    return top[0][0]
