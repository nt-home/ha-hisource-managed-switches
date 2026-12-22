"""System Information, Port configuration and System Config coverage."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import aiohttp
import pytest
from aiohttp.test_utils import TestServer
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    InvalidAuthError,
    ParseError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    PortCounters,
    PortData,
    StormRule,
    SystemSettings,
)
from custom_components.ha_hisource_managed_switches.infrastructure import adapter as mod
from custom_components.ha_hisource_managed_switches.infrastructure import parser
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
    SECTION_PAGES,
    HiSourceAdapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)

from .conftest import IDENTITY, SETTINGS, make_snapshot
from .emulator import SwitchEmulator

REAL = Path(__file__).parent / "fixtures" / "real"


def real(name: str) -> str:
    """Return a redacted capture of a real S21-5G page."""
    return (REAL / f"{name}.html").read_text(encoding="utf-8")


# ------------------------------------------------------------------ parsers
def test_real_system_info_has_network_fields() -> None:
    """Netmask, gateway and DNS come from the System Information page."""
    identity = parser.parse_system_info(real("sys_SystemInfoRpm"))
    assert identity.mac == "aa:bb:cc:dd:ee:ff"
    assert (identity.netmask, identity.gateway, identity.dns) == (
        "255.255.255.0",
        "192.0.2.1",
        "192.0.2.1",
    )
    assert identity.serial == "SN0001"
    assert identity.hardware == "AN8855"


def test_real_port_config_is_kept_per_port() -> None:
    """Configured speed, mode and flow control reach the port data."""
    config = parser.parse_port_config(real("sys_portsetting"))
    ports = parser.build_ports(
        config,
        [[1, 1, 1, 0, 1], [3, 3, 2, 1, 3], [1, 1, 1, 0, 1], [1, 1, 1, 1, 1]],
        [[1] * 5, [2] * 5, [3] * 5, [4] * 5],
    )
    assert [p.speed_cfg for p in ports] == [0] * 5
    assert [p.mode_cfg for p in ports] == [2] * 5
    assert [p.flow_control_cfg for p in ports] == [True] * 5
    assert [p.trunk_group for p in ports] == [0] * 5
    assert all(p.eee_enabled is None for p in ports)  # section not read yet


def test_real_system_config_pages() -> None:
    """Every System Config parser accepts the capture of the reference unit."""
    assert parser.parse_ip_settings(real("sys_Ipsetting")) is False
    loop = parser.parse_loop_prevention(real("cfg_LoopPreventionRpm"), 5)
    assert (loop.enabled, loop.recovery_time, loop.port_states) == (
        True,
        "00:00",
        (0, 0, 0, 0, 0),
    )
    assert parser.parse_eee(real("cfg_EEEConfig"), 5) == (True,) * 5
    jumbo = parser.parse_jumbo(real("cfg_JumboFrame"))
    assert (jumbo.enabled, jumbo.mtu_kb) == (True, 9)
    assert parser.parse_speed_limits(real("cfg_BandWidthControl"), 5) == (
        (0,) * 5,
        (0,) * 5,
    )
    storm = parser.parse_storm(real("security_StormControlRpm"), 5)
    assert len(storm) == 5
    assert storm[0] == (StormRule(False, False, 0),) * 3
    assert parser.parse_mirror(real("cfg_PortMirrorRpm")) == 0
    assert parser.parse_vlan_mode(real("vlan_PortBased")) == "port_isolate"
    assert parser.parse_vlan_mode(real("vlan_8021q")) == "port_isolate"
    assert parser.parse_cloud(real("cfg_CloudConnection")) is False


@pytest.mark.parametrize(
    ("bits", "expected"),
    [
        ("0x0", (False,) * 5),
        ("0x1F", (True,) * 5),
        ("0x05", (True, False, True, False, False)),
        ("21", (True, False, True, False, True)),
    ],
)
def test_eee_bitmask(bits: str, expected: tuple[bool, ...]) -> None:
    """The EEE mask is read as hexadecimal or decimal, bit N-1 is port N."""
    body = f"<script>var eeeinfo_ds = {{ portNum:5, enable_bit:{bits},}};</script>"
    assert parser.parse_eee(body, 5) == expected


@pytest.mark.parametrize(
    ("code", "kb"), [(0, None), (2, 2), (9, 9), (10, 12), (11, 15), (99, None)]
)
def test_jumbo_codes(code: int, kb: int | None) -> None:
    """Option codes map to kilobytes; unknown codes never raise."""
    body = f"var jumboinfo_ds = {{ enable:1, mtusize:{code}}};"
    assert parser.parse_jumbo(body).mtu_kb == kb


@pytest.mark.parametrize(("state", "mode"), [(1, "port_based"), (2, "vlan_802_1q")])
def test_vlan_modes(state: int, mode: str) -> None:
    """The VLAN state selects the mode; 3 is Port Isolate."""
    assert parser.parse_vlan_mode(f"var vlanState = {state};") == mode


def test_speed_limits_are_multiples_of_32_kbit() -> None:
    """The page stores 32 kbit/s units."""
    body = "var portspeed_info = {ingress:[1,0,2,0,0,], eggress:[0,0,0,0,10,]};"
    assert parser.parse_speed_limits(body, 5) == (
        (32, 0, 64, 0, 0),
        (0, 0, 0, 0, 320),
    )


def test_storm_rates_and_modes() -> None:
    """Each port gets broadcast, multicast and unknown unicast rules."""
    zeros = "[0,0,]"
    body = (
        f"var sc_info={{BCstate:[1,0,],UCstate:{zeros},MCstate:{zeros},"
        f"BCmode:[1,0,],MCmode:{zeros},UCmode:{zeros},"
        f"BCspeed:[500,0,],MCspeed:{zeros},UCspeed:{zeros},}}</script>"
    )
    rules = parser.parse_storm(body, 2)
    assert rules[0][0] == StormRule(True, True, 500)
    assert rules[1][0] == StormRule(False, False, 0)


@pytest.mark.parametrize(
    ("func", "body"),
    [
        (lambda b: parser.parse_ip_settings(b), "var ip_ds={state:-1};"),
        (lambda b: parser.parse_ip_settings(b), "var ip_ds={state:true};"),
        (lambda b: parser.parse_ip_settings(b), "nothing"),
        (lambda b: parser.parse_loop_prevention(b, 5), "var lpEn = [1];"),
        (
            lambda b: parser.parse_loop_prevention(b, 2),
            'var lpEn = [1,1];var recTime = ["00:00"];var portState = [0,0,];',
        ),
        (
            lambda b: parser.parse_loop_prevention(b, 2),
            'var lpEn = [1];var recTime = ["bad"];var portState = [0,0,];',
        ),
        (
            lambda b: parser.parse_loop_prevention(b, 2),
            'var lpEn = [7];var recTime = ["00:00"];var portState = [0,0,];',
        ),
        (
            lambda b: parser.parse_loop_prevention(b, 3),
            'var lpEn = [1];var recTime = ["00:00"];var portState = [0,0,];',
        ),
        (
            lambda b: parser.parse_loop_prevention(b, 2),
            'var lpEn = [1];var recTime = ["00:00"];var portState = [0,0,];'
            "var stpEn = 7;",
        ),
        (
            lambda b: parser.parse_eee(b, 5),
            "var eeeinfo_ds = { portNum:4, enable_bit:1};",
        ),
        (
            lambda b: parser.parse_eee(b, 5),
            "var eeeinfo_ds = { portNum:5, enable_bit:-1};",
        ),
        (lambda b: parser.parse_jumbo(b), "var jumboinfo_ds = { enable:2, mtusize:9};"),
        (
            lambda b: parser.parse_jumbo(b),
            "var jumboinfo_ds = { enable:1, mtusize:-1};",
        ),
        (
            lambda b: parser.parse_speed_limits(b, 2),
            "var portspeed_info = {ingress:[9999999999,0,], eggress:[0,0,]};",
        ),
        (
            lambda b: parser.parse_speed_limits(b, 3),
            "var portspeed_info = {ingress:[0,0,], eggress:[0,0,]};",
        ),
        (lambda b: parser.parse_mirror(b), "var mirr_info = {mirrEn:[]};"),
        (lambda b: parser.parse_mirror(b), "var mirr_info = {mirrEn:[3,0,]};"),
        (lambda b: parser.parse_vlan_mode(b), "var vlanState = 9;"),
        (lambda b: parser.parse_vlan_mode(b), "var vlanState = 1234567;"),
        (lambda b: parser.parse_vlan_mode(b), "var vlanState = -1;"),
        (lambda b: parser.parse_cloud(b), "var mqttd_ds = { enable:5};"),
        (lambda b: parser.parse_cloud(b), "x" * (parser.MAX_BODY_BYTES + 1)),
    ],
)
def test_section_parsers_fail_closed(func: Callable[[str], Any], body: str) -> None:
    """Malformed System Config pages raise ParseError, never wrong values."""
    with pytest.raises(ParseError):
        func(body)


def test_storm_rejects_bad_values() -> None:
    """A state or mode other than 0 or 1 and huge rates are rejected."""
    zeros = "[0,]"
    good = (
        "var sc_info={{BCstate:{a},UCstate:{z},MCstate:{z},BCmode:{z},MCmode:{z},"
        "UCmode:{z},BCspeed:{b},MCspeed:{z},UCspeed:{z},}}</script>"
    )
    assert parser.parse_storm(good.format(a="[1,]", z=zeros, b="[5,]"), 1)
    for state, speed in (("[2,]", "[5,]"), ("[1,]", "[9999999999,]")):
        with pytest.raises(ParseError):
            parser.parse_storm(good.format(a=state, z=zeros, b=speed), 1)


def test_hex_literal_does_not_touch_strings() -> None:
    """A hex-looking token inside a string is left alone."""
    body = "var data = {a:'0x1F',b:0x10};"
    assert parser.parse_inline_object(body, "data") == {"a": "0x1F", "b": 16}


def test_inline_list_and_int_reject_garbage() -> None:
    """Arrays must be flat and short; integers small and non-negative."""
    with pytest.raises(ParseError, match="missing array"):
        parser.parse_inline_list("var a = [[1]];", "a")
    with pytest.raises(ParseError, match="invalid array"):
        parser.parse_inline_list("var a = [1,,2];", "a")
    with pytest.raises(ParseError, match="not an array"):
        parser.parse_inline_list("var a = [" + ",".join(["1"] * 70) + "];", "a")
    with pytest.raises(ParseError, match="missing number"):
        parser.parse_inline_int("var a = 12abc;", "a")


def test_optional_network_fields() -> None:
    """A page without netmask, gateway or DNS still yields an identity."""
    body = (
        "var data_info = {sysnameStr:['x'],macStr:['AA-BB-CC-DD-EE-FF'],"
        "snStr:['1'],ipStr:['1.2.3.4'],firmwareStr:['V1'],hardwareStr:['H']};"
    )
    identity = parser.parse_system_info(body)
    assert (identity.netmask, identity.gateway, identity.dns) == ("", "", "")
    bad = body.replace("snStr", "netmaskStr:5,snStr")
    with pytest.raises(ParseError):
        parser.parse_system_info(bad)


# ------------------------------------------------------------------ adapter
pytestmark_adapter = pytest.mark.usefixtures("socket_enabled")

Rig = tuple[HiSourceAdapter, SwitchEmulator]


@pytest.fixture
async def rig() -> AsyncIterator[Rig]:
    """An adapter wired to a real client and a fresh emulator."""
    emulator = SwitchEmulator()
    server = TestServer(emulator.make_app(), host="127.0.0.1")
    await server.start_server()
    session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
    client = HiSourceClient(
        session, replace(SETTINGS, host="127.0.0.1", port=int(server.port or 0))
    )
    yield HiSourceAdapter(client), emulator
    await session.close()
    await server.close()


def _section_calls(emulator: SwitchEmulator) -> list[str]:
    paths = {path for path, _ in SECTION_PAGES.values()}
    return [p for p in emulator.paths() if p in paths]


@pytest.mark.usefixtures("socket_enabled")
async def test_first_fetch_reads_every_section(rig: Rig) -> None:
    """Setup reads all System Config pages once, read only (GET)."""
    adapter, emulator = rig
    snapshot = await adapter.async_fetch()
    assert sorted(_section_calls(emulator)) == sorted(
        path for path, _ in SECTION_PAGES.values()
    )
    assert snapshot.identity.netmask == "255.255.255.0"
    system = snapshot.system
    assert system.port_isolate is True
    assert system.loop_prevention is True
    assert system.loop_recovery_time == "00:00"
    assert system.jumbo_enabled is True
    assert system.jumbo_mtu_kb == 9
    assert system.mirror_sessions == 0
    assert system.cloud_connection is False
    assert system.dhcp_enabled is False
    assert [p.eee_enabled for p in snapshot.ports] == [True] * 5
    assert [p.flow_control_cfg for p in snapshot.ports] == [False] * 5
    assert [p.loop_state for p in snapshot.ports] == [0] * 5
    assert snapshot.ports[0].storm_broadcast == StormRule(False, False, 0)
    assert all(r.method == "GET" for r in emulator.requests if r.path != "/logon.cgi")
    assert not any(".cgi" in p for p in _section_calls(emulator))


@pytest.mark.usefixtures("socket_enabled")
async def test_later_refreshes_read_one_section_at_most(rig: Rig) -> None:
    """After setup a refresh adds at most one slow page, none while fresh."""
    adapter, emulator = rig
    await adapter.async_fetch()
    emulator.requests.clear()
    await adapter.async_fetch()
    assert _section_calls(emulator) == []


@pytest.mark.usefixtures("socket_enabled")
async def test_sections_refresh_after_max_age(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expired pages are re-read one per refresh and pick up changes."""
    adapter, emulator = rig
    await adapter.async_fetch()
    emulator.eee_bits = 0x01
    later = time.monotonic() + mod.SECTION_MAX_AGE_SECONDS + 1
    # Patch only the adapter's clock: the event loop must keep real time.
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: later))
    emulator.requests.clear()
    first = await adapter.async_fetch()
    # The refresh that renewed the identity page reads no System Config page.
    assert len(_section_calls(emulator)) == 0
    for _ in range(len(SECTION_PAGES)):
        snapshot = await adapter.async_fetch()
    assert len(_section_calls(emulator)) == len(SECTION_PAGES)
    assert [p.eee_enabled for p in snapshot.ports] == [
        True,
        False,
        False,
        False,
        False,
    ]
    assert first.ports  # the early refresh stayed usable


