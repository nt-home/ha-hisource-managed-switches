"""HTTP client for one HiSource S21 switch (serialised, cookie based)."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import aiohttp

from ..domain.errors import (
    CannotConnectError,
    CertificateError,
    CertificateMismatchError,
    InvalidAuthError,
    MaxSessionsError,
    NotSentError,
    ParseError,
)
from .parser import MAX_BODY_BYTES, check_size, is_login_stub

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ..domain.models import ConnectionSettings

REQUEST_TIMEOUT_SECONDS = 10
HTTP_ERROR_STATUS = 400
PATH_LOGIN = "/logon.cgi"
PATH_LOGOUT = "/logout.cgi"
# The switch changes its state through GET requests to these paths.
ACTION_SUFFIX = ".cgi"
# Only the .html pages are gated; /portCur.xml and /mibState.xml answer without a
# session on the reference unit, so they can never prove a login succeeded.
PATH_PROTECTED = "/sys_SystemInfoRpm.html"
LOGIN_MAX_MARKER = "login_max"
COOKIE_NAME = "Cookies"
LOGIN_PAGE = "index.html"
REDIRECT_STUB = f"redirect to {LOGIN_PAGE}"


async def _read_body(response: aiohttp.ClientResponse) -> bytes:
    """Read the whole body; fail closed once it exceeds the size limit.

    ``content.read(n)`` returns only the bytes buffered so far, which truncated
    chunked answers from the switch, so the stream is read until its end. The
    limit counts bytes: a truncated body is never returned, because its decoded
    text (multi-byte characters) could still fit the character limit.

    Raises:
        ParseError: The body is larger than ``MAX_BODY_BYTES``.
    """
    buffer = bytearray()
    async for chunk in response.content.iter_any():
        buffer += chunk
        if len(buffer) > MAX_BODY_BYTES:
            raise ParseError("oversized")
    return bytes(buffer)


def _session_cookie(response: aiohttp.ClientResponse) -> str | None:
    """Return the raw ``Cookies=<value>`` pair of a Set-Cookie header, if any.

    Raises:
        ParseError: The value holds characters that no request header may carry.
    """
    for header in response.headers.getall("Set-Cookie", []):
        pair = header.split(";", 1)[0].strip()
        if pair.startswith(f"{COOKIE_NAME}="):
            if not (pair.isascii() and pair.isprintable()):
                raise ParseError("cookie")
            return pair
    return None


class _SendOnce:
    """Client middleware that stops aiohttp from repeating a dropped request.

    aiohttp sends a GET again when the connection drops, and the switch drops it
    while it reboots, so one command would arrive twice. Use one per request.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self._sent = False

    async def __call__(
        self, request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
    ) -> aiohttp.ClientResponse:
        """Pass the first attempt on and refuse any other."""
        if self._sent:
            raise aiohttp.ServerDisconnectedError
        self._sent = True
        return await handler(request)


