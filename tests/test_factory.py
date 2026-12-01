"""The factory builds a real adapter with a dedicated cookie session."""

from __future__ import annotations

import aiohttp
from homeassistant.core import HomeAssistant

from custom_components.ha_hisource_smart_switches.application.factory import (
    create_adapter,
)
from custom_components.ha_hisource_smart_switches.infrastructure.adapter import (
    HiSourceAdapter,
)

from .conftest import SETTINGS


async def test_create_adapter_uses_dedicated_unsafe_cookie_jar(
    hass: HomeAssistant,
) -> None:
    """Each switch gets its own session whose jar accepts bare IP cookies."""
    adapter = create_adapter(hass, SETTINGS)
    assert isinstance(adapter, HiSourceAdapter)
    session = adapter._client._session  # noqa: SLF001
    assert isinstance(session.cookie_jar, aiohttp.CookieJar)
    assert session.cookie_jar._unsafe  # noqa: SLF001
    await adapter.async_close()
    assert session.closed
