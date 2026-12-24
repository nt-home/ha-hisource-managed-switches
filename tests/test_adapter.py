"""Tests for infrastructure.adapter against the switch emulator."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Collection
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from custom_components.ha_hisource_managed_switches.domain.errors import (
    FeatureConflictError,
    InvalidInputError,
    NotSentError,
    ParseError,
    UnsupportedDeviceError,
)
from custom_components.ha_hisource_managed_switches.infrastructure import adapter as mod
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
    HiSourceAdapter,
    port_mask,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)

from .conftest import SETTINGS
from .emulator import SwitchEmulator

pytestmark = pytest.mark.usefixtures("socket_enabled")

PROTECTED_DATA = (
    "/sys_SystemInfoRpm.html",
    "/sys_portsetting.html",
    "/portCur.xml",
    "/mibState.xml",
)


@pytest.fixture
async def rig() -> AsyncIterator[tuple[HiSourceAdapter, SwitchEmulator]]:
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


Rig = tuple[HiSourceAdapter, SwitchEmulator]


def _data_paths(emu: SwitchEmulator) -> list[str]:
    return [p for p in emu.paths() if p not in {"/logon.cgi"}]


@pytest.mark.parametrize(
    ("ports", "expected"),
    [([], 0), ([1], 1), ([4], 8), ([1, 2], 3), ([5, 5, 1], 17), ({2, 3}, 6)],
)
def test_port_mask(ports: Collection[int], expected: int) -> None:
    """Port N is bit N-1."""
    assert port_mask(ports, 5) == expected


@pytest.mark.parametrize("ports", [[0], [6], [-1], [True], [1, 99]])
def test_port_mask_rejects(ports: list[int]) -> None:
    """Out of range ports and booleans are rejected."""
    with pytest.raises(InvalidInputError):
        port_mask(ports, 5)


async def test_identity_is_cached_then_refreshed(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Identity is fetched once and refetched after ten minutes."""
    adapter, emu = rig
    identity = await adapter.async_get_identity()
    assert identity.mac == "aa:bb:cc:dd:ee:ff"
    assert await adapter.async_get_identity() is identity
    # One login verification fetch plus one identity read.
    assert len(emu.calls("/sys_SystemInfoRpm.html")) == 2

    now = time.monotonic()
    monkeypatch.setattr(mod, "time", SimpleNamespace(monotonic=lambda: now + 601))
    await adapter.async_get_identity()
    assert len(emu.calls("/sys_SystemInfoRpm.html")) == 3


async def test_fetch_builds_snapshot_with_three_requests(rig: Rig) -> None:
    """A warm fetch needs three sequential requests plus the MAC table scan."""
    adapter, emu = rig
    snapshot = await adapter.async_fetch()
    assert snapshot.identity.name == "Lab switch"
    assert [p.number for p in snapshot.ports] == [1, 2, 3, 4, 5]
    assert [p.admin_enabled for p in snapshot.ports] == [1, 1, 1, 0, 1]
    assert [p.link_up for p in snapshot.ports] == [1, 1, 1, 0, 1]
    assert snapshot.ports[0].counters.tx_bytes == 2**63
    assert snapshot.ports[4].counters.tx_bytes == 2**64 - 1

    emu.requests.clear()
    await adapter.async_fetch()
    assert emu.paths() == [
        "/sys_portsetting.html",
        "/portCur.xml",
        "/mibState.xml",
        "/freshdynamicmac.cgi",
        "/dynamicmacentry.xml",
    ]
    assert emu.max_concurrent == 1


@pytest.mark.parametrize("path", PROTECTED_DATA)
@pytest.mark.parametrize(
    "body", ["", "garbage", "<html></html>", "var data_info = {x:1};", "1,2,"]
)
async def test_fetch_fails_closed_on_malformed_bodies(
    rig: Rig, path: str, body: str
) -> None:
    """Any unusable body raises ParseError and no snapshot is produced."""
    adapter, emu = rig
    emu.overrides[path] = body
    with pytest.raises(ParseError):
        await adapter.async_fetch()


