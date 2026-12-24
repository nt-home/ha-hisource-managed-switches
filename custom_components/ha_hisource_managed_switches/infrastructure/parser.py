"""Fail-closed parsers for the JavaScript flavoured switch responses.

Bodies are never evaluated: bare keys are quoted and the result is loaded as JSON.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from ..domain.errors import ParseError
from ..domain.models import (
    JUMBO_MTU_KB,
    ClientEntry,
    DeviceIdentity,
    JumboFrame,
    LoopPrevention,
    PortConfig,
    PortCounters,
    PortData,
    StormRule,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_BODY_BYTES = 65536
STUB_MAX_LENGTH = 400
MAX_TEXT_LENGTH = 64
MAX_PORTS = 64
MAX_COUNTER = 2**64 - 1
# Results of ``dynamicmacentry.xml``: 4 and 6 mean more entries follow, 5 and 7 mean
# the table (or its last page) is complete.
CLIENT_MORE = frozenset({4, 6})
CLIENT_DONE = frozenset({5, 7})
MAX_CLIENT_ROWS = 16
MAX_STATIC_CLIENTS = 128
# The assignment is located first and the object matched from there once, so the
# scan stays linear however often a hostile page repeats ``staticinfo_ds={``.
_STATIC_START_RE = re.compile(r"\bstaticinfo_ds\s*=\s*(?=\{)")
_STATIC_RE = re.compile(r"(\{.*?\})\s*;\s*</script>", re.DOTALL)
_CLIENT_ROW_RE = re.compile(
    r"^\d{1,4},([0-9A-Fa-f]{12}),(0[xX][0-9A-Fa-f]{1,8}),\d{1,6}$"
)

VAR_SYSTEM_INFO = "data_info"
VAR_PORT_SETTINGS = "all_info"
MAX_RATE = 10**9
# ``vlanState`` of the VLAN pages: 1 port-based, 2 802.1Q, 3 neither = Port Isolate.
VLAN_MODES = {1: "port_based", 2: "vlan_802_1q", 3: "port_isolate"}

_TOKEN_RE = re.compile(
    r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|([{,]\s*)([A-Za-z_]\w*)\s*:|,(?=\s*[\]}])"""
    # The last branch consumes an escape outside a string, so that a run of escaped
    # quotes is never rescanned to the end of the body (quadratic time).
    r"""|(?<![\w.])0[xX][0-9A-Fa-f]{1,16}(?![\w.])|\\.""",
    re.DOTALL,
)
_MAC_RE = re.compile(r"^[0-9a-f]{12}$")
# Result code and row count of a client table answer.
_SMALL_NUMBER_RE = re.compile(r"[0-9]{1,4}")
# Characters that start HTML or Markdown markup, and the look-alikes shown instead.
_MARKUP = str.maketrans(
    {
        "<": "\u2039",
        ">": "\u203a",
        "[": "(",
        "]": ")",
        '"': "\u201d",
        "`": "\u2019",
    }
)


def is_login_stub(body: str) -> bool:
    """Return True for the short page that redirects to the login page."""
    return len(body) <= STUB_MAX_LENGTH and "index.html" in body


def check_size(body: str) -> None:
    """Reject oversized bodies before any parsing."""
    if len(body) > MAX_BODY_BYTES:
        raise ParseError("oversized")


def _to_json(text: str) -> str:
    """Quote bare keys, drop trailing commas and fix single quoted strings."""

    def _replace(match: re.Match[str]) -> str:
        piece = match.group(0)
        if piece == ",":
            return ""  # JavaScript trailing comma, invalid in JSON
        if piece[:2] in {"0x", "0X"}:
            return str(int(piece, 16))  # hexadecimal literal, invalid in JSON
        if match.group(2) is not None:
            return f'{match.group(1)}"{match.group(2)}":'
        if piece.startswith("'"):
            inner = piece[1:-1].replace('\\"', "\x00").replace('"', '\\"')
            return '"' + inner.replace("\x00", '\\"').replace("\\'", "'") + '"'
        return piece

    return _TOKEN_RE.sub(_replace, text)