@pytest.mark.usefixtures("socket_enabled")
async def test_bad_section_keeps_refresh_alive(rig: Rig) -> None:
    """A malformed page leaves its fields unknown and never fails the poll."""
    adapter, emulator = rig
    emulator.overrides["/cfg_EEEConfig.html"] = "<html>garbage</html>"
    snapshot = await adapter.async_fetch()
    assert [p.eee_enabled for p in snapshot.ports] == [None] * 5
    assert snapshot.system.jumbo_enabled is True  # other pages still arrive
    emulator.requests.clear()
    await adapter.async_fetch()
    assert "/cfg_EEEConfig.html" not in emulator.paths()  # retried later, not hot


@pytest.mark.usefixtures("socket_enabled")
async def test_unreachable_section_stops_the_round(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page that does not answer is skipped without raising."""
    adapter, emulator = rig
    client = adapter._client  # noqa: SLF001
    real_request = client.request

    async def flaky(path: str, params: Any = None) -> str:
        if path == "/cfg_EEEConfig.html":
            raise CannotConnectError
        return await real_request(path, params)

    monkeypatch.setattr(client, "request", flaky)
    snapshot = await adapter.async_fetch()
    assert snapshot.ports  # core data survived
    assert [p.eee_enabled for p in snapshot.ports] == [None] * 5
    # The round stopped at the failure: later pages were not requested.
    assert "/cfg_JumboFrame.html" not in emulator.paths()


@pytest.mark.usefixtures("socket_enabled")
async def test_lost_session_on_a_section_is_an_auth_failure(rig: Rig) -> None:
    """The stub on a System Config page still means the session is gone."""
    adapter, emulator = rig
    emulator.stub_paths.add("/cfg_JumboFrame.html")
    with pytest.raises(InvalidAuthError):
        await adapter.async_fetch()


# ----------------------------------------------------------------- entities
def _snapshot_with_config() -> Any:
    ports = tuple(
        PortData(
            number=i + 1,
            admin_enabled=True,
            link_up=True,
            speed_code=3,
            duplex_code=1,
            flow_control_on=False,
            counters=PortCounters(1, 2, 3, 4),
            speed_cfg=(0, 2, 3, 4, 9)[i],
            mode_cfg=(2, 1, 0, 2, 7)[i],
            flow_control_cfg=i % 2 == 0,
            trunk_group=(0, 1, 4, 0, 8)[i],
            eee_enabled=i != 1,
            ingress_limit_kbps=64 * i,
            egress_limit_kbps=32,
            loop_state=(0, 1, 2, 0, 5)[i],
            storm_broadcast=StormRule(i == 0, True, 100),
            storm_multicast=StormRule(False, False, 0),
            storm_unicast=StormRule(False, False, 0),
        )
        for i in range(5)
    )
    identity = replace(
        IDENTITY, netmask="255.255.255.0", gateway="192.0.2.1", dns="192.0.2.53"
    )
    system = SystemSettings(
        dhcp_enabled=False,
        vlan_mode="port_isolate",
        loop_prevention=True,
        loop_recovery_time="08:00",
        jumbo_enabled=True,
        jumbo_mtu_kb=9,
        mirror_sessions=1,
        cloud_connection=False,
    )
    return replace(make_snapshot(), identity=identity, ports=ports, system=system)


@pytest.fixture
async def loaded(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> MockConfigEntry:
    """Set up with every entity enabled and a fully populated snapshot."""
    mock_adapter.async_fetch.return_value = _snapshot_with_config()
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    for entry in er.async_entries_for_config_entry(registry, mock_entry.entry_id):
        if entry.disabled_by is not None:
            registry.async_update_entity(entry.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    return mock_entry


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


@pytest.mark.parametrize(
    ("entity", "expected"),
    [
        ("sensor.lab_switch_network_mac_address", "aa:bb:cc:dd:ee:ff"),
        ("sensor.lab_switch_device_serial_number", "SN0001"),
        ("sensor.lab_switch_device_firmware", "V2.0.1_20250416"),
        ("sensor.lab_switch_device_hardware", "AN8855"),
        ("sensor.lab_switch_network_ip_address", "192.0.2.21"),
        ("sensor.lab_switch_network_ip_subnet_mask", "255.255.255.0"),
        ("sensor.lab_switch_network_ip_gateway", "192.0.2.1"),
        ("sensor.lab_switch_network_ip_dns_server", "192.0.2.53"),
        ("sensor.lab_switch_feature_vlan_mode", "port_isolate"),
        ("sensor.lab_switch_feature_loop_recovery_time", "08:00"),
        ("select.lab_switch_feature_jumbo_frame_mtu", "9"),
        ("sensor.lab_switch_feature_port_mirroring_sessions", "1"),
        ("sensor.lab_switch_port_1_speed_setting", "automatic"),
        ("sensor.lab_switch_port_2_speed_setting", "100m"),
        ("sensor.lab_switch_port_5_speed_setting", STATE_UNKNOWN),
        ("sensor.lab_switch_port_1_duplex_setting", "automatic"),
        ("sensor.lab_switch_port_2_duplex_setting", "full"),
        ("sensor.lab_switch_port_3_duplex_setting", "half"),
        ("sensor.lab_switch_port_5_duplex_setting", STATE_UNKNOWN),
        ("sensor.lab_switch_port_1_flow_control_setting", "on"),
        ("sensor.lab_switch_port_2_flow_control_setting", "off"),
        ("sensor.lab_switch_port_1_trunk_group", "none"),
        ("sensor.lab_switch_port_2_trunk_group", "trunk_1"),
        ("sensor.lab_switch_port_5_trunk_group", STATE_UNKNOWN),
        ("sensor.lab_switch_port_2_loop_state", "blocked"),
        ("sensor.lab_switch_port_3_loop_state", "loop"),
        ("sensor.lab_switch_port_5_loop_state", STATE_UNKNOWN),
        ("sensor.lab_switch_port_3_ingress_speed_limit", "128"),
        ("sensor.lab_switch_port_1_egress_speed_limit", "32"),
        ("binary_sensor.lab_switch_feature_port_isolation", "on"),
        ("switch.lab_switch_feature_loop_prevention", "on"),
        ("switch.lab_switch_feature_jumbo_frame", "on"),
        ("binary_sensor.lab_switch_feature_port_mirroring", "on"),
        ("binary_sensor.lab_switch_feature_cloud_connection", "off"),
        ("binary_sensor.lab_switch_network_ip_dhcp_client", "off"),
        ("switch.lab_switch_port_1_eee", "on"),
        ("switch.lab_switch_port_2_eee", "off"),
        ("binary_sensor.lab_switch_port_1_broadcast_storm_suppression", "on"),
        ("binary_sensor.lab_switch_port_2_broadcast_storm_suppression", "off"),
    ],
)
async def test_values(
    hass: HomeAssistant, loaded: MockConfigEntry, entity: str, expected: str
) -> None:
    """System information, port configuration and System Config reach HA."""
    assert _state(hass, entity) == expected


async def test_storm_attributes(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """Storm suppression exposes its mode and rate as attributes."""
    state = hass.states.get(
        "binary_sensor.lab_switch_port_1_broadcast_storm_suppression"
    )
    assert state is not None
    assert state.attributes["mode"] == "kbps"
    assert state.attributes["rate"] == 100


async def test_unknown_until_read(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Sections that were not read yet show unknown, never a false off."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    for entity in (
        "binary_sensor.lab_switch_feature_port_isolation",
        "switch.lab_switch_feature_loop_prevention",
        "switch.lab_switch_feature_jumbo_frame",
        "select.lab_switch_feature_jumbo_frame_mtu",
        "switch.lab_switch_port_1_eee",
        "sensor.lab_switch_feature_vlan_mode",
    ):
        assert _state(hass, entity) == STATE_UNKNOWN, entity


async def test_enabled_by_default_policy(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Named System Config flags are on by default; noisy values are opt-in."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, mock_entry.entry_id)
    by_key = {e.translation_key: e for e in entries}
    for key in (
        "port_isolate",
        "loop_prevention",
        "jumbo_frame",
        "port_eee",
        "mac_address",
        "jumbo_mtu",
    ):
        assert by_key[key].disabled_by is None, key
        assert by_key[key].entity_category is not None
    for key in (
        "netmask",
        "gateway",
        "dns_server",
        "port_speed_setting",
        "port_duplex_setting",
        "port_flow_control_setting",
        "port_trunk_group",
        "port_loop_state",
        "port_ingress_limit",
        "port_egress_limit",
        "port_storm_broadcast",
        "dhcp_client",
    ):
        assert by_key[key].disabled_by is not None, key
        assert by_key[key].entity_category is not None, key


async def test_diagnostics_lists_flags_only(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """Diagnostics carry the feature flags and no network identifiers."""
    from custom_components.ha_hisource_managed_switches.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    data = await async_get_config_entry_diagnostics(hass, loaded)
    assert data["system"]["vlan_mode"] == "port_isolate"
    text = str(data)
    for secret in ("192.0.2.", "aa:bb:cc", "SN0001", "255.255.255"):
        assert secret not in text


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize(
    ("elapsed", "reads"), [(299, 0), (301, 0)], ids=["fresh", "expired"]
)
async def test_slow_interval_sets_the_age_of_slow_pages(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, elapsed: int, reads: int
) -> None:
    """The configured seconds decide when a slow page and the identity age out."""
    base, emulator = rig
    adapter = HiSourceAdapter(base._client, slow_seconds=300)  # noqa: SLF001
    await adapter.async_fetch()
    start = time.monotonic()
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: start + elapsed))
    emulator.requests.clear()
    await adapter.async_fetch()
    assert len(_section_calls(emulator)) == reads
    assert emulator.paths().count(mod.PATH_SYSTEM_INFO) == elapsed // 300
    if elapsed > 300:
        # The following refresh picks up the first expired page.
        await adapter.async_fetch()
        assert len(_section_calls(emulator)) == 1


@pytest.mark.usefixtures("socket_enabled")
async def test_no_refresh_exceeds_the_request_budget(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Steady-state refreshes use at most the identity page or one System Config
    page plus the three core requests and the two MAC table requests, even when
    everything ages out together.
    """
    adapter, emulator = rig
    await adapter.async_fetch()
    clock = time.monotonic()
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: clock))
    for _ in range(3 * len(SECTION_PAGES)):
        clock += mod.SECTION_MAX_AGE_SECONDS + 1
        emulator.requests.clear()
        await adapter.async_fetch()
        assert len(emulator.requests) <= 6


