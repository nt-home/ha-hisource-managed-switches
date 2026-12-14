"""Immutable domain models."""

from __future__ import annotations

from dataclasses import dataclass, field

# Link speed codes of the switch; shared by the speed sensors and the speed event.
SPEEDS = {0: "automatic", 1: "10m", 2: "100m", 3: "1000m", 4: "2500m"}
# Jumbo Frame option codes of the switch and their MTU in kilobytes. The code is
# what the web UI sends and reads; 0 means the feature is off.
JUMBO_MTU_KB = {2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7, 8: 8, 9: 9, 10: 12, 11: 15}
JUMBO_CODE_BY_KB = {kb: code for code, kb in JUMBO_MTU_KB.items()}
# MTU used when Jumbo Frame is turned on and no size was ever seen on the switch.
DEFAULT_JUMBO_MTU_KB = 9
DEFAULT_MODEL = "S21-5G"
MANUFACTURER_LABEL = "HiSource"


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

    @property
    def model(self) -> str:
        """Return the model label: the hardware string, else the product name."""
        return self.hardware or DEFAULT_MODEL

    @property
    def _suffix(self) -> str:
        """Return the last four characters of the serial (of the MAC without one)."""
        return (self.serial or self.mac.replace(":", ""))[-4:]

    @property
    def title(self) -> str:
        """Return the hub title, built like ha-linksys-velop: brand, model, suffix."""
        return f"{MANUFACTURER_LABEL} {self.model} {self._suffix}"

    @property
    def display_name(self) -> str:
        """Return the device name: the name set on the switch, else model and suffix."""
        return self.name.strip() or f"{self.model} {self._suffix}"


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
    # Spanning tree state of the page; the switch refuses Loop Prevention while on.
    stp_enabled: bool | None = None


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
class ClientEntry:
    """One client MAC address and the port it is bound to or was learned on.

    ``static`` marks an entry of the MAC configuration (a configured binding that
    stays listed whether or not the device is plugged in); a learned entry comes
    from the Dynamic MAC Address Table and proves the client is present.
    """

    mac: str
    port: int
    static: bool = False


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One consistent view of a switch, replaced atomically per refresh."""

    identity: DeviceIdentity
    ports: tuple[PortData, ...] = field(default_factory=tuple)
    system: SystemSettings = field(default_factory=SystemSettings)
    # Learned MAC addresses; None until the switch has delivered the table once.
    clients: tuple[ClientEntry, ...] | None = None
    # Port that leads towards the rest of the network; None while unknown.
    uplink_port: int | None = None

    @property
    def learned_clients(self) -> tuple[ClientEntry, ...] | None:
        """Return the clients seen on the wire (presence), without static bindings."""
        if self.clients is None:
            return None
        return tuple(client for client in self.clients if not client.static)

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
class ClientEvent:
    """A client that joined or left a port (``port`` is where it was seen)."""

    event_type: str
    mac: str
    port: int


@dataclass(frozen=True, slots=True)
class ConnectionSettings:
    """Decrypted connection settings; never logged or stored."""

    host: str
    port: int
    username: str
    password: str = field(repr=False)
    ssl: bool
    verify_ssl: bool
    # SHA-256 hex of the pinned certificate; used with ssl on and verify_ssl off.
    fingerprint: str | None = None