_END = r"\s*(?:;|(?=<))"


def _load(text: str, message: str) -> Any:
    try:
        return json.loads(_to_json(text))
    except (ValueError, RecursionError) as exc:
        raise ParseError(message) from exc


def parse_inline_object(body: str, name: str) -> dict[str, Any]:
    """Return the object assigned to ``name`` in an inline script."""
    check_size(body)
    match = re.search(
        rf"\b(?:var\s+)?{re.escape(name)}\s*=\s*(\{{[^{{}}]*\}}){_END}", body
    )
    if match is None:
        raise ParseError("missing object")
    value = _load(match.group(1), "invalid object")
    if not isinstance(value, dict):
        raise ParseError("not an object")
    return value


def parse_inline_list(body: str, name: str) -> list[Any]:
    """Return the flat array assigned to ``name`` in an inline script."""
    check_size(body)
    match = re.search(
        rf"\b(?:var\s+)?{re.escape(name)}\s*=\s*(\[[^\[\]{{}}]*\]){_END}", body
    )
    if match is None:
        raise ParseError("missing array")
    value = _load(match.group(1), "invalid array")
    if not isinstance(value, list) or len(value) > MAX_PORTS:
        raise ParseError("not an array")
    return value


def parse_inline_int(body: str, name: str) -> int:
    """Return the small non-negative integer assigned to ``name``."""
    check_size(body)
    match = re.search(rf"\b(?:var\s+)?{re.escape(name)}\s*=\s*(\d{{1,6}}){_END}", body)
    if match is None:
        raise ParseError("missing number")
    return int(match.group(1))


def _unwrap(value: Any) -> Any:
    """Return the single element of a one element list (the switch wraps values)."""
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _clean(text: str) -> str:
    """Return device text without control characters and markup.

    The text reaches names, states and events, which dashboards may render. An
    unpaired surrogate would even stop Home Assistant from saving its registries.
    """
    printable = "".join(ch for ch in text if ch.isprintable())
    return printable.strip().translate(_MARKUP)


def _text(data: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = _unwrap(data.get(key))
    if not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH:
        raise ParseError(key)
    value = _clean(value)
    if not value and not allow_empty:
        raise ParseError(key)
    return value


def _optional_text(data: dict[str, Any], key: str) -> str:
    """Return an optional text field: empty when the page does not send it."""
    return _text(data, key, allow_empty=True) if key in data else ""


def normalize_mac(raw: str) -> str:
    """Return the MAC address as lower case colon separated hex."""
    digits = re.sub(r"[^0-9A-Fa-f]", "", raw).lower()
    if not _MAC_RE.match(digits):
        raise ParseError("mac")
    return ":".join(digits[i : i + 2] for i in range(0, 12, 2))


def parse_system_info(body: str) -> DeviceIdentity:
    """Parse ``sys_SystemInfoRpm.html`` into a device identity."""
    data = parse_inline_object(body, VAR_SYSTEM_INFO)
    return DeviceIdentity(
        mac=normalize_mac(_text(data, "macStr")),
        name=_text(data, "sysnameStr", allow_empty=True),
        serial=_text(data, "snStr", allow_empty=True),
        firmware=_text(data, "firmwareStr"),
        hardware=_text(data, "hardwareStr", allow_empty=True),
        ip_address=_text(data, "ipStr", allow_empty=True),
        netmask=_optional_text(data, "netmaskStr"),
        gateway=_optional_text(data, "gatewayStr"),
        dns=_optional_text(data, "dnsStr"),
    )


def _int_list(data: dict[str, Any], key: str, count: int | None) -> tuple[int, ...]:
    value = data.get(key)
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], list):
        value = value[0]
    if not isinstance(value, list) or not 0 < len(value) <= MAX_PORTS:
        raise ParseError(key)
    if count is not None and len(value) != count:
        raise ParseError(key)
    result: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            raise ParseError(key)
        result.append(item)
    return tuple(result)


