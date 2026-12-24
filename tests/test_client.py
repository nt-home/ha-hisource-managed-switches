"""Tests for infrastructure.client against the switch emulator."""

from __future__ import annotations

import asyncio
import datetime
import ipaddress
import socket
import ssl
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    CertificateError,
    InvalidAuthError,
    MaxSessionsError,
    NotSentError,
    ParseError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    ConnectionSettings,
)
from custom_components.ha_hisource_managed_switches.infrastructure import client as mod
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)
from custom_components.ha_hisource_managed_switches.infrastructure.parser import (
    MAX_BODY_BYTES,
)

from .conftest import PASSWORD, SETTINGS
from .emulator import SwitchEmulator

pytestmark = pytest.mark.usefixtures("socket_enabled")

Factory = Callable[..., Awaitable[tuple[HiSourceClient, SwitchEmulator]]]


@pytest.fixture
async def make_client() -> AsyncIterator[Factory]:
    """Create clients bound to a fresh emulator on localhost."""
    servers: list[TestServer] = []
    sessions: list[aiohttp.ClientSession] = []

    async def factory(
        **settings: object,
    ) -> tuple[HiSourceClient, SwitchEmulator]:
        emulator = SwitchEmulator()
        server = TestServer(emulator.make_app(), host="127.0.0.1")
        await server.start_server()
        servers.append(server)
        session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        sessions.append(session)
        conf = replace(SETTINGS, host="127.0.0.1", port=server.port, **settings)  # type: ignore[arg-type]
        return HiSourceClient(session, conf), emulator

    yield factory
    for session in sessions:
        await session.close()
    for server in servers:
        await server.close()


async def test_lazy_login_then_request(make_client: Factory) -> None:
    """The first request logs in with a form POST and verifies the session."""
    client, emu = await make_client()
    assert emu.requests == []
    body = await client.request("/sys_portsetting.html")
    assert "all_info" in body
    # The login is verified with a gated .html page; the .xml pages are open.
    assert emu.paths() == [
        "/logon.cgi",
        "/sys_SystemInfoRpm.html",
        "/sys_portsetting.html",
    ]
    login = emu.calls("/logon.cgi")[0]
    assert login.method == "POST"
    assert login.form == {
        "username": "admin",
        "password": PASSWORD,
        "logon": "Login",
    }
    assert login.query == {}
    assert all(PASSWORD not in str(r.query) for r in emu.requests)
    await client.request("/mibState.xml")
    assert len(emu.calls("/logon.cgi")) == 1


async def test_params_are_sent_as_query(make_client: Factory) -> None:
    """Parameters are url encoded into the query string."""
    client, emu = await make_client()
    await client.request("/clear_mib_counter.cgi", {"port_bitmap": 8, "x": "a b"})
    assert emu.calls("/clear_mib_counter.cgi")[0].query == {
        "port_bitmap": "8",
        "x": "a b",
    }


async def test_wrong_password(make_client: Factory) -> None:
    """The stub after login means invalid credentials; nothing is cached."""
    client, emu = await make_client(password="wrong")
    with pytest.raises(InvalidAuthError):
        await client.request("/portCur.xml")
    with pytest.raises(InvalidAuthError):
        await client.request("/portCur.xml")
    assert len(emu.calls("/logon.cgi")) == 2


async def test_session_limit(make_client: Factory) -> None:
    """A login page with login_max raises MaxSessionsError."""
    client, emu = await make_client()
    emu.login_max = True
    with pytest.raises(MaxSessionsError):
        await client.request("/portCur.xml")
    assert emu.calls("/portCur.xml") == []


async def test_session_expiry_relogs_in_once(make_client: Factory) -> None:
    """A mid-session stub triggers one relogin and one retry."""
    client, emu = await make_client()
    await client.request("/sys_portsetting.html")
    emu.requests.clear()
    emu.expire_sessions()
    body = await client.request("/sys_portsetting.html")
    assert "all_info" in body
    assert emu.paths() == [
        "/sys_portsetting.html",
        "/logon.cgi",
        "/sys_SystemInfoRpm.html",
        "/sys_portsetting.html",
    ]
    assert emu.stub_count == 1


