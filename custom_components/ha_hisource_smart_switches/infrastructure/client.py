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
    InvalidAuthError,
    MaxSessionsError,
)
from .parser import MAX_BODY_BYTES, check_size, is_login_stub

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ..domain.models import ConnectionSettings

REQUEST_TIMEOUT_SECONDS = 10
PATH_LOGIN = "/logon.cgi"
PATH_LOGOUT = "/logout.cgi"
PATH_PROTECTED = "/portCur.xml"
LOGIN_MAX_MARKER = "login_max"
REDIRECT_STUB = "redirect to index.html"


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
        self._username = settings.username
        self._password = settings.password
        self._lock = asyncio.Lock()
        self._logged_in = False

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
                if data is None:
                    response = await self._session.get(url, allow_redirects=False)
                else:
                    response = await self._session.post(
                        url, data=data, allow_redirects=False
                    )
                async with response:
                    if 300 <= response.status < 400:  # noqa: PLR2004
                        # The switch redirects to the login page when not signed in.
                        return REDIRECT_STUB
                    raw = await response.content.read(MAX_BODY_BYTES + 1)
        except aiohttp.ClientConnectorCertificateError as exc:
            raise CertificateError from exc
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            raise CannotConnectError from exc
        body = raw.decode("utf-8", errors="replace")
        check_size(body)
        return body

    async def _login_locked(self) -> None:
        self._logged_in = False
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
        if is_login_stub(await self._fetch(PATH_PROTECTED)):
            raise InvalidAuthError
        self._logged_in = True

    async def request(
        self, path: str, params: Mapping[str, int | str] | None = None
    ) -> str:
        """GET a protected resource; log in lazily and retry once on the stub."""
        async with self._lock:
            if not self._logged_in:
                await self._login_locked()
            body = await self._fetch(path, params)
            if is_login_stub(body):
                await self._login_locked()
                body = await self._fetch(path, params)
                if is_login_stub(body):
                    self._logged_in = False
                    raise InvalidAuthError
            return body

    async def close(self) -> None:
        """Log out when logged in and close the session."""
        async with self._lock:
            if self._logged_in:
                with contextlib.suppress(CannotConnectError, CertificateError):
                    await self._fetch(PATH_LOGOUT)
                self._logged_in = False
            if self._detach_on_close:
                self._session.detach()
            else:
                await self._session.close()

    def forget_session(self) -> None:
        """Mark the session as lost, for example after a reboot."""
        self._logged_in = False
