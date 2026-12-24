"""Coordinator behaviour: refresh, backoff, events, coalescing, maintenance."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import UpdateFailed
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ha_hisource_managed_switches.const import (
    BACKOFF_BASE_SECONDS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_BUS_NAME,
    MAX_BACKOFF_SECONDS,
    OPT_PROTECTED_PORTS,
    OPT_SCAN_INTERVAL,
    REBOOT_CONFIRM_SECONDS,
)
from custom_components.ha_hisource_managed_switches.coordinator import (
    HiSourceCoordinator,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    CertificateError,
    InvalidAuthError,
    MaxSessionsError,
    NotAppliedError,
    ParseError,
    ProtectedPortError,
    RebootPendingError,
    UnsupportedDeviceError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    JumboFrame,
    LoopPrevention,
    SystemSettings,
)

from .conftest import IDENTITY, make_snapshot

AUDIT = "custom_components.ha_hisource_managed_switches.audit"
Events = list[tuple[int, str, dict[str, Any]]]


async def _setup(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    options: dict[str, Any] | None = None,
) -> HiSourceCoordinator:
    entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(entry, options=options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry.runtime_data  # type: ignore[no-any-return]


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> HiSourceCoordinator:
    """A loaded coordinator with the default options."""
    return await _setup(hass, mock_entry)


@pytest.fixture
def events(coordinator: HiSourceCoordinator) -> Events:
    """Collect the events emitted by the coordinator."""
    received: Events = []
    coordinator.async_add_event_listener(
        lambda port, kind, data, _context: received.append((port, kind, data))
    )
    return received


def _kinds(events: Events) -> list[tuple[int, str]]:
    return [(port, kind) for port, kind, _ in events]


async def test_success_refresh(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A successful refresh stores the snapshot and timing."""
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 0, 0, 0, 0))
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data.port(1).link_up is False  # type: ignore[union-attr]
    assert coordinator.last_refresh_seconds is not None
    assert coordinator.node_reachable
    assert coordinator.availability_state == "online"
    assert coordinator.online_since is not None
    assert coordinator.consecutive_failures == 0


async def test_default_and_custom_interval(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """The interval comes from the options, defaulting to 30 seconds."""
    coordinator = await _setup(hass, mock_entry, {OPT_SCAN_INTERVAL: 45})
    assert coordinator.update_interval == timedelta(seconds=45)
    assert DEFAULT_SCAN_INTERVAL == 30


async def test_default_interval(coordinator: HiSourceCoordinator) -> None:
    """Without options the default interval applies."""
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_SCAN_INTERVAL)


async def test_failure_is_unavailable_not_off(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A failed refresh marks entities unavailable and never off."""
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not coordinator.last_update_success
    assert not coordinator.node_reachable
    assert coordinator.availability_state == "online"
    assert hass.states.get("switch.lab_switch_port_1_enabled").state == "unavailable"  # type: ignore[union-attr]
    link = hass.states.get("binary_sensor.lab_switch_port_1_link")
    assert link is not None
    assert link.state == "unavailable"
    assert hass.states.get("binary_sensor.lab_switch_connectivity").state == "off"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CannotConnectError, "cannot_connect"),
        (ParseError, "cannot_connect"),
        (CertificateError, "certificate_error"),
        (MaxSessionsError, "max_sessions"),
    ],
)
async def test_failure_translation_keys(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    error: type[Exception],
    key: str,
) -> None:
    """Device errors become translated UpdateFailed errors."""
    fake_port.async_fetch.side_effect = error
    with pytest.raises(UpdateFailed) as caught:
        await coordinator._async_update_data()  # noqa: SLF001
    assert caught.value.translation_key == key
    assert caught.value.translation_domain == DOMAIN


async def test_backoff_exponential_capped_and_reset(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Back-off grows 10, 20, 40 ... seconds with jitter, caps and resets."""
    fake_port.async_fetch.side_effect = CannotConnectError
    seen: list[float] = []
    for _ in range(8):
        await coordinator.async_refresh()
        interval = coordinator.update_interval
        assert interval is not None
        seen.append(interval.total_seconds())
    for index, value in enumerate(seen):
        base = min(BACKOFF_BASE_SECONDS * 2**index, MAX_BACKOFF_SECONDS)
        assert max(base, 30) <= value <= max(base * 1.1, 30) + 0.001
    assert seen[-1] >= MAX_BACKOFF_SECONDS
    assert seen[-1] <= MAX_BACKOFF_SECONDS * 1.1
    assert seen[3] > seen[1]
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_SCAN_INTERVAL)
    assert coordinator.consecutive_failures == 0
    assert coordinator.last_error_class is None


