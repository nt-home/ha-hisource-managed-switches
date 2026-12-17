"""Event entities."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Event, EventStateChangedData, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    InvalidAuthError,
)

from .conftest import HOST, MAC, PASSWORD, make_snapshot

DEVICE = "event.lab_switch_device_events"


def _port(n: int) -> str:
    return f"event.lab_switch_port_{n}_events"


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


def _attrs(hass: HomeAssistant, entity_id: str) -> dict[str, object]:
    state = hass.states.get(entity_id)
    assert state is not None
    return dict(state.attributes)


async def test_event_types_declared(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Port and device entities declare their event types."""
    assert _attrs(hass, _port(1))["event_types"] == [
        "link_up",
        "link_down",
        "port_enabled",
        "port_disabled",
        "port_speed_changed",
        "port_loop_detected",
        "port_loop_cleared",
        "port_eee_enabled",
        "port_eee_disabled",
    ]
    assert _attrs(hass, DEVICE)["event_types"] == [
        "device_unreachable",
        "device_recovered",
        "node_online",
        "node_offline",
        "node_rebooted",
        "node_reboot_requested",
        "node_firmware_updated",
        "counters_reset",
        "authentication_failed",
        "uplink_changed",
        "node_reboot_failed",
        "loop_prevention_enabled",
        "loop_prevention_disabled",
        "jumbo_frame_enabled",
        "jumbo_frame_disabled",
        "jumbo_mtu_changed",
    ]
    entry = er.async_get(hass).async_get(_port(2))
    assert entry is not None
    assert entry.unique_id == f"{MAC}_port2_port_event"


async def test_no_event_on_first_refresh(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Nothing fired during setup."""
    assert _attrs(hass, _port(1))["event_type"] is None
    assert _attrs(hass, DEVICE)["event_type"] is None


async def test_port_link_event(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A link change fires on that port only, with the documented data."""
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 1, 1, 0, 1))
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    attrs = _attrs(hass, _port(1))
    assert attrs["event_type"] == "link_down"
    assert attrs["port"] == 1
    assert attrs["previous"] == "up"
    assert attrs["new"] == "down"
    assert attrs["timestamp"]
    assert _attrs(hass, _port(2))["event_type"] is None


async def test_port_admin_event(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """An admin change fires port_disabled."""
    fake_port.async_fetch.return_value = make_snapshot(admin=(1, 1, 0, 0, 1))
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    attrs = _attrs(hass, _port(3))
    assert attrs["event_type"] == "port_disabled"
    assert (attrs["previous"], attrs["new"]) == ("enabled", "disabled")


async def test_device_events_carry_no_secrets(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Device events fire on outage and recovery without address or secret."""
    coordinator = loaded.runtime_data
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(3):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    attrs = _attrs(hass, DEVICE)
    assert attrs["event_type"] == "node_offline"
    assert attrs["port"] == 0
    assert attrs["timestamp"]
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    attrs = _attrs(hass, DEVICE)
    assert attrs["event_type"] == "node_online"
    text = repr(attrs)
    for secret in (HOST, PASSWORD, "192.0.2.21", MAC):
        assert secret not in text


async def test_authentication_failed_event(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """An authentication failure fires on the device entity."""
    fake_port.async_fetch.side_effect = InvalidAuthError
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _attrs(hass, DEVICE)["event_type"] == "authentication_failed"


async def test_device_event_available_during_outage(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """The device and port event entities stay available to keep their history."""
    fake_port.async_fetch.side_effect = CannotConnectError
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(DEVICE).state != "unavailable"  # type: ignore[union-attr]
    assert hass.states.get(_port(1)).state != "unavailable"  # type: ignore[union-attr]


async def test_listeners_removed_on_unload(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Unloading the entry removes every coordinator callback."""
    coordinator = loaded.runtime_data
    assert len(coordinator._listeners_events) == 6  # noqa: SLF001
    assert await hass.config_entries.async_unload(loaded.entry_id)
    await hass.async_block_till_done()
    assert coordinator._listeners_events == []  # noqa: SLF001


async def test_entity_id_rename_keeps_listener(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Renaming the entity_id keeps the entity and its event subscription."""
    new_id = "event.renamed_port_1_events"
    er.async_get(hass).async_update_entity(_port(1), new_entity_id=new_id)
    await hass.async_block_till_done()
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 1, 1, 0, 1))
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _attrs(hass, new_id)["event_type"] == "link_down"


async def test_port_event_after_an_outage_is_not_written_as_unavailable(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A change seen by the refresh that ends an outage reaches automations.

    Automations on event entities skip changes that come from ``unavailable``, so
    the port event fired inside that refresh must be written while available.
    """
    coordinator = loaded.runtime_data
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    changes: list[Event[EventStateChangedData]] = []
    async_track_state_change_event(hass, [_port(1)], changes.append)
    fake_port.async_fetch.side_effect = None
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 1, 1, 0, 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    fired = [
        c
        for c in changes
        if (new := c.data["new_state"]) is not None
        and new.attributes.get("event_type") == "link_down"
    ]
    assert fired
    old = fired[0].data["old_state"]
    assert old is not None
    assert old.state != "unavailable"
