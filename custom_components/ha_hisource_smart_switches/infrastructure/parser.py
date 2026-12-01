"""Fail-closed parsers for the JavaScript flavoured switch responses.

Bodies are never evaluated: bare keys are quoted and the result is loaded as JSON.
"""

from __future__ import annotations

import json
import re
from typing import Any

from ..domain.errors import ParseError
from ..domain.models import DeviceIdentity, PortConfig, PortCounters, PortData

MAX_BODY_BYTES = 65536
STUB_MAX_LENGTH = 400
MAX_TEXT_LENGTH = 64
MAX_PORTS = 64
MAX_COUNTER = 2**64 - 1

VAR_SYSTEM_INFO = "data_info"
VAR_PORT_SETTINGS = "all_info"

_TOKEN_RE = re.compile(
    r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|([{,]\s*)([A-Za-z_]\w*)\s*:|,(?=\s*[\]}])""",
    re.DOTALL,
)
_MAC_RE = re.compile(r"^[0-9a-f]{12}$")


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
        if match.group(2) is not None:
            return f'{match.group(1)}"{match.group(2)}":'
        if piece.startswith("'"):
            inner = piece[1:-1].replace('\\"', "\x00").replace('"', '\\"')
            return '"' + inner.replace("\x00", '\\"').replace("\\'", "'") + '"'
        return piece

    return _TOKEN_RE.sub(_replace, text)


def parse_inline_object(body: str, name: str) -> dict[str, Any]:
    """Return the object assigned to ``name`` in an inline script."""
    check_size(body)
    match = re.search(rf"(?:var\s+)?{re.escape(name)}\s*=\s*(\{{[^{{}}]*\}})\s*;", body)
    if match is None:
        raise ParseError("missing object")
    text = _to_json(match.group(1))
    try:
        value = json.loads(text)
    except ValueError as exc:
        raise ParseError("invalid object") from exc
    if not isinstance(value, dict):
        raise ParseError("not an object")
    return value


def _unwrap(value: Any) -> Any:
    """Return the single element of a one element list (the switch wraps values)."""
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _text(data: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    value = _unwrap(data.get(key))
    if not isinstance(value, str) or len(value) > MAX_TEXT_LENGTH:
        raise ParseError(key)
    if not value and not allow_empty:
        raise ParseError(key)
    return value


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
    config: PortConfig, status: list[list[int]], counters: list[list[int]]
) -> tuple[PortData, ...]:
    """Combine the three responses into immutable port data."""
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
            )
        )
    return tuple(ports)
