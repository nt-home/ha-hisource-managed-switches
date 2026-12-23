"""Uplink port: detection, confirmation, sensor, event and activity text."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.const import EVENT_BUS_NAME
from custom_components.ha_hisource_managed_switches.coordinator import (
    HiSourceCoordinator,
)
from custom_components.ha_hisource_managed_switches.domain.clients import detect_uplink
from custom_components.ha_hisource_managed_switches.domain.events import UplinkTracker
from custom_components.ha_hisource_managed_switches.domain.models import ClientEntry
from custom_components.ha_hisource_managed_switches.logbook import describe

from .conftest import make_snapshot

SENSOR = "sensor.lab_switch_uplink_port"
M1, M2, M3, M4 = (f"00:11:22:33:44:0{i}" for i in range(1, 5))
PORTS = make_snapshot().ports  # ports 1, 2, 3 and 5 have a link


def test_uplink_is_the_port_with_the_most_learned_addresses() -> None:
    """Learned addresses behind a port mark it as the way to the network."""
    learned = (ClientEntry(M1, 5), ClientEntry(M2, 5), ClientEntry(M3, 2))
    assert detect_uplink(learned, (), PORTS) == 5


def test_static_bindings_do_not_vote() -> None:
    """Addresses bound in the MAC configuration sit on local ports."""
    static = (ClientEntry(M3, 1, static=True),)
    learned = (ClientEntry(M3, 1), ClientEntry(M1, 5))
    assert detect_uplink(learned, static, PORTS) == 5


@pytest.mark.parametrize(
    "learned",
    [None, (), (ClientEntry(M1, 5), ClientEntry(M2, 3)), (ClientEntry(M1, 4),)],
)
def test_unknown_when_empty_tied_or_without_link(
    learned: tuple[ClientEntry, ...] | None,
) -> None:
    """No table, a tie and a port without link never produce a guess."""
    assert detect_uplink(learned, (), PORTS) is None


def test_tracker_first_port_is_the_baseline() -> None:
    """The first port fires nothing, and an unknown reading keeps it."""
    tracker = UplinkTracker()
    assert tracker.observe(None) is None
    assert tracker.observe(5) is None
    assert tracker.observe(None) is None
    assert tracker.port == 5


def test_tracker_change_must_hold_for_two_refreshes() -> None:
    """A single odd reading is ignored; a held one reports previous and new."""
    tracker = UplinkTracker()
    tracker.observe(5)
    assert tracker.observe(1) is None
    assert tracker.observe(5) is None
    assert tracker.observe(1) is None
    assert tracker.observe(1) == (5, 1)
    assert tracker.port == 1
    assert tracker.observe(1) is None


def test_tracker_pending_value_must_be_stable() -> None:
    """Two different new ports in a row do not add up to a confirmation."""
    tracker = UplinkTracker()
    tracker.observe(5)
    assert tracker.observe(1) is None
    assert tracker.observe(2) is None
    assert tracker.port == 5


def test_logbook_text_for_the_uplink_change() -> None:
    """The Activity card names both ports."""
    data = {"type": "uplink_changed", "port": 0, "previous": "5", "new": "1"}
    assert describe(data)["message"] == "Uplink port changed from port 5 to port 1"
    failed = describe({"type": "node_reboot_failed", "port": 0})
    assert "Did not reboot" in failed["message"]


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> HiSourceCoordinator:
    """A loaded coordinator whose switch reports uplink port 5."""
    mock_adapter.async_fetch.return_value = replace(make_snapshot(), uplink_port=5)
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    return mock_entry.runtime_data  # type: ignore[no-any-return]


async def test_sensor_and_event_follow_the_uplink(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """The sensor shows the port; a held change fires one device event."""
    seen: list[Any] = []
    hass.bus.async_listen(EVENT_BUS_NAME, lambda e: seen.append(e.data))
    received: list[tuple[int, str, dict[str, Any]]] = []
    coordinator.async_add_event_listener(
        lambda p, k, d, _context: received.append((p, k, d))
    )
    state = hass.states.get(SENSOR)
    assert state is not None
    assert state.state == "5"

    fake_port.async_fetch.return_value = replace(make_snapshot(), uplink_port=1)
    await coordinator.async_refresh()
    assert hass.states.get(SENSOR).state == "5"  # type: ignore[union-attr]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "1"  # type: ignore[union-attr]
    changes = [(p, k, d["previous"], d["new"]) for p, k, d in received]
    assert changes == [(0, "uplink_changed", "5", "1")]
    assert [e["type"] for e in seen] == ["uplink_changed"]

    fake_port.async_fetch.return_value = replace(make_snapshot(), uplink_port=None)
    await coordinator.async_refresh()
    assert hass.states.get(SENSOR).state == "1"  # type: ignore[union-attr]
    assert len(received) == 1
