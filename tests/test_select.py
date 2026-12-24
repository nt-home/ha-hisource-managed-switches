"""Jumbo Frame MTU select (Configuration card)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.select import (
    ATTR_OPTION,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.select import (
    DOMAIN as SELECT_DOMAIN,
)
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    JumboFrame,
    SystemSettings,
)

from .conftest import MAC, make_snapshot

MTU = "select.lab_switch_feature_jumbo_frame_mtu"


async def _setup(
    hass: HomeAssistant,
    fake_port: MagicMock,
    entry: MockConfigEntry,
    system: SystemSettings,
) -> None:
    fake_port.async_fetch.return_value = make_snapshot(system=system)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _select(
    hass: HomeAssistant, option: str, context: Context | None = None
) -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {ATTR_ENTITY_ID: MTU, ATTR_OPTION: option},
        blocking=True,
        context=context,
    )


@pytest.fixture
async def on(
    hass: HomeAssistant, fake_port: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Jumbo Frame is on at 9 kB."""
    await _setup(
        hass,
        fake_port,
        mock_entry,
        SystemSettings(jumbo_enabled=True, jumbo_mtu_kb=9),
    )


@pytest.mark.usefixtures("mock_adapter", "on")
async def test_select_shows_the_size_and_is_a_configuration_entity(
    hass: HomeAssistant,
) -> None:
    """The options are the switch's own list, in kilobytes."""
    state = hass.states.get(MTU)
    assert state is not None
    assert state.state == "9"
    assert state.attributes["options"] == [
        "2", "3", "4", "5", "6", "7", "8", "9", "12", "15"
    ]  # fmt: skip
    entry = er.async_get(hass).async_get(MTU)
    assert entry is not None
    assert entry.entity_category is EntityCategory.CONFIG
    assert entry.unique_id == f"{MAC}_jumbo_mtu"
    assert entry.translation_key == "jumbo_mtu"


@pytest.mark.usefixtures("mock_adapter", "on")
async def test_select_changes_the_size(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """The chosen size is written with the feature kept on."""
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(True, 15)
    await _select(hass, "15")
    fake_port.async_set_jumbo_frame.assert_awaited_once_with(enabled=True, mtu_kb=15)
    assert hass.states.get(MTU).state == "15"  # type: ignore[union-attr]


@pytest.mark.usefixtures("mock_adapter", "on")
async def test_select_error_is_translated(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """A device error keeps the old size and reads as command_failed."""
    fake_port.async_set_jumbo_frame.side_effect = CannotConnectError
    with pytest.raises(HomeAssistantError) as caught:
        await _select(hass, "4")
    assert caught.value.translation_key == "command_failed"
    assert hass.states.get(MTU).state == "9"  # type: ignore[union-attr]


@pytest.mark.usefixtures("mock_adapter", "on")
async def test_select_needs_an_administrator(
    hass: HomeAssistant,
    fake_port: MagicMock,
    hass_read_only_user: object,
) -> None:
    """Read only users cannot change the size."""
    context = Context(user_id=hass_read_only_user.id)  # type: ignore[attr-defined]
    with pytest.raises(Unauthorized):
        await _select(hass, "4", context)
    fake_port.async_set_jumbo_frame.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter")
async def test_select_while_jumbo_is_off_is_refused(
    hass: HomeAssistant, fake_port: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Off has no size: it reads unknown and a choice asks to turn the feature on."""
    await _setup(
        hass,
        fake_port,
        mock_entry,
        SystemSettings(jumbo_enabled=False, jumbo_mtu_kb=None),
    )
    assert hass.states.get(MTU).state == "unknown"  # type: ignore[union-attr]
    with pytest.raises(ServiceValidationError) as caught:
        await _select(hass, "9")
    assert caught.value.translation_key == "jumbo_frame_off"
    fake_port.async_set_jumbo_frame.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter")
async def test_select_is_unknown_until_the_page_was_read(
    hass: HomeAssistant, fake_port: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Without the page, the state is unknown and a choice is refused."""
    await _setup(hass, fake_port, mock_entry, SystemSettings())
    assert hass.states.get(MTU).state == "unknown"  # type: ignore[union-attr]
    with pytest.raises(ServiceValidationError):
        await _select(hass, "9")


@pytest.mark.usefixtures("mock_adapter")
async def test_read_only_user_learns_nothing_while_jumbo_is_off(
    hass: HomeAssistant,
    fake_port: MagicMock,
    mock_entry: MockConfigEntry,
    hass_read_only_user: object,
) -> None:
    """The right to change comes before any other check."""
    system = SystemSettings(jumbo_enabled=False, jumbo_mtu_kb=None)
    await _setup(hass, fake_port, mock_entry, system)
    context = Context(user_id=hass_read_only_user.id)  # type: ignore[attr-defined]
    with pytest.raises(Unauthorized):
        await _select(hass, "9", context)
