"""Validation of user supplied connection values."""

from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from .errors import InvalidHostError, InvalidInputError

MAX_CREDENTIAL_LENGTH = 16
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)
_NUMERIC_LABEL_RE = re.compile(r"^(0[xX][0-9A-Fa-f]*|[0-9]+)$")


@dataclass(frozen=True)
class Endpoint:
    """A host as typed by the user, with the scheme and port a URL carried."""

    host: str
    port: int | None = None
    ssl: bool | None = None


def parse_endpoint(raw: str) -> Endpoint:
    """Split a bare host or an ``http(s)://host[:port][/path]`` URL.

    Raises:
        InvalidHostError: The value is not a plain host or a clean http(s) URL.
    """
    text = raw.strip()
    if "://" not in text:
        return Endpoint(text)
    try:
        parts = urlsplit(text)
        scheme = parts.scheme.lower()
        port = parts.port
        host = parts.hostname
    except ValueError:
        raise InvalidHostError("format") from None
    has_extras = bool(parts.query or parts.fragment or port == 0)
    has_userinfo = parts.username is not None or parts.password is not None
    if scheme not in ("http", "https") or not host or has_extras or has_userinfo:
        raise InvalidHostError("format")
    return Endpoint(host, port, scheme == "https")


def validate_host(raw: str) -> str:
    """Return a clean host name or address.

    Raises:
        InvalidHostError: The value is empty, malformed, loopback or link-local.
    """
    host = raw.strip()
    if not host:
        raise InvalidHostError("empty")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        lowered = host.lower().rstrip(".")
        if (
            not _HOSTNAME_RE.match(host)
            or lowered == "localhost"
            or lowered.endswith(".localhost")
            or _NUMERIC_LABEL_RE.match(lowered.rsplit(".", 1)[-1])
        ):
            raise InvalidHostError("format") from None
        return host
    if (
        address.is_loopback
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or address.is_reserved
    ):
        raise InvalidHostError("forbidden")
    return str(address)


def validate_port(value: int) -> int:
    """Return the port when it is within 1..65535."""
    if isinstance(value, bool) or not 1 <= value <= 65535:  # noqa: PLR2004
        raise InvalidInputError("port")
    return value


def validate_credential(value: str, field_name: str) -> str:
    """Return the value when it fits the switch limit of 16 characters."""
    if not 0 < len(value) <= MAX_CREDENTIAL_LENGTH:
        raise InvalidInputError(field_name)
    return value
