"""Port enable switches."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    EntityCategory,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.const import (
    DOMAIN,
    OPT_PROTECTED_PORTS,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    FeatureConflictError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    JumboFrame,
    LoopPrevention,
    SystemSettings,
)

from .conftest import MAC, make_snapshot

SW1 = "switch.lab_switch_port_1_enabled"
SW4 = "switch.lab_switch_port_4_enabled"
SW5 = "switch.lab_switch_port_5_enabled"


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up the entry with port 5 protected."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={OPT_PROTECTED_PORTS: ["5"]}
    )
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    return mock_entry


async def _call(
    hass: HomeAssistant, service: str, entity: str, context: Context | None = None
) -> None:
    await hass.services.async_call(
        SWITCH_DOMAIN,
        service,
        {ATTR_ENTITY_ID: entity},
        blocking=True,
        context=context,
    )


@pytest.mark.usefixtures("loaded")
async def test_states_follow_admin_not_link(hass: HomeAssistant) -> None:
    """Port 4 is link down and admin off; port 1 is up and enabled."""
    assert hass.states.get(SW1).state == "on"  # type: ignore[union-attr]
    assert hass.states.get(SW4).state == "off"  # type: ignore[union-attr]


async def test_unique_id_and_device(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Unique ids follow <mac>_port<N>_<key>."""
    entity = er.async_get(hass).async_get(SW1)
    assert entity is not None
    assert entity.unique_id == f"{MAC}_port1_port_enabled"


async def test_turn_off_and_on(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Toggling writes once and the state follows the confirmed value."""
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    await _call(hass, SERVICE_TURN_OFF, SW1)
    fake_port.async_set_ports_enabled.assert_awaited_once_with([1], enabled=False)
    assert hass.states.get(SW1).state == "off"  # type: ignore[union-attr]
    fake_port.async_set_ports_enabled.return_value = (True, True, True, False, True)
    await _call(hass, SERVICE_TURN_ON, SW1)
    assert hass.states.get(SW1).state == "on"  # type: ignore[union-attr]


async def test_simultaneous_toggles_one_call(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Two switches off in one service call produce one combined write."""
    fake_port.async_set_ports_enabled.return_value = (False, False, True, False, True)
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: [SW1, "switch.lab_switch_port_2_enabled"]},
        blocking=True,
    )
    fake_port.async_set_ports_enabled.assert_awaited_once_with([1, 2], enabled=False)