async def test_fresh_login_stub_raises_without_second_login(
    make_client: Factory,
) -> None:
    """A stub right after a fresh login never triggers another login attempt."""
    client, emu = await make_client()
    emu.stub_paths = {"/sys_portsetting.html"}
    with pytest.raises(InvalidAuthError):
        await client.request("/sys_portsetting.html")
    assert len(emu.calls("/sys_portsetting.html")) == 1
    assert len(emu.calls("/logon.cgi")) == 1


async def test_persistent_stub_raises_invalid_auth(make_client: Factory) -> None:
    """A stub after relogin raises InvalidAuthError and forgets the session."""
    client, emu = await make_client()
    await client.request("/sys_portsetting.html")
    emu.stub_paths = {"/sys_portsetting.html"}
    with pytest.raises(InvalidAuthError):
        await client.request("/sys_portsetting.html")
    assert len(emu.calls("/sys_portsetting.html")) == 3
    assert len(emu.calls("/logon.cgi")) == 2
    emu.stub_paths = set()
    assert "all_info" in await client.request("/sys_portsetting.html")
    assert len(emu.calls("/logon.cgi")) == 3


async def test_data_pages_are_open_without_a_session(make_client: Factory) -> None:
    """The .xml pages answer without a login, so they never prove a login."""
    client, emu = await make_client()
    assert (await client._fetch("/portCur.xml")).startswith("1,1,1,0,1,")  # noqa: SLF001
    assert emu.calls("/logon.cgi") == []


async def test_requests_are_serialised(make_client: Factory) -> None:
    """Concurrent callers never overlap on the wire."""
    client, emu = await make_client()
    results = await asyncio.gather(
        *(client.request("/portCur.xml") for _ in range(6)),
        *(client.request("/mibState.xml") for _ in range(6)),
    )
    assert len(results) == 12
    assert emu.max_concurrent == 1
    assert len(emu.calls("/logon.cgi")) == 1


