"""Port and device sensors."""

# pylint: disable=unexpected-keyword-arg  # false positive on kw_only dataclasses

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfDataRate, UnitOfInformation
from homeassistant.util import dt as dt_util

from .const import AVAILABILITY_STATES, CONNECTION_STATES
from .domain.models import SPEEDS, PortData, Snapshot
from .domain.uptime import format_online_for
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
    from homeassistant.helpers.typing import StateType

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

PARALLEL_UPDATES = 0

DUPLEXES = {0: "half", 1: "full"}
DUPLEX_SETTINGS = {0: "half", 1: "full", 2: "automatic"}
TRUNKS = {0: "none", 1: "trunk_1", 2: "trunk_2", 3: "trunk_3", 4: "trunk_4"}
LOOP_STATES = {0: "normal", 1: "blocked", 2: "loop"}
VLAN_MODES = ["port_isolate", "port_based", "vlan_802_1q"]


@dataclass(frozen=True, kw_only=True)
class PortSensorDescription(SensorEntityDescription):
    """Description of a per-port sensor."""

    value_fn: Callable[[PortData], StateType]
    raw_fn: Callable[[PortData], int] | None = None


@dataclass(frozen=True, kw_only=True)
class DeviceSensorDescription(SensorEntityDescription):
    """Description of a device level sensor."""

    value_fn: Callable[[Snapshot], StateType]


def _live(port: PortData, mapping: dict[int, str], code: int) -> str | None:
    if not port.link_up:
        return None
    return mapping.get(code)


def _mapped(mapping: dict[int, str], code: int | None) -> str | None:
    return None if code is None else mapping.get(code)


def _on_off(value: bool | None) -> str | None:
    return None if value is None else ("on" if value else "off")