async def test_backoff_jitter_bounds(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Jitter adds between 0 and 10 percent on top of the back-off."""
    fake_port.async_fetch.side_effect = CannotConnectError
    coordinator.consecutive_failures = 5  # next failure is the sixth: 320 -> cap 300
    with patch(
        "custom_components.ha_hisource_managed_switches.coordinator.random.uniform",
        return_value=30.0,
    ) as uniform:
        await coordinator.async_refresh()
    uniform.assert_called_once_with(0, 30.0)
    assert coordinator.update_interval == timedelta(seconds=330)


async def test_single_warning_at_three_failures(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The integration logs one warning when the third failure occurs."""
    fake_port.async_fetch.side_effect = CannotConnectError
    caplog.set_level(logging.WARNING)
    for _ in range(6):
        await coordinator.async_refresh()
    warnings = [
        r
        for r in caplog.records
        if r.name.startswith("custom_components.ha_hisource_managed_switches")
        and "consecutive" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert not coordinator.node_reachable
    assert coordinator.availability_state == "offline"
    assert coordinator.last_error_class == "CannotConnectError"


async def test_unreachable_then_recovered_events(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """The device events mark the outage once and the recovery once."""
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(5):
        await coordinator.async_refresh()
    assert _kinds(events) == [(0, "device_unreachable"), (0, "node_offline")]
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    assert _kinds(events)[-2:] == [(0, "device_recovered"), (0, "node_online")]
    assert coordinator.availability_state == "online"


async def test_auth_failure(
    hass: HomeAssistant,
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
    caplog: pytest.LogCaptureFixture,
    mock_entry: MockConfigEntry,
) -> None:
    """Authentication errors start reauth, emit an event and are audited."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    caught = coordinator.last_exception
    assert isinstance(caught, ConfigEntryAuthFailed)
    assert caught.translation_key == "invalid_auth"
    assert _kinds(events) == [(0, "authentication_failed")]
    assert "audit event=authentication outcome=failure" in caplog.text
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(flow["context"]["source"] == "reauth" for flow in flows)
    assert mock_entry.state is ConfigEntryState.LOADED


async def test_no_events_on_first_refresh(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The first refresh never emits events."""
    mock_entry.add_to_hass(hass)
    received: Events = []
    original = HiSourceCoordinator._emit  # noqa: SLF001

    def spy(self: HiSourceCoordinator, *args: Any) -> None:
        received.append((args[0], args[1], {}))
        original(self, *args)

    with patch.object(HiSourceCoordinator, "_emit", spy):
        assert await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
    assert received == []


@pytest.mark.parametrize(
    ("link", "admin", "expected"),
    [
        ((1, 1, 1, 1, 1), (1, 1, 1, 0, 1), [(4, "link_up")]),
        ((0, 1, 1, 0, 1), (1, 1, 1, 0, 1), [(1, "link_down")]),
        ((1, 1, 1, 0, 1), (1, 1, 1, 1, 1), [(4, "port_enabled")]),
        ((1, 1, 1, 0, 1), (1, 0, 1, 0, 1), [(2, "port_disabled")]),
    ],
)
async def test_events_on_change(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
    link: tuple[int, ...],
    admin: tuple[int, ...],
    expected: list[tuple[int, str]],
) -> None:
    """Link and admin changes emit one event each, and carry no secrets."""
    fake_port.async_fetch.return_value = make_snapshot(link=link, admin=admin)
    await coordinator.async_refresh()
    assert _kinds(events) == expected
    data = events[0][2]
    assert set(data) == {"port", "previous", "new", "timestamp"}
    assert "192.0.2.21" not in repr(data)


async def test_no_events_without_change(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """An identical snapshot emits nothing."""
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert events == []


async def test_listener_removal(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A removed listener is no longer called, and removing twice is safe."""
    received: list[str] = []
    remove = coordinator.async_add_event_listener(
        lambda _p, kind, _d, _context: received.append(kind)
    )
    fake_port.async_fetch.return_value = make_snapshot(link=(0, 0, 0, 0, 0))
    await coordinator.async_refresh()
    assert received
    count = len(received)
    remove()
    remove()
    fake_port.async_fetch.return_value = make_snapshot()
    await coordinator.async_refresh()
    assert len(received) == count


async def test_coalescing_one_call_per_value(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Simultaneous toggles produce one adapter call per value."""
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, False)
    await asyncio.gather(
        coordinator.async_set_port_enabled(1, enabled=False),
        coordinator.async_set_port_enabled(5, enabled=False),
        coordinator.async_set_port_enabled(2, enabled=True),
        coordinator.async_set_port_enabled(4, enabled=True),
    )
    calls = fake_port.async_set_ports_enabled.await_args_list
    assert len(calls) == 2
    assert calls[0].args == ([2, 4],)
    assert calls[0].kwargs == {"enabled": True}
    assert calls[1].args == ([1, 5],)
    assert calls[1].kwargs == {"enabled": False}


async def test_snapshot_patched_from_confirmed_state(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """The confirmed state replaces the admin flags without a new fetch."""
    fetches = fake_port.async_fetch.await_count
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, True)
    await coordinator.async_set_port_enabled(1, enabled=False)
    assert coordinator.data.port(1).admin_enabled is False  # type: ignore[union-attr]
    assert coordinator.data.port(4).admin_enabled is True  # type: ignore[union-attr]
    assert fake_port.async_fetch.await_count == fetches
    assert (1, "port_disabled") in _kinds(events)
    assert (4, "port_enabled") in _kinds(events)


async def test_protected_port_refuses_disable(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """Protected ports cannot be disabled but can be enabled."""
    coordinator = await _setup(hass, mock_entry, {OPT_PROTECTED_PORTS: ["5"]})
    assert coordinator.protected_ports == frozenset({5})
    with pytest.raises(ProtectedPortError):
        await coordinator.async_set_port_enabled(5, enabled=False)
    mock_adapter.async_set_ports_enabled.assert_not_awaited()
    await coordinator.async_set_port_enabled(5, enabled=True)
    mock_adapter.async_set_ports_enabled.assert_awaited_once()


async def test_protected_port_filtered_in_apply(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """A protected port that slips into a batch is dropped before writing."""
    coordinator = await _setup(hass, mock_entry, {OPT_PROTECTED_PORTS: [3]})
    await coordinator._async_apply({3: False, 1: False})  # noqa: SLF001
    mock_adapter.async_set_ports_enabled.assert_awaited_once()
    assert mock_adapter.async_set_ports_enabled.await_args.args == ([1],)


async def test_apply_without_effective_ports(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
) -> None:
    """When nothing remains to write, no call is made."""
    coordinator = await _setup(hass, mock_entry, {OPT_PROTECTED_PORTS: [3]})
    await coordinator._async_apply({3: False})  # noqa: SLF001
    mock_adapter.async_set_ports_enabled.assert_not_awaited()


async def test_write_error_reaches_all_waiters(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A failed combined write raises for every caller in the batch."""
    fake_port.async_set_ports_enabled.side_effect = CannotConnectError
    results = await asyncio.gather(
        coordinator.async_set_port_enabled(1, enabled=False),
        coordinator.async_set_port_enabled(2, enabled=False),
        return_exceptions=True,
    )
    assert all(isinstance(r, CannotConnectError) for r in results)
    assert fake_port.async_set_ports_enabled.await_count == 1


async def test_reboot_marks_unavailable_and_recovers(
    hass: HomeAssistant,
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
) -> None:
    """After a reboot the outage is a reboot, not an unreachable device."""
    await coordinator.async_reboot()
    await hass.async_block_till_done()
    fake_port.async_reboot.assert_awaited_once()
    assert not coordinator.last_update_success
    assert coordinator.update_interval == timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert (
        hass.states.get("switch.lab_switch_port_1_enabled").state  # type: ignore[union-attr]
        == "unavailable"
    )
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(4):
        await coordinator.async_refresh()
    assert (0, "device_unreachable") not in _kinds(events)
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    assert _kinds(events) == [
        (0, "node_reboot_requested"),
        (0, "node_rebooted"),
    ]
    assert coordinator.availability_state == "online"
    assert coordinator.last_update_success


def _after_reboot_counters(fake_port: MagicMock) -> None:
    """Make the next snapshot look like a switch that just booted (counters 0)."""
    base = make_snapshot()
    ports = tuple(
        replace(p, counters=replace(p.counters, tx_bytes=0, rx_bytes=0))
        for p in base.ports
    )
    fake_port.async_fetch.return_value = replace(base, ports=ports)


async def test_reboot_confirmed_by_rebooted_counters(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """Counters that start over prove a reboot even when no outage was seen."""
    await coordinator.async_reboot()
    _after_reboot_counters(fake_port)
    await coordinator.async_refresh()
    assert _kinds(events) == [
        (0, "node_reboot_requested"),
        (0, "node_rebooted"),
    ]


async def test_reboot_without_proof_stays_pending_then_fails(
    coordinator: HiSourceCoordinator, events: Events
) -> None:
    """No outage and no counter reset: wait, then report the reboot as failed."""
    await coordinator.async_reboot()
    await coordinator.async_refresh()
    assert _kinds(events) == [(0, "node_reboot_requested")]
    assert coordinator.update_interval == timedelta(seconds=BACKOFF_BASE_SECONDS)
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    await coordinator.async_refresh()
    assert _kinds(events) == [
        (0, "node_reboot_requested"),
        (0, "node_reboot_failed"),
    ]
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_SCAN_INTERVAL)
    await coordinator.async_refresh()
    assert (0, "node_rebooted") not in _kinds(events)


async def test_second_reboot_refused_while_one_is_pending(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A second press during a reboot is refused instead of rebooting again."""
    await coordinator.async_reboot()
    with pytest.raises(RebootPendingError):
        await coordinator.async_reboot()
    fake_port.async_reboot.assert_awaited_once()


async def test_clear_counters_calls_once_and_refreshes(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Clearing counters passes all ports once and then refreshes."""
    fetches = fake_port.async_fetch.await_count
    await coordinator.async_clear_counters()
    fake_port.async_clear_counters.assert_awaited_once_with([1, 2, 3, 4, 5])
    await coordinator.async_request_refresh()
    assert fake_port.async_fetch.await_count >= fetches


async def test_refresh_never_overlaps(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """The operation lock serialises a refresh and a write."""
    active = 0
    peak = 0

    async def slow_fetch() -> Any:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return make_snapshot()

    async def slow_write(ports: Any, *, enabled: bool) -> tuple[bool, ...]:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0)
        active -= 1
        return (True,) * 5

    fake_port.async_fetch.side_effect = slow_fetch
    fake_port.async_set_ports_enabled.side_effect = slow_write
    await asyncio.gather(
        coordinator.async_refresh(),
        coordinator.async_set_port_enabled(1, enabled=True),
        coordinator.async_refresh(),
    )
    assert peak == 1


async def test_clear_counters_emits_event(
    coordinator: HiSourceCoordinator, events: Events
) -> None:
    """Resetting the counters is announced on the device."""
    await coordinator.async_clear_counters()
    assert (0, "counters_reset") in _kinds(events)


async def test_firmware_change_emits_event(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """A new firmware string between refreshes emits node_firmware_updated."""
    snapshot = make_snapshot()
    fake_port.async_fetch.return_value = replace(
        snapshot, identity=replace(snapshot.identity, firmware="V9")
    )
    await coordinator.async_refresh()
    assert events[-1][1] == "node_firmware_updated"
    assert events[-1][2]["previous"] == "V2.0.1_20250416"
    assert events[-1][2]["new"] == "V9"


async def test_no_node_online_after_blip(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """One missed refresh never announces the switch as offline or online."""
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    kinds = [kind for _, kind in _kinds(events)]
    assert "node_offline" not in kinds
    assert "node_online" not in kinds
    assert "device_recovered" in kinds


async def test_refusal_after_outage_announces_online(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """A switch that answers with a refusal after silence is online again."""
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(3):
        await coordinator.async_refresh()
    assert coordinator.availability_state == "offline"
    fake_port.async_fetch.side_effect = MaxSessionsError
    await coordinator.async_refresh()
    assert coordinator.availability_state == "online"
    assert _kinds(events)[-1] == (0, "node_online")


async def test_cancelled_leader_never_blocks_later_toggles(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Cancelling the first caller fails its batch and leaves the queue usable."""
    fake_port.async_set_ports_enabled.return_value = (True, True, False, True, True)
    leader = asyncio.create_task(coordinator.async_set_port_enabled(1, enabled=False))
    await asyncio.sleep(0)
    follower = asyncio.create_task(coordinator.async_set_port_enabled(2, enabled=False))
    await asyncio.sleep(0)
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    with pytest.raises(CannotConnectError):
        await follower
    fake_port.async_set_ports_enabled.assert_not_awaited()
    await asyncio.wait_for(coordinator.async_set_port_enabled(3, enabled=False), 2)
    fake_port.async_set_ports_enabled.assert_awaited_once()


async def test_cancelled_write_frees_the_queue(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A write cancelled mid-flight frees the queue for the next change."""
    started = asyncio.Event()

    async def slow(*args: Any, **kwargs: Any) -> tuple[bool, ...]:
        started.set()
        await asyncio.sleep(10)
        return (True,) * 5

    fake_port.async_set_ports_enabled.side_effect = slow
    leader = asyncio.create_task(coordinator.async_set_port_enabled(1, enabled=False))
    await started.wait()
    leader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await leader
    # The queue is free again: the next change starts a new batch.
    fake_port.async_set_ports_enabled.side_effect = None
    fake_port.async_set_ports_enabled.return_value = (True, True, True, True, False)
    await asyncio.wait_for(coordinator.async_set_port_enabled(5, enabled=False), 2)


async def test_port_change_audit_carries_the_user_and_failures(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every outcome of a user's port change is audited with that user's id."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    entry = coordinator.config_entry.entry_id
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, True)
    await coordinator.async_set_port_enabled(
        1, enabled=False, context=Context(user_id="u-1")
    )
    assert f"event=port_change outcome=success entry={entry} user=u-1" in caplog.text
    fake_port.async_set_ports_enabled.side_effect = CannotConnectError
    with pytest.raises(CannotConnectError):
        await coordinator.async_set_port_enabled(
            2, enabled=False, context=Context(user_id="u-2")
        )
    assert f"event=port_change outcome=failure entry={entry} user=u-2" in caplog.text


async def test_protected_port_refusal_is_audited(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A refused disable of a protected port leaves an audit record."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    coordinator = await _setup(hass, mock_entry, {OPT_PROTECTED_PORTS: ["5"]})
    with pytest.raises(ProtectedPortError):
        await coordinator.async_set_port_enabled(
            5, enabled=False, context=Context(user_id="u-3")
        )
    assert "event=port_change outcome=denied" in caplog.text
    assert "user=u-3" in caplog.text


async def test_maintenance_failures_are_audited(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reboot and counter reset record success and failure with the user."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    fake_port.async_reboot.side_effect = CannotConnectError
    with pytest.raises(CannotConnectError):
        await coordinator.async_reboot(Context(user_id="u-4"))
    fake_port.async_clear_counters.side_effect = CannotConnectError
    with pytest.raises(CannotConnectError):
        await coordinator.async_clear_counters(Context(user_id="u-4"))
    assert "event=reboot outcome=failure" in caplog.text
    assert "event=clear_counters outcome=failure" in caplog.text
    fake_port.async_clear_counters.side_effect = None
    await coordinator.async_clear_counters(Context(user_id="u-5"))
    assert "event=clear_counters outcome=success" in caplog.text
    assert "user=u-5" in caplog.text


async def test_unusable_page_does_not_mark_the_switch_offline(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """A switch that answers with unusable data is online, never offline."""
    fake_port.async_fetch.side_effect = ParseError
    for _ in range(4):
        await coordinator.async_refresh()
    assert coordinator.consecutive_failures == 4
    assert coordinator.availability_state == "online"
    assert (0, "node_offline") not in _kinds(events)


async def _until_waiting(coordinator: Any) -> None:
    """Let the reboot call reach its wait."""
    for _ in range(100):
        if coordinator._reboot_waiters:  # noqa: SLF001
            return
        await asyncio.sleep(0)
    raise AssertionError("the reboot call never started waiting")


async def test_waiting_reboot_returns_once_the_switch_is_back(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """With a wait the call returns after the reboot is confirmed."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=30))
    await _until_waiting(coordinator)
    assert not task.done()
    _after_reboot_counters(fake_port)
    await coordinator.async_refresh()
    await task
    assert coordinator._reboot_waiters == []  # noqa: SLF001


async def test_waiting_reboot_fails_when_not_confirmed(
    coordinator: HiSourceCoordinator,
) -> None:
    """No sign of a reboot ends the wait with a translated error."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=30))
    await _until_waiting(coordinator)
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    await coordinator.async_refresh()
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "reboot_not_confirmed"


async def test_waiting_reboot_times_out(coordinator: HiSourceCoordinator) -> None:
    """A switch that stays away fails the wait after the timeout."""
    with pytest.raises(HomeAssistantError) as err:
        await coordinator.async_reboot(wait_timeout=0.01)
    assert err.value.translation_key == "reboot_wait_timeout"
    assert err.value.translation_placeholders == {"seconds": "0"}
    assert coordinator._reboot_waiters == []  # noqa: SLF001


# --------------------------------------------------------------- feature writes
SYSTEM_ON = SystemSettings(
    loop_prevention=True, jumbo_enabled=True, jumbo_mtu_kb=9, loop_recovery_time="00:00"
)


@pytest.fixture
async def configured(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> HiSourceCoordinator:
    """A coordinator whose snapshot has every System Config feature read."""
    mock_adapter.async_fetch.return_value = make_snapshot(
        system=SYSTEM_ON, eee=(True,) * 5
    )
    return await _setup(hass, mock_entry)


async def test_loop_prevention_change_is_published_with_an_event(
    configured: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The confirmed value replaces the snapshot, fires the event and is audited."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    received: Events = []
    configured.async_add_event_listener(
        lambda port, kind, data, _context: received.append((port, kind, data))
    )
    fake_port.async_set_loop_prevention.return_value = LoopPrevention(
        False, "00:00", (0,) * 5
    )
    await configured.async_set_loop_prevention(
        enabled=False, context=Context(user_id="u-1")
    )
    fake_port.async_set_loop_prevention.assert_awaited_once_with(enabled=False)
    assert configured.data.system.loop_prevention is False
    assert _kinds(received) == [(0, "loop_prevention_disabled")]
    assert received[0][2]["previous"] == "enabled"
    entry = configured.config_entry.entry_id
    assert f"event=loop_prevention_change outcome=success entry={entry}" in caplog.text
    assert "user=u-1" in caplog.text


async def test_jumbo_frame_change_is_published_with_events(
    configured: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A size change and an off switch each report, and the snapshot follows."""
    received: Events = []
    configured.async_add_event_listener(
        lambda port, kind, data, _context: received.append((port, kind, data))
    )
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(True, 15)
    await configured.async_set_jumbo_frame(enabled=True, mtu_kb=15)
    fake_port.async_set_jumbo_frame.assert_awaited_once_with(enabled=True, mtu_kb=15)
    assert configured.data.system.jumbo_mtu_kb == 15
    fake_port.async_set_jumbo_frame.return_value = JumboFrame(False, None)
    await configured.async_set_jumbo_frame(enabled=False)
    assert configured.data.system.jumbo_enabled is False
    assert _kinds(received) == [(0, "jumbo_mtu_changed"), (0, "jumbo_frame_disabled")]
    assert received[0][2]["new"] == "15"


async def test_eee_change_is_published_for_its_port(
    configured: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Only the confirmed port states change, and the port event fires."""
    received: Events = []
    configured.async_add_event_listener(
        lambda port, kind, data, _context: received.append((port, kind, data))
    )
    await configured.async_set_port_eee(1, enabled=False)
    fake_port.async_set_eee.assert_awaited_once_with([1], enabled=False)
    assert [p.eee_enabled for p in configured.data.ports] == [
        False,
        True,
        True,
        True,
        True,
    ]
    assert _kinds(received) == [(1, "port_eee_disabled")]


async def test_eee_with_fewer_confirmed_ports_keeps_the_others(
    configured: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A short answer never invents state for ports it did not report."""
    fake_port.async_set_eee.return_value = (False, False)
    await configured.async_set_port_eee(1, enabled=False)
    assert [p.eee_enabled for p in configured.data.ports] == [
        False,
        False,
        True,
        True,
        True,
    ]


@pytest.mark.parametrize(
    ("method", "kwargs", "mock"),
    [
        ("async_set_loop_prevention", {"enabled": True}, "async_set_loop_prevention"),
        ("async_set_jumbo_frame", {"enabled": True}, "async_set_jumbo_frame"),
        ("async_set_port_eee", {"port": 1, "enabled": True}, "async_set_eee"),
    ],
)
async def test_feature_write_failures_are_audited_and_leave_the_snapshot(
    configured: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
    method: str,
    kwargs: dict[str, Any],
    mock: str,
) -> None:
    """A failed write raises, is audited as a failure and publishes nothing."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    before = configured.data
    getattr(fake_port, mock).side_effect = CannotConnectError
    with pytest.raises(CannotConnectError):
        await getattr(configured, method)(context=Context(user_id="u-9"), **kwargs)
    assert "outcome=failure" in caplog.text
    assert "user=u-9" in caplog.text
    assert configured.data is before


# ------------------------------------------------- release defect regressions
async def test_bus_event_uses_the_entry_scoped_device_lookup(
    hass: HomeAssistant, coordinator: HiSourceCoordinator
) -> None:
    """The deprecated ``async_get_device`` is never used to find the switch."""
    fired: list[dict[str, Any]] = []
    hass.bus.async_listen(EVENT_BUS_NAME, lambda event: fired.append(event.data))
    with patch.object(
        dr.DeviceRegistry, "async_get_device", side_effect=AssertionError("deprecated")
    ):
        coordinator._emit_device("counters_reset")  # noqa: SLF001
        await hass.async_block_till_done()
    assert fired
    assert "device_id" in fired[0]


def _foreign_snapshot() -> Any:
    """Return a snapshot of another switch that took over the address."""
    snapshot = make_snapshot()
    return replace(snapshot, identity=replace(IDENTITY, mac="11:22:33:44:55:66"))


async def test_refresh_refuses_a_swapped_switch(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A different switch at the address fails the refresh and is never shown."""
    before = coordinator.data
    fake_port.async_fetch.return_value = _foreign_snapshot()
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert isinstance(coordinator.last_exception, UpdateFailed)
    assert coordinator.last_exception.translation_key == "wrong_device"
    assert coordinator.data is before
    fake_port.async_fetch.return_value = make_snapshot()
    await coordinator.async_refresh()
    assert coordinator.last_update_success


async def test_writes_refused_while_a_swapped_switch_answers(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """No write reaches a switch that is not the configured one."""
    fake_port.async_fetch.return_value = _foreign_snapshot()
    await coordinator.async_refresh()
    with pytest.raises(UnsupportedDeviceError):
        await coordinator.async_set_port_enabled(1, enabled=False)
    with pytest.raises(UnsupportedDeviceError):
        await coordinator.async_set_loop_prevention(enabled=True)
    with pytest.raises(UnsupportedDeviceError):
        await coordinator.async_clear_counters()
    with pytest.raises(UnsupportedDeviceError):
        await coordinator.async_reboot()
    fake_port.async_set_ports_enabled.assert_not_awaited()
    fake_port.async_set_loop_prevention.assert_not_awaited()
    fake_port.async_clear_counters.assert_not_awaited()
    fake_port.async_reboot.assert_not_awaited()
    fake_port.async_set_ports_enabled.return_value = (False, True, True, True, True)
    fake_port.async_fetch.return_value = make_snapshot()
    await coordinator.async_refresh()
    await coordinator.async_set_port_enabled(1, enabled=False)
    fake_port.async_set_ports_enabled.assert_awaited_once()


async def test_reboot_that_never_comes_back_reports_offline(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """Past the confirmation window a silent switch is offline, not rebooting."""
    await coordinator.async_reboot()
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(4):
        await coordinator.async_refresh()
    assert (0, "node_offline") not in _kinds(events)
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    await coordinator.async_refresh()
    assert (0, "device_unreachable") in _kinds(events)
    assert (0, "node_offline") in _kinds(events)
    assert coordinator.availability_state == "offline"
    await coordinator.async_refresh()
    assert _kinds(events).count((0, "node_offline")) == 1
    await coordinator.async_reboot()
    assert fake_port.async_reboot.await_count == 2


async def test_waiting_reboot_outlasts_the_confirmation_window(
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
    freezer: Any,
) -> None:
    """A switch that went down is waited for until the timeout of the caller."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=600))
    await _until_waiting(coordinator)
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    freezer.tick(REBOOT_CONFIRM_SECONDS + 1)
    for _ in range(5):
        await coordinator.async_refresh()
        # No back-off while a caller waits, or the return is noticed too late.
        assert coordinator.update_interval == timedelta(seconds=BACKOFF_BASE_SECONDS)
    assert not task.done()
    assert (0, "node_offline") in _kinds(events)
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    await task
    assert (0, "node_online") in _kinds(events)
    assert (0, "node_reboot_failed") not in _kinds(events)
    assert coordinator.update_interval == timedelta(seconds=DEFAULT_SCAN_INTERVAL)


async def test_waiting_reboot_tolerates_a_late_login_page(
    hass: HomeAssistant,
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    freezer: Any,
) -> None:
    """A slow boot that shows the login page never starts a re-authentication."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=600))
    await _until_waiting(coordinator)
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    freezer.tick(REBOOT_CONFIRM_SECONDS + 1)
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()
    assert not task.done()
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    await task


async def test_back_off_and_login_checks_return_after_the_wait(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A wait that timed out leaves no quick polling or tolerance behind."""
    fake_port.async_fetch.side_effect = CannotConnectError
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=0.05))
    await _until_waiting(coordinator)
    await coordinator.async_refresh()
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "reboot_wait_timeout"
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    await coordinator.async_refresh()
    interval = coordinator.update_interval
    assert interval is not None
    assert interval >= timedelta(seconds=DEFAULT_SCAN_INTERVAL)
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.config_entries.flow.async_progress()


async def test_concurrent_reboots_send_one_command(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Two presses at the same moment reboot the switch once."""

    async def _slow_reboot() -> None:
        await asyncio.sleep(0)

    fake_port.async_reboot.side_effect = _slow_reboot
    results = await asyncio.gather(
        coordinator.async_reboot(), coordinator.async_reboot(), return_exceptions=True
    )
    fake_port.async_reboot.assert_awaited_once()
    assert sum(isinstance(r, RebootPendingError) for r in results) == 1


async def test_failed_reboot_command_allows_a_new_one(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A reboot command that fails leaves no pending reboot behind."""
    fake_port.async_reboot.side_effect = CannotConnectError
    with pytest.raises(CannotConnectError):
        await coordinator.async_reboot()
    fake_port.async_reboot.side_effect = None
    await coordinator.async_reboot()
    assert fake_port.async_reboot.await_count == 2


# --------------------------------------------------------------- state tracking
async def test_reboot_is_polled_soon_with_a_long_interval(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
    freezer: Any,
) -> None:
    """A reboot is confirmed within seconds even when refreshes are minutes apart."""
    coordinator = await _setup(hass, mock_entry, {OPT_SCAN_INTERVAL: 600})
    await coordinator.async_reboot()
    _after_reboot_counters(mock_adapter)
    calls = mock_adapter.async_fetch.await_count
    freezer.tick(BACKOFF_BASE_SECONDS + 2)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert mock_adapter.async_fetch.await_count == calls + 1
    assert coordinator.last_update_success


async def test_availability_sensor_follows_an_answer_during_an_outage(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """``node_online`` and the Availability sensor never disagree."""
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(4):
        await coordinator.async_refresh()
    sensor = "sensor.lab_switch_availability"
    assert hass.states.get(sensor).state == "offline"  # type: ignore[union-attr]
    fake_port.async_fetch.side_effect = MaxSessionsError
    await coordinator.async_refresh()
    assert hass.states.get(sensor).state == "online"  # type: ignore[union-attr]


async def test_availability_sensor_follows_a_late_outage(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A switch that goes silent after refusals is shown offline at once."""
    fake_port.async_fetch.side_effect = MaxSessionsError
    for _ in range(4):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    assert coordinator.availability_state == "offline"
    assert (
        hass.states.get("sensor.lab_switch_availability").state  # type: ignore[union-attr]
        == "offline"
    )


async def test_availability_sensor_follows_a_rejected_login(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """A rejected login after an outage proves the switch is online."""
    fake_port.async_fetch.side_effect = CannotConnectError
    for _ in range(3):
        await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    assert (
        hass.states.get("sensor.lab_switch_availability").state  # type: ignore[union-attr]
        == "online"
    )


async def test_rejected_login_while_rebooting_is_retried(
    hass: HomeAssistant,
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
) -> None:
    """A switch that is still booting never starts a re-authentication."""
    await coordinator.async_reboot()
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()
    assert (0, "authentication_failed") not in _kinds(events)
    fake_port.async_fetch.side_effect = None
    _after_reboot_counters(fake_port)
    await coordinator.async_refresh()
    assert _kinds(events)[-1] == (0, "node_rebooted")


async def test_rejected_login_after_the_reboot_window_ends_the_wait(
    hass: HomeAssistant,
    coordinator: HiSourceCoordinator,
    fake_port: MagicMock,
    events: Events,
) -> None:
    """Past the window a rejected login is reported and frees the caller."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=30))
    await _until_waiting(coordinator)
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    fake_port.async_fetch.side_effect = InvalidAuthError
    await coordinator.async_refresh()
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "reboot_not_confirmed"
    assert _kinds(events)[1:] == [
        (0, "node_reboot_failed"),
        (0, "authentication_failed"),
    ]


async def test_a_refusal_is_no_proof_of_a_reboot(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """A switch that refuses a session answered, so it was never down."""
    await coordinator.async_reboot()
    fake_port.async_fetch.side_effect = MaxSessionsError
    await coordinator.async_refresh()
    fake_port.async_fetch.side_effect = None
    await coordinator.async_refresh()
    assert (0, "node_rebooted") not in _kinds(events)


async def test_cleared_counters_are_no_proof_of_a_reboot(
    coordinator: HiSourceCoordinator, fake_port: MagicMock, events: Events
) -> None:
    """Counters cleared while a reboot is pending do not confirm it."""
    await coordinator.async_reboot()
    _after_reboot_counters(fake_port)
    await coordinator.async_clear_counters()
    await coordinator.async_refresh()
    assert (0, "node_rebooted") not in _kinds(events)


async def test_unload_ends_a_waiting_reboot(
    hass: HomeAssistant, coordinator: HiSourceCoordinator
) -> None:
    """Unloading the entry frees the caller instead of leaving it to time out."""
    task = asyncio.create_task(coordinator.async_reboot(wait_timeout=30))
    await _until_waiting(coordinator)
    assert await hass.config_entries.async_unload(coordinator.config_entry.entry_id)
    done, _ = await asyncio.wait({task}, timeout=1)
    assert done
    assert isinstance(task.exception(), HomeAssistantError)


async def test_firmware_change_updates_the_device(
    hass: HomeAssistant, coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """The device page shows the new firmware without a reload."""
    fake_port.async_fetch.return_value = replace(
        make_snapshot(), identity=replace(IDENTITY, firmware="V9.9")
    )
    await coordinator.async_refresh()
    device = dr.async_entries_for_config_entry(
        dr.async_get(hass), coordinator.config_entry.entry_id
    )[0]
    assert device.sw_version == "V9.9"


# ------------------------------------------------------------ unapplied writes
@pytest.mark.parametrize(
    ("method", "kwargs", "mock", "shown", "action"),
    [
        (
            "async_set_loop_prevention",
            {"enabled": False},
            "async_set_loop_prevention",
            LoopPrevention(True, "00:00", (0,) * 5),
            "loop_prevention_change",
        ),
        (
            "async_set_jumbo_frame",
            {"enabled": False},
            "async_set_jumbo_frame",
            JumboFrame(True, 9),
            "jumbo_frame_change",
        ),
        (
            "async_set_jumbo_frame",
            {"enabled": True, "mtu_kb": 12},
            "async_set_jumbo_frame",
            JumboFrame(True, 9),
            "jumbo_frame_change",
        ),
        (
            "async_set_port_eee",
            {"port": 1, "enabled": False},
            "async_set_eee",
            (True,) * 5,
            "port_eee_change",
        ),
        (
            "async_set_port_enabled",
            {"port": 1, "enabled": False},
            "async_set_ports_enabled",
            (True, True, True, False, True),
            "port_change",
        ),
    ],
)
async def test_unapplied_write_is_a_failure(
    configured: HiSourceCoordinator,
    fake_port: MagicMock,
    caplog: pytest.LogCaptureFixture,
    method: str,
    kwargs: dict[str, Any],
    mock: str,
    shown: object,
    action: str,
) -> None:
    """A switch that keeps the old value is an error, never a silent success."""
    caplog.set_level(logging.INFO, logger=AUDIT)
    received: Events = []
    configured.async_add_event_listener(
        lambda port, kind, data, _context: received.append((port, kind, data))
    )
    getattr(fake_port, mock).return_value = shown
    with pytest.raises(NotAppliedError):
        await getattr(configured, method)(**kwargs)
    assert f"event={action} outcome=failure" in caplog.text
    assert f"event={action} outcome=success" not in caplog.text
    assert received == []


async def test_unapplied_port_fails_only_its_own_caller(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """In a merged write the ports that did change succeed."""
    fake_port.async_set_ports_enabled.return_value = (False, True, False, False, True)
    results = await asyncio.gather(
        *(coordinator.async_set_port_enabled(p, enabled=False) for p in (1, 2, 3)),
        return_exceptions=True,
    )
    assert results[0] is None
    assert isinstance(results[1], NotAppliedError)
    assert results[2] is None


async def test_reboot_outage_keeps_the_short_interval(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """A failed refresh during a reboot does not fall back to a long interval."""
    coordinator = await _setup(hass, mock_entry, {OPT_SCAN_INTERVAL: 600})
    await coordinator.async_reboot()
    mock_adapter.async_fetch.side_effect = CannotConnectError
    await coordinator.async_refresh()
    interval = coordinator.update_interval
    assert interval is not None
    assert interval < timedelta(seconds=2 * BACKOFF_BASE_SECONDS)


@pytest.mark.security
async def test_writes_refused_after_the_adapter_met_another_switch(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """The adapter refuses the other switch at login; writes stop as well."""
    fake_port.async_fetch.side_effect = UnsupportedDeviceError("wrong device")
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    with pytest.raises(UnsupportedDeviceError):
        await coordinator.async_reboot()
    fake_port.async_reboot.assert_not_awaited()


async def test_first_write_of_a_batch_is_shown_when_the_second_fails(
    coordinator: HiSourceCoordinator, fake_port: MagicMock
) -> None:
    """Two writes go out for one batch; the applied one must not be hidden."""
    calls: list[bool] = []

    async def write(_ports: object, *, enabled: bool) -> tuple[bool, ...]:
        calls.append(enabled)
        if len(calls) > 1:
            raise CannotConnectError
        return tuple(
            enabled if port.number in _ports else port.admin_enabled  # type: ignore[operator]
            for port in coordinator.data.ports
        )

    fake_port.async_set_ports_enabled.side_effect = write
    results = await asyncio.gather(
        coordinator.async_set_port_enabled(1, enabled=False),
        coordinator.async_set_port_enabled(4, enabled=True),
        return_exceptions=True,
    )
    assert any(isinstance(result, CannotConnectError) for result in results)
    first = calls[0]
    shown = coordinator.data.port(4 if first else 1)
    assert shown is not None
    assert shown.admin_enabled is first
