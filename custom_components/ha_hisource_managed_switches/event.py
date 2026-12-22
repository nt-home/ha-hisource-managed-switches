"""Event entities for automations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.event import EventEntity
from homeassistant.core import Context, callback

from .const import CLIENT_EVENT_TYPES, DEVICE_EVENT_TYPES, PORT_EVENT_TYPES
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
    """Add one event entity per port, one for the device and, if on, for clients."""
    coordinator = entry.runtime_data
    entities: list[EventEntity] = [
        PortEvent(coordinator, port.number) for port in coordinator.data.ports
    ]
    entities.append(DeviceEvent(coordinator))
    if coordinator.client_events_enabled:
        entities.append(ClientActivityEvent(coordinator))
    async_add_entities(entities)


class _BaseEvent(HiSourceEntity, EventEntity):
    """Fire events pushed by the coordinator; none on the first refresh."""

    def _matches(self, port: int) -> bool:
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator events; removed with the entity."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_event_listener(self._handle_event)
        )

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity_id changes; nothing is keyed on the id."""
        super().async_entity_id_changed(old_entity_id)

    def _handle_event(
        self, port: int, event_type: str, data: dict[str, Any], context: Context | None
    ) -> None:
        if self._matches(port) and event_type in self.event_types:
            # Always set one: the entity keeps its last context for some seconds,
            # which would blame an earlier caller for a change it did not make.
            self.async_set_context(context or Context())
            self._trigger_event(event_type, data)
            self.async_write_ha_state()


class PortEvent(_BaseEvent):
    """Link and administrative state changes of one port."""

    _attr_event_types = PORT_EVENT_TYPES

    def __init__(self, coordinator: HiSourceCoordinator, port: int) -> None:
        """Create the event entity."""
        super().__init__(coordinator, "port_event", port)

    @property
    def available(self) -> bool:
        """Stay available while the port exists, so outage-ending events count.

        An entity tied to the last refresh would go ``unavailable`` in an outage
        and come back with its old event, which automations and the Activity card
        would take for a new one.
        """
        return self.port_data is not None

    def _matches(self, port: int) -> bool:
        return port == self._port


class DeviceEvent(_BaseEvent):
    """Reachability, reboot and authentication events of the switch."""

    _attr_event_types = DEVICE_EVENT_TYPES

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the event entity."""
        super().__init__(coordinator, "device_event")

    @property
    def available(self) -> bool:
        """Stay available so outages can be recorded."""
        return True

    def _matches(self, port: int) -> bool:
        return port == 0


class ClientActivityEvent(_BaseEvent):
    """A client joined or left a port (the Clients option must be on)."""

    _attr_event_types = CLIENT_EVENT_TYPES

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the event entity."""
        super().__init__(coordinator, "client_events")

    @property
    def available(self) -> bool:
        """Stay available so the history survives an outage."""
        return True

    def _matches(self, port: int) -> bool:
        return port > 0
