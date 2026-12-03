"""Repair issue tests."""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    async_encrypt_settings,
)
from custom_components.ha_hisource_managed_switches.application.issues import (
    sync_certificate_issue,
)
from custom_components.ha_hisource_managed_switches.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    ISSUE_CERT_VERIFICATION_DISABLED,
)
from tests.conftest import MAC, SETTINGS


async def _entry(hass: HomeAssistant, *, ssl: bool, verify: bool) -> MockConfigEntry:
    data = await async_encrypt_settings(
        hass, replace(SETTINGS, ssl=ssl, verify_ssl=verify)
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        unique_id=MAC,
        data=data,
    )
    entry.add_to_hass(hass)
    return entry


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> object:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"{ISSUE_CERT_VERIFICATION_DISABLED}_{entry.entry_id}"
    )


@pytest.mark.parametrize(
    ("ssl", "verify", "expected"),
    [
        (True, False, True),
        (True, True, False),
        (False, False, False),
        (False, True, False),
    ],
)
async def test_issue_only_when_ssl_on_and_verify_off(
    hass: HomeAssistant, ssl: bool, verify: bool, expected: bool
) -> None:
    entry = await _entry(hass, ssl=ssl, verify=verify)
    sync_certificate_issue(hass, entry)
    assert (_issue(hass, entry) is not None) is expected


async def test_issue_cleared_when_verification_enabled(hass: HomeAssistant) -> None:
    entry = await _entry(hass, ssl=True, verify=False)
    sync_certificate_issue(hass, entry)
    assert _issue(hass, entry) is not None
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "verify_ssl": True}
    )
    sync_certificate_issue(hass, entry)
    assert _issue(hass, entry) is None


@pytest.mark.usefixtures("mock_adapter")
async def test_issue_raised_during_setup(hass: HomeAssistant) -> None:
    entry = await _entry(hass, ssl=True, verify=False)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(hass, entry) is not None
