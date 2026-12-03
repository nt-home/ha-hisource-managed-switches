"""Presence trackers for the clients the switch has learned (opt-in)."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from homeassistant.components.device_tracker import ScannerEntity, SourceType
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DEFAULT_CONSIDER_HOME, OPT_CONSIDER_HOME, OPT_TRACK_ALL
from .coordinator import HiSourceCoordinator

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a tracker for every client while "Track all clients" is on."""
    if not entry.options.get(OPT_TRACK_ALL, False):
        return
    coordinator = entry.runtime_data
    consider_home = float(entry.options.get(OPT_CONSIDER_HOME, DEFAULT_CONSIDER_HOME))
    known: set[str] = set()

    def _add_new() -> None:
        clients = coordinator.data.clients or ()
        fresh = [c.mac for c in clients if c.mac not in known]
        known.update(fresh)
        if fresh:
            async_add_entities(
                ClientTracker(coordinator, mac, consider_home) for mac in fresh
            )

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class ClientTracker(CoordinatorEntity[HiSourceCoordinator], ScannerEntity):
    """One client; home while it is in the MAC table or within consider-home."""

    _attr_has_entity_name = False
    _attr_entity_registry_enabled_default = False
    _attr_source_type = SourceType.ROUTER

    def __init__(
        self, coordinator: HiSourceCoordinator, mac: str, consider_home: float
    ) -> None:
        """Create the tracker; the MAC address is its identity and its name."""
        super().__init__(coordinator)
        self._mac = mac
        self._consider_home = consider_home
        self._last_seen = time.monotonic() if self._port() is not None else None
        self._attr_unique_id = mac
        self._attr_name = mac
        # Connect by MAC so the client merges with the same device that a router
        # integration (for example ha-linksys-velop) may already have created.
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)}, name=mac
        )

    def _port(self) -> int | None:
        clients = self.coordinator.data.clients or ()
        return next((c.port for c in clients if c.mac == self._mac), None)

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
