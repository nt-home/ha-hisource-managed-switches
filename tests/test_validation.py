"""Tests for domain.validation."""

from __future__ import annotations

import pytest

from custom_components.ha_hisource_managed_switches.domain.errors import (
    InvalidHostError,
    InvalidInputError,
)
from custom_components.ha_hisource_managed_switches.domain.validation import (
    parse_endpoint,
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


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("sw.example.org", ("sw.example.org", None, None)),
        ("https://sw.example.org", ("sw.example.org", None, True)),
        ("HTTPS://sw.example.org/", ("sw.example.org", None, True)),
        ("https://sw.example.org:8443/x/y", ("sw.example.org", 8443, True)),
        ("http://10.0.0.5:8080", ("10.0.0.5", 8080, False)),
        ("https://[2001:db8::1]:444", ("2001:db8::1", 444, True)),
    ],
)
def test_parse_endpoint(
    raw: str, expected: tuple[str, int | None, bool | None]
) -> None:
    result = parse_endpoint(raw)
    assert (result.host, result.port, result.ssl) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "ftp://sw.example.org",
        "https://",
        "https://user:pw@sw.example.org",
        "https://sw.example.org?x=1",
        "https://sw.example.org#frag",
        "https://sw.example.org:0",
        "https://sw.example.org:99999",
        "https://[::1",
    ],
)
def test_parse_endpoint_rejects(raw: str) -> None:
    with pytest.raises(InvalidHostError):
        parse_endpoint(raw)
