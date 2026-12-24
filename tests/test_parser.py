"""Tests for infrastructure.parser."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.ha_hisource_managed_switches.domain.errors import ParseError
from custom_components.ha_hisource_managed_switches.infrastructure import parser

from .emulator import STUB_BODY, SwitchEmulator

SYSTEM_INFO = SwitchEmulator().system_info()
PORT_SETTINGS = SwitchEmulator().port_settings()
PORT_STATUS = "1,1,1,0,1,&3,3,2,1,3,&1,1,1,0,1,&1,1,1,1,1,&"
# Generous bound on a CI runner; the quadratic scan took about a second.
STATIC_SCAN_MAX_SECONDS = 0.25
COUNTERS = "10,20,30,40,50,;1,2,3,4,5,;6,7,8,9,10,;11,12,13,14,15,"


def _info(**overrides: str) -> str:
    fields = {
        "sysnameStr": "'sw'",
        "macStr": "'AA-BB-CC-DD-EE-FF'",
        "snStr": "'SN'",
        "ipStr": "'192.0.2.1'",
        "firmwareStr": "'V1'",
        "hardwareStr": "'HW'",
    }
    fields.update(overrides)
    return "var data_info = {" + ",".join(f"{k}:{v}" for k, v in fields.items()) + "};"


def _settings(**overrides: str) -> str:
    fields = {
        "state": "[1,0]",
        "spd_cfg": "[0,0]",
        "mode_cfg": "[2,2]",
        "fc_cfg": "[0,1]",
        "ability": "[31,31]",
        "trunk_info": "[0,0]",
    }
    fields.update(overrides)
    return "var all_info = {" + ",".join(f"{k}:{v}" for k, v in fields.items()) + "};"


def test_stub_detection() -> None:
    """Short bodies naming index.html are the login stub."""
    assert parser.is_login_stub(STUB_BODY)
    assert len(STUB_BODY) == 322
    assert not parser.is_login_stub("short body")
    assert not parser.is_login_stub("index.html" + "x" * 500)


def test_check_size_boundary() -> None:
    """The limit is inclusive."""
    parser.check_size("x" * parser.MAX_BODY_BYTES)
    with pytest.raises(ParseError, match="oversized"):
        parser.check_size("x" * (parser.MAX_BODY_BYTES + 1))


def test_parse_inline_object_variants() -> None:
    """Quoted, bare and single-quoted keys all load; var is optional."""
    assert parser.parse_inline_object("a = {x:1, 'y': 'z'};", "a") == {
        "x": 1,
        "y": "z",
    }
    assert parser.parse_inline_object('var a = {"x":[1,2]} ;', "a") == {"x": [1, 2]}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("nothing here", "missing object"),
        ("var a = {x:1}", "missing object"),
        ("var a = {x:};", "invalid object"),
        ("var a = {x:1,,};", "invalid object"),
        ("x" * (parser.MAX_BODY_BYTES + 1), "oversized"),
    ],
)
def test_parse_inline_object_rejects(body: str, message: str) -> None:
    """Missing, invalid and oversized bodies fail closed."""
    with pytest.raises(ParseError, match=message):
        parser.parse_inline_object(body, "a")


def test_parse_inline_object_rejects_non_dict(monkeypatch: pytest.MonkeyPatch) -> None:
    """A loader result that is not a dict is rejected."""
    monkeypatch.setattr(parser, "json", SimpleNamespace(loads=lambda _text: [1]))
    with pytest.raises(ParseError, match="not an object"):
        parser.parse_inline_object("var a = {x:1};", "a")


def test_name_is_escaped_in_search() -> None:
    """The variable name is matched literally."""
    with pytest.raises(ParseError):
        parser.parse_inline_object("var abc = {x:1};", "a.c")


def test_parse_system_info_ok() -> None:
    """The reference page yields the identity."""
    identity = parser.parse_system_info(SYSTEM_INFO)
    assert identity.mac == "aa:bb:cc:dd:ee:ff"
    assert identity.name == "Lab switch"
    assert identity.firmware == "V2.0.1_20250416"
    assert identity.hardware == "AN8855"
    assert identity.serial == "SN0001"
    assert identity.ip_address == "192.0.2.21"


def test_parse_system_info_allows_empty_optional_fields() -> None:
    """Name, serial, hardware and IP may be empty; firmware may not."""
    body = _info(sysnameStr="''", snStr="''", hardwareStr="''", ipStr="''")
    assert parser.parse_system_info(body).name == ""
    with pytest.raises(ParseError, match="firmwareStr"):
        parser.parse_system_info(_info(firmwareStr="''"))


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"macStr": "'zz'"}, "mac"),
        ({"macStr": "'AA-BB-CC-DD-EE'"}, "mac"),
        ({"macStr": "'AA-BB-CC-DD-EE-FF-00'"}, "mac"),
        ({"macStr": "''"}, "macStr"),
        ({"macStr": "12"}, "macStr"),
        ({"firmwareStr": "null"}, "firmwareStr"),
        ({"firmwareStr": "['a', 'b']"}, "firmwareStr"),
        ({"firmwareStr": "[['a']]"}, "firmwareStr"),
        ({"firmwareStr": "[]"}, "firmwareStr"),
        ({"sysnameStr": "'" + "a" * 65 + "'"}, "sysnameStr"),
    ],
)
def test_parse_system_info_rejects(override: dict[str, str], field: str) -> None:
    """Bad or oversized fields fail closed."""
    with pytest.raises(ParseError, match=field):
        parser.parse_system_info(_info(**override))


def test_parse_system_info_missing_field() -> None:
    """A missing key is rejected."""
    body = _info().replace("firmwareStr:'V1',", "")
    with pytest.raises(ParseError, match="firmwareStr"):
        parser.parse_system_info(body)


def test_normalize_mac() -> None:
    """Separators and case are normalised."""
    assert parser.normalize_mac("AA:bb-CC.dd ee ff") == "aa:bb:cc:dd:ee:ff"


def test_parse_port_config_ok() -> None:
    """The reference page parses into per-port tuples."""
    config = parser.parse_port_config(PORT_SETTINGS)
    assert config.state == (1, 1, 1, 0, 1)
    assert config.ability == (31,) * 5
    assert config.trunk == (0,) * 5
    assert config.mode == (2,) * 5
    assert config.speed == (0,) * 5
    assert config.flow_control == (0,) * 5


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"state": "5"}, "state"),
        ({"state": "[]"}, "state"),
        ({"state": "[" + ",".join(["1"] * 65) + "]"}, "state"),
        ({"state": "[1,true]"}, "state"),
        ({"state": "[1,-1]"}, "state"),
        ({"state": "[1,'a']"}, "state"),
        ({"state": "[1,1.5]"}, "state"),
        ({"spd_cfg": "[0]"}, "spd_cfg"),
        ({"trunk_info": "[0,0,0]"}, "trunk_info"),
        ({"fc_cfg": "null"}, "fc_cfg"),
    ],
)
def test_parse_port_config_rejects(override: dict[str, str], field: str) -> None:
    """Wrong shapes, types and counts fail closed."""
    with pytest.raises(ParseError, match=field):
        parser.parse_port_config(_settings(**override))


def test_parse_port_config_small_ok() -> None:
    """A two port config parses."""
    assert parser.parse_port_config(_settings()).flow_control == (0, 1)


def test_parse_port_status_and_counters() -> None:
    """Rows parse into int lists and extra rows are dropped."""
    assert parser.parse_port_status(PORT_STATUS, 5)[1] == [3, 3, 2, 1, 3]
    rows = parser.parse_counters(COUNTERS + ";1,1,1,1,1,", 5)
    assert len(rows) == 4
    assert rows[0] == [10, 20, 30, 40, 50]


def test_rows_accept_max_counter_and_blank_rows() -> None:
    """The 64-bit maximum is allowed and empty rows are skipped."""
    big = str(parser.MAX_COUNTER)
    body = f"{big},0,;;0,0,;\n0,0,;0,0,;"
    assert parser.parse_counters(body, 2)[0] == [parser.MAX_COUNTER, 0]


@pytest.mark.parametrize(
    "body",
    [
        "1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&",
        "1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,&",
        "1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,1,&",
        "1,1,1,1,x,&1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&",
        "-1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&",
        f"{parser.MAX_COUNTER + 1},1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&1,1,1,1,1,&",
        "",
        "<html>login</html>",
        "x" * (parser.MAX_BODY_BYTES + 1),
    ],
)
def test_rows_reject(body: str) -> None:
    """Short, long, non numeric, out of range and oversized rows fail closed."""
    with pytest.raises(ParseError):
        parser.parse_port_status(body, 5)


def test_build_ports() -> None:
    """The three sources combine into immutable ports."""
    config = parser.parse_port_config(PORT_SETTINGS)
    ports = parser.build_ports(
        config,
        parser.parse_port_status(PORT_STATUS, 5),
        parser.parse_counters(COUNTERS, 5),
    )
    assert [p.number for p in ports] == [1, 2, 3, 4, 5]
    assert [p.admin_enabled for p in ports] == [True, True, True, False, True]
    assert [p.link_up for p in ports] == [True, True, True, False, True]
    assert [p.speed_code for p in ports] == [3, 3, 2, 1, 3]
    assert [p.flow_control_on for p in ports] == [True, True, True, True, True]
    assert ports[0].counters.tx_bytes == 10
    assert ports[4].counters.rx_packets == 15
    assert ports[3].duplex_code == 0


@pytest.mark.parametrize("token", ["1_0", "١", "+1", "-1", "1.0", "0x1", "1e1"])
def test_rows_accept_only_plain_ascii_digits(token: str) -> None:
    """int() quirks (underscores, unicode digits, signs) are not accepted."""
    with pytest.raises(ParseError):
        parser.parse_counters(f"{token},1;1,1;1,1;1,1", 2)


def test_rows_reject_digit_bomb() -> None:
    """A number beyond Python's int digit limit fails closed, not with ValueError."""
    with pytest.raises(ParseError):
        parser.parse_counters("9" * 5000 + ",1;1,1;1,1;1,1", 2)


