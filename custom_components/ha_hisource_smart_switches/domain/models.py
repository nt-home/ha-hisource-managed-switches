"""Immutable domain models."""

from __future__ import annotations

from dataclasses import dataclass, field

# Link speed codes of the switch; shared by the speed sensors and the speed event.
SPEEDS = {0: "automatic", 1: "10m", 2: "100m", 3: "1000m", 4: "2500m"}


@dataclass(frozen=True, slots=True)
class DeviceIdentity:
    """Static identity of one switch."""

    mac: str
    name: str
    serial: str
    firmware: str
    hardware: str
    ip_address: str
    netmask: str = ""
    gateway: str = ""
    dns: str = ""


@dataclass(frozen=True, slots=True)
class PortCounters:
    """Cumulative 64-bit traffic counters of one port."""

    tx_bytes: int
    rx_bytes: int
    tx_packets: int
    rx_packets: int


@dataclass(frozen=True, slots=True)
class StormRule:
    """Storm suppression of one traffic type on one port."""

    enabled: bool
    kbps_mode: bool
    rate: int


@dataclass(frozen=True, slots=True)
class LoopPrevention:
    """Global Loop Prevention settings and the per-port loop states."""

    enabled: bool
    recovery_time: str
    port_states: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class JumboFrame:
    """Jumbo Frame setting; ``mtu_kb`` is None while the feature is off."""

    enabled: bool
    mtu_kb: int | None


@dataclass(frozen=True, slots=True)
class PortData:
    """Configuration, live status and counters of one port.

    The optional fields hold configured values and System Config sections;
    they stay ``None`` until the slower System Config pages have been read.
    """

    number: int
    admin_enabled: bool
    link_up: bool
    speed_code: int
    duplex_code: int
    flow_control_on: bool
    counters: PortCounters
    speed_cfg: int | None = None
    mode_cfg: int | None = None
    flow_control_cfg: bool | None = None
    trunk_group: int | None = None
    eee_enabled: bool | None = None
    ingress_limit_kbps: int | None = None
    egress_limit_kbps: int | None = None
    loop_state: int | None = None
    storm_broadcast: StormRule | None = None
    storm_multicast: StormRule | None = None
    storm_unicast: StormRule | None = None


@dataclass(frozen=True, slots=True)
class SystemSettings:
    """Device level System Config values (None while not yet read)."""

    dhcp_enabled: bool | None = None
    vlan_mode: str | None = None
    loop_prevention: bool | None = None
    loop_recovery_time: str | None = None
    jumbo_enabled: bool | None = None
    jumbo_mtu_kb: int | None = None
    mirror_sessions: int | None = None
    cloud_connection: bool | None = None

    @property
    def port_isolate(self) -> bool | None:
        """Return True while the switch runs in Port Isolate mode."""
        return None if self.vlan_mode is None else self.vlan_mode == "port_isolate"


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One consistent view of a switch, replaced atomically per refresh."""

    identity: DeviceIdentity
    ports: tuple[PortData, ...] = field(default_factory=tuple)
    system: SystemSettings = field(default_factory=SystemSettings)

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