async def test_fetch_rejects_short_rows(rig: Rig) -> None:
    """A status table with too few columns is rejected."""
    adapter, emu = rig
    emu.overrides["/portCur.xml"] = "1,1,&3,3,&1,1,&1,1,&"
    with pytest.raises(ParseError):
        await adapter.async_fetch()
    emu.overrides.pop("/portCur.xml")
    emu.overrides["/mibState.xml"] = "1,1,1,1,1,;1,1,1,1,1,"
    with pytest.raises(ParseError):
        await adapter.async_fetch()


async def test_disable_sends_state_and_flowcontrol_always(rig: Rig) -> None:
    """Every write carries state, flowcontrol, port_type and the trunk map."""
    adapter, emu = rig
    result = await adapter.async_set_ports_enabled([2], enabled=False)
    assert result == (True, False, True, False, True)
    (write,) = emu.calls("/port_setting.cgi")
    assert write.query == {
        "port_bit": "2",
        "state": "0",
        "flowcontrol": "0",
        "port_type": "0",
        "trunkBitMap": "0",
    }
    assert emu.state == [1, 0, 1, 0, 1]
    # Fresh settings are always read before the write.
    assert emu.paths().index("/sys_portsetting.html") < emu.paths().index(
        "/port_setting.cgi"
    )


async def test_enable_uses_mask_for_several_ports(rig: Rig) -> None:
    """Two ports share one write with a combined mask."""
    adapter, emu = rig
    result = await adapter.async_set_ports_enabled({4, 1}, enabled=True)
    assert result == (True,) * 5
    (write,) = emu.calls("/port_setting.cgi")
    assert write.query["port_bit"] == "9"
    assert write.query["state"] == "1"
    assert write.query["flowcontrol"] == "0"


async def test_mixed_flow_control_splits_writes_and_keeps_flow(rig: Rig) -> None:
    """Ports with different flow control are written separately, each unchanged."""
    adapter, emu = rig
    emu.flow = [1, 0, 1, 0, 0]
    emu.trunk = [0, 0, 0, 0, 1]
    result = await adapter.async_set_ports_enabled([1, 2, 3], enabled=False)
    assert result == (False, False, False, False, True)
    first, second = emu.calls("/port_setting.cgi")
    assert (first.query["port_bit"], first.query["flowcontrol"]) == ("2", "0")
    assert (second.query["port_bit"], second.query["flowcontrol"]) == ("5", "1")
    for write in (first, second):
        assert write.query["state"] == "0"
        assert write.query["trunkBitMap"] == "16"
    assert emu.flow == [1, 0, 1, 0, 0]


async def test_empty_selection_writes_nothing(rig: Rig) -> None:
    """No ports means no write and the current admin state is returned."""
    adapter, emu = rig
    assert await adapter.async_set_ports_enabled([], enabled=True) == (
        True,
        True,
        True,
        False,
        True,
    )
    assert emu.calls("/port_setting.cgi") == []


@pytest.mark.parametrize("ports", [[0], [6], [1, 7]])
async def test_invalid_port_never_writes(rig: Rig, ports: list[int]) -> None:
    """Invalid ports are rejected before any write."""
    adapter, emu = rig
    with pytest.raises(InvalidInputError):
        await adapter.async_set_ports_enabled(ports, enabled=False)
    assert emu.calls("/port_setting.cgi") == []
    assert emu.state == [1, 1, 1, 0, 1]


async def test_write_response_is_parsed_fail_closed(rig: Rig) -> None:
    """A malformed write response raises ParseError."""
    adapter, emu = rig
    await adapter.async_get_identity()
    original = emu.port_settings()
    emu.overrides["/port_setting.cgi"] = "<html>ok</html>"
    with pytest.raises(ParseError):
        await adapter.async_set_ports_enabled([1], enabled=False)
    assert original  # settings page still served for reads


