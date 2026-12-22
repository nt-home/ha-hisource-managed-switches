"""Presence trackers for the clients the switch has learned (opt-in)."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from homeassistant.components.device_tracker import ScannerEntity, SourceType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_CONSIDER_HOME, OPT_CONSIDER_HOME, OPT_TRACK_ALL
from .coordinator import HiSourceCoordinator
from .domain.clients import CLIENT_MAX_ENTRIES, tracker_unique_id

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry
    from .domain.models import Snapshot

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


class LearnedPorts:
    """The port of every learned client, indexed once per snapshot."""

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Bind the index to the coordinator whose snapshot it follows."""
        self._coordinator = coordinator
        self._snapshot: Snapshot | None = None
        self._ports: dict[str, int] = {}

    def port(self, mac: str) -> int | None:
        """Return the port the client was learned on, or None when it is absent.

        Only learned entries prove presence; a static binding stays listed whether
        or not the device is plugged in.
        """
        snapshot = self._coordinator.data
        if snapshot is not self._snapshot:
            self._snapshot = snapshot
            self._ports = {c.mac: c.port for c in snapshot.learned_clients or ()}
        return self._ports.get(mac)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a tracker for every learned client while "Track all clients" is on.

    Clients registered by an earlier load get their tracker back at once, so a client
    that is away after a restart is "not home" instead of unavailable.

    At most ``CLIENT_MAX_ENTRIES`` trackers are registered per switch, counting
    the ones registered by earlier loads, so a flood of addresses cannot grow the
    registry without bound.
    """
    if not entry.options.get(OPT_TRACK_ALL, False):
        return
    coordinator = entry.runtime_data
    consider_home = float(entry.options.get(OPT_CONSIDER_HOME, DEFAULT_CONSIDER_HOME))
    ports = LearnedPorts(coordinator)
    prefix = tracker_unique_id(entry.unique_id, "")
    tracked = {
        item.unique_id.removeprefix(prefix)
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "device_tracker"
    }
    added = set(tracked)
    async_add_entities(
        ClientTracker(coordinator, mac, consider_home, ports) for mac in sorted(tracked)
    )
    limit_logged = False

    def _add_new() -> None:
        nonlocal limit_logged
        fresh: list[str] = []
        for client in coordinator.data.learned_clients or ():
            mac = client.mac
            if mac in added:
                continue
            if len(added) >= CLIENT_MAX_ENTRIES:
                if not limit_logged:
                    limit_logged = True
                    _LOGGER.debug(
                        "Client tracker limit of %d reached; new clients are skipped",
                        CLIENT_MAX_ENTRIES,
                    )
                continue
            added.add(mac)
            fresh.append(mac)
        if fresh:
            async_add_entities(
                ClientTracker(coordinator, mac, consider_home, ports) for mac in fresh
            )

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class ClientTracker(CoordinatorEntity[HiSourceCoordinator], ScannerEntity):
    """One client; home while it is in the MAC table or within consider-home."""

    _attr_has_entity_name = False
    _attr_entity_registry_enabled_default = False
    _attr_source_type = SourceType.ROUTER

    def __init__(
        self,
        coordinator: HiSourceCoordinator,
        mac: str,
        consider_home: float,
        ports: LearnedPorts,
    ) -> None:
        """Create the tracker; the MAC address is its name, scoped to the switch."""
        super().__init__(coordinator)
        self._mac = mac
        self._consider_home = consider_home
        self._ports = ports
        self._last_seen = time.monotonic() if self._port() is not None else None
        self._attr_unique_id = tracker_unique_id(
            coordinator.config_entry.unique_id, mac
        )
        self._attr_name = mac
        # Connect by MAC so the client merges with the same device that a router
        # integration (for example ha-linksys-velop) may already have created.
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)}, name=mac
        )

    def _port(self) -> int | None:
        return self._ports.port(self._mac)

    @property
    def unique_id(self) -> str | None:
        """Return the switch-scoped id; the scanner default is the bare client MAC.

        The bare MAC collides when two switches learn the same client: the
        registry entry would move to whichever switch registered it last.
        """
        return self._attr_unique_id

    @property
    def mac_address(self) -> str:
        """Return the client MAC address."""
        return self._mac

    @property
    def is_connected(self) -> bool:
        """Return True while in the table or inside the consider-home window."""
        if self._port() is not None:
            self._last_seen = time.monotonic()
            return True
        if self._last_seen is None:
            return False
        return time.monotonic() - self._last_seen < self._consider_home

    @property
    def extra_state_attributes(self) -> dict[str, int] | None:
        """Return the port the client is seen on, while it is seen."""
        port = self._port()
        return None if port is None else {"port": port}