async def test_timeout(make_client: Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    """A slow switch raises CannotConnectError and releases the lock."""
    monkeypatch.setattr(mod, "REQUEST_TIMEOUT_SECONDS", 0.1)
    client, emu = await make_client()
    emu.delay = 0.5
    with pytest.raises(CannotConnectError):
        await client.request("/portCur.xml")
    emu.delay = 0.0
    assert (await client.request("/portCur.xml")).startswith("1")


async def test_connection_refused(make_client: Factory) -> None:
    """A closed port raises CannotConnectError."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
    client = HiSourceClient(session, replace(SETTINGS, host="127.0.0.1", port=port))
    try:
        with pytest.raises(CannotConnectError):
            await client.request("/portCur.xml")
    finally:
        await session.close()


async def test_certificate_error_is_mapped() -> None:
    """TLS verification failures raise CertificateError."""
    cert_error = aiohttp.ClientConnectorCertificateError.__new__(
        aiohttp.ClientConnectorCertificateError
    )
    session = MagicMock()
    session.get = AsyncMock(side_effect=cert_error)
    session.post = AsyncMock(side_effect=cert_error)
    client = HiSourceClient(session, replace(SETTINGS, ssl=True))
    with pytest.raises(CertificateError):
        await client.request("/portCur.xml")


@pytest.mark.parametrize("fault", [OSError("boom"), TimeoutError()])
async def test_other_transport_errors_are_mapped(fault: Exception) -> None:
    """OS and timeout errors raise CannotConnectError."""
    session = MagicMock()
    session.post = AsyncMock(side_effect=fault)
    client = HiSourceClient(session, SETTINGS)
    with pytest.raises(CannotConnectError):
        await client.request("/portCur.xml")


@pytest.mark.parametrize(
    ("ssl", "host", "expected"),
    [
        (False, "192.0.2.1", "http://192.0.2.1:8080"),
        (True, "switch.example", "https://switch.example:8080"),
        (False, "2001:db8::1", "http://[2001:db8::1]:8080"),
    ],
)
def test_base_url(ssl: bool, host: str, expected: str) -> None:
    """The base URL carries scheme, bracketed IPv6 and port."""
    settings = ConnectionSettings(host, 8080, "u", "p", ssl, True)
    assert HiSourceClient(MagicMock(), settings)._base == expected  # noqa: SLF001


async def test_oversized_body_fails_closed(make_client: Factory) -> None:
    """A body beyond the limit raises ParseError after reading only the cap."""
    client, emu = await make_client()
    emu.overrides["/mibState.xml"] = b"1," * (MAX_BODY_BYTES)
    with pytest.raises(ParseError, match="oversized"):
        await client.request("/mibState.xml")


async def test_non_utf8_body_is_decoded_lossily(make_client: Factory) -> None:
    """Invalid bytes never raise; they become replacement characters."""
    client, emu = await make_client()
    emu.overrides["/mibState.xml"] = b"\xff\xfe1,2,"
    assert (await client.request("/mibState.xml")).endswith("1,2,")


async def test_redirect_is_treated_as_the_login_stub(make_client: Factory) -> None:
    """A 3xx answer is never followed; it counts as not logged in (one relogin)."""
    client, emu = await make_client()
    await client.request("/portCur.xml")
    emu.redirect_paths = {"/mibState.xml"}
    with pytest.raises(InvalidAuthError):
        await client.request("/mibState.xml")
    assert len(emu.calls("/mibState.xml")) == 2


async def test_close_logs_out(make_client: Factory) -> None:
    """Close sends logout once when logged in and closes the session."""
    client, emu = await make_client()
    await client.request("/portCur.xml")
    await client.close()
    assert len(emu.calls("/logout.cgi")) == 1
    assert emu.sessions == set()
    assert client._session.closed  # noqa: SLF001


async def test_close_without_login_skips_logout(make_client: Factory) -> None:
    """No session slot to release means no logout request."""
    client, emu = await make_client()
    await client.close()
    assert emu.requests == []
    assert client._session.closed  # noqa: SLF001


async def test_close_survives_unreachable_switch(make_client: Factory) -> None:
    """A failing logout is swallowed and the session is still closed."""
    client, _ = await make_client()
    await client.request("/portCur.xml")
    client._session.get = AsyncMock(side_effect=aiohttp.ClientError)  # type: ignore[method-assign]  # noqa: SLF001
    await client.close()
    assert client._logged_in is False  # noqa: SLF001


async def test_forget_session_forces_relogin(make_client: Factory) -> None:
    """After forget_session the next request logs in without a stub round trip."""
    client, emu = await make_client()
    await client.request("/portCur.xml")
    client.forget_session()
    await client.request("/portCur.xml")
    assert len(emu.calls("/logon.cgi")) == 2
    assert emu.stub_count == 0


async def test_close_detaches_a_shared_session(make_client: Factory) -> None:
    """Sessions owned by Home Assistant are detached, never closed."""
    client, _emu = await make_client()
    client._detach_on_close = True  # noqa: SLF001
    session = client._session  # noqa: SLF001
    await client.request("/portCur.xml")
    await client.close()
    assert session.closed


async def test_session_cookie_is_replayed_raw(make_client: Factory) -> None:
    """Values with ``/``, ``+`` and ``=`` are sent back unquoted, as a browser does."""
    client, emu = await make_client()
    emu.cookie_suffix = "/+=="
    body = await client.request("/sys_portsetting.html")
    assert "all_info" in body
    sent = [r.cookie for r in emu.requests if r.path == "/sys_portsetting.html"]
    assert sent
    assert all(cookie is not None and cookie.endswith("/+==") for cookie in sent)
    assert emu.stub_count == 0


async def test_cookie_is_forgotten_after_close(make_client: Factory) -> None:
    """Closing drops the stored session cookie."""
    client, _emu = await make_client()
    await client.request("/sys_portsetting.html")
    assert client._cookie is not None  # noqa: SLF001
    await client.close()
    assert client._cookie is None  # noqa: SLF001


async def test_chunked_answer_is_read_completely(make_client: Factory) -> None:
    """A body that arrives in many small chunks is never truncated."""
    client, emu = await make_client()
    emu.chunked_paths = {"/sys_portsetting.html", "/sys_SystemInfoRpm.html"}
    assert await client.request("/sys_portsetting.html") == emu.port_settings()
    assert await client.request("/sys_SystemInfoRpm.html") == emu.system_info()


def _self_signed(tmp_path: Path) -> tuple[ssl.SSLContext, ssl.SSLContext]:
    """Return (server, client) contexts for a self-signed 127.0.0.1 certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert_path, key_path)
    client_ctx = ssl.create_default_context(cafile=str(cert_path))
    return server_ctx, client_ctx


