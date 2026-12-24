"""Config, reauth, reconfigure and options flow tests."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import probatio
import pytest
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    async_decrypt_settings,
    async_remove_key,
)
from custom_components.ha_hisource_managed_switches.config_flow import _port_value
from custom_components.ha_hisource_managed_switches.const import DOMAIN
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    CertificateError,
    DeviceError,
    InvalidAuthError,
    InvalidInputError,
    MaxSessionsError,
    ParseError,
    SecretUnavailableError,
)
from tests.conftest import HOST, IDENTITY, MAC, PASSWORD, PKG, make_snapshot

HOST_B = "switch-b.example.invalid"
USER_INPUT: dict[str, Any] = {
    "host": HOST,
    "username": "admin",
    "password": PASSWORD,
    "ssl": False,
    "verify_ssl": True,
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
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "area_id" not in result["data"]
    assert result["title"] == "HiSource AN8855 0001"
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
async def test_user_flow_https_on_one_page(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """SSL and certificate verification are chosen on the connection page."""
    caplog.set_level("INFO")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**USER_INPUT, "ssl": True, "verify_ssl": False, "pin_certificate": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "event=certificate_verification outcome=disabled" in caplog.text
    settings = await async_decrypt_settings(hass, result["data"])
    assert settings.port == 443
    assert settings.ssl is True
    assert settings.verify_ssl is False


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_verified_https_is_not_audited_as_bypass(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Verified HTTPS and plain HTTP raise no certificate bypass record."""
    caplog.set_level("INFO")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "ssl": True, "verify_ssl": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "certificate_verification" not in caplog.text


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_form_is_one_page_in_velop_order(hass: HomeAssistant) -> None:
    """Host, port, user name, password and both toggles share one form."""
    result = await _start(hass)
    assert result["step_id"] == "user"
    schema = result["data_schema"]
    assert [str(key) for key in schema.schema] == [
        "host",
        "port",
        "username",
        "password",
        "ssl",
        "verify_ssl",
        "pin_certificate",
    ]
    keys = {str(key): key for key in schema.schema}
    assert keys["port"].default is probatio.UNDEFINED
    assert keys["ssl"].default() is True
    assert keys["verify_ssl"].default() is True
    assert keys["pin_certificate"].default() is True


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_form_never_echoes_the_password(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """A failed submit keeps the typed values but not the password."""
    fake_port.async_get_identity.side_effect = InvalidAuthError()
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "port": 8080}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested["host"] == HOST
    assert suggested["port"] == 8080
    assert "password" not in suggested
    assert PASSWORD not in repr(result)


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_user_flow_explicit_port_and_untitled(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    fake_port.async_get_identity.return_value = replace(IDENTITY, name="")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "port": 8080}
    )
    assert result["title"] == "HiSource AN8855 0001"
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
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_certificate_error_stays_on_the_connection_page(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """A certificate failure re-shows the page so verification can be turned off."""
    fake_port.async_get_identity.side_effect = CertificateError()
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, "ssl": True}
    )
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "certificate_error"}
    fake_port.async_get_identity.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**USER_INPUT, "ssl": True, "verify_ssl": False, "pin_certificate": False},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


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
        ({"port": 80.5}, "invalid_input"),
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
@pytest.mark.parametrize("port", [0, 65536, 70000])
async def test_port_outside_range_is_rejected_by_the_form(
    hass: HomeAssistant, port: int
) -> None:
    """The number box refuses ports outside 1 to 65535 before any request."""
    result = await _start(hass)
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**USER_INPUT, "port": port}
        )