REAL_SYSTEM_INFO = (
    '<!DOCTYPE html> <html> <script>var data_info = {sysnameStr:["Lab switch"],'
    'macStr:["AA:BB:CC:DD:EE:FF"],snStr:["SN0001"],ipStr:["192.0.2.21"],'
    'netmaskStr:["255.255.255.0"],gatewayStr:["192.0.2.1"],dnsStr:["192.0.2.1"],'
    'firmwareStr:["V2.0.1_20250416"], hardwareStr:["AN8855"]}; </script> '
    '<style> body { font: 62.5%/1 "Arial", sans-serif; } fieldset { width: 650px; } '
    "</style></html>"
)


def test_system_info_values_wrapped_in_one_element_arrays() -> None:
    """The real unit wraps every value as a one element array."""
    identity = parser.parse_system_info(REAL_SYSTEM_INFO)
    assert identity.mac == "aa:bb:cc:dd:ee:ff"
    assert identity.firmware == "V2.0.1_20250416"
    assert identity.hardware == "AN8855"
    assert identity.ip_address == "192.0.2.21"


def test_port_config_accepts_nested_per_port_lists() -> None:
    """Per-port lists may arrive wrapped in one outer list."""
    body = (
        "var all_info = {state:[[1,1,1,0,1]],spd_cfg:[[0,0,0,0,0]],"
        "mode_cfg:[[2,2,2,2,2]],fc_cfg:[[0,0,0,0,0]],ability:[[31,31,31,31,31]],"
        "trunk_info:[[0,0,0,0,0]]};"
    )
    assert parser.parse_port_config(body).state == (1, 1, 1, 0, 1)


