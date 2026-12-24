"""Certificate pinning: fingerprint reading, enforcement, flows and repair issues."""

from __future__ import annotations

import json
import ssl
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    async_decrypt_settings,
    async_encrypt_settings,
)
from custom_components.ha_hisource_managed_switches.application.issues import (
    sync_certificate_issue,
)
from custom_components.ha_hisource_managed_switches.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    ISSUE_CERT_VERIFICATION_DISABLED,
    ISSUE_CERTIFICATE_CHANGED,
)
from custom_components.ha_hisource_managed_switches.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
    CertificateMismatchError,
    SecretUnavailableError,
)
from custom_components.ha_hisource_managed_switches.infrastructure import tls
from custom_components.ha_hisource_managed_switches.infrastructure.client import (
    HiSourceClient,
)
from tests.conftest import HOST, MAC, PASSWORD, PKG, SETTINGS

from .emulator import SwitchEmulator
from .test_client import _self_signed

FP = "ab" * 32
OTHER_FP = "cd" * 32
SSL_SETTINGS = replace(SETTINGS, ssl=True, verify_ssl=False)
USER_INPUT = {
    "host": HOST,
    "username": "admin",
    "password": PASSWORD,
    "ssl": True,
    "verify_ssl": False,
    "pin_certificate": True,
}


# --- fingerprint reading -----------------------------------------------------


def test_fingerprint_of_known_vector() -> None:
    assert (
        tls.fingerprint_of(b"abc")
        == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        (FP, True),
        ("AB" * 32, False),
        ("ab" * 31, False),
        ("zz" * 32, False),
        (7, False),
    ],
)
def test_is_fingerprint(value: object, valid: bool) -> None:
    assert tls.is_fingerprint(value) is valid


@pytest.fixture
async def tls_server(tmp_path: Path):  # type: ignore[no-untyped-def]
    """An HTTPS switch emulator with a self-signed certificate."""
    server_ctx, _ = _self_signed(tmp_path)
    emulator = SwitchEmulator()
    runner = web.AppRunner(emulator.make_app())
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_ctx)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]  # noqa: SLF001
    der = ssl.PEM_cert_to_DER_cert((tmp_path / "cert.pem").read_text())
    yield emulator, port, tls.fingerprint_of(der)
    await runner.cleanup()


@pytest.mark.usefixtures("socket_enabled")
async def test_fetch_returns_the_presented_certificate(tls_server) -> None:  # type: ignore[no-untyped-def]
    _emulator, port, expected = tls_server
    assert await tls.async_fetch_fingerprint("127.0.0.1", port) == expected


@pytest.mark.usefixtures("socket_enabled")
async def test_fetch_sends_nothing(tls_server) -> None:  # type: ignore[no-untyped-def]
    """Only the handshake happens: no request, so no secret, reaches the switch."""
    emulator, port, _ = tls_server
    await tls.async_fetch_fingerprint("127.0.0.1", port)
    assert emulator.requests == []


@pytest.mark.usefixtures("socket_enabled")
async def test_fetch_plain_http_port_fails() -> None:
    async def handler(_: web.Request) -> web.Response:
        return web.Response(text="plain")

    app = web.Application()
    app.router.add_get("/", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]  # noqa: SLF001
    try:
        with pytest.raises(CannotConnectError):
            await tls.async_fetch_fingerprint("127.0.0.1", port)
    finally:
        await runner.cleanup()


@pytest.mark.usefixtures("socket_enabled")
async def test_fetch_closed_port_fails() -> None:
    with pytest.raises(CannotConnectError):
        await tls.async_fetch_fingerprint("127.0.0.1", 1)


async def test_fetch_timeout_is_a_connection_error() -> None:
    with (
        patch.object(tls.asyncio, "open_connection", side_effect=TimeoutError),
        pytest.raises(CannotConnectError),
    ):
        await tls.async_fetch_fingerprint("192.0.2.1", 443)


@pytest.mark.parametrize(
    "ssl_object", [None, MagicMock(**{"getpeercert.return_value": None})]
)
async def test_fetch_without_certificate_fails(ssl_object: object) -> None:
    writer = MagicMock()
    writer.get_extra_info.return_value = ssl_object
    writer.wait_closed = AsyncMock(side_effect=OSError)
    with (
        patch.object(
            tls.asyncio, "open_connection", AsyncMock(return_value=(None, writer))
        ),
        pytest.raises(CannotConnectError),
    ):
        await tls.async_fetch_fingerprint("192.0.2.1", 443)
    writer.close.assert_called_once()


