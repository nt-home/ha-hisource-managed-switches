"""Integration action tests."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    STORAGE_KEY,
    async_decrypt_settings,
    async_remove_key,
)
from custom_components.ha_hisource_managed_switches.const import DOMAIN
from tests.conftest import PASSWORD, SETTINGS


async def _loaded(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("service", ["refresh_now", "rotate_secret_key"])
async def test_admin_only(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_read_only_user: Any,
    service: str,
) -> None:
    await _loaded(hass, mock_entry)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            service,
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


@pytest.mark.usefixtures("mock_adapter")
async def test_refresh_now(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    before = fake_port.async_fetch.await_count
    await hass.services.async_call(DOMAIN, "refresh_now", blocking=True)
    await hass.async_block_till_done()
    assert fake_port.async_fetch.await_count > before


@pytest.mark.usefixtures("mock_adapter")
async def test_refresh_now_no_device(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    await _loaded(hass, mock_entry)
    await hass.config_entries.async_unload(mock_entry.entry_id)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "refresh_now", blocking=True)
    assert err.value.translation_key == "no_device"


@pytest.mark.usefixtures("mock_adapter")
async def test_rotate_success_no_secret_in_log(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _loaded(hass, mock_entry)
    old_key = hass_storage[STORAGE_KEY]["data"]["keys"][0]
    with caplog.at_level(logging.DEBUG):
        await hass.services.async_call(DOMAIN, "rotate_secret_key", blocking=True)
    new_key = hass_storage[STORAGE_KEY]["data"]["keys"][0]
    assert new_key != old_key
    assert "audit event=key_rotation outcome=success" in caplog.text
    for secret in (PASSWORD, old_key, new_key, SETTINGS.host):
        assert secret not in caplog.text
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == PASSWORD


@pytest.mark.usefixtures("mock_adapter")
async def test_rotate_failure(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _loaded(hass, mock_entry)
    await async_remove_key(hass)
    with caplog.at_level(logging.DEBUG), pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "rotate_secret_key", blocking=True)
    assert err.value.translation_key == "secret_unavailable"
    assert "audit event=key_rotation outcome=failure" in caplog.text
    assert PASSWORD not in caplog.text
