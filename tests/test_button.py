"""Maintenance buttons."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
)

from .conftest import MAC

REBOOT = "button.lab_switch_restart"
CLEAR = "button.lab_switch_reset_counters"


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the entry and enable the Restart button."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    registry.async_update_entity(REBOOT, disabled_by=None)
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    return mock_entry


async def _press(
    hass: HomeAssistant, entity: str, context: Context | None = None
) -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN,
        SERVICE_PRESS,
        {ATTR_ENTITY_ID: entity},
        blocking=True,
        context=context,
    )


async def test_enabled_by_default(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Both maintenance buttons are enabled by default."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    reboot = registry.async_get(REBOOT)
    assert reboot is not None
    assert reboot.disabled_by is None
    assert reboot.unique_id == f"{MAC}_reboot"
    assert hass.states.get(REBOOT) is not None
    clear = registry.async_get(CLEAR)
    assert clear is not None
    assert clear.disabled_by is None
    assert clear.unique_id == f"{MAC}_clear_counters"
    assert clear.entity_category is None
    assert hass.states.get(CLEAR) is not None


async def test_reboot_pressed_once(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Pressing reboot calls the adapter once and marks entities unavailable."""
    await _press(hass, REBOOT)
    fake_port.async_reboot.assert_awaited_once()
    state = hass.states.get("switch.lab_switch_port_1_enabled")
    assert state is not None
    assert state.state == "unavailable"


async def test_clear_counters(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Clear counters is sent once for all ports."""
    await _press(hass, CLEAR)
    fake_port.async_clear_counters.assert_awaited_once_with([1, 2, 3, 4, 5])


@pytest.mark.parametrize("entity", [REBOOT, CLEAR])
async def test_read_only_user_refused(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    hass_read_only_user: object,
    entity: str,
) -> None:
    """Only administrators can press a maintenance button."""
    context = Context(user_id=hass_read_only_user.id)  # type: ignore[attr-defined]
    with pytest.raises(Unauthorized):
        await _press(hass, entity, context)
    fake_port.async_reboot.assert_not_awaited()
    fake_port.async_clear_counters.assert_not_awaited()


async def test_admin_user_allowed(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    hass_admin_user: object,
) -> None:
    """Administrators can press a maintenance button."""
    context = Context(user_id=hass_admin_user.id)  # type: ignore[attr-defined]
    await _press(hass, CLEAR, context)
    fake_port.async_clear_counters.assert_awaited_once()


@pytest.mark.parametrize(
    ("entity", "method"),
    [(REBOOT, "async_reboot"), (CLEAR, "async_clear_counters")],
)
async def test_errors_translated_and_not_retried(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    entity: str,
    method: str,
) -> None:
    """A device error becomes command_failed and the call is made once."""
    getattr(fake_port, method).side_effect = CannotConnectError
    with pytest.raises(HomeAssistantError) as caught:
        await _press(hass, entity)
    assert caught.value.translation_key == "command_failed"
    assert getattr(fake_port, method).await_count == 1


async def test_buttons_stay_available_while_the_switch_restarts(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The Activity card must not show an extra press when the buttons return."""
    await _press(hass, REBOOT)
    for entity in (REBOOT, CLEAR):
        state = hass.states.get(entity)
        assert state is not None
        assert state.state != "unavailable"


async def test_second_press_during_restart_is_refused(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A second press while restarting fails with its own message."""
    await _press(hass, REBOOT)
    with pytest.raises(HomeAssistantError) as raised:
        await _press(hass, REBOOT)
    assert raised.value.translation_key == "reboot_pending"
    fake_port.async_reboot.assert_awaited_once()
