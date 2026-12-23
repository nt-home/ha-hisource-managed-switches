"""Clients: MAC table parsing, events, count sensor, trackers and options."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import aiohttp
import pytest
from aiohttp.test_utils import TestServer
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.ha_hisource_managed_switches import (
    async_remove_config_entry_device,
)
from custom_components.ha_hisource_managed_switches.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    EVENT_BUS_NAME,
)
from custom_components.ha_hisource_managed_switches.domain.errors import ParseError
from custom_components.ha_hisource_managed_switches.domain.events import ClientTracker
from custom_components.ha_hisource_managed_switches.domain.models import (
    ClientEntry,
    ClientEvent,
)
from custom_components.ha_hisource_managed_switches.infrastructure import adapter as mod
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
    HiSourceAdapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)
from custom_components.ha_hisource_managed_switches.infrastructure.parser import (
    parse_clients,
)
from custom_components.ha_hisource_managed_switches.logbook import describe

from .conftest import IDENTITY, MAC, SETTINGS, make_snapshot
from .emulator import SwitchEmulator

A = "00:12:34:33:9a:88"
B = "00:50:56:1a:00:ab"
SENSOR = "sensor.lab_switch_network_clients"
EVENT = "event.lab_switch_network_client_activity"


def _row(mac: str = "001234339a88", bits: str = "0x8") -> str:
    return f"1,{mac},{bits},301;"


# ------------------------------------------------------------------- parser
def test_parse_clients_real_layout() -> None:
    """The layout captured from the reference unit: bit N is port N."""
    body = "5;3;" + _row() + _row("0050561a00ab", "0x20") + _row("001300037f84", "0x4")
    done, count, rows = parse_clients(body, 5, "aa:bb:cc:dd:ee:ff")
    assert done
    assert count == 3
    assert rows == [
        ClientEntry(A, 3),
        ClientEntry(B, 5),
        ClientEntry("00:13:00:03:7f:84", 2),
    ]


def test_parse_clients_unfinished_scan_is_not_an_error() -> None:
    """The scan answer ``1;0; ;`` means: ask again."""
    assert parse_clients("1;0; ;", 5, MAC) == (False, 0, [])


def test_parse_clients_more_pages_and_empty_table() -> None:
    """Result 4 asks for more, result 5 with no rows is an empty table."""
    assert parse_clients("4;1;" + _row(), 5, MAC) == (False, 1, [ClientEntry(A, 3)])
    assert parse_clients("5;0;", 5, MAC) == (True, 0, [])


def test_parse_clients_drops_own_mac_and_cpu_port() -> None:
    """The switch's own address and entries without a front port are skipped."""
    body = "5;3;" + _row(bits="0x1") + _row("aabbccddeeff") + _row("0050561a00ab")
    assert parse_clients(body, 5, MAC) == (True, 3, [ClientEntry(B, 3)])


@pytest.mark.parametrize(
    "body",
    [
        "",
        "x;1;",
        "5",
        "5;x;",
        "5;99;",
        "5;1;garbage;",
        "5;1;1,zz,0x8,3;",
        "5;1;1,001234339a88,8,3;",
        "5;1;<html>;",
    ],
)
def test_parse_clients_fails_closed(body: str) -> None:
    """Malformed answers raise instead of producing clients."""
    with pytest.raises(ParseError):
        parse_clients(body, 5, MAC)


def test_parse_clients_rejects_oversize() -> None:
    """The size limit applies before parsing."""
    with pytest.raises(ParseError):
        parse_clients("5;1;" + "x" * 70000, 5, MAC)


# ------------------------------------------------------------------ tracker
def _table(*macs: tuple[str, int]) -> tuple[ClientEntry, ...]:
    return tuple(ClientEntry(mac, port) for mac, port in macs)


def test_tracker_baseline_is_silent_and_unknown_is_ignored() -> None:
    """The first table fires nothing; ``None`` changes nothing."""
    tracker = ClientTracker()
    assert tracker.observe(None) == []
    assert tracker.observe(_table((A, 1))) == []
    assert tracker.observe(None) == []
    assert tracker.observe(_table((A, 1))) == []


def test_tracker_debounces_join_and_leave() -> None:
    """A change must hold for two refreshes."""
    tracker = ClientTracker()
    tracker.observe(_table((A, 1)))
    assert tracker.observe(_table((A, 1), (B, 2))) == []
    assert tracker.observe(_table((A, 1), (B, 2))) == [
        ClientEvent("client_joined", B, 2)
    ]
    assert tracker.observe(_table((A, 1))) == []
    assert tracker.observe(_table((A, 1))) == [ClientEvent("client_left", B, 2)]
    assert tracker.observe(_table((A, 1))) == []


