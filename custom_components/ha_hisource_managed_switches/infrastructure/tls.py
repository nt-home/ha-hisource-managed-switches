"""Read and compare TLS certificate fingerprints (trust on first use pinning)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import ssl

from ..domain.errors import CannotConnectError

FETCH_TIMEOUT_SECONDS = 5
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")


def fingerprint_of(der: bytes) -> str:
    """Return the lowercase SHA-256 hex digest of a DER encoded certificate."""
    return hashlib.sha256(der).hexdigest()


def is_fingerprint(value: object) -> bool:
    """Return True when the value is a lowercase SHA-256 hex digest."""
    return isinstance(value, str) and FINGERPRINT_RE.match(value) is not None


def _fetch_context() -> ssl.SSLContext:
    """Return a context that accepts any certificate, for reading it only.

    Nothing is ever sent over this connection, so no secret is exposed; the
    certificate is verified by the pin on every later request.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # noqa: S504  # pylint: disable=no-member
    return context


# Built once at import, which Home Assistant runs in its import executor, so no
# SSL context is ever created on the event loop. It is only read afterwards.
_FETCH_CONTEXT = _fetch_context()


async def async_fetch_fingerprint(host: str, port: int) -> str:
    """Connect once and return the fingerprint of the certificate presented.

    Raises:
        CannotConnectError: The host did not answer with a TLS certificate.
    """
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SECONDS):
            _reader, writer = await asyncio.open_connection(
                host, port, ssl=_FETCH_CONTEXT
            )
    except (TimeoutError, OSError, ssl.SSLError) as exc:
        # "from None": the cause names the address, which must never reach a log.
        raise CannotConnectError(type(exc).__name__) from None
    try:
        ssl_object = writer.get_extra_info("ssl_object")
        der = ssl_object.getpeercert(binary_form=True) if ssl_object else None
    finally:
        writer.close()
        with contextlib.suppress(OSError, ssl.SSLError, TimeoutError):
            async with asyncio.timeout(FETCH_TIMEOUT_SECONDS):
                await writer.wait_closed()
    if not der:
        raise CannotConnectError("the host presented no certificate")
    return fingerprint_of(der)