async def test_clear_counters_sends_bitmap_only(rig: Rig) -> None:
    """The bitmap is sent and the response is not used as counter values."""
    adapter, emu = rig
    await adapter.async_clear_counters([4, 5])
    (call,) = emu.calls("/clear_mib_counter.cgi")
    assert call.query == {"port_bitmap": "24"}
    with pytest.raises(InvalidInputError):
        await adapter.async_clear_counters([9])
    assert len(emu.calls("/clear_mib_counter.cgi")) == 1


async def test_reboot_once_and_relogin_without_retry(rig: Rig) -> None:
    """Reboot is sent once; the next call logs in afresh with no stub round trip."""
    adapter, emu = rig
    await adapter.async_fetch()
    emu.requests.clear()
    await adapter.async_reboot()
    (call,) = emu.calls("/reboot.cgi")
    assert call.query == {"reboot_op": "reboot"}
    await adapter.async_fetch()
    assert len(emu.calls("/reboot.cgi")) == 1
    assert len(emu.calls("/logon.cgi")) == 1
    assert emu.stub_count == 0


async def test_close_logs_out(rig: Rig) -> None:
    """Closing the adapter logs the session out."""
    adapter, emu = rig
    await adapter.async_fetch()
    await adapter.async_close()
    assert len(emu.calls("/logout.cgi")) == 1


async def test_reboot_answered_with_the_login_page_is_not_repeated(rig: Rig) -> None:
    """A switch that ends the session with its reboot must be asked only once."""
    adapter, emu = rig
    await adapter.async_fetch()
    emu.requests.clear()
    emu.redirect_paths.add("/reboot.cgi")
    await adapter.async_reboot()
    assert len(emu.calls("/reboot.cgi")) == 1
    assert len(emu.calls("/logon.cgi")) == 0


async def test_reboot_proves_the_session_before_sending(rig: Rig) -> None:
    """An expired session is renewed first, so a login page after the command
    can only mean the command was taken."""
    adapter, emu = rig
    await adapter.async_fetch()
    emu.expire_sessions()
    emu.requests.clear()
    await adapter.async_reboot()
    paths = emu.paths()
    assert paths.index("/logon.cgi") < paths.index("/reboot.cgi")
    assert len(emu.calls("/reboot.cgi")) == 1


async def test_reboot_dropped_connection_counts_as_taken() -> None:
    """The switch may cut the connection while it goes down."""
    from custom_components.ha_hisource_managed_switches.domain.errors import (
        CannotConnectError,
    )

    client = MagicMock()
    client.request = AsyncMock(side_effect=[None, CannotConnectError()])
    await HiSourceAdapter(client).async_reboot()
    assert client.request.await_count == 2
    client.forget_session.assert_called_once()


async def test_reboot_fails_when_the_switch_is_not_reachable_beforehand() -> None:
    """If the proof read fails, no reboot is sent and the error reaches the user."""
    from custom_components.ha_hisource_managed_switches.domain.errors import (
        CannotConnectError,
    )

    client = MagicMock()
    client.request = AsyncMock(side_effect=CannotConnectError())
    with pytest.raises(CannotConnectError):
        await HiSourceAdapter(client).async_reboot()
    assert client.request.await_count == 1


# --------------------------------------------------------------- feature writes
async def test_loop_prevention_off_and_on_are_confirmed_by_a_reread(rig: Rig) -> None:
    """The write carries only ``lpEn`` and the page is read again to confirm it."""
    adapter, emu = rig
    off = await adapter.async_set_loop_prevention(enabled=False)
    assert (off.enabled, emu.loop_enabled) == (False, 0)
    (write,) = emu.calls("/loop_prevention_set.cgi")
    assert write.query == {"lpEn": "0"}
    paths = emu.paths()
    assert paths[-1] == "/cfg_LoopPreventionRpm.html"
    assert paths.index("/loop_prevention_set.cgi") < len(paths) - 1
    on = await adapter.async_set_loop_prevention(enabled=True)
    assert (on.enabled, emu.loop_enabled) == (True, 1)


