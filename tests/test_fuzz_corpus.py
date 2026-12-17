"""Replay hostile payloads: every one must fail closed with ParseError, quickly."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from custom_components.ha_hisource_managed_switches.domain.errors import ParseError
from custom_components.ha_hisource_managed_switches.infrastructure import parser

pytestmark = pytest.mark.security

CORPUS = Path(__file__).parent / "fixtures" / "payloads"
MAX_SECONDS = 3.0
PORTS = 5
OWN_MAC = "aa:bb:cc:dd:ee:ff"

PARSERS: dict[str, Callable[[str], Any]] = {
    "system_info": parser.parse_system_info,
    "port_config": parser.parse_port_config,
    "port_status": lambda body: parser.parse_port_status(body, PORTS),
    "counters": lambda body: parser.parse_counters(body, PORTS),
    "ip_settings": parser.parse_ip_settings,
    "vlan_mode": parser.parse_vlan_mode,
    "loop_prevention": lambda body: parser.parse_loop_prevention(body, PORTS),
    "eee": lambda body: parser.parse_eee(body, PORTS),
    "jumbo": parser.parse_jumbo,
    "speed_limit": lambda body: parser.parse_speed_limits(body, PORTS),
    "storm": lambda body: parser.parse_storm(body, PORTS),
    "mirror": parser.parse_mirror,
    "cloud": parser.parse_cloud,
    "static_clients": lambda body: parser.parse_static_clients(body, PORTS),
    "clients": lambda body: parser.parse_clients(body, PORTS, OWN_MAC),
}
FILES = sorted(p for p in CORPUS.glob("*.txt") if not p.name.startswith("."))


def test_corpus_is_present_and_named() -> None:
    """Every file names a known target before the double underscore."""
    assert len(FILES) >= 40
    assert {p.name.split("__")[0] for p in FILES} == set(PARSERS)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_hostile_payload_fails_closed(path: Path) -> None:
    """The parser raises ParseError (nothing else) without taking long."""
    body = path.read_bytes().decode("utf-8", errors="replace")
    parse = PARSERS[path.name.split("__")[0]]
    started = time.perf_counter()
    with pytest.raises(ParseError):
        parse(body)
    assert time.perf_counter() - started < MAX_SECONDS
