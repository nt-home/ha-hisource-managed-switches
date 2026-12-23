"""Activity (logbook) card: switch events are listed on the device."""

from __future__ import annotations

import itertools
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.ha_hisource_managed_switches.const import DOMAIN, EVENT_BUS_NAME
from custom_components.ha_hisource_managed_switches.coordinator import (
    HiSourceCoordinator,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
)
from custom_components.ha_hisource_managed_switches.logbook import MAX_TEXT, describe

from .conftest import MAC, make_snapshot

if TYPE_CHECKING:
    from pytest_homeassistant.typing import ClientSessionGenerator

_IDS = itertools.count(1)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations() -> None:
    """Override the shared fixture: the recorder must be created before ``hass``."""


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, adapter: MagicMock
) -> HiSourceCoordinator:
    hass.config.components.add("frontend")
    with patch("homeassistant.components.frontend.async_register_built_in_panel"):
        assert await async_setup_component(hass, "logbook", {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry.runtime_data


async def _rows(
    hass: HomeAssistant, ws_client: Any, entry: MockConfigEntry
) -> list[dict[str, Any]]:
    await async_wait_recording_done(hass)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, MAC), entry.entry_id
    )
    assert device is not None
    now = dt_util.utcnow()
    await ws_client.send_json(
        {
            "id": next(_IDS),
            "type": "logbook/get_events",
            "start_time": (now - timedelta(hours=1)).isoformat(),
            "end_time": (now + timedelta(hours=1)).isoformat(),
            "device_ids": [device.id],
        }
    )
    response = await ws_client.receive_json()
    assert response["success"]
    return [r for r in response["result"] if r.get("domain") == DOMAIN]


async def test_port_and_device_events_are_listed(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    hass_ws_client: ClientSessionGenerator,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """Link changes and an outage appear in the device's Activity card."""
    coordinator = await _setup(hass, mock_entry, mock_adapter)
    ws_client = await hass_ws_client(hass)
    mock_adapter.async_fetch.return_value = make_snapshot(link=(0, 1, 1, 0, 1))
    await coordinator.async_refresh()
    mock_adapter.async_fetch.side_effect = CannotConnectError("down")
    for _ in range(3):
        await coordinator.async_refresh()
    mock_adapter.async_fetch.side_effect = None
    mock_adapter.async_fetch.return_value = make_snapshot()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    messages = [
        f"{r['name']} {r['message']}" for r in await _rows(hass, ws_client, mock_entry)
    ]
    assert "Lab switch Port 1 link is down" in messages
    assert "Lab switch Stopped answering" in messages
    assert "Lab switch Answers again" in messages


async def test_bus_event_carries_the_device(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """The bus event names the device so the logbook can place it."""
    coordinator = await _setup(hass, mock_entry, mock_adapter)
    seen: list[Any] = []
    hass.bus.async_listen(EVENT_BUS_NAME, lambda event: seen.append(event.data))
    mock_adapter.async_fetch.return_value = make_snapshot(admin=(1, 1, 1, 1, 1))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert seen[0]["type"] == "port_enabled"
    assert seen[0]["port"] == 4
    assert seen[0]["device_name"] == "Lab switch"
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, MAC), mock_entry.entry_id
    )
    assert device is not None
    assert seen[0]["device_id"] == device.id


