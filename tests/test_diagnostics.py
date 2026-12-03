"""Diagnostics redaction tests."""

from __future__ import annotations

import json

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.diagnostics import (
    async_get_config_entry_diagnostics,
)
from tests.conftest import HOST, IDENTITY, MAC, PASSWORD


@pytest.mark.usefixtures("mock_adapter")
async def test_diagnostics_redacted(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    result = await async_get_config_entry_diagnostics(hass, mock_entry)
    text = json.dumps(result)
    for secret in (
        HOST,
        PASSWORD,
        "admin",
        MAC,
        IDENTITY.serial,
        IDENTITY.ip_address,
        "enc:v1:",
        "Lab switch",
    ):
        assert secret not in text
    data = result["entry"]["data"]
    for key in ("host", "port", "username", "password"):
        assert data[key] == "**REDACTED**"
    assert result["entry"]["unique_id"] == "**REDACTED**"
    assert result["firmware"] == IDENTITY.firmware
    assert result["port_count"] == 5
    assert "last_refresh_seconds" in result
    assert result["consecutive_failures"] == 0
    assert result["last_update_success"] is True
    assert result["update_interval_seconds"] == 30
