"""Integration actions (administrator only)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.const import ATTR_DOMAIN, EVENT_CALL_SERVICE
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .application.audit import async_audit_refusal, audit
from .application.credentials import async_rotate_key
from .const import (
    DOMAIN,
    REBOOT_WAIT_DEFAULT_SECONDS,
    REBOOT_WAIT_MAX_SECONDS,
    REBOOT_WAIT_MIN_SECONDS,
)
from .domain.errors import DeviceError, RebootPendingError, SecretUnavailableError

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import Event, HomeAssistant, ServiceCall

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

SERVICE_REFRESH_NOW = "refresh_now"
SERVICE_ROTATE_KEY = "rotate_secret_key"
SERVICE_REBOOT_NODE = "reboot_node"

ATTR_DEVICE_ID = "device_id"
ATTR_WAIT = "wait_for_online"
ATTR_TIMEOUT = "timeout"

_REBOOT_SCHEMA = probatio.Schema(
    {
        probatio.Required(ATTR_DEVICE_ID): probatio.All(cv.ensure_list, [cv.string]),
        probatio.Optional(ATTR_WAIT, default=False): cv.boolean,
        probatio.Optional(
            ATTR_TIMEOUT, default=REBOOT_WAIT_DEFAULT_SECONDS
        ): probatio.All(
            probatio.Coerce(int),
            probatio.Range(min=REBOOT_WAIT_MIN_SECONDS, max=REBOOT_WAIT_MAX_SECONDS),
        ),
    }
)


async def _async_refresh_now(call: ServiceCall) -> None:
    entries: list[HiSourceConfigEntry] = call.hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    if not entries:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="no_device")
    for entry in entries:
        audit("refresh", "requested", entry.entry_id, call.context.user_id)
        await entry.runtime_data.async_request_refresh()


async def _async_rotate_key(call: ServiceCall) -> None:
    user_id = call.context.user_id
    try:
        await async_rotate_key(call.hass)
    except SecretUnavailableError as exc:
        audit("key_rotation", "failure", None, user_id)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="secret_unavailable"
        ) from exc
    audit("key_rotation", "success", None, user_id)


def _resolve_coordinators(
    call: ServiceCall,
) -> list[HiSourceCoordinator]:
    """Return the coordinator of every selected device, or refuse the call."""
    registry = dr.async_get(call.hass)
    loaded: list[HiSourceConfigEntry] = call.hass.config_entries.async_loaded_entries(
        DOMAIN
    )
    found: list[HiSourceCoordinator] = []
    for device_id in dict.fromkeys(call.data[ATTR_DEVICE_ID]):
        device = registry.async_get(device_id)
        macs = {i[1] for i in (device.identifiers if device else ()) if i[0] == DOMAIN}
        coordinator = next(
            (
                entry.runtime_data
                for entry in loaded
                if entry.runtime_data.data.identity.mac in macs
            ),
            None,
        )
        if coordinator is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="unknown_node"
            )
        found.append(coordinator)
    return found


async def _async_reboot_node(call: ServiceCall) -> None:
    """Reboot the selected switches at once and optionally wait for them."""
    targets = _resolve_coordinators(call)
    timeout = call.data[ATTR_TIMEOUT] if call.data[ATTR_WAIT] else None
    results = await asyncio.gather(
        *(
            coordinator.async_reboot(call.context, wait_timeout=timeout)
            for coordinator in targets
        ),
        return_exceptions=True,
    )
    for result in results:
        if isinstance(result, BaseException):
            if isinstance(result, DeviceError):
                key = (
                    "reboot_pending"
                    if isinstance(result, RebootPendingError)
                    else "command_failed"
                )
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key=key
                ) from result
            raise result


@callback
def _is_own_action(event_data: Mapping[str, Any]) -> bool:
    """Return True for a call of one of this integration's actions."""
    return bool(event_data[ATTR_DOMAIN] == DOMAIN)


def async_register_actions(hass: HomeAssistant) -> None:
    """Register the actions once, from ``async_setup``, and audit refused calls."""

    async def _audit_call(event: Event) -> None:
        # Home Assistant refuses a non-administrator before the action runs, so
        # the refusal is recorded from the event it fires for every call.
        await async_audit_refusal(hass, event.context.user_id)

    hass.bus.async_listen(EVENT_CALL_SERVICE, _audit_call, event_filter=_is_own_action)
    async_register_admin_service(hass, DOMAIN, SERVICE_REFRESH_NOW, _async_refresh_now)
    async_register_admin_service(hass, DOMAIN, SERVICE_ROTATE_KEY, _async_rotate_key)
    async_register_admin_service(
        hass, DOMAIN, SERVICE_REBOOT_NODE, _async_reboot_node, _REBOOT_SCHEMA
    )