async def test_https_endpoint_full_flow(tmp_path: Path) -> None:
    """The client logs in and reads over TLS, trusting only the given CA."""
    server_ctx, client_ctx = _self_signed(tmp_path)
    emulator = SwitchEmulator()
    runner = web.AppRunner(emulator.make_app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_ctx)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]  # noqa: SLF001
    conf = replace(SETTINGS, host="127.0.0.1", port=port, ssl=True)
    try:
        trusted = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=client_ctx),
            cookie_jar=aiohttp.DummyCookieJar(),
        )
        client = HiSourceClient(trusted, conf)
        assert (await client.request("/sys_SystemInfoRpm.html")).strip()
        await client.close()
        # Without the CA the certificate is refused and reported as such.
        untrusted = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        with pytest.raises(CertificateError):
            await HiSourceClient(untrusted, conf).request("/sys_SystemInfoRpm.html")
        await untrusted.close()
        # Verification off (the verify_ssl=False setting) accepts it.
        lax = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=False),
            cookie_jar=aiohttp.DummyCookieJar(),
        )
        lax_client = HiSourceClient(lax, replace(conf, verify_ssl=False))
        assert (await lax_client.request("/sys_SystemInfoRpm.html")).strip()
        await lax_client.close()
    finally:
        await runner.cleanup()


@pytest.mark.parametrize("status", [401, 404, 500, 502, 503, 504])
async def test_http_error_status_is_a_connection_problem(status: int) -> None:
    """A proxy 502 on the login must not be reported as wrong credentials."""

    async def broken(_: web.Request) -> web.Response:
        return web.Response(status=status, text="<h1>Bad Gateway</h1>")

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", broken)
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
    try:
        client = HiSourceClient(
            session, replace(SETTINGS, host="127.0.0.1", port=server.port)
        )
        with pytest.raises(CannotConnectError):
            await client.request("/sys_portsetting.html")
    finally:
        await session.close()
        await server.close()


async def test_foreign_redirect_is_a_connection_problem(make_client: Factory) -> None:
    """A redirect that is not the login page never reads as bad credentials."""
    client, emu = await make_client()
    await client.request("/portCur.xml")
    emu.redirect_paths = {"/mibState.xml"}
    emu.redirect_target = "https://elsewhere.example/"
    with pytest.raises(CannotConnectError, match="HTTP 302"):
        await client.request("/mibState.xml")
    assert len(emu.calls("/mibState.xml")) == 1


async def test_close_logs_out_after_a_half_finished_login(
    make_client: Factory,
) -> None:
    """A login whose follow-up check failed still releases its session slot."""
    client, emu = await make_client()
    real = client._fetch  # noqa: SLF001

    async def flaky(path: str, params: object = None, data: object = None) -> str:
        if path == mod.PATH_PROTECTED and data is None:
            raise CannotConnectError
        return await real(path, params, data)  # type: ignore[arg-type]

    client._fetch = flaky  # type: ignore[method-assign]  # noqa: SLF001
    with pytest.raises(CannotConnectError):
        await client.request("/portCur.xml")
    assert len(emu.sessions) == 1
    client._fetch = real  # type: ignore[method-assign]  # noqa: SLF001
    await client.close()
    assert len(emu.calls("/logout.cgi")) == 1
    assert emu.sessions == set()


async def test_oversized_multibyte_body_fails_closed(make_client: Factory) -> None:
    """The limit counts bytes: a truncated multi-byte body is never parsed."""
    client, emu = await make_client()
    emu.overrides["/mibState.xml"] = "é".encode() * MAX_BODY_BYTES
    with pytest.raises(ParseError, match="oversized"):
        await client.request("/mibState.xml")


