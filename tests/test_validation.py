"""Tests for domain.validation."""

from __future__ import annotations

import pytest

from custom_components.ha_hisource_smart_switches.domain.errors import (
    InvalidHostError,
    InvalidInputError,
)
from custom_components.ha_hisource_smart_switches.domain.validation import (
    validate_credential,
    validate_host,
    validate_port,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("192.0.2.21", "192.0.2.21"),
        ("  192.0.2.21 ", "192.0.2.21"),
        ("2001:db8::1", "2001:db8::1"),
        ("switch.example.invalid", "switch.example.invalid"),
        ("Switch-1", "Switch-1"),
        ("a" * 63 + ".example", "a" * 63 + ".example"),
    ],
)
def test_validate_host_accepts(raw: str, expected: str) -> None:
    """Valid addresses and host names are returned cleaned."""
    assert validate_host(raw) == expected


@pytest.mark.parametrize("raw", ["", "   "])
def test_validate_host_rejects_empty(raw: str) -> None:
    """Empty input is rejected."""
    with pytest.raises(InvalidHostError, match="empty"):
        validate_host(raw)


@pytest.mark.parametrize(
    "raw",
    [
        "localhost",
        "LOCALHOST.",
        "foo.localhost",
        "bad_host",
        "-bad.example",
        "bad-.example",
        "a" * 64 + ".example",
        "http://switch",
        "switch/path",
        "switch:80",
        "1.2.3",
        "0x7f.1",
        "10",
        "0x7f000001",
        "a b",
        "a" * 254,
    ],
)
def test_validate_host_rejects_format(raw: str) -> None:
    """Malformed names, localhost and numeric look-alikes are rejected."""
    with pytest.raises(InvalidHostError, match="format"):
        validate_host(raw)


@pytest.mark.parametrize(
    "raw",
    ["127.0.0.1", "::1", "0.0.0.0", "224.0.0.1", "169.254.1.1", "240.0.0.1", "fe80::1"],
)
def test_validate_host_rejects_forbidden_addresses(raw: str) -> None:
    """Loopback, unspecified, multicast, link-local and reserved are rejected."""
    with pytest.raises(InvalidHostError, match="forbidden"):
        validate_host(raw)


@pytest.mark.parametrize("value", [1, 80, 443, 65535])
def test_validate_port_accepts(value: int) -> None:
    """Ports in range are returned unchanged."""
    assert validate_port(value) == value


@pytest.mark.parametrize("value", [0, -1, 65536, True])
def test_validate_port_rejects(value: int) -> None:
    """Out of range ports and booleans are rejected."""
    with pytest.raises(InvalidInputError, match="port"):
        validate_port(value)


@pytest.mark.parametrize("value", ["a", "admin", "x" * 16])
def test_validate_credential_accepts(value: str) -> None:
    """One to sixteen characters are accepted."""
    assert validate_credential(value, "password") == value


@pytest.mark.parametrize("value", ["", "x" * 17])
def test_validate_credential_rejects(value: str) -> None:
    """Empty and over-long values are rejected, naming the field only."""
    with pytest.raises(InvalidInputError) as info:
        validate_credential(value, "username")
    assert info.value.args == ("username",)
