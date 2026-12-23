"""Setup, unload, migration and key store lifecycle tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches import async_migrate_entry
from custom_components.ha_hisource_managed_switches.application.credentials import (
    STORAGE_KEY,
    async_decrypt_settings,
    async_encrypt_settings,
    async_remove_key,
)
from custom_components.ha_hisource_managed_switches.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    CertificateError,
    InvalidAuthError,
    MaxSessionsError,
    SecretUnavailableError,
)
from tests.conftest import IDENTITY, MAC, SETTINGS


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
async def test_setup_and_unload_logs_out(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert hass.states.async_all()
    fake_port.async_close.assert_not_awaited()
    assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state.value == "not_loaded"
    fake_port.async_close.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(
    "exc",
    [CannotConnectError(), CertificateError(), MaxSessionsError()],
)
async def test_not_ready(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    exc: Exception,
) -> None:
    fake_port.async_get_identity.side_effect = exc
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
    fake_port.async_close.assert_awaited()


@pytest.mark.usefixtures("mock_adapter")
async def test_wrong_device_not_ready(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    fake_port.async_get_identity.return_value = replace(
        IDENTITY, mac="11:22:33:44:55:66"
    )
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_RETRY


@pytest.mark.usefixtures("mock_adapter")
async def test_invalid_auth_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    fake_port.async_get_identity.side_effect = InvalidAuthError()
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


@pytest.mark.usefixtures("mock_adapter")
async def test_lost_key_store_starts_reauth(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await async_remove_key(hass)
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]
    fake_port.async_get_identity.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter")
async def test_rotation_due_rotates_key(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    old = hass_storage[STORAGE_KEY]
    old["data"]["rotated_at"] = (datetime.now(UTC) - timedelta(days=400)).isoformat()
    before_keys = list(old["data"]["keys"])
    before_pw = mock_entry.data["password"]
    await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    data = hass_storage[STORAGE_KEY]["data"]
    assert len(data["keys"]) == 2
    assert data["keys"][1] == before_keys[0]
    assert data["keys"][0] != before_keys[0]
    assert mock_entry.data["password"] != before_pw
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == SETTINGS.password


@pytest.mark.usefixtures("mock_adapter")
async def test_no_rotation_when_fresh(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    before = list(hass_storage[STORAGE_KEY]["data"]["keys"])
    await _setup(hass, mock_entry)
    assert hass_storage[STORAGE_KEY]["data"]["keys"] == before


@pytest.mark.usefixtures("mock_adapter")
async def test_initial_area_applied_once(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    areas = ar.async_get(hass)
    first = areas.async_create("Rack")
    second = areas.async_create("Office")
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, data={**mock_entry.data, "area_id": first.id}
    )
    await _setup(hass, mock_entry)
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((DOMAIN, MAC), mock_entry.entry_id)
    assert device is not None
    assert device.area_id == first.id
    assert mock_entry.data["area_id"] is None
    registry.async_update_device(device.id, area_id=second.id)
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    device = registry.async_get_device_by_identifier((DOMAIN, MAC), mock_entry.entry_id)
    assert device is not None
    assert device.area_id == second.id


@pytest.mark.usefixtures("mock_adapter")
async def test_no_area_leaves_device_unassigned(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    await _setup(hass, mock_entry)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, MAC), mock_entry.entry_id
    )
    assert device is not None
    assert device.area_id is None


async def test_migration_refuses_future_major(hass: HomeAssistant) -> None:
    future = MockConfigEntry(domain=DOMAIN, version=2, data={})
    current = MockConfigEntry(
        domain=DOMAIN, version=1, minor_version=CONFIG_ENTRY_MINOR_VERSION, data={}
    )
    assert await async_migrate_entry(hass, future) is False
    assert await async_migrate_entry(hass, current) is True
    future.add_to_hass(hass)
    await hass.config_entries.async_setup(future.entry_id)
    assert future.state is ConfigEntryState.MIGRATION_ERROR


@pytest.mark.usefixtures("mock_adapter")
async def test_key_store_removed_with_last_entry(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
) -> None:
    other_settings = replace(SETTINGS, host="other.example.invalid")
    other = MockConfigEntry(
        domain=DOMAIN,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        unique_id="11:22:33:44:55:66",
        title="Other",
        data=await async_encrypt_settings(hass, other_settings),
    )
    mock_entry.add_to_hass(hass)
    other.add_to_hass(hass)
    assert STORAGE_KEY in hass_storage
    await hass.config_entries.async_remove(mock_entry.entry_id)
    assert STORAGE_KEY in hass_storage
    await hass.config_entries.async_remove(other.entry_id)
    assert STORAGE_KEY not in hass_storage


async def test_integration_disabled_diagnostics_are_enabled_on_setup(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """MAC address and button entities disabled by 0.6 are switched on."""
    from homeassistant.helpers import entity_registry as er

    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    user_disabled = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{MAC}_serial_number",
        config_entry=mock_entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    old = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{MAC}_mac_address",
        config_entry=mock_entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    old_button = registry.async_get_or_create(
        "button",
        DOMAIN,
        f"{MAC}_clear_counters",
        config_entry=mock_entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.entity_id).disabled_by is None  # type: ignore[union-attr]
    assert registry.async_get(old_button.entity_id).disabled_by is None  # type: ignore[union-attr]
    assert (
        registry.async_get(user_disabled.entity_id).disabled_by  # type: ignore[union-attr]
        is er.RegistryEntryDisabler.USER
    )


@pytest.mark.usefixtures("mock_adapter")
async def test_unreadable_secret_does_not_block_key_maintenance_of_others(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A rotation that hits a damaged secret is audited and setup carries on."""
    caplog.set_level("INFO", logger="custom_components.ha_hisource_managed_switches")
    with patch(
        "custom_components.ha_hisource_managed_switches.async_maintain_keys",
        AsyncMock(side_effect=SecretUnavailableError),
    ):
        await _setup(hass, mock_entry)
    assert mock_entry.state is ConfigEntryState.LOADED
    assert "audit event=key_rotation outcome=failure" in caplog.text