def test_fetch_context_floor_is_tls12() -> None:
    assert tls._fetch_context().minimum_version >= ssl.TLSVersion.TLSv1_2  # noqa: SLF001


# --- enforcement in the client -----------------------------------------------


async def _client(
    port: int, fingerprint: str | None, **extra: object
) -> tuple[HiSourceClient, aiohttp.ClientSession]:
    session = aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(ssl=False),
        cookie_jar=aiohttp.DummyCookieJar(),
    )
    conf = replace(
        SSL_SETTINGS,
        host="127.0.0.1",
        port=port,
        fingerprint=fingerprint,
        **extra,  # type: ignore[arg-type]
    )
    return HiSourceClient(session, conf), session


@pytest.mark.usefixtures("socket_enabled")
async def test_client_accepts_the_pinned_certificate(tls_server) -> None:  # type: ignore[no-untyped-def]
    emulator, port, expected = tls_server
    client, session = await _client(port, expected)
    try:
        assert (await client.request("/sys_SystemInfoRpm.html")).strip()
        assert emulator.calls("/logon.cgi")
    finally:
        await client.close()
        await session.close()


@pytest.mark.usefixtures("socket_enabled")
async def test_client_refuses_another_certificate_before_the_login(
    tls_server,  # type: ignore[no-untyped-def]
) -> None:
    emulator, port, _ = tls_server
    client, session = await _client(port, OTHER_FP)
    try:
        with pytest.raises(CertificateMismatchError) as caught:
            await client.request("/sys_SystemInfoRpm.html")
        # The password never left: the request was dropped during the handshake.
        assert emulator.requests == []
        assert caught.value.__cause__ is None
        assert OTHER_FP not in repr(caught.value) + str(caught.value)
        assert "127.0.0.1" not in repr(caught.value) + str(caught.value)
    finally:
        await client.close()
        await session.close()


@pytest.mark.usefixtures("socket_enabled")
async def test_client_close_survives_a_mismatch(tls_server) -> None:  # type: ignore[no-untyped-def]
    _emulator, port, expected = tls_server
    client, session = await _client(port, expected)
    await client.request("/sys_SystemInfoRpm.html")
    client._pin = aiohttp.Fingerprint(bytes.fromhex(OTHER_FP))  # noqa: SLF001
    await client.close()  # logout hits the mismatch and is swallowed
    await session.close()


@pytest.mark.parametrize(
    ("ssl_on", "verify", "pinned"),
    [
        (True, True, False),
        (False, False, False),
        (False, True, False),
        (True, False, True),
    ],
)
async def test_pin_applies_only_to_unverified_https(
    ssl_on: bool, verify: bool, pinned: bool
) -> None:
    session = aiohttp.ClientSession()
    client = HiSourceClient(
        session, replace(SETTINGS, ssl=ssl_on, verify_ssl=verify, fingerprint=FP)
    )
    assert (client._pin is not None) is pinned  # noqa: SLF001
    await session.close()


# --- stored settings ---------------------------------------------------------


async def test_pin_is_stored_plain_and_secrets_stay_encrypted(
    hass: HomeAssistant,
) -> None:
    data = await async_encrypt_settings(hass, replace(SSL_SETTINGS, fingerprint=FP))
    assert data["pinned_fingerprint"] == FP
    assert all(data[k].startswith("enc:v1:") for k in ("host", "port", "password"))
    assert (await async_decrypt_settings(hass, data)).fingerprint == FP
    cleared = await async_encrypt_settings(hass, SSL_SETTINGS)
    assert cleared["pinned_fingerprint"] is None
    assert (await async_decrypt_settings(hass, cleared)).fingerprint is None


async def test_legacy_entry_without_pin_key_has_no_pin(hass: HomeAssistant) -> None:
    data = await async_encrypt_settings(hass, SSL_SETTINGS)
    del data["pinned_fingerprint"]
    assert (await async_decrypt_settings(hass, data)).fingerprint is None


@pytest.mark.parametrize("bad", ["", "xyz", "AB" * 32, 5])
async def test_damaged_pin_never_becomes_no_pin(
    hass: HomeAssistant, bad: object
) -> None:
    data = await async_encrypt_settings(hass, SSL_SETTINGS)
    data["pinned_fingerprint"] = bad
    with pytest.raises(SecretUnavailableError):
        await async_decrypt_settings(hass, data)


# --- flows -------------------------------------------------------------------


@pytest.fixture
def pin_fetch() -> AsyncMock:
    with patch(
        f"{PKG}.config_flow.async_pin_certificate", AsyncMock(return_value=FP)
    ) as m:
        yield m


