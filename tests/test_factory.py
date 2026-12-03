"""The factory builds a real adapter with a dedicated cookie session."""

from __future__ import annotations

import aiohttp
from homeassistant.core import HomeAssistant

from custom_components.ha_hisource_managed_switches.application.factory import (
    create_adapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
    HiSourceAdapter,
)

from .conftest import SETTINGS


async def test_create_adapter_uses_dedicated_session_without_cookie_jar(
    hass: HomeAssistant,
) -> None:
    """Each switch gets its own session; cookies are replayed by the client."""
    adapter = create_adapter(hass, SETTINGS)
    assert isinstance(adapter, HiSourceAdapter)
    session = adapter._client._session  # noqa: SLF001
    assert isinstance(session.cookie_jar, aiohttp.DummyCookieJar)
    await adapter.async_close()
    assert session.closed


async def test_create_adapter_passes_the_slow_interval(hass: HomeAssistant) -> None:
    """The slow-page age defaults to ten minutes and can be set per switch."""
    default = create_adapter(hass, SETTINGS)
    custom = create_adapter(hass, SETTINGS, 1800)
    assert default._slow_seconds == 600  # type: ignore[attr-defined]  # noqa: SLF001
    assert custom._slow_seconds == 1800  # type: ignore[attr-defined]  # noqa: SLF001
    await default.async_close()
    await custom.async_close()
