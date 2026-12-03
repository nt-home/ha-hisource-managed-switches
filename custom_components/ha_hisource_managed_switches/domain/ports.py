"""Contracts owned by the domain and implemented by infrastructure."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection

    from .models import DeviceIdentity, Snapshot


class SwitchPort(Protocol):
    """Contract for talking to one switch."""

    async def async_get_identity(self) -> DeviceIdentity:
        """Log in if needed and return the identity of the switch."""

    async def async_fetch(self) -> Snapshot:
        """Return a fresh snapshot using at most three sequential requests."""

    async def async_set_ports_enabled(
        self, ports: Collection[int], *, enabled: bool
    ) -> tuple[bool, ...]:
        """Enable or disable ports and return the confirmed admin state."""

    async def async_clear_counters(self, ports: Collection[int]) -> None:
        """Ask the switch to clear the traffic counters of the ports."""

    async def async_reboot(self) -> None:
        """Ask the switch to reboot; never retried."""

    async def async_close(self) -> None:
        """Log out and release the session slot."""
