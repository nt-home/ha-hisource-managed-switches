"""Port and device sensors."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    MaxSessionsError,
)

from .conftest import MAC, make_snapshot

P = "sensor.lab_switch_port_"
DISABLED = (
    "link_duplex",
    "link_flow_control",
    "traffic_sent",
    "traffic_received",
    "traffic_packets_sent",
    "traffic_packets_received",
)


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the entry with every sensor enabled."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(registry, mock_entry.entry_id):
        if entry.disabled_by is not None:
            registry.async_update_entity(entry.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    return mock_entry


def _get(hass: HomeAssistant, entity_id: str):  # type: ignore[no-untyped-def]
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


async def test_disabled_by_default(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Everything but speed is disabled by default; diagnostics are enabled."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    for suffix in DISABLED:
        entry = registry.async_get(f"{P}1_{suffix}")
        assert entry is not None, suffix
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(f"{P}1_link_speed") is not None
    assert hass.states.get(f"{P}1_link_duplex") is None
    for entity_id in (
        "sensor.lab_switch_device_firmware",
        "sensor.lab_switch_connection",
    ):
        assert hass.states.get(entity_id) is not None


@pytest.mark.parametrize(
    ("port", "state", "raw"),
    [(1, "1000m", 3), (3, "100m", 2)],
)
async def test_speed_mapping(
    hass: HomeAssistant, loaded: MockConfigEntry, port: int, state: str, raw: int
) -> None:
    """Speed codes map to enum options and keep the raw code."""
    sensor = _get(hass, f"{P}{port}_link_speed")
    assert sensor.state == state
    assert sensor.attributes["raw_code"] == raw
    assert sensor.attributes["device_class"] == "enum"


@pytest.mark.parametrize(
    ("code", "expected"),
    [(0, "automatic"), (1, "10m"), (2, "100m"), (3, "1000m"), (4, "2500m")],
)
async def test_all_speed_codes(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    code: int,
    expected: str,
) -> None:
    """Every known speed code has an option."""
    snapshot = make_snapshot()
    ports = (replace(snapshot.ports[0], speed_code=code), *snapshot.ports[1:])
    fake_port.async_fetch.return_value = replace(snapshot, ports=ports)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, f"{P}1_link_speed").state == expected


async def test_unknown_speed_code_is_unknown_with_raw(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """An unmapped code yields an unknown state but keeps the raw code."""
    snapshot = make_snapshot()
    ports = (replace(snapshot.ports[0], speed_code=9), *snapshot.ports[1:])
    fake_port.async_fetch.return_value = replace(snapshot, ports=ports)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    sensor = _get(hass, f"{P}1_link_speed")
    assert sensor.state == STATE_UNKNOWN
    assert sensor.attributes["raw_code"] == 9


async def test_none_when_link_down(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Live values are unknown with no raw code while the link is down."""
    for suffix in ("link_speed", "link_duplex", "link_flow_control"):
        sensor = _get(hass, f"{P}4_{suffix}")
        assert sensor.state == STATE_UNKNOWN
        assert "raw_code" not in sensor.attributes


