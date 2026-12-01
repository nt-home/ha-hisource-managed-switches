"""The only place that builds a switch adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING

import aiohttp
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from ..infrastructure.adapter import HiSourceAdapter
from ..infrastructure.client import HiSourceClient

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..domain.models import ConnectionSettings
    from ..domain.ports import SwitchPort

USER_AGENT = "ha-hisource-smart-switches"


def create_adapter(hass: HomeAssistant, settings: ConnectionSettings) -> SwitchPort:
    """Create an adapter with a dedicated session and its own cookie jar.

    The switch host is a bare IP address, so the jar must accept such cookies;
    certificate verification is controlled per switch and never globally.
    """
    session = async_create_clientsession(
        hass,
        verify_ssl=settings.verify_ssl,
        auto_cleanup=False,
        cookie_jar=aiohttp.CookieJar(unsafe=True),
        headers={"User-Agent": USER_AGENT},
    )
    return HiSourceAdapter(HiSourceClient(session, settings, detach_on_close=True))
