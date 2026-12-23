"""Connectivity and port link binary sensors."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    InvalidAuthError,
)

from .conftest import MAC, make_snapshot


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the entry."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    return mock_entry


def _state(hass: HomeAssistant, port: int) -> str:
    state = hass.states.get(f"binary_sensor.lab_switch_port_{port}_link")
    assert state is not None
    return state.state


async def test_link_states(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Link state comes from the link status, never from the admin state."""
    assert [_state(hass, n) for n in range(1, 6)] == ["on", "on", "on", "off", "on"]


async def test_link_independent_of_admin(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Admin disabled with link up reports link up (and the reverse)."""
    fake_port.async_fetch.return_value = make_snapshot(
        link=(1, 0, 1, 0, 1), admin=(0, 1, 1, 0, 1)
    )
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, 1) == "on"
    assert _state(hass, 2) == "off"


async def test_unique_id_and_class(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The entity is a connectivity sensor with the documented unique id."""
    registry = er.async_get(hass)
    entry = registry.async_get("binary_sensor.lab_switch_port_3_link")
    assert entry is not None
    assert entry.unique_id == f"{MAC}_port3_port_link"
    state = hass.states.get("binary_sensor.lab_switch_port_3_link")
    assert state is not None
    assert state.attributes["device_class"] == "connectivity"


async def test_unavailable_not_off_on_failure(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A failing refresh never reports a false off state."""
    fake_port.async_fetch.side_effect = CannotConnectError
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert {_state(hass, n) for n in range(1, 6)} == {"unavailable"}
    fake_port.async_fetch.side_effect = None
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, 1) == "on"


async def test_one_entity_per_detected_port(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Entities are generated from the detected port count."""
    from dataclasses import replace

    mock_adapter.async_fetch.return_value = replace(
        make_snapshot(), ports=make_snapshot().ports[:3]
    )
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    ids = [
        s.entity_id
        for s in hass.states.async_all("binary_sensor")
        if s.entity_id.endswith("_link")
    ]
    assert len(ids) == 3


async def test_port_flag_without_its_port_has_no_value(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """A flag of a port that left the snapshot is unknown and has no attributes."""
    from dataclasses import replace

    from custom_components.ha_hisource_managed_switches.binary_sensor import (
        PortFlagDescription,
        PortFlagSensor,
    )

    coordinator = loaded.runtime_data
    description = PortFlagDescription(key="port_flag_probe", value_fn=lambda p: True)
    sensor = PortFlagSensor(coordinator, description, 5)
    assert sensor.is_on is True
    assert sensor.extra_state_attributes is None  # no attribute function
    coordinator.async_set_updated_data(
        replace(coordinator.data, ports=coordinator.data.ports[:2])
    )
    assert sensor.is_on is None
    assert sensor.extra_state_attributes is None


async def test_connectivity_follows_every_refresh(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """On while refreshes succeed; off, never unavailable, after a failure."""
    entity_id = "binary_sensor.lab_switch_connectivity"
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None
    assert entry.unique_id == f"{MAC}_node_connectivity"
    assert entry.entity_category is None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "on"
    assert state.attributes["device_class"] == "connectivity"
    assert state.attributes["friendly_name"].endswith("Connectivity")
    for error, expected in (
        (CannotConnectError, "off"),
        (None, "on"),
        (InvalidAuthError, "off"),
        (None, "on"),
    ):
        fake_port.async_fetch.side_effect = error
        await loaded.runtime_data.async_refresh()
        await hass.async_block_till_done()
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == expected
