"""Config, reauth, reconfigure and options flow tests."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_smart_switches.application.credentials import (
    async_decrypt_settings,
)
from custom_components.ha_hisource_smart_switches.const import DOMAIN
from custom_components.ha_hisource_smart_switches.domain.errors import (
    CannotConnectError,
    CertificateError,
    DeviceError,
    InvalidAuthError,
    MaxSessionsError,
    ParseError,
)
from tests.conftest import HOST, IDENTITY, MAC, PASSWORD, make_snapshot

HOST_B = "switch-b.example.invalid"
USER_INPUT: dict[str, Any] = {
    "host": HOST,
    "username": "admin",
    "password": PASSWORD,
    "ssl": False,
}

ERRORS: list[tuple[Exception, str]] = [
    (CannotConnectError(), "cannot_connect"),
    (InvalidAuthError(), "invalid_auth"),
    (CertificateError(), "certificate_error"),
    (MaxSessionsError(), "max_sessions"),
    (ParseError(), "unsupported_device"),
    (DeviceError(), "unknown"),
]


async def _start(hass: HomeAssistant) -> Any:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_http(hass: HomeAssistant, fake_port: MagicMock) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Lab switch"
    data = result["data"]
    for key in ("host", "port", "username", "password"):
        assert data[key].startswith("enc:v1:")
    flat = repr(data)
    assert PASSWORD not in flat
    assert HOST not in flat
    assert "admin" not in flat
    assert data["ssl"] is False
    assert data["verify_ssl"] is True
    assert result["result"].unique_id == MAC
    settings = await async_decrypt_settings(hass, data)
    assert settings.port == 80
    assert settings.host == HOST
    fake_port.async_close.assert_awaited()


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_https_tls_step(hass: HomeAssistant) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "ssl": True}
    )
    assert result["step_id"] == "tls"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"verify_ssl": False}
    )
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"area_id": "living_room"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["area_id"] == "living_room"
    settings = await async_decrypt_settings(hass, result["data"])
    assert settings.port == 443
    assert settings.ssl is True
    assert settings.verify_ssl is False


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_explicit_port_and_untitled(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    fake_port.async_get_identity.return_value = replace(IDENTITY, name="")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "port": 8080}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["title"] == f"HiSource {MAC[-5:]}"
    settings = await async_decrypt_settings(hass, result["data"])
    assert settings.port == 8080


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
@pytest.mark.parametrize(("exc", "key"), ERRORS)
async def test_user_flow_errors_then_recover(
    hass: HomeAssistant, fake_port: MagicMock, exc: Exception, key: str
) -> None:
    fake_port.async_get_identity.side_effect = exc
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": key}
    fake_port.async_get_identity.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["step_id"] == "area"


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_tls_step_error(hass: HomeAssistant, fake_port: MagicMock) -> None:
    fake_port.async_get_identity.side_effect = CertificateError()
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "ssl": True}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"verify_ssl": True}
    )
    assert result["step_id"] == "tls"
    assert result["errors"] == {"base": "certificate_error"}


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
@pytest.mark.parametrize(
    ("override", "key"),
    [
        ({"host": "127.0.0.1"}, "invalid_host"),
        ({"host": "127.1"}, "invalid_host"),
        ({"host": "localhost"}, "invalid_host"),
        ({"host": "   "}, "invalid_host"),
        ({"password": "x" * 17}, "invalid_input"),
        ({"password": ""}, "invalid_input"),
        ({"port": 70000}, "invalid_input"),
    ],
)
async def test_user_flow_invalid_values(
    hass: HomeAssistant, fake_port: MagicMock, override: dict[str, Any], key: str
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, **override}
    )
    assert result["errors"] == {"base": key}
    fake_port.async_get_identity.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_duplicate_mac_aborts(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def _loaded(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


# --- reauth ---------------------------------------------------------------


@pytest.mark.usefixtures("mock_adapter")
async def test_reauth_success(hass: HomeAssistant, mock_entry: MockConfigEntry) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pass"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == "new-pass"
    assert settings.host == HOST
    assert "new-pass" not in repr(mock_entry.data)


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(("exc", "key"), ERRORS[:4])
async def test_reauth_errors(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    exc: Exception,
    key: str,
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.side_effect = exc
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pass"}
    )
    assert result["errors"] == {"base": key}


@pytest.mark.usefixtures("mock_adapter")
async def test_reauth_mac_mismatch(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.return_value = replace(
        IDENTITY, mac="11:22:33:44:55:66"
    )
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pass"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


# --- reconfigure ----------------------------------------------------------

RECONF: dict[str, Any] = {
    "host": HOST_B,
    "port": 8443,
    "ssl": True,
    "verify_ssl": False,
    "password": "other-pass",
}


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_success(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], RECONF)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert (settings.host, settings.port) == (HOST_B, 8443)
    assert settings.ssl is True
    assert settings.verify_ssl is False
    assert settings.password == "other-pass"
    assert settings.username == "admin"
    assert HOST_B not in repr(mock_entry.data)


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_error_then_success(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.side_effect = CannotConnectError()
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], RECONF)
    assert result["errors"] == {"base": "cannot_connect"}
    fake_port.async_get_identity.side_effect = None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], RECONF)
    assert result["reason"] == "reconfigure_successful"


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_different_mac(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.return_value = replace(
        IDENTITY, mac="11:22:33:44:55:66"
    )
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], RECONF)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_secret_unavailable(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, data={**mock_entry.data, "host": "garbage"}
    )
    result = await mock_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "secret_unavailable"


# --- options --------------------------------------------------------------


@pytest.mark.usefixtures("mock_adapter")
async def test_options_not_loaded(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["data_schema"] is not None
    selector = result["data_schema"].schema["protected_ports"]
    assert len(selector.config["options"]) == 8
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 45, "protected_ports": ["1"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options["scan_interval"] == 45


@pytest.mark.usefixtures("mock_adapter")
async def test_options_loaded_uses_port_count(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    fake_port.async_fetch = AsyncMock(return_value=make_snapshot())
    await _loaded(hass, mock_entry)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["data_schema"] is not None
    selector = result["data_schema"].schema["protected_ports"]
    assert selector.config["options"] == ["1", "2", "3", "4", "5"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 20, "protected_ports": ["5"]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
@pytest.mark.parametrize(
    ("url", "ssl_field", "port", "ssl", "host"),
    [
        ("https://switch.example.org", False, 443, True, "switch.example.org"),
        ("https://switch.example.org/", False, 443, True, "switch.example.org"),
        ("https://switch.example.org:8443/x", False, 8443, True, "switch.example.org"),
        ("http://switch.example.org", True, 80, False, "switch.example.org"),
    ],
)
async def test_user_flow_accepts_url(
    hass: HomeAssistant,
    url: str,
    ssl_field: bool,
    port: int,
    ssl: bool,
    host: str,
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "host": url, "ssl": ssl_field}
    )
    if ssl:
        assert result["step_id"] == "tls"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"verify_ssl": True}
        )
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    settings = await async_decrypt_settings(hass, result["data"])
    assert (settings.host, settings.port, settings.ssl) == (host, port, ssl)


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_rejects_bad_url(hass: HomeAssistant) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "host": "ftp://switch.example.org"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_host"}


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_accepts_url_and_rejects_bad(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**RECONF, "host": "ftp://x.example.org"}
    )
    assert result["errors"] == {"base": "invalid_host"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**RECONF, "host": "https://switch-b.example.org", "ssl": False, "port": 1},
    )
    assert result["reason"] == "reconfigure_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert (settings.host, settings.ssl) == ("switch-b.example.org", True)
