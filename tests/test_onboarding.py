"""Probe and validation tests for onboarding."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.ha_hisource_managed_switches.application.audit import audit
from custom_components.ha_hisource_managed_switches.application.onboarding import (
    async_probe_device,
    validate_settings,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    InvalidAuthError,
    InvalidHostError,
    InvalidInputError,
    ParseError,
    UnsupportedDeviceError,
)
from tests.conftest import HOST, IDENTITY, PASSWORD, SETTINGS

ONBOARDING = "custom_components.ha_hisource_managed_switches.application.onboarding"


def test_validate_settings_accepts_good() -> None:
    assert validate_settings(SETTINGS) is SETTINGS


@pytest.mark.parametrize(
    ("override", "error"),
    [
        ({"host": ""}, InvalidHostError),
        ({"host": "127.0.0.1"}, InvalidHostError),
        ({"host": "127.1"}, InvalidHostError),
        ({"host": "0x7f.1"}, InvalidHostError),
        ({"host": "2130706433"}, InvalidHostError),
        ({"host": "::1"}, InvalidHostError),
        ({"host": "169.254.1.1"}, InvalidHostError),
        ({"host": "foo.localhost"}, InvalidHostError),
        ({"port": 0}, InvalidInputError),
        ({"port": 65536}, InvalidInputError),
        ({"username": ""}, InvalidInputError),
        ({"username": "u" * 17}, InvalidInputError),
        ({"password": "p" * 17}, InvalidInputError),
    ],
)
def test_validate_settings_rejects(override: dict[str, object], error: type) -> None:
    with pytest.raises(error):
        validate_settings(replace(SETTINGS, **override))  # type: ignore[arg-type]


@pytest.mark.parametrize("host", ["127.1", "127.0.0.1", "localhost", "0x7f000001"])
@pytest.mark.usefixtures("mock_adapter")
async def test_loopback_never_reaches_adapter(
    hass: HomeAssistant, fake_port: MagicMock, host: str
) -> None:
    with pytest.raises(InvalidHostError):
        await async_probe_device(hass, replace(SETTINGS, host=host))
    fake_port.async_get_identity.assert_not_awaited()
    fake_port.async_close.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter")
async def test_probe_success_closes(hass: HomeAssistant, fake_port: MagicMock) -> None:
    assert await async_probe_device(hass, SETTINGS) == IDENTITY
    fake_port.async_close.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
async def test_parse_error_is_unsupported_and_closed(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    fake_port.async_get_identity.side_effect = ParseError()
    with pytest.raises(UnsupportedDeviceError):
        await async_probe_device(hass, SETTINGS)
    fake_port.async_close.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("exc", [InvalidAuthError(), CannotConnectError()])
async def test_other_errors_propagate_and_close(
    hass: HomeAssistant, fake_port: MagicMock, exc: Exception
) -> None:
    fake_port.async_get_identity.side_effect = exc
    with pytest.raises(type(exc)):
        await async_probe_device(hass, SETTINGS)
    fake_port.async_close.assert_awaited_once()


def test_audit_record_has_only_event_outcome_entry(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO):
        audit("setup", "success", "abc123")
        audit("setup", "failure")
    messages = [r.getMessage() for r in caplog.records if "audit" in r.name]
    assert messages == [
        "audit event=setup outcome=success entry=abc123",
        "audit event=setup outcome=failure entry=-",
    ]


@pytest.mark.usefixtures("mock_adapter")
async def test_flow_audit_has_no_secrets(
    hass: HomeAssistant, fake_port: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    from homeassistant.config_entries import SOURCE_USER

    fake_port.async_get_identity.side_effect = InvalidAuthError()
    with caplog.at_level(logging.DEBUG):
        result = await hass.config_entries.flow.async_init(
            "ha_hisource_managed_switches", context={"source": SOURCE_USER}
        )
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"host": HOST, "username": "admin", "password": PASSWORD, "ssl": False},
        )
    assert "audit event=setup outcome=failure entry=-" in caplog.text
    assert PASSWORD not in caplog.text
    assert HOST not in caplog.text


@pytest.mark.usefixtures("mock_adapter")
async def test_probe_is_bounded_in_total(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    """A probe that outlasts the total limit is a connection failure, closed."""

    async def _hang() -> None:
        await asyncio.sleep(3600)

    fake_port.async_get_identity.side_effect = _hang
    with (
        patch(f"{ONBOARDING}.PROBE_TIMEOUT_SECONDS", 0.01),
        pytest.raises(CannotConnectError),
    ):
        await async_probe_device(hass, SETTINGS)
    fake_port.async_close.assert_awaited_once()