def test_tracker_flap_is_suppressed() -> None:
    """A MAC that appears for one refresh only never fires."""
    tracker = ClientTracker()
    tracker.observe(_table((A, 1)))
    assert tracker.observe(_table((A, 1), (B, 2))) == []
    assert tracker.observe(_table((A, 1))) == []
    assert tracker.observe(_table((A, 1), (B, 2))) == []
    assert tracker.observe(_table((A, 1))) == []


def test_tracker_roam_leaves_one_port_and_joins_another() -> None:
    """Moving to another port is a leave and a join."""
    tracker = ClientTracker()
    tracker.observe(_table((A, 1)))
    tracker.observe(_table((A, 2)))
    assert tracker.observe(_table((A, 2))) == [
        ClientEvent("client_left", A, 1),
        ClientEvent("client_joined", A, 2),
    ]


def test_tracker_pending_value_must_be_stable() -> None:
    """Two different new values in a row do not add up to a confirmation."""
    tracker = ClientTracker()
    tracker.observe(_table((A, 1)))
    assert tracker.observe(_table((A, 2))) == []
    assert tracker.observe(_table((A, 3))) == []


# ------------------------------------------------------------------ adapter
@pytest.fixture
async def rig() -> AsyncIterator[tuple[HiSourceAdapter, SwitchEmulator]]:
    """Adapter against the emulator, without real sleeping between polls."""
    emulator = SwitchEmulator()
    server = TestServer(emulator.make_app())
    await server.start_server()
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
    settings = replace(SETTINGS, host=server.host, port=server.port)
    adapter = HiSourceAdapter(HiSourceClient(session, settings))
    try:
        with patch.object(mod, "CLIENT_POLL_DELAY_SECONDS", 0):
            yield adapter, emulator
    finally:
        await adapter.async_close()
        await server.close()


pytestmark_adapter = pytest.mark.usefixtures("socket_enabled")