async def _start(hass: HomeAssistant) -> dict:  # type: ignore[type-arg]
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_setup_pins_by_default(
    hass: HomeAssistant, pin_fetch: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["pinned_fingerprint"] == FP
    assert "pin_certificate" not in result["data"]
    pin_fetch.assert_awaited_once_with(HOST, 443)
    assert "event=certificate_verification outcome=pinned" in caplog.text
    assert FP not in caplog.text


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_pin_is_used_for_the_probe(
    hass: HomeAssistant, pin_fetch: AsyncMock
) -> None:
    """The very first login already runs against the pinned certificate."""
    seen: list[str | None] = []

    def build(_hass: HomeAssistant, settings: object, *_: object) -> MagicMock:
        seen.append(settings.fingerprint)  # type: ignore[attr-defined]
        port = MagicMock()
        port.async_close = AsyncMock()
        port.async_get_identity = AsyncMock(side_effect=CertificateMismatchError)
        return port

    with patch(f"{PKG}.application.onboarding.create_adapter", build):
        result = await _start(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], USER_INPUT
        )
    assert seen == [FP]
    assert result["errors"] == {"base": "certificate_changed"}


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
@pytest.mark.parametrize(
    "override",
    [
        {"pin_certificate": False},
        {"verify_ssl": True},
        {"ssl": False, "verify_ssl": False},
    ],
)
async def test_no_pin_when_not_wanted_or_not_applicable(
    hass: HomeAssistant, pin_fetch: AsyncMock, override: dict[str, bool]
) -> None:
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, **override}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["pinned_fingerprint"] is None
    pin_fetch.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter", "mock_setup_entry")
async def test_pin_failure_is_reported_and_nothing_stored(
    hass: HomeAssistant, pin_fetch: AsyncMock, fake_port: MagicMock
) -> None:
    pin_fetch.side_effect = CannotConnectError
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    fake_port.async_get_identity.assert_not_awaited()
    assert hass.config_entries.async_entries(DOMAIN) == []


async def _entry(
    hass: HomeAssistant, fingerprint: str | None, *, verify: bool = False
) -> MockConfigEntry:
    data = await async_encrypt_settings(
        hass, replace(SSL_SETTINGS, verify_ssl=verify, fingerprint=fingerprint)
    )
    data["area_id"] = None
    entry = MockConfigEntry(
        domain=DOMAIN,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        unique_id=MAC,
        title="Lab switch",
        data=data,
    )
    entry.add_to_hass(hass)
    return entry


RECONF = {
    "host": HOST,
    "port": 80,
    "ssl": True,
    "verify_ssl": False,
    "pin_certificate": True,
}


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_shows_the_current_pin_state(hass: HomeAssistant) -> None:
    for fingerprint, expected in ((FP, True), (None, False)):
        entry = await _entry(hass, fingerprint)
        result = await entry.start_reconfigure_flow(hass)
        key = next(
            k for k in result["data_schema"].schema if str(k) == "pin_certificate"
        )
        assert key.description["suggested_value"] is expected
        hass.config_entries.flow.async_abort(result["flow_id"])
        await hass.config_entries.async_remove(entry.entry_id)


@pytest.mark.usefixtures("mock_adapter")
async def test_reconfigure_repins_the_current_certificate(
    hass: HomeAssistant, pin_fetch: AsyncMock
) -> None:
    pin_fetch.return_value = OTHER_FP
    entry = await _entry(hass, FP)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**RECONF, "password": PASSWORD}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["pinned_fingerprint"] == OTHER_FP
    pin_fetch.assert_awaited_once()
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("override", [{"pin_certificate": False}, {"verify_ssl": True}])
async def test_reconfigure_clears_the_pin(
    hass: HomeAssistant, pin_fetch: AsyncMock, override: dict[str, bool]
) -> None:
    entry = await _entry(hass, FP)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**RECONF, **override, "password": PASSWORD}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data["pinned_fingerprint"] is None
    pin_fetch.assert_not_awaited()
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
async def test_reauth_keeps_the_pin_and_never_trusts_a_new_certificate(
    hass: HomeAssistant, pin_fetch: AsyncMock, fake_port: MagicMock
) -> None:
    entry = await _entry(hass, FP)
    seen: list[str | None] = []

    def build(_hass: HomeAssistant, settings: object, *_: object) -> MagicMock:
        seen.append(settings.fingerprint)  # type: ignore[attr-defined]
        return fake_port

    fake_port.async_get_identity.side_effect = CertificateMismatchError
    with patch(f"{PKG}.application.onboarding.create_adapter", build):
        result = await entry.start_reauth_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"password": "new-pass"}
        )
    assert seen == [FP]
    assert result["errors"] == {"base": "certificate_changed"}
    pin_fetch.assert_not_awaited()
    assert entry.data["pinned_fingerprint"] == FP


