"""Integration actions (administrator only)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service import async_register_admin_service

from .application.audit import audit
from .application.credentials import async_rotate_key
from .const import DOMAIN
from .domain.errors import SecretUnavailableError

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant, ServiceCall

    from .coordinator import HiSourceConfigEntry

SERVICE_REFRESH_NOW = "refresh_now"
SERVICE_ROTATE_KEY = "rotate_secret_key"


async def _async_refresh_now(call: ServiceCall) -> None:
    entries: list[HiSourceConfigEntry] = call.hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    if not entries:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_device")
    for entry in entries:
        await entry.runtime_data.async_request_refresh()


async def _async_rotate_key(call: ServiceCall) -> None:
    try:
        await async_rotate_key(call.hass)
    except SecretUnavailableError as exc:
        audit("key_rotation", "failure")
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="secret_unavailable"
        ) from exc
    audit("key_rotation", "success")


def async_register_actions(hass: HomeAssistant) -> None:
    """Register the actions once, from ``async_setup``."""
    async_register_admin_service(hass, DOMAIN, SERVICE_REFRESH_NOW, _async_refresh_now)
    async_register_admin_service(hass, DOMAIN, SERVICE_ROTATE_KEY, _async_rotate_key)