def parse_port_config(body: str) -> PortConfig:
    """Parse ``sys_portsetting.html`` (also the write response) into a config."""
    data = parse_inline_object(body, VAR_PORT_SETTINGS)
    state = _int_list(data, "state", None)
    count = len(state)
    return PortConfig(
        state=state,
        speed=_int_list(data, "spd_cfg", count),
        mode=_int_list(data, "mode_cfg", count),
        flow_control=_int_list(data, "fc_cfg", count),
        ability=_int_list(data, "ability", count),
        trunk=_int_list(data, "trunk_info", count),
    )


def _rows(body: str, separator: str, count: int, rows_needed: int) -> list[list[int]]:
    check_size(body)
    rows: list[list[int]] = []
    for raw_row in body.strip().split(separator):
        tokens = [token.strip() for token in raw_row.split(",") if token.strip()]
        if not tokens:
            continue
        if not all(token.isascii() and token.isdecimal() for token in tokens):
            raise ParseError("row")
        try:
            values = [int(token) for token in tokens]
        except ValueError as exc:
            raise ParseError("row") from exc
        if len(values) != count or any(not 0 <= v <= MAX_COUNTER for v in values):
            raise ParseError("row")
        rows.append(values)
    if len(rows) < rows_needed:
        raise ParseError("rows")
    return rows[:rows_needed]


def parse_port_status(body: str, count: int) -> list[list[int]]:
    """Parse ``portCur.xml``: link, speed, duplex and flow control rows."""
    return _rows(body, "&", count, 4)


def parse_counters(body: str, count: int) -> list[list[int]]:
    """Parse ``mibState.xml``: tx bytes, rx bytes, tx packets, rx packets."""
    return _rows(body, ";", count, 4)


def build_ports(
    config: PortConfig,
    status: list[list[int]],
    counters: list[list[int]],
    extras: Mapping[str, Any] | None = None,
) -> tuple[PortData, ...]:
    """Combine the responses into immutable port data.

    ``extras`` holds the parsed System Config sections by name; a section that
    has not been read yet leaves its fields at ``None``.

    Raises:
        ParseError: A section was read for another number of ports.
    """
    extra = extras or {}
    loop: LoopPrevention | None = extra.get("loop")
    eee: tuple[bool, ...] | None = extra.get("eee")
    limits: tuple[tuple[int, ...], tuple[int, ...]] | None = extra.get("speed_limit")
    storm: tuple[tuple[StormRule, StormRule, StormRule], ...] | None = extra.get(
        "storm"
    )
    per_port = (
        None if loop is None else loop.port_states,
        eee,
        *(limits or ()),
        storm,
    )
    if any(v is not None and len(v) != len(config.state) for v in per_port):
        raise ParseError("port count")
    ports: list[PortData] = []
    for index, state in enumerate(config.state):
        ports.append(
            PortData(
                number=index + 1,
                admin_enabled=state == 1,
                link_up=status[0][index] == 1,
                speed_code=status[1][index],
                duplex_code=status[2][index],
                flow_control_on=status[3][index] != 0,
                counters=PortCounters(
                    tx_bytes=counters[0][index],
                    rx_bytes=counters[1][index],
                    tx_packets=counters[2][index],
                    rx_packets=counters[3][index],
                ),
                speed_cfg=config.speed[index],
                mode_cfg=config.mode[index],
                flow_control_cfg=config.flow_control[index] != 0,
                trunk_group=config.trunk[index],
                eee_enabled=None if eee is None else eee[index],
                ingress_limit_kbps=None if limits is None else limits[0][index],
                egress_limit_kbps=None if limits is None else limits[1][index],
                loop_state=None if loop is None else loop.port_states[index],
                storm_broadcast=None if storm is None else storm[index][0],
                storm_multicast=None if storm is None else storm[index][1],
                storm_unicast=None if storm is None else storm[index][2],
            )
        )
    return tuple(ports)