class HiSourceClient:
    """Talk to one switch: one request at a time, lazy login, one retry."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        settings: ConnectionSettings,
        *,
        detach_on_close: bool = False,
    ) -> None:
        """Bind the client to a dedicated session and the settings.

        Sessions created by Home Assistant share a connector and must be detached,
        not closed; ``detach_on_close`` selects that behaviour.
        """
        self._detach_on_close = detach_on_close
        scheme = "https" if settings.ssl else "http"
        host = f"[{settings.host}]" if ":" in settings.host else settings.host
        self._base = f"{scheme}://{host}:{settings.port}"
        self._session = session
        # Pin the certificate only for an unverified HTTPS endpoint; a verified
        # certificate chain replaces the pin. ``ssl=True`` keeps the session setting.
        self._pin = (
            aiohttp.Fingerprint(bytes.fromhex(settings.fingerprint))
            if settings.ssl and not settings.verify_ssl and settings.fingerprint
            else None
        )
        self._username = settings.username
        self._password = settings.password
        self._lock = asyncio.Lock()
        # Set by close(): the session is gone, so later requests fail as a lost
        # connection instead of aiohttp's untranslated RuntimeError.
        self._closed = False
        self._logged_in = False
        # The raw ``Cookies=<value>`` pair from the login response. It is replayed
        # byte for byte: aiohttp's cookie jar re-quotes values that contain
        # characters such as ``/``, ``+``, ``=`` or spaces, which the switch rejects.
        self._cookie: str | None = None
        self._session_check: Callable[[str], None] | None = None

    def set_session_check(self, check: Callable[[str], None]) -> None:
        """Run ``check`` on the System Info page of every new session.

        Another switch may answer at the address once a session is lost. A check
        that raises stops the request that needed the login before it is sent.
        """
        self._session_check = check

    async def _fetch(
        self,
        path: str,
        params: Mapping[str, int | str] | None = None,
        data: Mapping[str, str] | None = None,
    ) -> str:
        url = self._base + path
        if params:
            url = f"{url}?{urlencode(params)}"
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                headers = {"Cookie": self._cookie} if self._cookie else None
                if data is None:
                    response = await self._session.get(
                        url,
                        headers=headers,
                        allow_redirects=False,
                        ssl=self._pin or True,
                        middlewares=(
                            (_SendOnce(),) if path.endswith(ACTION_SUFFIX) else None
                        ),
                    )
                else:
                    response = await self._session.post(
                        url,
                        data=data,
                        headers=headers,
                        allow_redirects=False,
                        ssl=self._pin or True,
                    )
                async with response:
                    if data is not None:
                        self._cookie = _session_cookie(response) or self._cookie
                    if 300 <= response.status < HTTP_ERROR_STATUS:  # noqa: PLR2004
                        # The switch redirects to the login page when not signed in.
                        # Any other redirect (for example a proxy sending HTTP to
                        # HTTPS) says nothing about the credentials.
                        if LOGIN_PAGE in response.headers.get("Location", ""):
                            return REDIRECT_STUB
                        raise CannotConnectError(f"HTTP {response.status}")
                    if response.status >= HTTP_ERROR_STATUS:
                        # A reverse proxy answers 502/503/504 when the switch sends
                        # something it rejects; that is a connection problem, never
                        # proof that the credentials are wrong.
                        raise CannotConnectError(f"HTTP {response.status}")
                    raw = await _read_body(response)
        except aiohttp.ServerFingerprintMismatch:
            # No message and no cause: the aiohttp error holds both fingerprints
            # and the address, which must never reach a log.
            raise CertificateMismatchError from None
        except aiohttp.ClientConnectorCertificateError:
            raise CertificateError from None
        except aiohttp.ClientConnectorError as exc:
            raise NotSentError(type(exc).__name__) from None
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            # "from None" here too: the cause names the address of the switch.
            raise CannotConnectError(type(exc).__name__) from None
        body = raw.decode("utf-8", errors="replace")
        check_size(body)
        return body

    async def _logout_locked(self) -> None:
        """Free the session slot on the switch, as far as it still answers."""
        with contextlib.suppress(
            CannotConnectError, CertificateError, CertificateMismatchError
        ):
            await self._fetch(PATH_LOGOUT)

    async def _login_locked(self) -> None:
        if self._cookie and not self._logged_in:
            # An earlier login worked but its follow-up check failed: its session
            # still holds one of the few slots of the switch.
            await self._logout_locked()
        self._logged_in = False
        self._cookie = None
        body = await self._fetch(
            PATH_LOGIN,
            data={
                "username": self._username,
                "password": self._password,
                "logon": "Login",
            },
        )
        if LOGIN_MAX_MARKER in body:
            raise MaxSessionsError
        page = await self._fetch(PATH_PROTECTED)
        if is_login_stub(page):
            raise InvalidAuthError
        if self._session_check is not None:
            self._session_check(page)
        self._logged_in = True

    async def request(
        self,
        path: str,
        params: Mapping[str, int | str] | None = None,
        *,
        once: bool = False,
    ) -> str:
        """GET a protected resource; log in lazily and retry once on the stub.

        ``once`` is for actions that must never be repeated (reboot): the request
        is sent a single time and a login stub in the answer is returned as it is,
        because such an action may end the session itself.

        Raises:
            NotSentError: The client was closed or could not connect.
            CannotConnectError: The switch did not answer.
        """
        async with self._lock:
            if self._closed:
                raise NotSentError("client closed")
            fresh_login = not self._logged_in
            if fresh_login:
                await self._login_locked()
            body = await self._fetch(path, params)
            if once:
                if is_login_stub(body):
                    self._logged_in = False
                return body
            if is_login_stub(body):
                if fresh_login:
                    # Logged in moments ago: a second login cannot help.
                    self._logged_in = False
                    raise InvalidAuthError
                await self._login_locked()
                body = await self._fetch(path, params)
                if is_login_stub(body):
                    self._logged_in = False
                    raise InvalidAuthError
            return body

    async def close(self) -> None:
        """Log out when logged in and close the session."""
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                # A login whose follow-up check failed still holds a session slot.
                if self._logged_in or self._cookie:
                    await self._logout_locked()
            finally:
                self.forget_session()
                if self._detach_on_close:
                    self._session.detach()
                else:
                    await self._session.close()

    def forget_session(self) -> None:
        """Mark the session as lost, for example after a reboot."""
        self._logged_in = False
        self._cookie = None
