"""Connectivity, port link, port configuration and System Config binary sensors."""

# pylint: disable=unexpected-keyword-arg  # false positive on kw_only dataclasses

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory

from .domain.models import PortData, Snapshot, StormRule
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PortFlagDescription(BinarySensorEntityDescription):
    """Description of a per-port configuration flag."""

    value_fn: Callable[[PortData], bool | None]
    attrs_fn: Callable[[PortData], dict[str, Any] | None] | None = None


@dataclass(frozen=True, kw_only=True)
class SystemFlagDescription(BinarySensorEntityDescription):
    """Description of a device level System Config flag."""

    value_fn: Callable[[Snapshot], bool | None]


def _storm_attrs(rule: StormRule | None) -> dict[str, Any] | None:
    if rule is None:
        return None
    return {"mode": "kbps" if rule.kbps_mode else "pps", "rate": rule.rate}


PORT_FLAGS: tuple[PortFlagDescription, ...] = (
    PortFlagDescription(
        key="port_storm_broadcast",
        translation_key="port_storm_broadcast",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: (
            None if p.storm_broadcast is None else p.storm_broadcast.enabled
        ),
        attrs_fn=lambda p: _storm_attrs(p.storm_broadcast),
    ),
    PortFlagDescription(
        key="port_storm_multicast",
        translation_key="port_storm_multicast",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: (
            None if p.storm_multicast is None else p.storm_multicast.enabled
        ),
        attrs_fn=lambda p: _storm_attrs(p.storm_multicast),
    ),
    PortFlagDescription(
        key="port_storm_unicast",
        translation_key="port_storm_unicast",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: None if p.storm_unicast is None else p.storm_unicast.enabled,
        attrs_fn=lambda p: _storm_attrs(p.storm_unicast),
    ),
)

SYSTEM_FLAGS: tuple[SystemFlagDescription, ...] = (
    SystemFlagDescription(
        key="port_isolate",
        translation_key="port_isolate",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.system.port_isolate,
    ),
    SystemFlagDescription(
        key="port_mirror",
        translation_key="port_mirror",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: (
            None if s.system.mirror_sessions is None else s.system.mirror_sessions > 0
        ),
    ),
    SystemFlagDescription(
        key="cloud_connection",
        translation_key="cloud_connection",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.system.cloud_connection,
    ),
    SystemFlagDescription(
        key="dhcp_client",
        translation_key="dhcp_client",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.system.dhcp_enabled,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the connectivity sensor, link sensors, port flags and system flags."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [ConnectivitySensor(coordinator)]
    for port in coordinator.data.ports:
        entities.append(PortLinkSensor(coordinator, port.number))
        entities.extend(
            PortFlagSensor(coordinator, description, port.number)
            for description in PORT_FLAGS
        )
    entities.extend(SystemFlagSensor(coordinator, d) for d in SYSTEM_FLAGS)
    async_add_entities(entities)


class ConnectivitySensor(HiSourceEntity, BinarySensorEntity):
    """Whether Home Assistant reaches the switch and reads its data."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "node_connectivity")

    @property
    def available(self) -> bool:
        """Report off, not unavailable, when the switch is unreachable."""
        return True

    @property
    def is_on(self) -> bool:
        """Return True when the switch is reachable."""
        return self.coordinator.node_reachable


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


class PortFlagSensor(HiSourceEntity, BinarySensorEntity):
    """A configuration flag of one port."""

    entity_description: PortFlagDescription

    def __init__(
        self,
        coordinator: HiSourceCoordinator,
        description: PortFlagDescription,
        port: int,
    ) -> None:
        """Create the sensor."""
        super().__init__(coordinator, description.key, port)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the flag from the shared snapshot (None until it was read)."""
        data = self.port_data
        if data is None:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra details such as the storm suppression rate."""
        attrs = self.entity_description.attrs_fn
        data = self.port_data
        if attrs is None or data is None:
            return None
        return attrs(data)


class SystemFlagSensor(HiSourceEntity, BinarySensorEntity):
    """A device level System Config flag."""

    entity_description: SystemFlagDescription

    def __init__(
        self, coordinator: HiSourceCoordinator, description: SystemFlagDescription
    ) -> None:
        """Create the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the flag from the shared snapshot (None until it was read)."""
        return self.entity_description.value_fn(self.coordinator.data)