@pytestmark_adapter
async def test_adapter_reads_mac_table(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """The snapshot holds the learned MACs with their ports."""
    adapter, _ = rig
    snapshot = await adapter.async_fetch()
    assert snapshot.clients == (
        ClientEntry(A, 3),
        ClientEntry(B, 5),
        ClientEntry("00:13:00:03:7f:84", 2),
    )


@pytestmark_adapter
async def test_adapter_polls_until_the_scan_is_done(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """Unfinished scans are polled again, within the limit."""
    adapter, emulator = rig
    emulator.scan_polls = 3
    snapshot = await adapter.async_fetch()
    assert snapshot.clients is not None
    assert len(emulator.calls("/dynamicmacentry.xml")) == 4


@pytestmark_adapter
async def test_adapter_keeps_last_table_when_scan_never_ends(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """A scan that does not finish publishes nothing new."""
    adapter, emulator = rig
    first = await adapter.async_fetch()
    emulator.scan_polls = 1000
    emulator.macs = []
    second = await adapter.async_fetch()
    assert second.clients == first.clients
    assert len(emulator.calls("/dynamicmacentry.xml")) <= 1 + mod.CLIENT_MAX_POLLS


@pytestmark_adapter
async def test_adapter_bad_table_never_fails_the_refresh(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """A malformed MAC table is skipped; ports and counters still arrive."""
    adapter, emulator = rig
    emulator.overrides["/dynamicmacentry.xml"] = "garbage"
    snapshot = await adapter.async_fetch()
    assert snapshot.clients is None
    assert len(snapshot.ports) == 5


@pytestmark_adapter
async def test_adapter_reads_several_pages(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """A page of 64 entries without an end marker continues with the next page."""
    adapter, emulator = rig
    pages = [
        "4;16;" + "".join(_row(f"0000000000{i:02x}") for i in range(16))
        for _ in range(4)
    ]
    last = "5;1;" + _row("0000000000ff")
    answers = iter([*pages, last])
    with patch.object(
        emulator, "mac_table", side_effect=lambda: next(answers), create=True
    ):
        snapshot = await adapter.async_fetch()
    assert snapshot.clients is not None
    assert len(snapshot.clients) == 17
    starts = emulator.calls("/freshdynamicmac.cgi")
    assert [call.query["firstreq"] for call in starts] == ["1", "0"]


@pytestmark_adapter
async def test_adapter_rejects_runaway_tables(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """More entries than the limit are treated as a bad table."""
    adapter, emulator = rig
    with patch.object(mod, "CLIENT_MAX_ENTRIES", 2):
        snapshot = await adapter.async_fetch()
    assert snapshot.clients is None


# ----------------------------------------------------------- Home Assistant
async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Entry with the clients options off (the default)."""
    mock_adapter.async_fetch.return_value = make_snapshot(
        clients=_table((A, 1), (B, 2))
    )
    return await _setup(hass, mock_entry)


async def test_network_clients_sensor_works_with_options_off(
    hass: HomeAssistant, loaded: MockConfigEntry, fake_port: MagicMock
) -> None:
    """The count is always on; it follows the table."""
    state = hass.states.get(SENSOR)
    assert state is not None
    assert state.state == "2"
    assert state.attributes["state_class"] == "measurement"
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((A, 1)))
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "1"  # type: ignore[union-attr]
    fake_port.async_fetch.return_value = make_snapshot(clients=None)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(SENSOR).state == "unknown"  # type: ignore[union-attr]


async def test_clients_are_off_by_default(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """No client event entity and no tracker without the options."""
    registry = er.async_get(hass)
    assert hass.states.get(EVENT) is None
    assert not [e for e in registry.entities.values() if e.domain == "device_tracker"]
    assert loaded.runtime_data.client_events_enabled is False


@pytest.fixture
async def with_events(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Entry with join and leave events on."""
    mock_adapter.async_fetch.return_value = make_snapshot(clients=_table((A, 1)))
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_entry, options={"client_events": True})
    return await _setup(hass, mock_entry)


async def test_client_join_and_leave_events(
    hass: HomeAssistant, with_events: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A debounced join and leave fire on the entity and on the bus."""
    seen: list[dict[str, object]] = []
    hass.bus.async_listen(EVENT_BUS_NAME, lambda event: seen.append(dict(event.data)))
    state = hass.states.get(EVENT)
    assert state is not None
    assert state.attributes["event_types"] == ["client_joined", "client_left"]
    assert state.attributes["event_type"] is None
    coordinator = with_events.runtime_data
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((A, 1), (B, 2)))
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    attrs = hass.states.get(EVENT).attributes  # type: ignore[union-attr]
    assert attrs["event_type"] == "client_joined"
    assert attrs["client_mac"] == B
    assert attrs["client_name"] == B
    assert attrs["port"] == 2
    joined = [e for e in seen if e["type"] == "client_joined"]
    assert len(joined) == 1
    assert joined[0]["client_mac"] == B
    assert "device_id" in joined[0]
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((A, 1)))
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(EVENT).attributes["event_type"] == "client_left"  # type: ignore[union-attr]
    assert (
        not hass.states.get("event.lab_switch_port_2_events").attributes[  # type: ignore[union-attr]
            "event_type"
        ]
    )


async def test_no_replay_of_existing_clients_after_a_reload(
    hass: HomeAssistant, with_events: MockConfigEntry
) -> None:
    """Setting up again fires nothing for clients that were already there."""
    await hass.config_entries.async_reload(with_events.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(EVENT).attributes["event_type"] is None  # type: ignore[union-attr]


async def test_client_events_removed_when_option_turned_off(
    hass: HomeAssistant, with_events: MockConfigEntry
) -> None:
    """Switching the option off removes the entity on the next load."""
    hass.config_entries.async_update_entry(with_events, options={})
    await hass.config_entries.async_reload(with_events.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(EVENT) is None
    assert er.async_get(hass).async_get(EVENT) is None


async def test_logbook_text_for_clients() -> None:
    """The Activity card names the client and the port."""
    joined = describe(
        {"type": "client_joined", "client_mac": A, "port": 3, "device_name": "Lab"}
    )
    assert joined["message"] == f"Client {A} connected on port 3"
    left = describe({"type": "client_left", "client_mac": A, "port": 3})
    assert left["message"] == f"Client {A} disconnected from port 3"


@pytest.fixture
async def with_trackers(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Entry that tracks every client, with a short consider-home window."""
    mock_adapter.async_fetch.return_value = make_snapshot(
        clients=_table((A, 1), (B, 2))
    )
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={"track_all_clients": True, "consider_home": 60}
    )
    return await _setup(hass, mock_entry)


async def test_trackers_are_disabled_by_default(
    hass: HomeAssistant, with_trackers: MockConfigEntry
) -> None:
    """Track all clients registers trackers that the user enables on demand."""
    registry = er.async_get(hass)
    trackers = [e for e in registry.entities.values() if e.domain == "device_tracker"]
    assert {e.unique_id for e in trackers} == {f"{MAC}_{A}", f"{MAC}_{B}"}
    assert all(e.disabled_by is er.RegistryEntryDisabler.INTEGRATION for e in trackers)


async def test_tracker_presence_and_consider_home(
    hass: HomeAssistant, with_trackers: MockConfigEntry, fake_port: MagicMock
) -> None:
    """An enabled tracker is home while seen and for the consider-home window."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("device_tracker", DOMAIN, f"{MAC}_{A}")
    assert entity_id is not None
    registry.async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "home"
    assert state.attributes["mac"] == A
    assert state.attributes["port"] == 1
    coordinator = with_trackers.runtime_data
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((B, 2)))
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "home"  # type: ignore[union-attr]
    assert "port" not in hass.states.get(entity_id).attributes  # type: ignore[union-attr]
    with patch(
        "custom_components.ha_hisource_managed_switches.device_tracker.time.monotonic",
        return_value=10**9,
    ):
        coordinator.async_update_listeners()
        await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "not_home"  # type: ignore[union-attr]


async def test_new_clients_get_trackers_later(
    hass: HomeAssistant, with_trackers: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A client learned after setup gets its tracker on the next refresh."""
    fake_port.async_fetch.return_value = make_snapshot(
        clients=_table((A, 1), (B, 2), ("00:00:00:00:00:01", 4))
    )
    await with_trackers.runtime_data.async_refresh()
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert registry.async_get_entity_id(
        "device_tracker", DOMAIN, f"{MAC}_00:00:00:00:00:01"
    )


async def test_unknown_client_is_not_home_before_first_sight() -> None:
    """A tracker built for a client not in the table starts away."""
    from custom_components.ha_hisource_managed_switches.device_tracker import (
        ClientTracker as Tracker,
    )
    from custom_components.ha_hisource_managed_switches.device_tracker import (
        LearnedPorts,
    )

    coordinator = MagicMock()
    coordinator.data = make_snapshot(clients=None)
    tracker = Tracker(coordinator, A, 60, LearnedPorts(coordinator))
    assert tracker.is_connected is False
    assert tracker.extra_state_attributes is None
    assert tracker.mac_address == A


async def test_trackers_removed_when_option_turned_off(
    hass: HomeAssistant, with_trackers: MockConfigEntry
) -> None:
    """Turning Track all clients off removes the trackers."""
    hass.config_entries.async_update_entry(with_trackers, options={})
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    assert not [e for e in registry.entities.values() if e.domain == "device_tracker"]


# ------------------------------------------------- naming and defaults
def test_identity_names_follow_the_velop_rule() -> None:
    """Title is brand, model and serial suffix; the device keeps the set name."""
    assert IDENTITY.title == "HiSource AN8855 0001"
    assert IDENTITY.display_name == "Lab switch"
    bare = replace(IDENTITY, name="  ", serial="", hardware="")
    assert bare.model == "S21-5G"
    assert bare.title == "HiSource S21-5G eeff"
    assert bare.display_name == "S21-5G eeff"


async def test_legacy_title_is_renamed_but_a_custom_one_is_kept(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Only the old automatic titles are replaced."""
    mock_entry.add_to_hass(hass)
    await _setup(hass, mock_entry)
    assert mock_entry.title == "HiSource AN8855 0001"
    custom = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MAC,
        title="My switch",
        data=mock_entry.data,
        minor_version=mock_entry.minor_version,
    )
    hass.config_entries.async_update_entry(mock_entry, title="My switch")
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.title == "My switch"
    assert custom.title == "My switch"


async def test_reboot_button_is_enabled_by_default(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """The Reboot button is on for new installs and for old disabled ones."""
    mock_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "button",
        DOMAIN,
        f"{MAC}_reboot",
        config_entry=mock_entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    await _setup(hass, mock_entry)
    assert registry.async_get(old.entity_id).disabled_by is None  # type: ignore[union-attr]
    assert hass.states.get(old.entity_id) is not None


_ = (timedelta, dt_util, async_fire_time_changed)


# ------------------------------------------------- tracker release regressions
STATIC = "00:0e:c6:00:00:01"
TRACKER_MOD = "custom_components.ha_hisource_managed_switches.device_tracker"


def _tracker_id(hass: HomeAssistant, client: str, owner: str = MAC) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "device_tracker", DOMAIN, f"{owner}_{client}"
    )


async def test_static_binding_is_not_presence(
    hass: HomeAssistant, with_trackers: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A configured binding gets no tracker and never makes a client home."""
    fake_port.async_fetch.return_value = make_snapshot(
        clients=(*_table((A, 1)), ClientEntry(STATIC, 3, static=True))
    )
    await with_trackers.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _tracker_id(hass, STATIC) is None
    entity_id = _tracker_id(hass, A)
    assert entity_id is not None
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    fake_port.async_fetch.return_value = make_snapshot(
        clients=(ClientEntry(A, 1, static=True),)
    )
    await with_trackers.runtime_data.async_refresh()
    with patch(f"{TRACKER_MOD}.time.monotonic", return_value=10**9):
        with_trackers.runtime_data.async_update_listeners()
        await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "not_home"
    assert "port" not in state.attributes


async def test_two_switches_track_the_same_client(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    """A client seen by two switches gets one tracker per switch, no collision."""
    other_mac = "11:22:33:44:55:66"
    ports: list[MagicMock] = []
    for mac in (MAC, other_mac):
        port = MagicMock()
        identity = replace(IDENTITY, mac=mac)
        port.async_get_identity = AsyncMock(return_value=identity)
        port.async_fetch = AsyncMock(
            return_value=replace(
                make_snapshot(clients=_table((A, 1))), identity=identity
            )
        )
        port.async_close = AsyncMock()
        ports.append(port)
    other = MockConfigEntry(
        domain=DOMAIN,
        minor_version=mock_entry.minor_version,
        unique_id=other_mac,
        title="Other switch",
        data=mock_entry.data,
    )
    with patch(
        "custom_components.ha_hisource_managed_switches.create_adapter",
        side_effect=ports,
    ):
        for entry in (mock_entry, other):
            entry.add_to_hass(hass)
            hass.config_entries.async_update_entry(
                entry, options={"track_all_clients": True}
            )
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
    first = _tracker_id(hass, A)
    second = _tracker_id(hass, A, other_mac)
    assert first is not None
    assert second is not None
    assert first != second
    for entry in (mock_entry, other):
        assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_tracker_unique_ids_are_migrated(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """A tracker registered with the bare client MAC keeps its entity id."""
    old = MockConfigEntry(
        domain=DOMAIN,
        minor_version=1,
        unique_id=MAC,
        title=mock_entry.title,
        data=mock_entry.data,
        options={"track_all_clients": True},
    )
    old.add_to_hass(hass)
    registry = er.async_get(hass)
    legacy = registry.async_get_or_create(
        "device_tracker", DOMAIN, A, config_entry=old, suggested_object_id="phone"
    )
    port_switch = registry.async_get_or_create(
        "switch", DOMAIN, f"{MAC}_port1_enabled", config_entry=old
    )
    mock_adapter.async_fetch.return_value = make_snapshot(clients=_table((A, 1)))
    await _setup(hass, old)
    assert old.minor_version == CONFIG_ENTRY_MINOR_VERSION
    migrated = registry.async_get(legacy.entity_id)
    assert migrated is not None
    assert migrated.unique_id == f"{MAC}_{A}"
    assert _tracker_id(hass, A) == legacy.entity_id
    assert registry.async_get(port_switch.entity_id).unique_id == port_switch.unique_id  # type: ignore[union-attr]
    trackers = [
        e
        for e in er.async_entries_for_config_entry(registry, old.entry_id)
        if e.domain == "device_tracker"
    ]
    assert len(trackers) == 1


async def test_tracker_count_is_bounded(
    hass: HomeAssistant,
    mock_adapter: MagicMock,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A flood of client addresses never grows the registry past the limit."""
    caplog.set_level(logging.DEBUG, logger=TRACKER_MOD)
    flood = tuple(f"02:00:00:00:00:{i:02x}" for i in range(4))
    mock_adapter.async_fetch.return_value = make_snapshot(
        clients=_table(*((mac, 1) for mac in flood[:3]))
    )
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, options={"track_all_clients": True}
    )
    with patch(f"{TRACKER_MOD}.CLIENT_MAX_ENTRIES", 2):
        await _setup(hass, mock_entry)
        mock_adapter.async_fetch.return_value = make_snapshot(
            clients=_table(*((mac, 1) for mac in flood))
        )
        await mock_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        trackers = [
            e
            for e in er.async_entries_for_config_entry(registry, mock_entry.entry_id)
            if e.domain == "device_tracker"
        ]
        assert len(trackers) == 2
        await hass.config_entries.async_reload(mock_entry.entry_id)
        await hass.async_block_till_done()
        trackers = [
            e
            for e in er.async_entries_for_config_entry(registry, mock_entry.entry_id)
            if e.domain == "device_tracker"
        ]
        assert len(trackers) == 2
    limit_logs = [
        r for r in caplog.records if r.name == TRACKER_MOD and "limit" in r.getMessage()
    ]
    assert len(limit_logs) == 2  # once per load
    ours = " ".join(r.getMessage() for r in caplog.records if r.name == TRACKER_MOD)
    assert not any(mac in ours for mac in flood)


async def test_tracker_ports_are_indexed_once_per_snapshot() -> None:
    """Many trackers share one MAC to port map per snapshot."""
    from custom_components.ha_hisource_managed_switches.device_tracker import (
        ClientTracker as Tracker,
    )
    from custom_components.ha_hisource_managed_switches.device_tracker import (
        LearnedPorts,
    )

    coordinator = MagicMock()
    coordinator.data = make_snapshot(clients=_table((A, 1), (B, 2)))
    ports = LearnedPorts(coordinator)
    trackers = [Tracker(coordinator, mac, 60, ports) for mac in (A, B, STATIC)]
    with patch.object(
        type(coordinator.data),
        "learned_clients",
        new_callable=PropertyMock,
        return_value=_table((A, 1), (B, 2)),
    ) as learned:
        coordinator.data = make_snapshot(clients=_table((A, 1), (B, 2)))
        for tracker in trackers:
            _ = tracker.is_connected, tracker.extra_state_attributes
        assert learned.call_count == 1
    assert [t.extra_state_attributes for t in trackers] == [
        {"port": 1},
        {"port": 2},
        None,
    ]


@pytestmark_adapter
async def test_adapter_pages_by_raw_rows(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """Dropped rows still fill a page, so the next page is requested."""
    adapter, emulator = rig
    pages = [
        "4;16;"
        + "".join(
            _row(f"0000000000{page * 16 + i:02x}", "0x1" if page + i == 0 else "0x8")
            for i in range(16)
        )
        for page in range(4)
    ]
    answers = iter([*pages, "5;1;" + _row("0000000000ff")])
    with patch.object(emulator, "mac_table", side_effect=lambda: next(answers)):
        snapshot = await adapter.async_fetch()
    assert snapshot.clients is not None
    assert len(snapshot.clients) == 64
    starts = emulator.calls("/freshdynamicmac.cgi")
    assert [call.query["firstreq"] for call in starts] == ["1", "0"]


async def test_absent_client_is_not_home_after_a_reload(
    hass: HomeAssistant, with_trackers: MockConfigEntry, fake_port: MagicMock
) -> None:
    """A client that is away keeps a working tracker, so its return is seen."""
    entity_id = _tracker_id(hass, A)
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((B, 2)))
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "not_home"  # type: ignore[union-attr]
    fake_port.async_fetch.return_value = make_snapshot(clients=_table((A, 1), (B, 2)))
    await with_trackers.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "home"  # type: ignore[union-attr]


async def test_client_devices_are_removed_with_their_trackers(
    hass: HomeAssistant, with_trackers: MockConfigEntry
) -> None:
    """Only the switch stays; it can never be deleted by hand, a client can."""
    devices = dr.async_get(hass)
    er.async_get(hass).async_update_entity(_tracker_id(hass, A), disabled_by=None)
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    found = dr.async_entries_for_config_entry(devices, with_trackers.entry_id)
    assert len(found) > 1
    for device in found:
        is_switch = (DOMAIN, MAC) in device.identifiers
        assert (
            await async_remove_config_entry_device(hass, with_trackers, device)
            is not is_switch
        )
    hass.config_entries.async_update_entry(with_trackers, options={})
    await hass.config_entries.async_reload(with_trackers.entry_id)
    await hass.async_block_till_done()
    left = dr.async_entries_for_config_entry(devices, with_trackers.entry_id)
    assert [(DOMAIN, MAC) in d.identifiers for d in left] == [True]
