"""Adapter that implements the domain ``SwitchPort`` on top of the client."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

from ..domain.clients import CLIENT_MAX_ENTRIES, detect_uplink, merge_clients
from ..domain.errors import (
    CannotConnectError,
    FeatureConflictError,
    InvalidInputError,
    NotSentError,
    ParseError,
    UnsupportedDeviceError,
)
from ..domain.models import (
    DEFAULT_JUMBO_MTU_KB,
    JUMBO_CODE_BY_KB,
    ClientEntry,
    JumboFrame,
    LoopPrevention,
    Snapshot,
    SystemSettings,
)
from .parser import (
    build_ports,
    parse_clients,
    parse_cloud,
    parse_counters,
    parse_eee,
    parse_ip_settings,
    parse_jumbo,
    parse_loop_prevention,
    parse_mirror,
    parse_port_config,
    parse_port_status,
    parse_speed_limits,
    parse_static_clients,
    parse_storm,
    parse_system_info,
    parse_vlan_mode,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from ..domain.models import DeviceIdentity
    from .client import HiSourceClient

_LOGGER = logging.getLogger(__name__)

SECTION_MAX_AGE_SECONDS = 600
SECTION_RETRY_SECONDS = 120
# After the first refresh (setup) at most one System Config page is read per
# refresh, so a refresh stays within the identity refresh's 4 requests.
SECTIONS_PER_REFRESH = 1
PATH_SYSTEM_INFO = "/sys_SystemInfoRpm.html"
PATH_PORT_SETTINGS = "/sys_portsetting.html"
PATH_PORT_STATUS = "/portCur.xml"
PATH_COUNTERS = "/mibState.xml"
PATH_CLIENTS_START = "/freshdynamicmac.cgi"
PATH_CLIENTS = "/dynamicmacentry.xml"
# The switch walks its MAC table in the background: start a scan, then poll. A scan
# page holds at most 64 entries; a follow-up start continues with the next page.
CLIENT_PAGE_SIZE = 64
CLIENT_PAGE_REQUESTS = 4
CLIENT_MAX_POLLS = 12
CLIENT_POLL_DELAY_SECONDS = 0.25
PATH_PORT_SETTING_WRITE = "/port_setting.cgi"
PATH_CLEAR_COUNTERS = "/clear_mib_counter.cgi"
PATH_REBOOT = "/reboot.cgi"
PATH_LOOP_WRITE = "/loop_prevention_set.cgi"
PATH_JUMBO_WRITE = "/jumboframeSet.cgi"
PATH_EEE_WRITE = "/eeeSet.cgi"

# Read-only System Config pages: name -> (path, parser taking body and port count).
# Port Isolate has no page of its own here: ``vlan_MTU.html`` makes the reference
# unit drop the connection, so the mode is read from the port-based VLAN page.
SECTION_PAGES: dict[str, tuple[str, Callable[[str, int], Any]]] = {
    "ip": ("/sys_Ipsetting.html", lambda body, _count: parse_ip_settings(body)),
    "vlan": ("/vlan_PortBased.html", lambda body, _count: parse_vlan_mode(body)),
    "loop": ("/cfg_LoopPreventionRpm.html", parse_loop_prevention),
    "eee": ("/cfg_EEEConfig.html", parse_eee),
    "jumbo": ("/cfg_JumboFrame.html", lambda body, _count: parse_jumbo(body)),
    "speed_limit": ("/cfg_BandWidthControl.html", parse_speed_limits),
    "storm": ("/security_StormControlRpm.html", parse_storm),
    "mirror": ("/cfg_PortMirrorRpm.html", lambda body, _count: parse_mirror(body)),
    "cloud": ("/cfg_CloudConnection.html", lambda body, _count: parse_cloud(body)),
    # The MAC configuration (static bindings) is part of the network clients.
    "static_macs": ("/security_Maccfg.html", parse_static_clients),
}


def _scan_params(*, first: bool) -> dict[str, int]:
    return {"firstreq": int(first), "times": CLIENT_PAGE_REQUESTS}


def port_mask(ports: Collection[int], count: int) -> int:
    """Return the bitmask for port numbers (port N is ``1 << (N - 1)``)."""
    mask = 0
    for port in ports:
        if isinstance(port, bool) or not 1 <= port <= count:
            raise InvalidInputError("port")
        mask |= 1 << (port - 1)
    return mask


class HiSourceAdapter:
    """Switch access for one S21 device."""

    def __init__(
        self, client: HiSourceClient, slow_seconds: int = SECTION_MAX_AGE_SECONDS
    ) -> None:
        """Wrap a client; the identity and System Config pages age ``slow_seconds``."""
        self._client = client
        self._slow_seconds = slow_seconds
        self._identity: DeviceIdentity | None = None
        self._identity_at = 0.0
        self._sections: dict[str, Any] = {}
        self._section_due: dict[str, float] = {}
        self._sections_loaded = False
        # Port count the cached sections were read for.
        self._sections_count: int | None = None
        # Last complete MAC table; kept when a scan fails so clients never flap.
        self._clients: tuple[ClientEntry, ...] | None = None
        # Last Jumbo Frame size seen enabled; used when the feature is turned on
        # again without a size (the switch forgets the size while it is off).
        self._last_jumbo_kb: int | None = None
        client.set_session_check(self._accept_session)

    def _accept_session(self, page: str) -> None:
        """Take the identity of a new session; refuse another switch."""
        self._store_identity(parse_system_info(page))

    def _store_identity(self, identity: DeviceIdentity) -> None:
        """Keep a fresh identity; the first one binds the adapter to its switch.

        Raises:
            UnsupportedDeviceError: Another switch answers at the address.
        """
        if self._identity is not None and identity.mac != self._identity.mac:
            raise UnsupportedDeviceError("wrong device")
        self._identity = identity
        self._identity_at = time.monotonic()

    async def async_get_identity(self) -> DeviceIdentity:
        """Return the identity, fetching it when missing or older than 10 minutes."""
        identity = self._identity
        age = time.monotonic() - self._identity_at
        if identity is None or age > self._slow_seconds:
            identity = parse_system_info(await self._client.request(PATH_SYSTEM_INFO))
            self._store_identity(identity)
        return identity

    async def async_fetch(self) -> Snapshot:
        """Fetch configuration, status and counters sequentially."""
        identity_at = self._identity_at
        identity = await self.async_get_identity()
        identity_renewed = self._identity_at != identity_at
        config = parse_port_config(await self._client.request(PATH_PORT_SETTINGS))
        count = len(config.state)
        status = parse_port_status(await self._client.request(PATH_PORT_STATUS), count)
        counters = parse_counters(await self._client.request(PATH_COUNTERS), count)
        if count != self._sections_count:
            self._reset_sections(count)
        # The refresh that renewed the identity page skips the System Config
        # pages, so no refresh exceeds the documented request budget.
        if not identity_renewed or not self._sections_loaded:
            await self._refresh_sections(count)
        await self._refresh_clients(identity.mac, count)
        ports = build_ports(config, status, counters, self._sections)
        static = self._sections.get("static_macs")
        return Snapshot(
            identity=identity,
            ports=ports,
            system=self._system_settings(),
            clients=merge_clients(self._clients, static, identity.mac),
            uplink_port=detect_uplink(self._clients, static, ports),
        )

    async def _refresh_clients(self, own_mac: str, count: int) -> None:
        """Read the learned MAC addresses; a failed scan keeps the last table.

        Only a lost session propagates (it is handled like any other request). A
        partial table is never published, because it would look like clients that
        left.
        """
        entries: list[ClientEntry] = []
        try:
            await self._client.request(PATH_CLIENTS_START, _scan_params(first=True))
            page = 0
            for poll in range(CLIENT_MAX_POLLS):
                complete, rows, found = parse_clients(
                    await self._client.request(PATH_CLIENTS), count, own_mac
                )
                page += rows
                entries.extend(found)
                if len(entries) > CLIENT_MAX_ENTRIES:
                    raise ParseError("clients")
                if complete:
                    self._clients = tuple(dict.fromkeys(entries))
                    return
                if page >= CLIENT_PAGE_SIZE:
                    page = 0
                    await self._client.request(
                        PATH_CLIENTS_START, _scan_params(first=False)
                    )
                elif poll + 1 < CLIENT_MAX_POLLS:
                    await asyncio.sleep(CLIENT_POLL_DELAY_SECONDS)
        except ParseError, CannotConnectError:
            _LOGGER.debug("The MAC address table could not be read")
            return
        _LOGGER.debug("The MAC address table scan did not finish")

    def _reset_sections(self, count: int) -> None:
        """Drop the sections read for another port count; all are read again."""
        self._sections.clear()
        self._section_due.clear()
        self._sections_loaded = False
        self._sections_count = count

    async def _refresh_sections(self, count: int) -> None:
        """Read the System Config pages that are due: all at setup, then one each.

        A page that cannot be read keeps its last value and is retried soon; it
        never fails the refresh, but a lost session still propagates.
        """
        now = time.monotonic()
        due = sorted(
            (name for name in SECTION_PAGES if self._section_due.get(name, 0) <= now),
            key=lambda name: self._section_due.get(name, 0),
        )
        limit = SECTIONS_PER_REFRESH if self._sections_loaded else len(due)
        self._sections_loaded = True
        for name in due[:limit]:
            path, parse = SECTION_PAGES[name]
            try:
                value = parse(await self._client.request(path), count)
            except ParseError:
                _LOGGER.debug("System Config page %s could not be parsed", path)
                self._section_due[name] = time.monotonic() + SECTION_RETRY_SECONDS
            except CannotConnectError:
                _LOGGER.debug("System Config page %s did not answer", path)
                self._section_due[name] = time.monotonic() + SECTION_RETRY_SECONDS
                return
            else:
                self._store_section(name, value)

    def _system_settings(self) -> SystemSettings:
        loop = self._sections.get("loop")
        jumbo = self._sections.get("jumbo")
        return SystemSettings(
            dhcp_enabled=self._sections.get("ip"),
            vlan_mode=self._sections.get("vlan"),
            loop_prevention=None if loop is None else loop.enabled,
            loop_recovery_time=None if loop is None else loop.recovery_time,
            jumbo_enabled=None if jumbo is None else jumbo.enabled,
            jumbo_mtu_kb=None if jumbo is None else jumbo.mtu_kb,
            mirror_sessions=self._sections.get("mirror"),
            cloud_connection=self._sections.get("cloud"),
        )

    async def async_set_ports_enabled(
        self, ports: Collection[int], *, enabled: bool
    ) -> tuple[bool, ...]:
        """Enable or disable ports, always sending fresh ``state`` and flow control."""
        config = parse_port_config(await self._client.request(PATH_PORT_SETTINGS))
        count = len(config.state)
        mask = port_mask(ports, count)
        if mask == 0:
            return tuple(value == 1 for value in config.state)
        trunk_map = sum(1 << i for i, value in enumerate(config.trunk) if value)
        groups: dict[int, int] = {}
        for index in range(count):
            if mask & (1 << index):
                flow = 1 if config.flow_control[index] else 0
                groups[flow] = groups.get(flow, 0) | (1 << index)
        confirmed = config
        for flow, group_mask in sorted(groups.items()):
            body = await self._client.request(
                PATH_PORT_SETTING_WRITE,
                {
                    "port_bit": group_mask,
                    "state": int(enabled),
                    "flowcontrol": flow,
                    "port_type": 0,
                    "trunkBitMap": trunk_map,
                },
            )
            confirmed = parse_port_config(body)
        return tuple(value == 1 for value in confirmed.state)

    async def _port_count(self) -> int:
        """Return the number of ports from a fresh Port Settings page."""
        return len(
            parse_port_config(await self._client.request(PATH_PORT_SETTINGS)).state
        )

    def _store_section(self, name: str, value: Any) -> None:
        """Keep a section just read from the switch and age it from now."""
        if name == "jumbo" and value.mtu_kb is not None:
            self._last_jumbo_kb = value.mtu_kb
        self._sections[name] = value
        self._section_due[name] = time.monotonic() + self._slow_seconds

    async def async_set_loop_prevention(self, *, enabled: bool) -> LoopPrevention:
        """Turn Loop Prevention on or off; the page is read again to confirm it.

        The switch refuses to enable it while spanning tree is on, so that case is
        reported instead of sending a write that would silently do nothing.
        """
        count = await self._port_count()
        path = SECTION_PAGES["loop"][0]
        current = parse_loop_prevention(await self._client.request(path), count)
        if current.enabled == enabled:
            self._store_section("loop", current)
            return current
        if enabled and current.stp_enabled:
            raise FeatureConflictError("spanning tree")
        await self._client.request(PATH_LOOP_WRITE, {"lpEn": int(enabled)})
        confirmed = parse_loop_prevention(await self._client.request(path), count)
        self._store_section("loop", confirmed)
        return confirmed

    async def async_set_jumbo_frame(
        self, *, enabled: bool, mtu_kb: int | None = None
    ) -> JumboFrame:
        """Turn Jumbo Frame on or off, or change its size while it is on.

        Turning it off sends size ``0``; turning it on without a size uses the last
        size the switch showed, else the default.
        """
        if mtu_kb is not None and mtu_kb not in JUMBO_CODE_BY_KB:
            raise InvalidInputError("mtu")
        path = SECTION_PAGES["jumbo"][0]
        current = parse_jumbo(await self._client.request(path))
        self._store_section("jumbo", current)
        wanted = mtu_kb or current.mtu_kb or self._last_jumbo_kb or DEFAULT_JUMBO_MTU_KB
        if not enabled:
            wanted_code = 0
            if not current.enabled:
                return current
        else:
            if current.enabled and current.mtu_kb == wanted:
                return current
            wanted_code = JUMBO_CODE_BY_KB[wanted]
        await self._client.request(
            PATH_JUMBO_WRITE,
            {"jumboframe_en": int(enabled), "mtu_size": wanted_code},
        )
        confirmed = parse_jumbo(await self._client.request(path))
        self._store_section("jumbo", confirmed)
        return confirmed

    async def async_set_eee(
        self, ports: Collection[int], *, enabled: bool
    ) -> tuple[bool, ...]:
        """Enable or disable EEE on ports; only ports that change are sent."""
        count = await self._port_count()
        mask = port_mask(ports, count)
        path = SECTION_PAGES["eee"][0]
        current = parse_eee(await self._client.request(path), count)
        on_mask = sum(1 << i for i, value in enumerate(current) if value)
        change = (mask & ~on_mask) if enabled else (mask & on_mask)
        if change == 0:
            self._store_section("eee", current)
            return current
        await self._client.request(
            PATH_EEE_WRITE, {"state": int(enabled), "portBit": change}
        )
        confirmed = parse_eee(await self._client.request(path), count)
        self._store_section("eee", confirmed)
        return confirmed

    async def async_clear_counters(self, ports: Collection[int]) -> None:
        """Request clearing of the counters; the effect is not assumed."""
        config = parse_port_config(await self._client.request(PATH_PORT_SETTINGS))
        mask = port_mask(ports, len(config.state))
        await self._client.request(PATH_CLEAR_COUNTERS, {"port_bitmap": mask})

    async def async_reboot(self) -> None:
        """Request a reboot exactly once; the session is dropped afterwards.

        A read first proves the session is alive, so an answer that is a login
        page or a dropped connection after the request means the switch took the
        command and went down, never that it was refused.

        Raises:
            NotSentError: The command never reached the switch.
        """
        await self._client.request(PATH_PORT_SETTINGS)
        try:
            await self._client.request(PATH_REBOOT, {"reboot_op": "reboot"}, once=True)
        except NotSentError:
            raise
        except CannotConnectError:
            _LOGGER.debug("The switch dropped the connection after the reboot")
        finally:
            self._client.forget_session()

    async def async_close(self) -> None:
        """Log out and close the session."""
        await self._client.close()
