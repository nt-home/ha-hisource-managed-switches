"""Full lifecycle through the config flow against the fake switch."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ha_hisource_smart_switches.const import DOMAIN

from .conftest import HOST, MAC, PASSWORD, make_snapshot


@pytest.mark.usefixtures("mock_adapter")
async def test_full_lifecycle(hass: HomeAssistant, fake_port: MagicMock) -> None:
    """Create the entry, use the entities, refresh and unload."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"host": HOST, "username": "admin", "password": PASSWORD, "ssl": False},
    )
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == MAC
    assert entry.title == "Lab switch"
    assert PASSWORD not in repr(entry.data)

    assert len(hass.states.async_all("switch")) == 5
    links = [
        s
        for s in hass.states.async_all("binary_sensor")
        if s.entity_id.endswith("_link")
    ]
    assert len(links) == 5
    assert len(hass.states.async_all("event")) == 6
    assert hass.states.get("switch.lab_switch_port_1_enabled").state == "on"  # type: ignore[union-attr]

    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    await hass.services.async_call(
        "switch",
        "turn_off",
        {ATTR_ENTITY_ID: "switch.lab_switch_port_1_enabled"},
        blocking=True,
    )
    fake_port.async_set_ports_enabled.assert_awaited_once_with([1], enabled=False)
    assert hass.states.get("switch.lab_switch_port_1_enabled").state == "off"  # type: ignore[union-attr]

    fake_port.async_fetch.return_value = make_snapshot(
        link=(0, 1, 1, 0, 1), admin=(0, 1, 1, 0, 1)
    )
    before = fake_port.async_fetch.await_count
    await hass.services.async_call(DOMAIN, "refresh_now", {}, blocking=True)
    await hass.async_block_till_done()
    assert fake_port.async_fetch.await_count > before
    assert hass.states.get("binary_sensor.lab_switch_port_1_link").state == "off"  # type: ignore[union-attr]
    assert (
        hass.states.get("event.lab_switch_port_1_events").attributes["event_type"]  # type: ignore[union-attr]
        == "link_down"
    )

    fake_port.async_close.reset_mock()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state.value == ConfigEntryState.NOT_LOADED.value
    fake_port.async_close.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
async def test_refresh_now_without_entries_fails(hass: HomeAssistant) -> None:
    """The action reports no_device when nothing is loaded."""
    from homeassistant.exceptions import HomeAssistantError
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(HomeAssistantError) as caught:
        await hass.services.async_call(DOMAIN, "refresh_now", {}, blocking=True)
    assert caught.value.translation_key == "no_device"


@pytest.mark.usefixtures("mock_adapter")
async def test_duplicate_device_aborts(hass: HomeAssistant) -> None:
    """The same MAC cannot be added twice."""
    for expected in (FlowResultType.FORM, FlowResultType.ABORT):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": HOST, "username": "admin", "password": PASSWORD, "ssl": False},
        )
        assert result["type"] is expected
        if expected is FlowResultType.FORM:
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {}
            )
            assert result["type"] is FlowResultType.CREATE_ENTRY
            await hass.async_block_till_done()