@pytest.mark.parametrize(
    ("tail", "expected"),
    [("var stpEn = 0;", False), ("var stpEn = 1;", True), ("", None)],
)
def test_loop_prevention_reads_spanning_tree(tail: str, expected: bool | None) -> None:
    """The STP flag is optional: firmware without it reads as unknown."""
    body = f'var lpEn = [1];var recTime = ["00:00"];var portState = [0,0,];{tail}'
    assert parser.parse_loop_prevention(body, 2).stp_enabled is expected


def test_real_loop_page_reports_spanning_tree_off() -> None:
    """The captured page of the reference unit has spanning tree off."""
    loop = parser.parse_loop_prevention(real("cfg_LoopPreventionRpm"), 5)
    assert loop.stp_enabled is False


def _six_port_pages(emulator: SwitchEmulator) -> None:
    """Make the port pages describe six ports instead of five."""
    six = "[1,1,1,1,1,1]"
    emulator.overrides["/sys_portsetting.html"] = (
        f"<script>var all_info = {{state:{six},spd_cfg:[0,0,0,0,0,0],"
        f"mode_cfg:[2,2,2,2,2,2],fc_cfg:[0,0,0,0,0,0],ability:{six},"
        "trunk_info:[0,0,0,0,0,0]};</script>"
    )
    emulator.overrides["/portCur.xml"] = "&".join(["1,1,1,1,1,1,"] * 4) + "&"
    emulator.overrides["/mibState.xml"] = ";".join(["1,2,3,4,5,6,"] * 4)