async def test_request_after_close_is_a_connection_error(make_client: Factory) -> None:
    """A request queued behind close() never leaks aiohttp's RuntimeError."""
    client, emu = await make_client()
    await client.request("/portCur.xml")
    pending = asyncio.ensure_future(client.request("/mibState.xml"))
    await client.close()
    with pytest.raises(CannotConnectError):
        await pending
    with pytest.raises(CannotConnectError):
        await client.request("/portCur.xml")
    await client.close()
    assert len(emu.calls("/logout.cgi")) == 1


async def test_half_finished_logins_never_pile_up_sessions(
    make_client: Factory,
) -> None:
    """Each new login first frees the slot of a login whose check failed."""
    client, emu = await make_client()
    real = client._fetch  # noqa: SLF001

    async def flaky(path: str, params: object = None, data: object = None) -> str:
        if path == mod.PATH_PROTECTED and data is None:
            raise CannotConnectError
        return await real(path, params, data)  # type: ignore[arg-type]

    client._fetch = flaky  # type: ignore[method-assign]  # noqa: SLF001
    for _ in range(3):
        with pytest.raises(CannotConnectError):
            await client.request("/portCur.xml")
    client._fetch = real  # type: ignore[method-assign]  # noqa: SLF001
    await client.request("/portCur.xml")
    assert len(emu.sessions) == 1
    await client.close()
    assert emu.sessions == set()


async def test_dropped_command_is_sent_only_once(make_client: Factory) -> None:
    """aiohttp repeats a GET after a dropped connection; a command must not be."""
    client, emu = await make_client()
    await client.request("/sys_portsetting.html")
    emu.drop_paths.add("/clear_mib_counter.cgi")
    with pytest.raises(CannotConnectError) as caught:
        await client.request("/clear_mib_counter.cgi")
    assert not isinstance(caught.value, NotSentError)
    assert len(emu.calls("/clear_mib_counter.cgi")) == 1


@pytest.mark.security
async def test_connection_errors_never_carry_the_address(make_client: Factory) -> None:
    """A debug traceback prints message, cause and context; none names the host."""
    client, emu = await make_client()
    await client.request("/sys_portsetting.html")
    emu.drop_paths.add("/clear_mib_counter.cgi")
    with pytest.raises(CannotConnectError) as dropped:
        await client.request("/clear_mib_counter.cgi")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    async with aiohttp.ClientSession() as session:
        settings = replace(SETTINGS, host="127.0.0.1", port=port)
        with pytest.raises(NotSentError) as refused:
            await HiSourceClient(session, settings).request("/sys_portsetting.html")
    for error in (dropped.value, refused.value):
        assert "127.0.0.1" not in "".join(traceback.format_exception(error))


@pytest.mark.security
@pytest.mark.parametrize("bad", ["a\x01b", "caf\u00e9"])
async def test_unusable_cookie_fails_closed_and_the_client_closes(
    make_client: Factory, bad: str
) -> None:
    """A cookie that no request header may carry is a parse error, not a crash."""
    client, _ = await make_client()
    response = MagicMock()
    response.headers.getall.return_value = [f"Cookies={bad}; path=/"]
    with pytest.raises(ParseError, match="cookie"):
        mod._session_cookie(response)  # noqa: SLF001
    await client.close()
    assert client._session.closed  # noqa: SLF001


async def test_session_is_closed_even_when_the_logout_crashes(
    make_client: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the logout raises, the connection pool is released."""
    client, _ = await make_client()
    await client.request("/sys_portsetting.html")
    monkeypatch.setattr(client, "_logout_locked", AsyncMock(side_effect=ValueError))
    with pytest.raises(ValueError):  # noqa: PT011
        await client.close()
    assert client._session.closed  # noqa: SLF001


async def test_failed_session_check_stops_the_request(make_client: Factory) -> None:
    """The request that needed the login is never sent when the check raises."""
    client, emu = await make_client()
    client.set_session_check(MagicMock(side_effect=ParseError("mac")))
    with pytest.raises(ParseError):
        await client.request("/clear_mib_counter.cgi")
    assert emu.calls("/clear_mib_counter.cgi") == []
