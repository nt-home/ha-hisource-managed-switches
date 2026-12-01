"""Port link state binary sensors."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one link sensor per detected port."""
    coordinator = entry.runtime_data
    async_add_entities(
        PortLinkSensor(coordinator, port.number) for port in coordinator.data.ports
    )


class PortLinkSensor(HiSourceEntity, BinarySensorEntity):
    """Physical link state of one port (never its administrative state)."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: HiSourceCoordinator, port: int) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "port_link", port)

    @property
    def is_on(self) -> bool | None:
        """Return True when the link is up."""
        data = self.port_data
        return None if data is None else data.link_up
