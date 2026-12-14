"""Describe switch events for the Activity (logbook) card of the device."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.logbook import LOGBOOK_ENTRY_MESSAGE, LOGBOOK_ENTRY_NAME
from homeassistant.core import callback

from .const import DOMAIN, EVENT_BUS_NAME

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeassistant.core import Event, HomeAssistant

DEVICE_LABEL = "HiSource switch"
MAX_TEXT = 64

# Fixed sentences; the device name comes first, so each reads "<name> <message>".
_PORT_MESSAGES: dict[str, str] = {
    "link_up": "port {port} link is up",
    "link_down": "port {port} link is down",
    "port_enabled": "port {port} was enabled",
    "port_disabled": "port {port} was disabled",
    "port_speed_changed": "port {port} link speed changed to {new}",
    "port_loop_detected": "port {port} detected a network loop",
    "port_loop_cleared": "port {port} network loop cleared",
    "port_eee_enabled": "port {port} EEE was enabled",
    "port_eee_disabled": "port {port} EEE was disabled",
    "client_joined": "{client} connected on port {port}",
    "client_left": "{client} disconnected from port {port}",
}
_DEVICE_MESSAGES: dict[str, str] = {
    "device_unreachable": "stopped answering",
    "device_recovered": "answers again",
    # Same wording as ha-linksys-velop for the shared event names.
    "node_online": "came back online",
    "node_offline": "went offline",
    "node_rebooted": "rebooted",
    "node_reboot_requested": "reboot requested",
    "node_firmware_updated": "updated to firmware {new}",
    "counters_reset": "counters were reset",
    "authentication_failed": "sign-in failed",
    "uplink_changed": "uplink port changed from port {previous} to port {new}",
    "node_reboot_failed": "did not reboot (no sign of a reboot was seen)",
    "loop_prevention_enabled": "loop prevention was enabled",
    "loop_prevention_disabled": "loop prevention was disabled",
    "jumbo_frame_enabled": "jumbo frame was enabled",
    "jumbo_frame_disabled": "jumbo frame was disabled",
    "jumbo_mtu_changed": "jumbo frame MTU changed from {previous} kB to {new} kB",
}


def _clean(value: object) -> str:
    """Return untrusted text as short printable text."""
    text = "".join(ch for ch in str(value) if ch.isprintable()).strip()
    return text[:MAX_TEXT]


def describe(data: Mapping[str, Any]) -> dict[str, str]:
    """Return the logbook name and message for one integration event."""
    kind = _clean(data.get("type", ""))
    name = _clean(data.get("device_name") or "") or DEVICE_LABEL
    port = _clean(data.get("port", ""))
    new = _clean(data.get("new", ""))
    previous = _clean(data.get("previous", ""))
    client = _clean(data.get("client_mac", ""))
    template = _PORT_MESSAGES.get(kind) if port.isdecimal() else None
    template = template or _DEVICE_MESSAGES.get(kind)
    message = (
        template.format(port=port, new=new, client=client, previous=previous)
        if template
        else kind
    )
    return {LOGBOOK_ENTRY_NAME: name, LOGBOOK_ENTRY_MESSAGE: message}


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, str]]], None],
) -> None:
    """Teach the logbook how to show the bus events of this integration."""

    @callback
    def _describe(event: Event) -> dict[str, str]:
        return describe(event.data)

    async_describe_event(DOMAIN, EVENT_BUS_NAME, _describe)