async def test_protected_port_refused(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Turning off a protected port raises a translated validation error."""
    with pytest.raises(ServiceValidationError) as caught:
        await _call(hass, SERVICE_TURN_OFF, SW5)
    assert caught.value.translation_key == "protected_port"
    assert caught.value.translation_placeholders == {"port": "5"}
    fake_port.async_set_ports_enabled.assert_not_awaited()
    assert hass.states.get(SW5).state == "on"  # type: ignore[union-attr]


async def test_device_error_translated(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Device errors surface as command_failed."""
    fake_port.async_set_ports_enabled.side_effect = CannotConnectError
    with pytest.raises(HomeAssistantError) as caught:
        await _call(hass, SERVICE_TURN_OFF, SW1)
    assert caught.value.translation_key == "command_failed"
    assert hass.states.get(SW1).state == "on"  # type: ignore[union-attr]


async def test_read_only_user_refused(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    hass_read_only_user: object,
) -> None:
    """Non administrators cannot change a port."""
    context = Context(user_id=hass_read_only_user.id)  # type: ignore[attr-defined]
    with pytest.raises(Unauthorized):
        await _call(hass, SERVICE_TURN_OFF, SW1, context)
    fake_port.async_set_ports_enabled.assert_not_awaited()


async def test_admin_user_allowed(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    fake_port: MagicMock,
    hass_admin_user: object,
) -> None:
    """Administrators can change a port."""
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    context = Context(user_id=hass_admin_user.id)  # type: ignore[attr-defined]
    await _call(hass, SERVICE_TURN_OFF, SW1, context)
    fake_port.async_set_ports_enabled.assert_awaited_once()


async def test_unknown_user_refused(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A context with an unknown user id is refused by the entity check."""
    entity = next(e for e in hass.data["switch"].entities if e.entity_id == SW1)
    entity._context = Context(user_id="does-not-exist")  # noqa: SLF001
    with pytest.raises(Unauthorized):
        await entity.async_require_admin()


async def test_port_removed_makes_unavailable(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A port missing from the latest snapshot becomes unavailable."""
    snapshot = make_snapshot()
    from dataclasses import replace

    loaded.runtime_data.async_set_updated_data(
        replace(snapshot, ports=snapshot.ports[:3])
    )
    await hass.async_block_till_done()
    assert hass.states.get(SW5).state == "unavailable"  # type: ignore[union-attr]
    assert hass.states.get(SW1).state == "on"  # type: ignore[union-attr]
    assert DOMAIN in hass.config.components


# ------------------------------------------------------ Configuration card switches
LOOP = "switch.lab_switch_feature_loop_prevention"
JUMBO = "switch.lab_switch_feature_jumbo_frame"
EEE1 = "switch.lab_switch_port_1_eee"


@pytest.fixture
async def configured(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up with every System Config feature read (loop and jumbo on)."""
    mock_adapter.async_fetch.return_value = make_snapshot(
        system=SystemSettings(loop_prevention=True, jumbo_enabled=True, jumbo_mtu_kb=9),
        eee=(True, False, True, True, True),
    )
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return mock_entry


@pytest.mark.usefixtures("configured")
async def test_feature_switches_are_configuration_entities(
    hass: HomeAssistant,
) -> None:
    """They sit in the Configuration card and follow the snapshot."""
    registry = er.async_get(hass)
    for entity_id, key in (
        (LOOP, "loop_prevention"),
        (JUMBO, "jumbo_frame"),
        (EEE1, "port_eee"),
    ):
        entry = registry.async_get(entity_id)
        assert entry is not None
        assert entry.entity_category is EntityCategory.CONFIG
        assert entry.disabled_by is None
        assert entry.translation_key == key
    assert hass.states.get(LOOP).state == "on"  # type: ignore[union-attr]
    assert hass.states.get(JUMBO).state == "on"  # type: ignore[union-attr]
    assert hass.states.get(EEE1).state == "on"  # type: ignore[union-attr]
    assert hass.states.get("switch.lab_switch_port_2_eee").state == "off"  # type: ignore[union-attr]
    assert er.async_get(hass).async_get(EEE1).unique_id == f"{MAC}_port1_port_eee"  # type: ignore[union-attr]
    assert registry.async_get(LOOP).unique_id == f"{MAC}_loop_prevention"  # type: ignore[union-attr]


@pytest.mark.usefixtures("loaded")
async def test_feature_switches_are_unknown_until_read(hass: HomeAssistant) -> None:
    """A page that was not read yet shows unknown, never a false off."""
    for entity_id in (LOOP, JUMBO, EEE1):
        assert hass.states.get(entity_id).state == "unknown", entity_id  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
async def test_loop_prevention_toggle(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """Turning it off writes once and the state follows the confirmed value."""
    await _call(hass, SERVICE_TURN_OFF, LOOP)
    fake_port.async_set_loop_prevention.assert_awaited_once_with(enabled=False)
    assert hass.states.get(LOOP).state == "off"  # type: ignore[union-attr]
    fake_port.async_set_loop_prevention.return_value = LoopPrevention(
        True, "00:00", (0,) * 5
    )
    await _call(hass, SERVICE_TURN_ON, LOOP)
    assert hass.states.get(LOOP).state == "on"  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
async def test_jumbo_frame_toggle(hass: HomeAssistant, fake_port: MagicMock) -> None:
    """Jumbo Frame goes off and on without naming a size."""
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(False, None)
    await _call(hass, SERVICE_TURN_OFF, JUMBO)
    fake_port.async_set_jumbo_frame.assert_awaited_with(enabled=False, mtu_kb=None)
    assert hass.states.get(JUMBO).state == "off"  # type: ignore[union-attr]
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(True, 9)
    await _call(hass, SERVICE_TURN_ON, JUMBO)
    fake_port.async_set_jumbo_frame.assert_awaited_with(enabled=True, mtu_kb=None)
    assert hass.states.get(JUMBO).state == "on"  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
async def test_port_eee_toggle(hass: HomeAssistant, fake_port: MagicMock) -> None:
    """EEE is written for the one port of the entity."""
    fake_port.async_set_eee.return_value = (False, False, True, True, True)
    await _call(hass, SERVICE_TURN_OFF, EEE1)
    fake_port.async_set_eee.assert_awaited_once_with([1], enabled=False)
    assert hass.states.get(EEE1).state == "off"  # type: ignore[union-attr]
    fake_port.async_set_eee.return_value = (True, False, True, True, True)
    await _call(hass, SERVICE_TURN_ON, EEE1)
    assert hass.states.get(EEE1).state == "on"  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
async def test_conflict_is_a_validation_error(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """Spanning tree blocking Loop Prevention reads as a user error, not a fault."""
    fake_port.async_set_loop_prevention.side_effect = FeatureConflictError
    with pytest.raises(ServiceValidationError) as caught:
        await _call(hass, SERVICE_TURN_ON, LOOP)
    assert caught.value.translation_key == "feature_conflict"
    assert hass.states.get(LOOP).state == "on"  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
@pytest.mark.parametrize("entity", [LOOP, JUMBO, EEE1])
async def test_device_error_translated_for_features(
    hass: HomeAssistant, fake_port: MagicMock, entity: str
) -> None:
    """Device errors surface as command_failed and keep the old state."""
    for mock in (
        fake_port.async_set_loop_prevention,
        fake_port.async_set_jumbo_frame,
        fake_port.async_set_eee,
    ):
        mock.side_effect = CannotConnectError
    before = hass.states.get(entity).state  # type: ignore[union-attr]
    with pytest.raises(HomeAssistantError) as caught:
        await _call(hass, SERVICE_TURN_OFF, entity)
    assert caught.value.translation_key == "command_failed"
    assert hass.states.get(entity).state == before  # type: ignore[union-attr]


@pytest.mark.usefixtures("configured")
@pytest.mark.parametrize("entity", [LOOP, JUMBO, EEE1])
async def test_features_need_an_administrator(
    hass: HomeAssistant,
    fake_port: MagicMock,
    hass_read_only_user: object,
    hass_admin_user: object,
    entity: str,
) -> None:
    """Read only users are refused before any write; administrators may write."""
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(False, None)
    read_only = Context(user_id=hass_read_only_user.id)  # type: ignore[attr-defined]
    with pytest.raises(Unauthorized):
        await _call(hass, SERVICE_TURN_OFF, entity, read_only)
    fake_port.async_set_loop_prevention.assert_not_awaited()
    fake_port.async_set_jumbo_frame.assert_not_awaited()
    fake_port.async_set_eee.assert_not_awaited()
    admin = Context(user_id=hass_admin_user.id)  # type: ignore[attr-defined]
    await _call(hass, SERVICE_TURN_OFF, entity, admin)