REAL_PORT_SETTINGS = (
    "<!DOCTYPE html> <html> <script> var _trunk_info = [0,0,0,0,0]; "
    'var _port_list = new Map([["1","a"],["2","b"]]); </script> <script> '
    "var max_port_num = [5]; var sgmii_port_begin = [24]; var all_info = { "
    "state:[1,1,1,0,1,], spd_cfg:[0,0,0,0,0,], mode_cfg:[2,2,2,2,2,], "
    "fc_cfg:[1,1,1,1,1,], ability:[31,31,31,31,31,], trunk_info:[0,0,0,0,0,], }; "
    "var portState = [0,0,0,0,0,]; var errType = 0; </script> "
    "<style> body { font: 62.5%/1 Arial; } </style></html>"
)


def test_port_config_with_javascript_trailing_commas() -> None:
    """The real page ends arrays and the object with trailing commas."""
    config = parser.parse_port_config(REAL_PORT_SETTINGS)
    assert config.state == (1, 1, 1, 0, 1)
    assert config.flow_control == (1, 1, 1, 1, 1)
    assert config.ability == (31,) * 5


def test_trailing_comma_inside_a_string_is_kept() -> None:
    """Only structural commas are removed, never text inside strings."""
    body = (
        'var data_info = {sysnameStr:["a,]"],macStr:["AA:BB:CC:DD:EE:FF"],'
        'snStr:[""],ipStr:[""],firmwareStr:["f"],hardwareStr:[""],};'
    )
    assert parser.parse_system_info(body).name == "a,)"