# --- setup, runtime and repair issues ----------------------------------------


def _issue(hass: HomeAssistant, entry: MockConfigEntry, key: str) -> object:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{key}_{entry.entry_id}")


@pytest.mark.usefixtures("mock_adapter")
async def test_setup_mismatch_raises_the_issue_and_retries(
    hass: HomeAssistant, fake_port: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    entry = await _entry(hass, FP)
    fake_port.async_get_identity.side_effect = CertificateMismatchError
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert _issue(hass, entry, ISSUE_CERTIFICATE_CHANGED) is not None
    assert "event=certificate outcome=mismatch" in caplog.text
    assert FP not in caplog.text
    # Once the certificate matches again the next setup clears the issue.
    fake_port.async_get_identity.side_effect = None
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert _issue(hass, entry, ISSUE_CERTIFICATE_CHANGED) is None


@pytest.mark.usefixtures("mock_adapter")
async def test_runtime_mismatch_raises_the_issue(
    hass: HomeAssistant, fake_port: MagicMock
) -> None:
    entry = await _entry(hass, FP)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    fake_port.async_fetch.side_effect = CertificateMismatchError
    await entry.runtime_data.async_refresh()
    assert entry.runtime_data.last_update_success is False
    assert _issue(hass, entry, ISSUE_CERTIFICATE_CHANGED) is not None
    assert entry.runtime_data.last_error_class is not None


@pytest.mark.parametrize(("fingerprint", "raised"), [(None, True), (FP, False)])
async def test_unverified_certificate_issue_only_without_pin(
    hass: HomeAssistant, fingerprint: str | None, raised: bool
) -> None:
    entry = await _entry(hass, fingerprint)
    sync_certificate_issue(hass, entry)
    assert (_issue(hass, entry, ISSUE_CERT_VERIFICATION_DISABLED) is not None) is raised


@pytest.mark.usefixtures("mock_adapter")
async def test_diagnostics_redact_the_fingerprint(hass: HomeAssistant) -> None:
    entry = await _entry(hass, FP)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert FP not in json.dumps(result)
    assert result["entry"]["data"]["pinned_fingerprint"] == "**REDACTED**"


async def test_pin_fetch_validates_the_address() -> None:
    from custom_components.ha_hisource_managed_switches.application.onboarding import (  # noqa: PLC0415
        async_pin_certificate,
    )
    from custom_components.ha_hisource_managed_switches.domain.errors import (  # noqa: PLC0415
        InvalidHostError,
    )

    with pytest.raises(InvalidHostError):
        await async_pin_certificate("127.0.0.1", 443)


async def test_pin_fetch_returns_the_fingerprint() -> None:
    from custom_components.ha_hisource_managed_switches.application.onboarding import (  # noqa: PLC0415
        async_pin_certificate,
    )

    with patch(
        "custom_components.ha_hisource_managed_switches.application.onboarding"
        ".async_fetch_fingerprint",
        AsyncMock(return_value=FP),
    ):
        assert await async_pin_certificate("switch.example.invalid", 443) == FP


async def test_fetch_never_builds_a_context_on_the_event_loop() -> None:
    """The certificate read reuses the context built when the module was imported."""
    writer = MagicMock()
    writer.get_extra_info.return_value = None
    writer.wait_closed = AsyncMock()
    opened = AsyncMock(return_value=(None, writer))
    with (
        patch.object(tls, "_fetch_context", side_effect=AssertionError("on loop")),
        patch.object(tls.asyncio, "open_connection", opened),
        pytest.raises(CannotConnectError),
    ):
        await tls.async_fetch_fingerprint("192.0.2.1", 443)
    assert opened.await_args is not None
    context = opened.await_args.kwargs["ssl"]
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


@pytest.mark.security
@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("override", [{}, {"pin_certificate": False}])
async def test_stored_password_never_goes_to_an_untrusted_certificate(
    hass: HomeAssistant,
    pin_fetch: AsyncMock,
    fake_port: MagicMock,
    override: dict[str, bool],
) -> None:
    """A new or dropped pin needs the password typed; nothing is probed before."""
    pin_fetch.return_value = OTHER_FP
    entry = await _entry(hass, FP)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**RECONF, **override}
    )
    assert result["errors"] == {"base": "password_required"}
    fake_port.async_get_identity.assert_not_awaited()
    assert entry.data["pinned_fingerprint"] == FP
