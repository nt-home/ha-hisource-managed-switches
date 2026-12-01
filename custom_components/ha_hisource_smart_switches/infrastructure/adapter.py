"""Adapter that implements the domain ``SwitchPort`` on top of the client."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..domain.errors import InvalidInputError
from ..domain.models import Snapshot
from .parser import (
    build_ports,
    parse_counters,
    parse_port_config,
    parse_port_status,
    parse_system_info,
)

if TYPE_CHECKING:
    from collections.abc import Collection

    from ..domain.models import DeviceIdentity
    from .client import HiSourceClient

IDENTITY_MAX_AGE_SECONDS = 600
PATH_SYSTEM_INFO = "/sys_SystemInfoRpm.html"
PATH_PORT_SETTINGS = "/sys_portsetting.html"
PATH_PORT_STATUS = "/portCur.xml"
PATH_COUNTERS = "/mibState.xml"
PATH_PORT_SETTING_WRITE = "/port_setting.cgi"
PATH_CLEAR_COUNTERS = "/clear_mib_counter.cgi"
PATH_REBOOT = "/reboot.cgi"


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

    def __init__(self, client: HiSourceClient) -> None:
        """Wrap a client."""
        self._client = client
        self._identity: DeviceIdentity | None = None
        self._identity_at = 0.0

    async def async_get_identity(self) -> DeviceIdentity:
        """Return the identity, fetching it when missing or older than 10 minutes."""
        now = time.monotonic()
        if self._identity is None or now - self._identity_at > IDENTITY_MAX_AGE_SECONDS:
            self._identity = parse_system_info(
                await self._client.request(PATH_SYSTEM_INFO)
            )
            self._identity_at = now
        return self._identity

    async def async_fetch(self) -> Snapshot:
        """Fetch configuration, status and counters sequentially."""
        identity = await self.async_get_identity()
        config = parse_port_config(await self._client.request(PATH_PORT_SETTINGS))
        count = len(config.state)
        status = parse_port_status(await self._client.request(PATH_PORT_STATUS), count)
        counters = parse_counters(await self._client.request(PATH_COUNTERS), count)
        return Snapshot(identity=identity, ports=build_ports(config, status, counters))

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

    async def async_clear_counters(self, ports: Collection[int]) -> None:
        """Request clearing of the counters; the effect is not assumed."""
        config = parse_port_config(await self._client.request(PATH_PORT_SETTINGS))
        mask = port_mask(ports, len(config.state))
        await self._client.request(PATH_CLEAR_COUNTERS, {"port_bitmap": mask})

    async def async_reboot(self) -> None:
        """Request a reboot once; the session is dropped afterwards."""
        await self._client.request(PATH_REBOOT, {"reboot_op": "reboot"})
        self._client.forget_session()

    async def async_close(self) -> None:
        """Log out and close the session."""
        await self._client.close()