async def test_read_only_entities_replaced_by_controls_are_removed(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Old diagnostics of Loop Prevention, Jumbo Frame, EEE and MTU are pruned."""
    from homeassistant.helpers import entity_registry as er

    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    stale = [
        registry.async_get_or_create(
            platform, DOMAIN, f"{MAC}{suffix}", config_entry=mock_entry
        ).entity_id
        for platform, suffix in (
            ("binary_sensor", "_loop_prevention"),
            ("binary_sensor", "_jumbo_frame"),
            ("binary_sensor", "_port3_port_eee"),
            ("sensor", "_jumbo_mtu"),
        )
    ]
    kept = registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{MAC}_port_isolate", config_entry=mock_entry
    ).entity_id
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert all(registry.async_get(entity_id) is None for entity_id in stale)
    assert registry.async_get(kept) is not None
    # The controls that replace them keep the same unique ids on their platforms.
    assert registry.async_get_entity_id("switch", DOMAIN, f"{MAC}_loop_prevention")
    assert registry.async_get_entity_id("select", DOMAIN, f"{MAC}_jumbo_mtu")
    assert registry.async_get_entity_id("switch", DOMAIN, f"{MAC}_port3_port_eee")


@pytest.mark.usefixtures("mock_adapter")
async def test_connection_sensor_is_replaced_by_connectivity(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The old enum sensor goes; similar keys and another switch are not touched."""
    from homeassistant.helpers import entity_registry as er

    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    stale = registry.async_get_or_create(
        "sensor", DOMAIN, f"{MAC}_connection_state", config_entry=mock_entry
    ).entity_id
    cloud = registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{MAC}_cloud_connection", config_entry=mock_entry
    ).entity_id
    other_entry = MockConfigEntry(domain=DOMAIN, unique_id="00:00:5e:00:53:99")
    other_entry.add_to_hass(hass)
    other = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "00:00:5e:00:53:99_connection_state",
        config_entry=other_entry,
    ).entity_id
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(stale) is None
    assert registry.async_get(cloud) is not None
    assert registry.async_get(other) is not None
    new = registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{MAC}_node_connectivity"
    )
    assert new == "binary_sensor.lab_switch_connectivity"
    # A second load finds nothing left to remove and keeps the new entity.
    assert await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(new) is not None


@pytest.mark.usefixtures("mock_adapter")
async def test_home_assistant_stop_logs_out(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A stop frees the session slot; entries are not unloaded at that point."""
    await _setup(hass, mock_entry)
    fake_port.async_close.assert_not_awaited()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    fake_port.async_close.assert_awaited_once()
