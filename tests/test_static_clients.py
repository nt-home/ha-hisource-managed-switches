"""Network clients: static MAC configuration merged with the learned table."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from custom_components.ha_hisource_managed_switches.domain.clients import (
    merge_clients,
)
from custom_components.ha_hisource_managed_switches.domain.errors import ParseError
from custom_components.ha_hisource_managed_switches.domain.models import ClientEntry
from custom_components.ha_hisource_managed_switches.infrastructure import adapter as mod
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
    HiSourceAdapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)
from custom_components.ha_hisource_managed_switches.infrastructure.parser import (
    parse_static_clients,
)

from .conftest import SETTINGS
from .emulator import SwitchEmulator

FIXTURE = Path(__file__).parent / "fixtures" / "real" / "security_Maccfg.html"
OWN = "0a:0b:0c:0d:0e:0f"
S1, S2, S3 = "00:11:22:33:44:01", "00:11:22:33:44:02", "00:11:22:33:44:03"
D1 = "00:50:56:1a:00:ab"


def test_parse_real_page() -> None:
    """The page captured from the production unit gives its three static MACs."""
    entries = parse_static_clients(FIXTURE.read_text(encoding="utf-8"), 5)
    assert entries == (
        ClientEntry(S1, 1, static=True),
        ClientEntry(S2, 2, static=True),
        ClientEntry(S3, 1, static=True),
    )


def test_parse_empty_table_and_port_filter() -> None:
    """An empty table is valid; ports outside the front panel are dropped."""
    body = "<script>var staticinfo_ds={sys_mac:'a',mac_info:[],hostnum:0,};</script>"
    assert parse_static_clients(body, 5) == ()
    rows = (
        "{idx:1,vids:1,mac:'001122334401',port:9},"
        "{idx:2,vids:1,mac:'001122334402',port:true},"
        "{idx:3,vids:1,mac:'001122334403',port:3},"
    )
    body = f"<script>var staticinfo_ds={{mac_info:[{rows}],}};</script>"
    assert parse_static_clients(body, 5) == (ClientEntry(S3, 3, static=True),)


@pytest.mark.parametrize(
    "body",
    [
        "",
        "var staticinfo_ds = nothing;",
        "<script>var staticinfo_ds={mac_info:5};</script>",
        "<script>var staticinfo_ds={mac_info:[{mac:'zz',port:1}]};</script>",
        "<script>var staticinfo_ds={mac_info:[1]};</script>",
        "<script>var staticinfo_ds={mac_info:[{mac:'001122334401',port:1},"
        + "{mac:'001122334401',port:1},".join([""] * 200)
        + "]};</script>",
        "x" * 70000,
    ],
)
def test_parse_fails_closed(body: str) -> None:
    """Malformed or oversized pages raise instead of producing clients."""
    with pytest.raises(ParseError):
        parse_static_clients(body, 5)


def test_merge_counts_each_mac_once() -> None:
    """A MAC in both tables is one client and keeps its learned entry."""
    static = (ClientEntry(S1, 1, static=True), ClientEntry(S2, 2, static=True))
    learned = (ClientEntry(S2, 3), ClientEntry(D1, 5), ClientEntry(OWN, 5))
    merged = merge_clients(learned, static, OWN)
    assert merged == (
        ClientEntry(S1, 1, static=True),
        ClientEntry(S2, 3),
        ClientEntry(D1, 5),
    )


def test_merge_is_unknown_until_both_tables_are_read() -> None:
    """A half table would show a wrong count, so it stays unknown."""
    assert merge_clients(None, (), OWN) is None
    assert merge_clients((), None, OWN) is None
    assert merge_clients((), (), OWN) == ()


@pytest.fixture
async def rig() -> AsyncIterator[tuple[HiSourceAdapter, SwitchEmulator]]:
    """Adapter against the emulator."""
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


pytestmark = pytest.mark.usefixtures("socket_enabled")


async def test_production_scenario_counts_four_unique_clients(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """Three static bindings plus one learned address are four clients."""
    adapter, emulator = rig
    emulator.static_macs = [
        ("001122334401", 1),
        ("001122334402", 2),
        ("001122334403", 1),
    ]
    emulator.macs = [("0050561a00ab", 5)]
    snapshot = await adapter.async_fetch()
    assert snapshot.clients is not None
    assert len(snapshot.clients) == 4
    assert snapshot.learned_clients == (ClientEntry(D1, 5),)
    assert snapshot.uplink_port == 5


async def test_same_mac_in_both_tables_counts_once(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """De-duplication works across the two tables."""
    adapter, emulator = rig
    emulator.static_macs = [("001122334401", 1)]
    emulator.macs = [("001122334401", 1), ("0050561a00ab", 5)]
    snapshot = await adapter.async_fetch()
    assert snapshot.clients is not None
    assert sorted(c.mac for c in snapshot.clients) == [S1, D1]


async def test_unreadable_static_page_keeps_clients_unknown(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """Without the MAC configuration the count is unknown, not too low."""
    adapter, emulator = rig
    emulator.overrides["/security_Maccfg.html"] = "<html>broken</html>"
    emulator.macs = [("0050561a00ab", 5)]
    snapshot = await adapter.async_fetch()
    assert snapshot.clients is None
    assert snapshot.uplink_port == 5


async def test_static_page_is_read_once_per_slow_interval(
    rig: tuple[HiSourceAdapter, SwitchEmulator],
) -> None:
    """The MAC configuration is a slow System Config page, not read every poll."""
    adapter, emulator = rig
    for _ in range(3):
        await adapter.async_fetch()
    assert len(emulator.calls("/security_Maccfg.html")) == 1
