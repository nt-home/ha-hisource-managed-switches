"""Contracts owned by the domain and implemented by infrastructure."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection

    from .models import DeviceIdentity, JumboFrame, LoopPrevention, Snapshot


class SwitchPort(Protocol):
    """Contract for talking to one switch."""

    async def async_get_identity(self) -> DeviceIdentity:
        """Log in if needed and return the identity of the switch."""

    async def async_fetch(self) -> Snapshot:
        """Return a fresh snapshot using sequential requests, one at a time.

        A refresh reads the port settings, status and counters pages, the MAC
        table scan (a start request and its polls), at most one due System Config
        page after the first refresh, and the identity page when it is due; the
        first refresh reads every System Config page.
        """

    async def async_set_ports_enabled(
        self, ports: Collection[int], *, enabled: bool
    ) -> tuple[bool, ...]:
        """Enable or disable ports and return the confirmed admin state."""

    async def async_set_loop_prevention(self, *, enabled: bool) -> LoopPrevention:
        """Turn Loop Prevention on or off and return the confirmed setting."""

    async def async_set_jumbo_frame(
        self, *, enabled: bool, mtu_kb: int | None = None
    ) -> JumboFrame:
        """Turn Jumbo Frame on or off (optionally set its MTU); return the setting."""

    async def async_set_eee(
        self, ports: Collection[int], *, enabled: bool
    ) -> tuple[bool, ...]:
        """Enable or disable EEE on ports and return the confirmed state per port."""

    async def async_clear_counters(self, ports: Collection[int]) -> None:
        """Ask the switch to clear the traffic counters of the ports."""

    async def async_reboot(self) -> None:
        """Ask the switch to reboot; never retried."""

    async def async_close(self) -> None:
        """Log out and release the session slot."""
