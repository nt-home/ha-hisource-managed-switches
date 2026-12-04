"""Tests for infrastructure.adapter against the switch emulator."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Collection
from dataclasses import replace
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from custom_components.ha_hisource_managed_switches.domain.errors import (
    InvalidInputError,
    ParseError,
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
    from unittest.mock import AsyncMock, MagicMock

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
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.ha_hisource_managed_switches.domain.errors import (
        CannotConnectError,
    )

    client = MagicMock()
    client.request = AsyncMock(side_effect=CannotConnectError())
    with pytest.raises(CannotConnectError):
        await HiSourceAdapter(client).async_reboot()
    assert client.request.await_count == 1