async def test_bus_event_without_device_registry_entry(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """An event before the device exists is still fired, without a device id."""
    coordinator = await _setup(hass, mock_entry, mock_adapter)
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((DOMAIN, MAC), mock_entry.entry_id)
    assert device is not None
    registry.async_remove_device(device.id)
    seen: list[Any] = []
    hass.bus.async_listen(EVENT_BUS_NAME, lambda event: seen.append(event.data))
    coordinator._emit_device("node_rebooted")  # noqa: SLF001
    await hass.async_block_till_done()
    assert "device_id" not in seen[0]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (
            {"type": "link_up", "port": 2, "device_name": "Lab"},
            "Lab Port 2 link is up",
        ),
        ({"type": "port_disabled", "port": 3}, "HiSource switch Port 3 was disabled"),
        ({"type": "node_rebooted", "port": 0}, "HiSource switch Rebooted"),
        ({"type": "authentication_failed"}, "HiSource switch Sign-in failed"),
        ({"type": "node_online", "port": 0}, "HiSource switch Came back online"),
        ({"type": "node_offline", "port": 0}, "HiSource switch Went offline"),
        (
            {"type": "node_reboot_requested", "port": 0},
            "HiSource switch Reboot requested",
        ),
        (
            {"type": "node_firmware_updated", "port": 0, "new": "V2.0.2"},
            "HiSource switch Updated to firmware V2.0.2",
        ),
        ({"type": "counters_reset", "port": 0}, "HiSource switch Counters were reset"),
        (
            {"type": "port_speed_changed", "port": 2, "new": "100m"},
            "HiSource switch Port 2 link speed changed to 100m",
        ),
        (
            {"type": "port_loop_detected", "port": 2},
            "HiSource switch Port 2 detected a network loop",
        ),
        (
            {"type": "port_loop_cleared", "port": 2},
            "HiSource switch Port 2 network loop cleared",
        ),
        (
            {"type": "port_eee_enabled", "port": 3},
            "HiSource switch Port 3 EEE was enabled",
        ),
        (
            {"type": "port_eee_disabled", "port": 3},
            "HiSource switch Port 3 EEE was disabled",
        ),
        (
            {"type": "loop_prevention_disabled", "port": 0},
            "HiSource switch Loop prevention was disabled",
        ),
        (
            {"type": "loop_prevention_enabled", "port": 0},
            "HiSource switch Loop prevention was enabled",
        ),
        (
            {"type": "jumbo_frame_enabled", "port": 0},
            "HiSource switch Jumbo frame was enabled",
        ),
        (
            {"type": "jumbo_frame_disabled", "port": 0},
            "HiSource switch Jumbo frame was disabled",
        ),
        (
            {"type": "jumbo_mtu_changed", "port": 0, "previous": "9", "new": "15"},
            "HiSource switch Jumbo frame MTU changed from 9 kB to 15 kB",
        ),
        ({"type": "something_new", "port": 1}, "HiSource switch Something new"),
        ({"type": "link_up", "port": "x"}, "HiSource switch Link up"),
    ],
)
def test_describe_sentences(data: dict[str, Any], expected: str) -> None:
    """Each event type reads as one short sentence."""
    result = describe(data)
    assert f"{result['name']} {result['message']}" == expected


def test_describe_cleans_untrusted_text() -> None:
    """Names are cut and stripped of control characters."""
    result = describe({"type": "link_up", "port": 1, "device_name": "A\x00" * 100})
    assert len(result["name"]) <= MAX_TEXT
    assert "\x00" not in result["name"]


async def test_activity_names_the_user_behind_an_action(
    recorder_mock: Recorder,
    enable_custom_integrations: None,
    hass: HomeAssistant,
    hass_ws_client: ClientSessionGenerator,
    hass_admin_user: object,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """Each action is listed once on the Activity card, with the user who did it."""
    await _setup(hass, mock_entry, mock_adapter)
    ws_client = await hass_ws_client(hass)
    mock_adapter.async_set_ports_enabled.return_value = (False, True, True, False, True)
    mock_adapter.async_fetch.return_value = make_snapshot(admin=(0, 1, 1, 0, 1))
    user_id = hass_admin_user.id  # type: ignore[attr-defined]
    for domain, service, entity_id in (
        ("switch", "turn_off", "switch.lab_switch_port_1_enabled"),
        ("button", "press", "button.lab_switch_purge_counters"),
        ("button", "press", "button.lab_switch_reboot"),
    ):
        await hass.services.async_call(
            domain,
            service,
            {"entity_id": entity_id},
            blocking=True,
            context=Context(user_id=user_id),
        )
    await hass.async_block_till_done()
    rows = await _rows(hass, ws_client, mock_entry)
    assert [(r["message"], r.get("context_user_id")) for r in rows] == [
        ("Port 1 was disabled", user_id),
        ("Counters were reset", user_id),
        ("Reboot requested", user_id),
    ]
