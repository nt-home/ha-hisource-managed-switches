"""Probe a switch before a config entry is created."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..domain.errors import ParseError, UnsupportedDeviceError
from ..domain.validation import validate_credential, validate_host, validate_port
from ..infrastructure.tls import async_fetch_fingerprint
from .factory import create_adapter

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..domain.models import ConnectionSettings, DeviceIdentity


def validate_settings(settings: ConnectionSettings) -> ConnectionSettings:
    """Validate every user supplied value before any network call."""
    validate_host(settings.host)
    validate_port(settings.port)
    validate_credential(settings.username, "username")
    validate_credential(settings.password, "password")
    return settings


async def async_probe_device(
    hass: HomeAssistant, settings: ConnectionSettings
) -> DeviceIdentity:
    """Log in, fetch a protected page and read the MAC; always log out again."""
    validate_settings(settings)
    adapter = create_adapter(hass, settings)
    try:
        return await adapter.async_get_identity()
    except ParseError as exc:
        raise UnsupportedDeviceError from exc
    finally:
        await adapter.async_close()


async def async_pin_certificate(host: str, port: int) -> str:
    """Return the fingerprint of the certificate the switch presents now.

    Raises:
        CannotConnectError: The host did not present a TLS certificate.
    """
    validate_host(host)
    validate_port(port)
    return await async_fetch_fingerprint(host, port)
