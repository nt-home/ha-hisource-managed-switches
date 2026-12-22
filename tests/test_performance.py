"""Performance and soak checks against a fast fake device."""

from __future__ import annotations

import asyncio
import gc
import time
import tracemalloc
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.const import DEFAULT_SCAN_INTERVAL

from .conftest import make_snapshot

pytestmark = [pytest.mark.perf, pytest.mark.soak]


async def _setup(
    hass: HomeAssistant, entry: MockConfigEntry, fake_port: MagicMock, delay: float
) -> None:
    async def fetch() -> object:
        await asyncio.sleep(delay)
        return make_snapshot()

    fake_port.async_fetch.side_effect = fetch
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
async def test_p95_refresh_under_half_interval(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """The 95th percentile of 100 refreshes stays under 50 percent of the interval."""
    await _setup(hass, mock_entry, fake_port, 0.005)
    coordinator = mock_entry.runtime_data
    durations: list[float] = []
    for _ in range(100):
        started = time.perf_counter()
        await coordinator.async_refresh()
        durations.append(time.perf_counter() - started)
    durations.sort()
    p95 = durations[94]
    assert p95 < DEFAULT_SCAN_INTERVAL * 0.5
    assert coordinator.last_refresh_seconds is not None
    assert coordinator.last_refresh_seconds < DEFAULT_SCAN_INTERVAL * 0.5


@pytest.mark.usefixtures("mock_adapter")
async def test_one_fetch_per_refresh(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Each refresh issues exactly one adapter fetch (one shared poll)."""
    await _setup(hass, mock_entry, fake_port, 0)
    before = fake_port.async_fetch.await_count
    await mock_entry.runtime_data.async_refresh()
    assert fake_port.async_fetch.await_count == before + 1


@pytest.mark.usefixtures("mock_adapter")
async def test_toggle_confirmed_quickly(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A port toggle completes well within 5 seconds."""
    await _setup(hass, mock_entry, fake_port, 0.005)
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, True)
    started = time.perf_counter()
    await mock_entry.runtime_data.async_set_port_enabled(1, enabled=False)
    assert time.perf_counter() - started < 5


@pytest.mark.usefixtures("mock_adapter")
async def test_memory_growth_bounded(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    """Memory growth stays under 100000 bytes across 500 refreshes."""
    await _setup(hass, mock_entry, fake_port, 0)
    coordinator = mock_entry.runtime_data
    snapshot = make_snapshot()

    async def plain_fetch() -> object:
        # A plain coroutine: mock call history would itself grow with each call.
        return snapshot

    coordinator.client.async_fetch = plain_fetch
    for _ in range(50):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    gc.collect()
    tracemalloc.start()
    baseline, _ = tracemalloc.get_traced_memory()
    for _ in range(500):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    gc.collect()
    current, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert current - baseline < 100_000