PORT_SENSORS: tuple[PortSensorDescription, ...] = (
    PortSensorDescription(
        key="port_speed",
        translation_key="port_speed",
        device_class=SensorDeviceClass.ENUM,
        options=list(SPEEDS.values()),
        value_fn=lambda p: _live(p, SPEEDS, p.speed_code),
        raw_fn=lambda p: p.speed_code,
    ),
    PortSensorDescription(
        key="port_duplex",
        translation_key="port_duplex",
        device_class=SensorDeviceClass.ENUM,
        options=list(DUPLEXES.values()),
        entity_registry_enabled_default=False,
        value_fn=lambda p: _live(p, DUPLEXES, p.duplex_code),
        raw_fn=lambda p: p.duplex_code,
    ),
    PortSensorDescription(
        key="port_flow_control",
        translation_key="port_flow_control",
        device_class=SensorDeviceClass.ENUM,
        options=["on", "off"],
        entity_registry_enabled_default=False,
        value_fn=lambda p: (
            None if not p.link_up else ("on" if p.flow_control_on else "off")
        ),
    ),
    PortSensorDescription(
        key="port_tx_bytes",
        translation_key="port_tx_bytes",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.counters.tx_bytes,
    ),
    PortSensorDescription(
        key="port_rx_bytes",
        translation_key="port_rx_bytes",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.counters.rx_bytes,
    ),
    PortSensorDescription(
        key="port_tx_packets",
        translation_key="port_tx_packets",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.counters.tx_packets,
    ),
    PortSensorDescription(
        key="port_rx_packets",
        translation_key="port_rx_packets",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.counters.rx_packets,
    ),
    PortSensorDescription(
        key="port_speed_setting",
        translation_key="port_speed_setting",
        device_class=SensorDeviceClass.ENUM,
        options=list(SPEEDS.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: _mapped(SPEEDS, p.speed_cfg),
    ),
    PortSensorDescription(
        key="port_duplex_setting",
        translation_key="port_duplex_setting",
        device_class=SensorDeviceClass.ENUM,
        options=list(DUPLEX_SETTINGS.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: _mapped(DUPLEX_SETTINGS, p.mode_cfg),
    ),
    PortSensorDescription(
        key="port_flow_control_setting",
        translation_key="port_flow_control_setting",
        device_class=SensorDeviceClass.ENUM,
        options=["on", "off"],
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: _on_off(p.flow_control_cfg),
    ),
    PortSensorDescription(
        key="port_trunk_group",
        translation_key="port_trunk_group",
        device_class=SensorDeviceClass.ENUM,
        options=list(TRUNKS.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: _mapped(TRUNKS, p.trunk_group),
    ),
    PortSensorDescription(
        key="port_loop_state",
        translation_key="port_loop_state",
        device_class=SensorDeviceClass.ENUM,
        options=list(LOOP_STATES.values()),
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: _mapped(LOOP_STATES, p.loop_state),
    ),
    PortSensorDescription(
        key="port_ingress_limit",
        translation_key="port_ingress_limit",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.ingress_limit_kbps,
    ),
    PortSensorDescription(
        key="port_egress_limit",
        translation_key="port_egress_limit",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda p: p.egress_limit_kbps,
    ),
)

DEVICE_SENSORS: tuple[DeviceSensorDescription, ...] = (
    DeviceSensorDescription(
        key="clients_total",
        translation_key="clients_total",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda s: None if s.clients is None else len(s.clients),
    ),
    DeviceSensorDescription(
        key="uplink_port",
        translation_key="uplink_port",
        value_fn=lambda s: s.uplink_port,
    ),
    DeviceSensorDescription(
        key="firmware",
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.identity.firmware,
    ),
    DeviceSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.identity.ip_address or None,
    ),
    DeviceSensorDescription(
        key="hardware",
        translation_key="hardware",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.identity.hardware or None,
    ),
    DeviceSensorDescription(
        key="serial",
        translation_key="serial",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.identity.serial or None,
    ),
    DeviceSensorDescription(
        key="mac_address",
        translation_key="mac_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.identity.mac,
    ),
    DeviceSensorDescription(
        key="netmask",
        translation_key="netmask",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.identity.netmask or None,
    ),
    DeviceSensorDescription(
        key="gateway",
        translation_key="gateway",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.identity.gateway or None,
    ),
    DeviceSensorDescription(
        key="dns_server",
        translation_key="dns_server",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.identity.dns or None,
    ),
    DeviceSensorDescription(
        key="vlan_mode",
        translation_key="vlan_mode",
        device_class=SensorDeviceClass.ENUM,
        options=VLAN_MODES,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.system.vlan_mode,
    ),
    DeviceSensorDescription(
        key="loop_recovery_time",
        translation_key="loop_recovery_time",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.system.loop_recovery_time,
    ),
    DeviceSensorDescription(
        key="jumbo_mtu",
        translation_key="jumbo_mtu",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KILOBYTES,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda s: s.system.jumbo_mtu_kb,
    ),
    DeviceSensorDescription(
        key="mirror_sessions",
        translation_key="mirror_sessions",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda s: s.system.mirror_sessions,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors from the detected port count."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [
        PortSensor(coordinator, description, port.number)
        for port in coordinator.data.ports
        for description in PORT_SENSORS
    ]
    entities.extend(DeviceSensor(coordinator, d) for d in DEVICE_SENSORS)
    entities.extend(
        (
            ConnectionStateSensor(coordinator),
            AvailabilitySensor(coordinator),
            OnlineSinceSensor(coordinator),
        )
    )
    async_add_entities(entities)


class PortSensor(HiSourceEntity, SensorEntity):
    """A sensor of one port."""

    entity_description: PortSensorDescription

    def __init__(
        self,
        coordinator: HiSourceCoordinator,
        description: PortSensorDescription,
        port: int,
    ) -> None:
        """Create the sensor."""
        super().__init__(coordinator, description.key, port)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        """Return the value from the shared snapshot."""
        data = self.port_data
        return None if data is None else self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose unknown device codes as raw integers."""
        data = self.port_data
        raw = self.entity_description.raw_fn
        if data is None or raw is None or not data.link_up:
            return None
        return {"raw_code": raw(data)}


class DeviceSensor(HiSourceEntity, SensorEntity):
    """A diagnostic sensor of the switch itself."""

    entity_description: DeviceSensorDescription

    def __init__(
        self, coordinator: HiSourceCoordinator, description: DeviceSensorDescription
    ) -> None:
        """Create the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        """Return the value from the shared snapshot."""
        return self.entity_description.value_fn(self.coordinator.data)


class ConnectionStateSensor(HiSourceEntity, SensorEntity):
    """Network state: can Home Assistant reach the switch and read its data."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = CONNECTION_STATES

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "connection_state")

    @property
    def available(self) -> bool:
        """Always available so that failures remain visible."""
        return True

    @property
    def native_value(self) -> str:
        """Return ``connected`` or ``disconnected``."""
        return self.coordinator.connection_state


class AvailabilitySensor(HiSourceEntity, SensorEntity):
    """Physical state of the switch, whatever the state of the network."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = AVAILABILITY_STATES

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "availability")

    @property
    def available(self) -> bool:
        """Always available so that an offline switch remains visible."""
        return True

    @property
    def native_value(self) -> str:
        """Return ``online`` or ``offline``."""
        return self.coordinator.availability_state


class OnlineSinceSensor(HiSourceEntity, SensorEntity):
    """When the switch last came online, with the elapsed time spelled out."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the sensor."""
        super().__init__(coordinator, "online_since")

    @property
    def native_value(self) -> datetime | None:
        """Return the moment the switch was last seen coming online."""
        return self.coordinator.online_since

    @property
    def extra_state_attributes(self) -> dict[str, str] | None:
        """Return the elapsed time in years, months, weeks, days, hours, minutes."""
        since = self.coordinator.online_since
        if since is None:
            return None
        return {"online_for": format_online_for(dt_util.utcnow() - since)}