async def test_duplex_and_flow_control(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Duplex and flow control map to enum options."""
    assert _get(hass, f"{P}1_link_duplex").state == "full"
    assert _get(hass, f"{P}1_link_duplex").attributes["raw_code"] == 1
    assert _get(hass, f"{P}1_link_flow_control").state == "off"
    assert "raw_code" not in _get(hass, f"{P}1_link_flow_control").attributes
    snapshot = make_snapshot()
    ports = (
        replace(snapshot.ports[0], duplex_code=0, flow_control_on=True),
        *snapshot.ports[1:],
    )
    fake_port.async_fetch.return_value = replace(snapshot, ports=ports)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, f"{P}1_link_duplex").state == "half"
    assert _get(hass, f"{P}1_link_flow_control").state == "on"


async def test_counters(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Counters expose the 64-bit integers with a total-increasing class."""
    assert _get(hass, f"{P}2_traffic_sent").state == "2000"
    assert _get(hass, f"{P}2_traffic_received").state == "4000"
    assert _get(hass, f"{P}2_traffic_packets_sent").state == "2"
    assert _get(hass, f"{P}2_traffic_packets_received").state == "3"
    for suffix in (
        "traffic_sent",
        "traffic_received",
        "traffic_packets_sent",
        "traffic_packets_received",
    ):
        attrs = _get(hass, f"{P}2_{suffix}").attributes
        assert attrs["state_class"] == "total_increasing"
    assert _get(hass, f"{P}2_traffic_sent").attributes["unit_of_measurement"] == "B"


async def test_large_counter(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Values above 32 bits are kept exactly."""
    snapshot = make_snapshot()
    big = 2**40 + 7
    counters = replace(snapshot.ports[0].counters, tx_packets=big)
    ports = (replace(snapshot.ports[0], counters=counters), *snapshot.ports[1:])
    fake_port.async_fetch.return_value = replace(snapshot, ports=ports)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, f"{P}1_traffic_packets_sent").state == str(big)


async def test_device_diagnostic_sensors(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Identity values are diagnostic sensors."""
    expected = {
        "device_firmware": "V2.0.1_20250416",
        "network_ip_address": "192.0.2.21",
        "device_hardware": "AN8855",
        "device_serial_number": "SN0001",
    }
    registry = er.async_get(hass)
    for key, value in expected.items():
        entity_id = f"sensor.lab_switch_{key}"
        assert _get(hass, entity_id).state == value
        entry = registry.async_get(entity_id)
        assert entry is not None
        assert entry.entity_category is EntityCategory.DIAGNOSTIC
    assert registry.async_get("sensor.lab_switch_device_firmware").unique_id == (  # type: ignore[union-attr]
        f"{MAC}_firmware"
    )


async def test_empty_identity_values_unknown(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Empty identity strings show as unknown."""
    snapshot = make_snapshot()
    identity = replace(snapshot.identity, serial="", hardware="", ip_address="")
    fake_port.async_fetch.return_value = replace(snapshot, identity=identity)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    for key in ("device_serial_number", "device_hardware", "network_ip_address"):
        assert _get(hass, f"sensor.lab_switch_{key}").state == STATE_UNKNOWN


async def test_connection_and_availability_are_separate(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Connection tracks the network; Availability only goes offline when silent."""
    coordinator = loaded.runtime_data
    connection, availability = (
        "sensor.lab_switch_connection",
        "sensor.lab_switch_availability",
    )
    assert _get(hass, connection).state == "connected"
    assert _get(hass, availability).state == "online"
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, connection).state == "disconnected"
    assert _get(hass, availability).state == "online"
    assert _get(hass, f"{P}1_link_speed").state == "unavailable"
    for _ in range(3):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, connection).state == "disconnected"
    assert _get(hass, availability).state == "offline"
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, connection).state == "connected"
    assert _get(hass, availability).state == "online"
    assert _get(hass, f"{P}1_link_speed").state == "1000m"


async def test_refusal_keeps_switch_online(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A switch that answers with a refusal is disconnected but still online."""
    coordinator = loaded.runtime_data
    fake_port.async_fetch.side_effect = MaxSessionsError
    for _ in range(4):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert _get(hass, "sensor.lab_switch_connection").state == "disconnected"
    assert _get(hass, "sensor.lab_switch_availability").state == "online"


async def test_online_since_timestamp_and_elapsed_text(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Online since is a timestamp with the elapsed time spelled out."""
    coordinator = loaded.runtime_data
    since = dt_util.utcnow() - timedelta(days=9, hours=3, minutes=5, seconds=30)
    coordinator.online_since = since.replace(microsecond=0)
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    state = _get(hass, "sensor.lab_switch_device_online_since")
    assert state.attributes["device_class"] == "timestamp"
    assert dt_util.parse_datetime(state.state) == coordinator.online_since
    assert state.attributes["online_for"] == "1 week, 2 days, 3 hours, 5 minutes"


async def test_online_since_resets_after_outage(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A recovery from an offline outage restarts the online time."""
    coordinator = loaded.runtime_data
    old = dt_util.utcnow() - timedelta(days=3)
    coordinator.online_since = old
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()  # one blip: still online, time kept
    assert coordinator.online_since == old
    for _ in range(3):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    assert coordinator.online_since is not None
    assert coordinator.online_since > old + timedelta(days=2)


async def test_mac_enabled_by_default(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The MAC address is on without enabling it."""
    assert hass.states.get("sensor.lab_switch_network_mac_address") is not None


async def test_port_sensor_unavailable_when_port_missing(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """A port that disappears makes its sensors unavailable."""
    snapshot = make_snapshot()
    loaded.runtime_data.async_set_updated_data(
        replace(snapshot, ports=snapshot.ports[:2])
    )
    await hass.async_block_till_done()
    assert _get(hass, f"{P}5_link_speed").state == "unavailable"
    assert _get(hass, f"{P}1_link_speed").state == "1000m"


def test_online_for_is_not_recorded() -> None:
    """The elapsed text changes every minute and stays out of the recorder."""
    from custom_components.ha_hisource_managed_switches.sensor import (
        OnlineSinceSensor,
    )

    assert "online_for" in OnlineSinceSensor._unrecorded_attributes  # noqa: SLF001