@pytest.mark.usefixtures("socket_enabled")
async def test_port_count_change_drops_the_cached_sections(rig: Rig) -> None:
    """Sections cached for another port count are read again, never indexed."""
    adapter, emulator = rig
    first = await adapter.async_fetch()
    assert [p.eee_enabled for p in first.ports] == [True] * 5
    _six_port_pages(emulator)
    emulator.requests.clear()
    snapshot = await adapter.async_fetch()
    assert len(snapshot.ports) == 6
    # The five port System Config pages no longer fit and stay unknown.
    assert all(p.eee_enabled is None for p in snapshot.ports)
    assert all(p.loop_state is None for p in snapshot.ports)
    assert sorted(_section_calls(emulator)) == sorted(
        path for path, _ in SECTION_PAGES.values()
    )


def test_build_ports_rejects_sections_of_another_port_count() -> None:
    """A section that does not match the port count fails closed."""
    config = parser.parse_port_config(real("sys_portsetting"))
    status = [[1] * 5, [3] * 5, [1] * 5, [1] * 5]
    counters = [[1] * 5, [2] * 5, [3] * 5, [4] * 5]
    for extras in (
        {"eee": (True,) * 4},
        {"speed_limit": ((0,) * 5, (0,) * 4)},
        {"loop": parser.parse_loop_prevention(real("cfg_LoopPreventionRpm"), 5)},
        {"storm": parser.parse_storm(real("security_StormControlRpm"), 5)[:3]},
    ):
        if "loop" in extras:
            loop = extras["loop"]
            extras = {"loop": replace(loop, port_states=(0,) * 3)}  # type: ignore[arg-type]
        with pytest.raises(ParseError):
            parser.build_ports(config, status, counters, extras)


@pytest.mark.usefixtures("socket_enabled")
async def test_jumbo_size_seen_by_a_refresh_is_restored(rig: Rig) -> None:
    """Turning the feature on again uses the last size any page read showed."""
    adapter, emulator = rig
    emulator.jumbo = (1, 10)
    await adapter.async_fetch()
    emulator.jumbo = (0, 0)  # turned off on the switch itself
    result = await adapter.async_set_jumbo_frame(enabled=True)
    assert (result.enabled, result.mtu_kb) == (True, 12)