@pytest.mark.parametrize(
    ("func", "body"),
    [
        (parser.parse_mirror, "var mirr_info = {mirrEn:[[0,1]]};"),
        (parser.parse_cloud, "var mqttd_ds = {enable:[1,0]};"),
        (parser.parse_jumbo, "var jumboinfo_ds = {enable:[1,1],mtusize:3};"),
        (parser.parse_cloud, "var mqttd_ds = {enable:'1'};"),
        (parser.parse_cloud, "var mqttd_ds = {enable:1.0};"),
    ],
)
def test_flag_of_the_wrong_type_fails_closed(func: Any, body: str) -> None:
    """Lists, strings and floats are never 0/1 flags, and never a TypeError."""
    with pytest.raises(ParseError):
        func(body)


def test_recursion_in_the_json_loader_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A loader that runs out of recursion depth is a parse error."""
    monkeypatch.setattr(
        parser.json, "loads", lambda _text: (_ for _ in ()).throw(RecursionError())
    )
    with pytest.raises(ParseError):
        parser.parse_static_clients("<script>staticinfo_ds={mac_info:[]};</script>", 5)


def test_static_clients_scan_is_linear_on_repeated_openers() -> None:
    """Thousands of unterminated assignments are rejected without backtracking."""
    body = "staticinfo_ds={" * (parser.MAX_BODY_BYTES // 15)
    started = time.perf_counter()
    with pytest.raises(ParseError):
        parser.parse_static_clients(body, 5)
    assert time.perf_counter() - started < STATIC_SCAN_MAX_SECONDS


def test_static_clients_uses_the_first_assignment() -> None:
    """The first ``staticinfo_ds`` assignment is the one that is parsed."""
    first = "[{idx:1,vids:1,mac:'000ec6000001',port:2}]"
    second = "[{idx:1,vids:1,mac:'000ec6000001',port:3}]"
    body = (
        f"<script>staticinfo_ds={{sys_mac:'x',mac_info:{first}}};</script>"
        f"<script>staticinfo_ds={{sys_mac:'x',mac_info:{second}}};</script>"
    )
    assert parser.parse_static_clients(body, 5)[0].port == 2


@pytest.mark.security
@pytest.mark.parametrize("unit", ['\\"', "\\'", '"\\', "{a", "0x"])
def test_hostile_bodies_scan_in_linear_time(unit: str) -> None:
    """Runs of escaped quotes used to be rescanned to the end of the body."""
    filler = unit * ((parser.MAX_BODY_BYTES - 100) // len(unit))
    started = time.perf_counter()
    with pytest.raises(ParseError):
        parser.parse_inline_object("var a = {x:" + filler + "};", "a")
    assert time.perf_counter() - started < STATIC_SCAN_MAX_SECONDS


@pytest.mark.security
@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("<img src=x onerror=y>", "\u2039img src=x onerror=y\u203a"),
        ("[a](http://example.invalid)", "(a)(http://example.invalid)"),
        ("a`b", "a\u2019b"),
        ("a\\ud800b", "ab"),
        ("a\\u202eb\\u0007", "ab"),
        ("  Tầng 2  ", "Tầng 2"),
    ],
)
def test_device_text_is_cleaned(raw: str, shown: str) -> None:
    """Names carry no markup, control characters or unpaired surrogates."""
    name = parser.parse_system_info(_info(sysnameStr=f"'{raw}'")).name
    assert name == shown
    name.encode()


@pytest.mark.security
@pytest.mark.parametrize("body", ["9" * 5000 + ";1;", "5;" + "9" * 5000 + ";"])
def test_client_table_numbers_are_bounded(body: str) -> None:
    """int() refuses very long numbers with an error the coordinator cannot map."""
    with pytest.raises(ParseError):
        parser.parse_clients(body, 5, "aa:bb:cc:dd:ee:ff")
