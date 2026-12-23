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

# Fixed sentences in sentence case; the Activity card shows them beside the name.
_PORT_MESSAGES: dict[str, str] = {
    "link_up": "Port {port} link is up",
    "link_down": "Port {port} link is down",
    "port_enabled": "Port {port} was enabled",
    "port_disabled": "Port {port} was disabled",
    "port_speed_changed": "Port {port} link speed changed to {new}",
    "port_loop_detected": "Port {port} detected a network loop",
    "port_loop_cleared": "Port {port} network loop cleared",
    "port_eee_enabled": "Port {port} EEE was enabled",
    "port_eee_disabled": "Port {port} EEE was disabled",
    "client_joined": "Client {client} connected on port {port}",
    "client_left": "Client {client} disconnected from port {port}",
}
_DEVICE_MESSAGES: dict[str, str] = {
    "device_unreachable": "Stopped answering",
    "device_recovered": "Answers again",
    "node_online": "Came back online",
    "node_offline": "Went offline",
    "node_rebooted": "Rebooted",
    "node_reboot_requested": "Reboot requested",
    "node_firmware_updated": "Updated to firmware {new}",
    "counters_reset": "Counters were reset",
    "authentication_failed": "Sign-in failed",
    "uplink_changed": "Uplink port changed from port {previous} to port {new}",
    "node_reboot_failed": "Did not reboot (no sign of a reboot was seen)",
    "loop_prevention_enabled": "Loop prevention was enabled",
    "loop_prevention_disabled": "Loop prevention was disabled",
    "jumbo_frame_enabled": "Jumbo frame was enabled",
    "jumbo_frame_disabled": "Jumbo frame was disabled",
    "jumbo_mtu_changed": "Jumbo frame MTU changed from {previous} kB to {new} kB",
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
        else kind.replace("_", " ").capitalize()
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