def parse_ip_settings(body: str) -> bool:
    """Parse ``sys_Ipsetting.html``: True when the switch uses DHCP."""
    data = parse_inline_object(body, "ip_ds")
    state = data.get("state")
    if isinstance(state, bool) or not isinstance(state, int) or state < 0:
        raise ParseError("state")
    return state >= 1


def _flag(value: Any, key: str) -> bool:
    """Return a 0/1 flag, possibly wrapped in a one element list."""
    value = _unwrap(value)
    if isinstance(value, bool) or not isinstance(value, int) or value not in {0, 1}:
        raise ParseError(key)
    return bool(value == 1)


def _ints(body: str, name: str, count: int) -> tuple[int, ...]:
    values = parse_inline_list(body, name)
    if len(values) != count:
        raise ParseError(name)
    return _int_list({name: values}, name, count)


def _optional_flag(body: str, name: str) -> bool | None:
    """Return a 0/1 page flag, or None when this firmware does not define it."""
    try:
        value = parse_inline_int(body, name)
    except ParseError:
        return None
    return _flag(value, name)


_TIME_RE = re.compile(r"[0-9]{2}:[0-9]{2}")


def parse_loop_prevention(body: str, count: int) -> LoopPrevention:
    """Parse ``cfg_LoopPreventionRpm.html``."""
    enabled = parse_inline_list(body, "lpEn")
    recovery = parse_inline_list(body, "recTime")
    if len(enabled) != 1 or len(recovery) != 1:
        raise ParseError("loop")
    time_text = recovery[0]
    if not isinstance(time_text, str) or not _TIME_RE.fullmatch(time_text):
        raise ParseError("recTime")
    return LoopPrevention(
        enabled=_flag(enabled[0], "lpEn"),
        recovery_time=time_text,
        port_states=_ints(body, "portState", count),
        stp_enabled=_optional_flag(body, "stpEn"),
    )


def parse_eee(body: str, count: int) -> tuple[bool, ...]:
    """Parse ``cfg_EEEConfig.html`` (a bitmask of EEE enabled ports)."""
    data = parse_inline_object(body, "eeeinfo_ds")
    mask = data.get("enable_bit")
    if (
        isinstance(mask, bool)
        or not isinstance(mask, int)
        or mask < 0
        or data.get("portNum") != count
    ):
        raise ParseError("eee")
    return tuple(bool(mask & (1 << index)) for index in range(count))


def parse_jumbo(body: str) -> JumboFrame:
    """Parse ``cfg_JumboFrame.html``."""
    data = parse_inline_object(body, "jumboinfo_ds")
    enabled = _flag(data.get("enable"), "enable")
    code = data.get("mtusize")
    if isinstance(code, bool) or not isinstance(code, int) or code < 0:
        raise ParseError("mtusize")
    return JumboFrame(enabled=enabled, mtu_kb=JUMBO_MTU_KB.get(code))