async def test_loop_prevention_unchanged_sends_no_write(rig: Rig) -> None:
    """Asking for the state the switch already has never writes."""
    adapter, emu = rig
    result = await adapter.async_set_loop_prevention(enabled=True)
    assert result.enabled is True
    assert emu.calls("/loop_prevention_set.cgi") == []


async def test_loop_prevention_refused_while_spanning_tree_is_on(rig: Rig) -> None:
    """The switch ignores the request with STP on, so it is reported, not sent."""
    adapter, emu = rig
    emu.loop_enabled = 0
    emu.stp = 1
    with pytest.raises(FeatureConflictError):
        await adapter.async_set_loop_prevention(enabled=True)
    assert emu.calls("/loop_prevention_set.cgi") == []
    # Turning it off is always allowed.
    emu.loop_enabled = 1
    await adapter.async_set_loop_prevention(enabled=False)
    assert emu.loop_enabled == 0


async def test_loop_prevention_a_malformed_reread_fails_closed(rig: Rig) -> None:
    """A confirmation page that cannot be parsed is an error, never a guess."""
    adapter, emu = rig
    emu.overrides["/cfg_LoopPreventionRpm.html"] = "<html>garbage</html>"
    with pytest.raises(ParseError):
        await adapter.async_set_loop_prevention(enabled=False)
    assert emu.calls("/loop_prevention_set.cgi") == []


async def test_jumbo_off_sends_size_zero_and_on_restores_the_last_size(
    rig: Rig,
) -> None:
    """Off sends ``mtu_size=0``; on again reuses the size seen before it went off."""
    adapter, emu = rig
    emu.jumbo = (1, 11)
    off = await adapter.async_set_jumbo_frame(enabled=False)
    assert (off.enabled, off.mtu_kb) == (False, None)
    assert emu.calls("/jumboframeSet.cgi")[0].query == {
        "jumboframe_en": "0",
        "mtu_size": "0",
    }
    assert emu.jumbo == (0, 0)
    on = await adapter.async_set_jumbo_frame(enabled=True)
    assert (on.enabled, on.mtu_kb) == (True, 15)
    assert emu.calls("/jumboframeSet.cgi")[1].query == {
        "jumboframe_en": "1",
        "mtu_size": "11",
    }


async def test_jumbo_on_without_history_uses_the_default_size(rig: Rig) -> None:
    """A switch that never showed a size gets 9 kB."""
    adapter, emu = rig
    emu.jumbo = (0, 0)
    result = await adapter.async_set_jumbo_frame(enabled=True)
    assert result.mtu_kb == 9
    assert emu.calls("/jumboframeSet.cgi")[0].query["mtu_size"] == "9"


@pytest.mark.parametrize(("kb", "code"), [(2, "2"), (12, "10"), (15, "11")])
async def test_jumbo_size_change_uses_the_option_code(
    rig: Rig, kb: int, code: str
) -> None:
    """The size in kilobytes maps to the option code of the web UI."""
    adapter, emu = rig
    result = await adapter.async_set_jumbo_frame(enabled=True, mtu_kb=kb)
    assert result.mtu_kb == kb
    assert emu.calls("/jumboframeSet.cgi")[0].query["mtu_size"] == code


async def test_jumbo_unchanged_sends_no_write(rig: Rig) -> None:
    """Same state and size, or already off, never writes."""
    adapter, emu = rig
    await adapter.async_set_jumbo_frame(enabled=True, mtu_kb=9)
    emu.jumbo = (0, 0)
    await adapter.async_set_jumbo_frame(enabled=False)
    assert emu.calls("/jumboframeSet.cgi") == []


@pytest.mark.parametrize("kb", [0, 1, 10, 16, -3])
async def test_jumbo_invalid_size_never_writes(rig: Rig, kb: int) -> None:
    """Only the sizes of the switch's own list are accepted."""
    adapter, emu = rig
    with pytest.raises(InvalidInputError):
        await adapter.async_set_jumbo_frame(enabled=True, mtu_kb=kb)
    assert emu.requests == []