def test_port_value_helper() -> None:
    """An empty box means the default port; a fractional port is invalid."""
    assert _port_value("") is None
    assert _port_value(None) is None
    assert _port_value(8080.0) == 8080
    for bad in (80.5, float("nan"), float("inf")):
        with pytest.raises(InvalidInputError):
            _port_value(bad)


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
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.side_effect = exc
    result = await mock_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pass"}
    )
    assert result["errors"] == {"base": key}
    entry = mock_entry.entry_id
    assert f"event=reauthentication outcome=failure entry={entry}" in caplog.text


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
    "pin_certificate": False,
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
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_entry.add_to_hass(hass)
    fake_port.async_get_identity.return_value = replace(
        IDENTITY, mac="11:22:33:44:55:66"
    )
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], RECONF)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    entry = mock_entry.entry_id
    assert f"event=reconfiguration outcome=failure entry={entry}" in caplog.text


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


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_empty_password_keeps_the_stored_one(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """The same address with an empty password reuses the stored password."""
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested == {
        "host": HOST,
        "port": 80,
        "ssl": False,
        "verify_ssl": True,
        "pin_certificate": False,
    }
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "host": HOST,
            "port": 80,
            "ssl": False,
            "verify_ssl": True,
            "pin_certificate": False,
        },
    )
    assert result["reason"] == "reconfigure_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == PASSWORD
    assert settings.host == HOST


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_toggle_only_keeps_the_stored_password(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """Changing only the verification toggle needs no new password."""
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "host": HOST,
            "port": 80,
            "ssl": False,
            "verify_ssl": False,
            "pin_certificate": False,
            "password": "",
        },
    )
    assert result["reason"] == "reconfigure_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.verify_ssl is False
    assert settings.password == PASSWORD


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(
    "change",
    [{"host": HOST_B}, {"port": 8080}, {"ssl": True}],
    ids=["host", "port", "ssl"],
)
async def test_reconfigure_new_address_needs_the_password_again(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    change: dict[str, Any],
) -> None:
    """The stored password is never sent to a changed address unprompted."""
    mock_entry.add_to_hass(hass)
    base = {
        "host": HOST,
        "port": 80,
        "ssl": False,
        "verify_ssl": True,
        "pin_certificate": False,
    }
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**base, **change}
    )
    assert result["errors"] == {"base": "password_required"}
    fake_port.async_get_identity.assert_not_awaited()
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }
    assert "password" not in suggested
    for key, value in change.items():
        assert suggested[key] == value
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**base, **change, "password": "typed-pass"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert (
        await async_decrypt_settings(hass, mock_entry.data)
    ).password == "typed-pass"


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_empty_port_uses_the_default(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """An empty port means 443 when SSL is on."""
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "host": HOST,
            "ssl": True,
            "verify_ssl": True,
            "pin_certificate": False,
            "password": "typed-pass",
        },
    )
    assert result["reason"] == "reconfigure_successful"
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert (settings.port, settings.ssl) == (443, True)


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_certificate_bypass_is_audited(
    hass: HomeAssistant, mock_entry: MockConfigEntry, caplog: pytest.LogCaptureFixture
) -> None:
    """Turning verification off on an SSL switch leaves an audit record."""
    caplog.set_level("INFO")
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**RECONF, "host": HOST, "port": 443, "ssl": True, "verify_ssl": False},
    )
    assert result["reason"] == "reconfigure_successful"
    assert "event=certificate_verification outcome=disabled" in caplog.text


# --- options --------------------------------------------------------------


def _section_keys(result: Any) -> dict[str, dict[str, Any]]:
    """Return {section: {field: schema key}} of an options form."""
    return {
        str(name): {str(key): key for key in section.schema.schema}
        for name, section in result["data_schema"].schema.items()
    }


@pytest.mark.usefixtures("mock_adapter")
async def test_options_not_loaded(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    # The switch device exists only once the entry has loaded.
    assert list(_section_keys(result)) == ["refresh", "ports", "clients"]
    ports = result["data_schema"].schema["ports"].schema.schema
    selector = next(iter(ports.values()))
    assert len(selector.config["options"]) == 8
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 45, "slow_interval": 20},
            "ports": {"protected_ports": ["1"]},
            "clients": {},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options == {
        "scan_interval": 45,
        "slow_interval": 20,
        "protected_ports": ["1"],
        "client_events": False,
        "track_all_clients": False,
        "consider_home": 180,
    }