def parse_speed_limits(
    body: str, count: int
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Parse ``cfg_BandWidthControl.html``: ingress and egress limit in kbit/s."""
    data = parse_inline_object(body, "portspeed_info")
    ingress = _int_list(data, "ingress", count)
    egress = _int_list(data, "eggress", count)  # the page's own spelling
    # The page stores multiples of 32 kbit/s; 0 means unlimited.
    if any(v > MAX_RATE for v in (*ingress, *egress)):
        raise ParseError("rate")
    return tuple(v * 32 for v in ingress), tuple(v * 32 for v in egress)


def parse_storm(
    body: str, count: int
) -> tuple[tuple[StormRule, StormRule, StormRule], ...]:
    """Parse ``security_StormControlRpm.html``: broadcast, multicast, unicast."""
    data = parse_inline_object(body, "sc_info")
    rules: list[list[StormRule]] = [[] for _ in range(count)]
    for prefix in ("BC", "MC", "UC"):
        states = _int_list(data, f"{prefix}state", count)
        modes = _int_list(data, f"{prefix}mode", count)
        speeds = _int_list(data, f"{prefix}speed", count)
        if any(v > MAX_RATE for v in speeds) or any(v > 1 for v in (*states, *modes)):
            raise ParseError(prefix)
        for index in range(count):
            rules[index].append(
                StormRule(
                    enabled=states[index] == 1,
                    kbps_mode=modes[index] == 1,
                    rate=speeds[index],
                )
            )
    return tuple((r[0], r[1], r[2]) for r in rules)


def parse_mirror(body: str) -> int:
    """Parse ``cfg_PortMirrorRpm.html``: the number of enabled sessions."""
    data = parse_inline_object(body, "mirr_info")
    value = data.get("mirrEn")
    if not isinstance(value, list) or not 0 < len(value) <= MAX_PORTS:
        raise ParseError("mirrEn")
    return sum(1 for item in value if _flag(item, "mirrEn"))


def parse_vlan_mode(body: str) -> str:
    """Parse the VLAN mode (Port Isolate, port-based or 802.1Q) of a VLAN page."""
    mode = VLAN_MODES.get(parse_inline_int(body, "vlanState"))
    if mode is None:
        raise ParseError("vlanState")
    return mode


def parse_cloud(body: str) -> bool:
    """Parse ``cfg_CloudConnection.html``: True when Cloud Connection is on."""
    return _flag(parse_inline_object(body, "mqttd_ds").get("enable"), "enable")


def parse_clients(
    body: str, count: int, own_mac: str
) -> tuple[bool, int, list[ClientEntry]]:
    """Parse one ``dynamicmacentry.xml`` answer into ``(complete, rows, entries)``.

    The answer is ``result;rows;vid,mac,0x<port bits>,age;...``. An unfinished
    scan answers with another result code and no rows; that is not an error, the
    caller polls again. Bit N of the port bitmap is port N (bit 0 is the CPU port).
    Entries without a front panel port and the switch's own address are dropped, but
    ``rows`` still counts them, because the switch pages its table by raw rows.
    """
    check_size(body)
    parts = body.strip().split(";")
    if len(parts) < 2 or not _SMALL_NUMBER_RE.fullmatch(parts[0].strip()):  # noqa: PLR2004
        raise ParseError("clients")
    result = int(parts[0])
    if result not in CLIENT_MORE | CLIENT_DONE:
        return False, 0, []
    rows = parts[1].strip()
    if not _SMALL_NUMBER_RE.fullmatch(rows) or int(rows) > MAX_CLIENT_ROWS:
        raise ParseError("clients")
    entries: list[ClientEntry] = []
    for raw in parts[2 : 2 + int(rows)]:
        match = _CLIENT_ROW_RE.match(raw.strip())
        if match is None:
            raise ParseError("clients")
        mac = normalize_mac(match.group(1))
        bits = int(match.group(2), 16)
        port = next((n for n in range(1, count + 1) if bits & (1 << n)), None)
        if port is not None and mac != own_mac:
            entries.append(ClientEntry(mac, port))
    return result in CLIENT_DONE, int(rows), entries


def parse_static_clients(body: str, count: int) -> tuple[ClientEntry, ...]:
    """Parse the MAC configuration of ``security_Maccfg.html`` (static bindings).

    The page holds ``staticinfo_ds = {sys_mac, mac_info: [{idx, vids, mac, port}]}``.
    Entries without a front panel port are dropped; the switch's own address is
    removed later, when both tables are merged.
    """
    check_size(body)
    start = _STATIC_START_RE.search(body)
    match = None if start is None else _STATIC_RE.match(body, start.end())
    if match is None:
        raise ParseError("static clients")
    data = _load(match.group(1), "static clients")
    rows = data.get("mac_info") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > MAX_STATIC_CLIENTS:
        raise ParseError("static clients")
    entries: list[ClientEntry] = []
    for row in rows:
        mac = row.get("mac") if isinstance(row, dict) else None
        port = row.get("port") if isinstance(row, dict) else None
        if not isinstance(mac, str) or not _MAC_RE.match(mac.lower()):
            raise ParseError("static clients")
        if isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= count:
            entries.append(ClientEntry(normalize_mac(mac), port, static=True))
    return tuple(entries)
