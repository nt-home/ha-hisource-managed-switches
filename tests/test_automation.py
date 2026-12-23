"""Real automations and the real logbook on top of the integration's events."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_capture_events

from custom_components.ha_hisource_managed_switches.const import (
    DOMAIN,
    EVENT_BUS_NAME,
    REBOOT_CONFIRM_SECONDS,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
)

from .conftest import make_snapshot

PORT_1 = "event.lab_switch_port_1_events"
DEVICE = "event.lab_switch_device_events"
SEEN = "seen_by_automation"


@pytest.fixture(autouse=True)
def _own_config_dir(hass: HomeAssistant, tmp_path: Path) -> None:
    """Keep the blueprints the automation integration writes out of the repository."""
    hass.config.config_dir = str(tmp_path)


async def _load(
    hass: HomeAssistant, entry: MockConfigEntry, trigger: dict[str, Any], sensor: str
) -> list[Any]:
    """Load the switch and an automation that reports the state it can see."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "mode": "queued",
                "triggers": trigger,
                "actions": {
                    "event": SEEN,
                    "event_data_template": {"state": f"{{{{ states('{sensor}') }}}}"},
                },
            }
        },
    )
    await hass.async_block_till_done()
    return async_capture_events(hass, SEEN)


def _received(entity_id: str, *kinds: str) -> dict[str, Any]:
    return {
        "trigger": "event.received",
        "target": {"entity_id": entity_id},
        "options": {"event_type": list(kinds)},
    }


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(
    "trigger",
    [
        _received(PORT_1, "link_down"),
        {
            "trigger": "event",
            "event_type": EVENT_BUS_NAME,
            "event_data": {"type": "link_down", "port": 1},
        },
    ],
    ids=["event entity", "bus event"],
)
async def test_automation_sees_the_state_its_event_reports(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    trigger: dict[str, Any],
) -> None:
    """A condition or template on the port agrees with the event that triggered."""
    link = "binary_sensor.lab_switch_port_1_link"
    seen = await _load(hass, mock_entry, trigger, link)
    assert hass.states.get(link).state == "on"  # type: ignore[union-attr]
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 1, 1, 0, 1))
    await mock_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["state"] for e in seen] == ["off"]


@pytest.mark.usefixtures("mock_adapter")
async def test_every_event_of_one_refresh_triggers(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Two events of one refresh on one entity start the automation twice."""
    seen = await _load(
        hass,
        mock_entry,
        _received(DEVICE, "device_recovered", "node_online"),
        "sensor.lab_switch_availability",
    )
    coordinator = mock_entry.runtime_data
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(3):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["state"] for e in seen] == ["online", "online"]


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("state", ["off", "on"])
async def test_connectivity_state_triggers_an_automation(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock, state: str
) -> None:
    """Losing and regaining the switch each start a state trigger exactly once."""
    connectivity = "binary_sensor.lab_switch_connectivity"
    trigger = {"trigger": "state", "entity_id": connectivity, "to": state}
    seen = await _load(hass, mock_entry, trigger, connectivity)
    coordinator = mock_entry.runtime_data
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(4):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    for _ in range(2):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert [e.data["state"] for e in seen] == [state]


@pytest.mark.usefixtures("mock_adapter")
async def test_automation_sees_the_state_a_write_reports(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """The port switch already shows the new state when port_disabled fires."""
    switch = "switch.lab_switch_port_1_enabled"
    seen = await _load(hass, mock_entry, _received(PORT_1, "port_disabled"), switch)
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": switch}, blocking=True
    )
    await hass.async_block_till_done()
    assert [e.data["state"] for e in seen] == ["off"]


@pytest.mark.usefixtures("mock_adapter")
async def test_write_events_still_fire_after_a_cancelled_refresh(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A refresh cancelled half way never leaves events held back."""
    switch = "switch.lab_switch_port_1_enabled"
    seen = await _load(hass, mock_entry, _received(PORT_1, "port_disabled"), switch)
    started = asyncio.Event()

    async def _hang() -> None:
        started.set()
        await asyncio.Event().wait()

    fake_port.async_fetch.side_effect = _hang
    task = asyncio.create_task(mock_entry.runtime_data.async_refresh())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    fake_port.async_fetch.side_effect = None
    fake_port.async_set_ports_enabled.return_value = (False, True, True, False, True)
    await mock_entry.runtime_data.async_set_port_enabled(1, enabled=False)
    await hass.async_block_till_done()
    assert len(seen) == 1


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("returns", [True, False], ids=["comes back", "stays silent"])
async def test_automation_notifies_only_once_the_switch_is_back(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    fake_port: MagicMock,
    freezer: Any,
    returns: bool,
) -> None:
    """The step after reboot_node runs after the return, and only then."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    (device,) = dr.async_entries_for_config_entry(
        dr.async_get(hass), mock_entry.entry_id
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "triggers": {"trigger": "event", "event_type": "weekly_restart"},
                "actions": [
                    {
                        "action": f"{DOMAIN}.reboot_node",
                        "data": {
                            "device_id": [device.id],
                            "wait_for_online": True,
                            "timeout": 1200,
                        },
                    },
                    {"event": SEEN},
                ],
            }
        },
    )
    seen = async_capture_events(hass, SEEN)
    coordinator = mock_entry.runtime_data
    hass.bus.async_fire("weekly_restart")
    for _ in range(100):
        if coordinator._reboot_waiters:  # noqa: SLF001
            break
        await asyncio.sleep(0)
    fake_port.async_reboot.assert_awaited_once()
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    freezer.tick(REBOOT_CONFIRM_SECONDS + 60)
    await coordinator.async_refresh()
    assert seen == []
    if returns:
        fake_port.async_fetch.side_effect = None
        await coordinator.async_refresh()
    else:
        assert await hass.config_entries.async_unload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert len(seen) == (1 if returns else 0)
