"""The only place that builds a switch adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING

import aiohttp
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from ..infrastructure.adapter import SECTION_MAX_AGE_SECONDS, HiSourceAdapter
from ..infrastructure.client import HiSourceClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..domain.models import ConnectionSettings
    from ..domain.ports import SwitchPort

USER_AGENT = "ha-hisource-managed-switches"


def create_adapter(
    hass: HomeAssistant,
    settings: ConnectionSettings,
    slow_seconds: int = SECTION_MAX_AGE_SECONDS,
) -> SwitchPort:
    """Create an adapter with a dedicated session per switch.

    The client replays the raw session cookie itself, so the session keeps no cookie
    jar; certificate verification is controlled per switch and never globally.
    ``slow_seconds`` is how long the identity and System Config pages stay fresh.
    """
    session = async_create_clientsession(
        hass,
        verify_ssl=settings.verify_ssl,
        auto_cleanup=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        headers={"User-Agent": USER_AGENT},
    )
    return HiSourceAdapter(
        HiSourceClient(session, settings, detach_on_close=True), slow_seconds
    )
