"""Security controls: no secret ever leaves the vault in plaintext."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.components.diagnostics import REDACTED
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.json import json_dumps

from custom_components.ha_hisource_managed_switches.const import (
    DOMAIN,
    SENSITIVE_KEYS,
)
from custom_components.ha_hisource_managed_switches.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    InvalidAuthError,
)

from .conftest import HOST, MAC, PASSWORD, make_snapshot

pytestmark = pytest.mark.security


def _states_text(hass: HomeAssistant) -> str:
    return json_dumps(
        [
            {"id": s.entity_id, "state": s.state, "attrs": dict(s.attributes)}
            for s in hass.states.async_all()
        ]
    )


@pytest.mark.usefixtures("mock_adapter")
async def test_no_secret_in_logs_states_diagnostics_or_entry(
    hass: HomeAssistant,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Run a full session and scan every observable output for secrets."""
    caplog.set_level(logging.DEBUG)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"host": HOST, "username": "admin", "password": PASSWORD, "ssl": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is ConfigEntryState.LOADED
    coordinator = entry.runtime_data

    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.lab_switch_port_1_enabled"},
        blocking=True,
    )
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(4):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 0, 0, 0, 0))
    await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    await hass.services.async_call(DOMAIN, "refresh_now", {}, blocking=True)
    await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    cipher_values = [str(entry.data[key]) for key in SENSITIVE_KEYS]
    assert all(cipher_values)
    assert len(set(cipher_values)) == len(cipher_values)

    outputs = {
        "logs": caplog.text + "\n".join(r.getMessage() for r in caplog.records),
        "states": _states_text(hass),
        "diagnostics": json.dumps(diagnostics, default=str),
    }
    for name, text in outputs.items():
        for secret in (PASSWORD, HOST):
            assert secret not in text, f"{secret!r} leaked into {name}"
        for cipher in cipher_values:
            assert cipher not in text, f"ciphertext leaked into {name}"
    assert MAC not in outputs["diagnostics"]
    assert diagnostics["entry"]["data"]["password"] == REDACTED
    assert diagnostics["entry"]["data"]["host"] == REDACTED


@pytest.mark.usefixtures("mock_adapter")
async def test_entry_data_holds_only_ciphertext(
    hass: HomeAssistant, mock_entry: Any
) -> None:
    """Sensitive entry values are encrypted and decrypt back to the originals."""
    from custom_components.ha_hisource_managed_switches.application.credentials import (
        async_decrypt_settings,
    )

    mock_entry.add_to_hass(hass)
    stored = json.dumps(dict(mock_entry.data))
    for plain in (PASSWORD, HOST, "admin"):
        assert plain not in stored
    for key in SENSITIVE_KEYS:
        assert isinstance(mock_entry.data[key], str)
        assert mock_entry.data[key] not in (PASSWORD, HOST, "admin", "80")
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == PASSWORD
    assert settings.host == HOST


@pytest.mark.usefixtures("mock_adapter")
async def test_repr_of_settings_hides_password(hass: HomeAssistant) -> None:
    """ConnectionSettings never prints the password."""
    from .conftest import SETTINGS

    assert PASSWORD not in repr(SETTINGS)


@pytest.mark.usefixtures("mock_adapter")
async def test_audit_records_carry_no_secret(
    hass: HomeAssistant,
    mock_entry: Any,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Audit lines name the event and entry only."""
    audit_logger = "custom_components.ha_hisource_managed_switches.audit"
    caplog.set_level(logging.INFO, logger=audit_logger)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, True)
    await mock_entry.runtime_data.async_set_port_enabled(1, enabled=False)
    lines = [r.getMessage() for r in caplog.records if r.name == audit_logger]
    assert any("event=port_change outcome=success" in line for line in lines)
    for line in lines:
        assert HOST not in line
        assert PASSWORD not in line
