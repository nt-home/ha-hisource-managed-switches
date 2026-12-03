"""Redacted diagnostics download."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import HiSourceConfigEntry

TO_REDACT = {
    "host",
    "port",
    "username",
    "password",
    "pinned_fingerprint",
    "cookie",
    "mac",
    "serial",
    "unique_id",
    "title",
    "area_id",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HiSourceConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for one switch."""
    coordinator = entry.runtime_data
    interval = coordinator.update_interval
    return {
        "entry": async_redact_data(
            {
                "data": dict(entry.data),
                "options": dict(entry.options),
                "unique_id": entry.unique_id,
                "title": entry.title,
            },
            TO_REDACT,
        ),
        "firmware": coordinator.data.identity.firmware,
        "port_count": len(coordinator.data.ports),
        # Feature flags only: no MAC, serial, IP, netmask, gateway or DNS.
        "system": asdict(coordinator.data.system),
        "last_update_success": coordinator.last_update_success,
        "last_refresh_seconds": coordinator.last_refresh_seconds,
        "consecutive_failures": coordinator.consecutive_failures,
        "last_error_class": coordinator.last_error_class,
        "update_interval_seconds": interval.total_seconds() if interval else None,
    }