async def test_eee_sends_only_the_ports_that_change(rig: Rig) -> None:
    """Ports already in the wanted state are left out of ``portBit``."""
    adapter, emu = rig
    result = await adapter.async_set_eee([1, 2], enabled=False)
    assert result == (False, False, True, True, True)
    (write,) = emu.calls("/eeeSet.cgi")
    assert write.query == {"state": "0", "portBit": "3"}
    again = await adapter.async_set_eee([2, 3], enabled=False)
    assert again == (False, False, False, True, True)
    assert emu.calls("/eeeSet.cgi")[1].query["portBit"] == "4"
    back = await adapter.async_set_eee([1], enabled=True)
    assert back == (True, False, False, True, True)
    assert emu.calls("/eeeSet.cgi")[2].query == {"state": "1", "portBit": "1"}


async def test_eee_unchanged_or_invalid_port_never_writes(rig: Rig) -> None:
    """Nothing to change is no write; a bad port is refused before any write."""
    adapter, emu = rig
    assert await adapter.async_set_eee([3], enabled=True) == (True,) * 5
    assert emu.calls("/eeeSet.cgi") == []
    with pytest.raises(InvalidInputError):
        await adapter.async_set_eee([6], enabled=False)
    assert emu.calls("/eeeSet.cgi") == []


async def test_confirmed_writes_feed_the_next_snapshot(rig: Rig) -> None:
    """A confirmed write is what the following refresh reports, with no re-read."""
    adapter, emu = rig
    await adapter.async_fetch()
    await adapter.async_set_loop_prevention(enabled=False)
    await adapter.async_set_jumbo_frame(enabled=True, mtu_kb=4)
    await adapter.async_set_eee([5], enabled=False)
    emu.requests.clear()
    snapshot = await adapter.async_fetch()
    assert snapshot.system.loop_prevention is False
    assert (snapshot.system.jumbo_enabled, snapshot.system.jumbo_mtu_kb) == (True, 4)
    assert snapshot.ports[4].eee_enabled is False
    assert "/cfg_JumboFrame.html" not in emu.paths()


@pytest.mark.security
@pytest.mark.parametrize("action", ["reboot", "clear", "port", "fetch"])
async def test_another_switch_after_a_new_login_gets_no_command(
    rig: Rig, action: str
) -> None:
    """A lost session logs in again; a switch with another MAC is refused there."""
    adapter, emu = rig
    await adapter.async_fetch()
    emu.expire_sessions()
    emu.mac = "11-22-33-44-55-66"
    emu.requests.clear()
    calls = {
        "reboot": adapter.async_reboot,
        "clear": lambda: adapter.async_clear_counters([1]),
        "port": lambda: adapter.async_set_ports_enabled([1], enabled=False),
        "fetch": adapter.async_fetch,
    }
    for _ in range(2):
        with pytest.raises(UnsupportedDeviceError):
            await calls[action]()
    changed = {"/reboot.cgi", "/clear_mib_counter.cgi", "/port_setting.cgi"}
    assert not changed & set(emu.paths())
    emu.mac = "AA-BB-CC-DD-EE-FF"
    assert (await adapter.async_fetch()).identity.mac == "aa:bb:cc:dd:ee:ff"


async def test_dropped_reboot_is_sent_once(rig: Rig) -> None:
    """The connection drops with the reboot: taken, and never sent again."""
    adapter, emu = rig
    await adapter.async_fetch()
    emu.drop_paths.add("/reboot.cgi")
    await adapter.async_reboot()
    assert len(emu.calls("/reboot.cgi")) == 1


async def test_reboot_that_never_left_is_reported() -> None:
    """No connection for the command itself means no reboot."""
    client = MagicMock()
    client.request = AsyncMock(side_effect=[None, NotSentError()])
    with pytest.raises(NotSentError):
        await HiSourceAdapter(client).async_reboot()
