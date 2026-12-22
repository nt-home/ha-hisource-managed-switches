"""Attribution of events to the user or automation behind an action."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from unittest.mock import MagicMock

import pytest
from homeassistant.core import Context, Event, HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.ha_hisource_managed_switches.const import DOMAIN, EVENT_BUS_NAME
from custom_components.ha_hisource_managed_switches.domain.models import (
    LoopPrevention,
    SystemSettings,
)

from .conftest import make_snapshot

DEVICE = "event.lab_switch_device_events"
PORT_1 = "event.lab_switch_port_1_events"
PORT_2 = "event.lab_switch_port_2_events"
Call = Callable[[str, str, dict[str, object], Context], Awaitable[None]]


@pytest.fixture
async def bus_events(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> list[Event]:
    """Load a switch whose features were all read; collect its bus events."""
    mock_adapter.async_fetch.return_value = make_snapshot(
        system=SystemSettings(loop_prevention=True, jumbo_enabled=True, jumbo_mtu_kb=9),
        eee=(True,) * 5,
    )
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return async_capture_events(hass, EVENT_BUS_NAME)


@pytest.fixture
def call(hass: HomeAssistant, bus_events: list[Event]) -> Call:
    """Return a caller that runs one action in a given context."""

    async def _call(
        domain: str, service: str, data: dict[str, object], context: Context
    ) -> None:
        await hass.services.async_call(
            domain, service, data, blocking=True, context=context
        )
        await hass.async_block_till_done()

    return _call


@pytest.mark.parametrize(
    ("domain", "service", "target", "extra", "kind", "event_entity"),
    [
        (
            "switch",
            "turn_off",
            "switch.lab_switch_port_1_enabled",
            {},
            "port_disabled",
            PORT_1,
        ),
        (
            "switch",
            "turn_off",
            "switch.lab_switch_port_1_eee",
            {},
            "port_eee_disabled",
            PORT_1,
        ),
        (
            "switch",
            "turn_off",
            "switch.lab_switch_feature_loop_prevention",
            {},
            "loop_prevention_disabled",
            DEVICE,
        ),
        (
            "select",
            "select_option",
            "select.lab_switch_feature_jumbo_frame_mtu",
            {"option": "12"},
            "jumbo_mtu_changed",
            DEVICE,
        ),
        (
            "button",
            "press",
            "button.lab_switch_purge_counters",
            {},
            "counters_reset",
            DEVICE,
        ),
        (
            "button",
            "press",
            "button.lab_switch_reboot",
            {},
            "node_reboot_requested",
            DEVICE,
        ),
    ],
)
async def test_action_events_carry_the_callers_context(
    hass: HomeAssistant,
    call: Call,
    bus_events: list[Event],
    fake_port: MagicMock,
    hass_admin_user: object,
    domain: str,
    service: str,
    target: str,
    extra: dict[str, object],
    kind: str,
    event_entity: str,
) -> None:
    """The bus event and the event entity name the user who acted."""
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    fake_port.async_set_loop_prevention.return_value = LoopPrevention(
        False, "00:00", (0,) * 5
    )
    context = Context(user_id=hass_admin_user.id)  # type: ignore[attr-defined]
    await call(domain, service, {"entity_id": target, **extra}, context)
    fired = [e for e in bus_events if e.data["type"] == kind]
    assert [e.context.id for e in fired] == [context.id]
    assert fired[0].context.user_id == context.user_id
    state = hass.states.get(event_entity)
    assert state is not None
    assert state.attributes["event_type"] == kind
    assert state.context.id == context.id


async def test_reboot_action_event_carries_the_context(
    hass: HomeAssistant,
    call: Call,
    bus_events: list[Event],
    mock_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The reboot_node action is attributed like the button."""
    device = dr.async_entries_for_config_entry(device_registry, mock_entry.entry_id)[0]
    context = Context()
    await call(DOMAIN, "reboot_node", {"device_id": device.id}, context)
    assert [e.context.id for e in bus_events] == [context.id]


async def test_coalesced_port_changes_keep_their_own_context(
    hass: HomeAssistant, call: Call, bus_events: list[Event], fake_port: MagicMock
) -> None:
    """Two changes merged into one write stay attributed to their own callers."""
    fake_port.async_set_ports_enabled.return_value = (False, False, True, False, True)
    first, second = Context(), Context()
    await asyncio.gather(
        *(
            call(
                "switch",
                "turn_off",
                {"entity_id": f"switch.lab_switch_port_{port}_enabled"},
                context,
            )
            for port, context in ((1, first), (2, second))
        )
    )
    fake_port.async_set_ports_enabled.assert_awaited_once()
    by_port = {e.data["port"]: e.context.id for e in bus_events}
    assert by_port == {1: first.id, 2: second.id}


async def test_later_detected_change_is_not_attributed_to_the_caller(
    hass: HomeAssistant,
    call: Call,
    bus_events: list[Event],
    fake_port: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """A change found by a refresh right after an action gets its own context."""
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    context = Context()
    await call(
        "switch",
        "turn_off",
        {"entity_id": "switch.lab_switch_port_1_enabled"},
        context,
    )
    fake_port.async_fetch.return_value = make_snapshot(
        link=(0, 1, 1, 0, 1), admin=(0, 1, 1, 0, 1)
    )
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert bus_events[-1].data["type"] == "link_down"
    assert bus_events[-1].context.id != context.id
    state = hass.states.get(PORT_1)
    assert state is not None
    assert state.attributes["event_type"] == "link_down"
    assert state.context.id != context.id