@pytest.mark.usefixtures("mock_adapter")
async def test_options_refresh_section_defaults_and_bounds(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The Refresh section holds seconds and minutes boxes with the defaults."""
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    keys = _section_keys(result)["refresh"]
    assert keys["scan_interval"].default() == 30
    assert keys["slow_interval"].default() == 10
    refresh = result["data_schema"].schema["refresh"].schema.schema
    seconds, minutes = refresh[keys["scan_interval"]], refresh[keys["slow_interval"]]
    assert (seconds.config["min"], seconds.config["max"]) == (10, 600)
    assert seconds.config["unit_of_measurement"] == "s"
    assert (minutes.config["min"], minutes.config["max"]) == (5, 1440)
    assert minutes.config["unit_of_measurement"] == "min"
    assert result["data_schema"].schema["refresh"].options == {"collapsed": False}


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(
    "refresh",
    [
        {"scan_interval": 9, "slow_interval": 10},
        {"scan_interval": 601, "slow_interval": 10},
        {"scan_interval": 30, "slow_interval": 4},
        {"scan_interval": 30, "slow_interval": 1441},
    ],
)
async def test_options_refresh_out_of_range_is_rejected(
    hass: HomeAssistant, mock_entry: MockConfigEntry, refresh: dict[str, int]
) -> None:
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "refresh": refresh,
                "ports": {"protected_ports": []},
                "clients": {},
            },
        )


@pytest.mark.usefixtures("mock_adapter")
async def test_options_stored_values_are_the_form_defaults(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The form opens on the saved options, flat keys mapped into sections."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry,
        options={"scan_interval": 45, "slow_interval": 60, "protected_ports": ["2"]},
    )
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    keys = _section_keys(result)
    assert keys["refresh"]["scan_interval"].default() == 45
    assert keys["refresh"]["slow_interval"].default() == 60
    assert keys["ports"]["protected_ports"].default() == ["2"]


@pytest.mark.usefixtures("mock_adapter")
async def test_options_loaded_uses_port_count_and_assigns_the_area(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
) -> None:
    fake_port.async_fetch = AsyncMock(return_value=make_snapshot())
    await _loaded(hass, mock_entry)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    assert list(_section_keys(result)) == ["device", "refresh", "ports", "clients"]
    ports = result["data_schema"].schema["ports"].schema.schema
    selector = next(iter(ports.values()))
    assert selector.config["options"] == ["1", "2", "3", "4", "5"]
    area = ar.async_get(hass).async_create("Dining room")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 20, "slow_interval": 15},
            "ports": {"protected_ports": ["5"]},
            "clients": {},
            "device": {"area_id": area.id},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, MAC), mock_entry.entry_id
    )
    assert device is not None
    assert device.area_id == area.id
    assert mock_entry.runtime_data.update_interval.total_seconds() == 20
    # The form now offers the current area as a suggestion and allows clearing it.
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    device_key = _section_keys(result)["device"]["area_id"]
    assert device_key.description == {"suggested_value": area.id}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 20, "slow_interval": 15},
            "ports": {"protected_ports": ["5"]},
            "clients": {},
            "device": {},
        },
    )
    await hass.async_block_till_done()
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, MAC), mock_entry.entry_id
    )
    assert device is not None
    assert device.area_id is None


@pytest.mark.usefixtures("mock_adapter")
async def test_options_unchanged_area_is_left_alone(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    fake_port.async_fetch = AsyncMock(return_value=make_snapshot())
    await _loaded(hass, mock_entry)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 30, "slow_interval": 10},
            "ports": {},
            "clients": {},
            "device": {},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["protected_ports"] == []


@pytest.mark.usefixtures("mock_adapter")
async def test_slow_interval_option_reaches_the_adapter(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The saved minutes are handed to the adapter as seconds at setup."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_entry, options={"slow_interval": 25})
    with patch(f"{PKG}.create_adapter", return_value=MagicMock()) as factory:
        factory.return_value.async_get_identity = AsyncMock(return_value=IDENTITY)
        factory.return_value.async_fetch = AsyncMock(return_value=make_snapshot())
        assert await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    assert factory.call_args.args[2] == 25 * 60


async def test_options_form_serialises_for_the_frontend(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Every top-level field is a collapsible section the frontend can draw."""
    with patch(f"{PKG}.create_adapter", return_value=fake_port):
        await _loaded(hass, mock_entry)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    fields = probatio.to_field_list(
        result["data_schema"], custom_serializer=cv.custom_serializer
    )
    assert [f["name"] for f in fields] == ["device", "refresh", "ports", "clients"]
    assert all(f["type"] == "expandable" for f in fields)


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
    assert result["type"] is FlowResultType.CREATE_ENTRY
    settings = await async_decrypt_settings(hass, result["data"])
    assert (settings.host, settings.port, settings.ssl) == (host, port, ssl)
    assert settings.verify_ssl is True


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
    # The URL decides: the port the form was filled with belongs to the old address.
    assert (settings.host, settings.port, settings.ssl) == (
        "switch-b.example.org",
        443,
        True,
    )


@pytest.mark.usefixtures("mock_adapter")
async def test_reauth_aborts_when_the_key_store_is_gone(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A lost key store ends reauth with a clear reason instead of a form loop."""
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reauth_flow(hass)
    await async_remove_key(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pass"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "secret_unavailable"


@pytest.mark.usefixtures("mock_adapter")
async def test_user_flow_aborts_when_the_key_store_is_damaged(
    hass: HomeAssistant,
) -> None:
    """An unreadable key store is explained instead of failing the flow."""
    result = await _start(hass)
    with patch(f"{PKG}.config_flow.async_encrypt_settings") as encrypt:
        encrypt.side_effect = SecretUnavailableError
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "secret_unavailable"


@pytest.mark.usefixtures("mock_adapter")
async def test_options_keep_a_high_protected_port_while_not_loaded(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A stored port above the fallback count can still be saved."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={"protected_ports": ["12"]}
    )
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 45, "slow_interval": 20},
            "ports": {},
            "clients": {},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_entry.options["protected_ports"] == ["12"]


@pytest.mark.usefixtures("mock_adapter")
async def test_options_with_a_fraction_show_an_error(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """The number box lets fractions through; they are refused, not rounded."""
    mock_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "refresh": {"scan_interval": 30.5, "slow_interval": 10},
            "ports": {"protected_ports": []},
            "clients": {},
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_input"}
    assert not mock_entry.options
