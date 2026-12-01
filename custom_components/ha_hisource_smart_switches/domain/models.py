"""Immutable domain models."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """Static identity of one switch."""

    mac: str
    name: str
    serial: str
    firmware: str
    hardware: str
    ip_address: str


@dataclass(frozen=True, slots=True)
class PortCounters:
    """Cumulative 64-bit traffic counters of one port."""

    tx_bytes: int
    rx_bytes: int
    tx_packets: int
    rx_packets: int


@dataclass(frozen=True, slots=True)
class PortData:
    """Configuration, live status and counters of one port."""

    number: int
    admin_enabled: bool
    link_up: bool
    speed_code: int
    duplex_code: int
    flow_control_on: bool
    counters: PortCounters


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One consistent view of a switch, replaced atomically per refresh."""

    identity: DeviceIdentity
    ports: tuple[PortData, ...] = field(default_factory=tuple)

    def port(self, number: int) -> PortData | None:
        """Return the port with the given number, if present."""
        for port in self.ports:
            if port.number == number:
                return port
        return None


@dataclass(frozen=True, slots=True)
class PortConfig:
    """Editable per-port configuration read fresh before every write."""

    state: tuple[int, ...]
    speed: tuple[int, ...]
    mode: tuple[int, ...]
    flow_control: tuple[int, ...]
    ability: tuple[int, ...]
    trunk: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PortEvent:
    """A change between two consecutive snapshots."""

    port: int
    event_type: str
    previous: str
    new: str


@dataclass(frozen=True, slots=True)
class ConnectionSettings:
    """Decrypted connection settings; never logged or stored."""

    host: str
    port: int
    username: str
    password: str = field(repr=False)
    ssl: bool
    verify_ssl: bool
