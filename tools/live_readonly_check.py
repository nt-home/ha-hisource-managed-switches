"""Run the integration's own adapter against a real switch, read-only.

``HiSourceAdapter.async_fetch`` only logs in and issues GET requests for the
read pages; no write endpoint is called. The password comes from the
environment or a hidden prompt and is never printed.

    HISOURCE_HOST=10.7.7.21 .venv/bin/python tools/live_readonly_check.py
"""

from __future__ import annotations

import asyncio
import getpass
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.ha_hisource_smart_switches.domain.models import (  # noqa: E402
    ConnectionSettings,
)
from custom_components.ha_hisource_smart_switches.infrastructure.adapter import (  # noqa: E402
    SECTION_PAGES,
    HiSourceAdapter,
)
from custom_components.ha_hisource_smart_switches.infrastructure.client import (  # noqa: E402
    HiSourceClient,
)


async def main() -> int:
    """Fetch two refreshes and print a redacted summary."""
    host = os.environ.get("HISOURCE_HOST", "10.7.7.21")
    user = os.environ.get("HISOURCE_USER", "admin")
    password = os.environ.get("HISOURCE_PASSWORD") or getpass.getpass(
        f"Password for {user}@{host}: "
    )
    settings = ConnectionSettings(host, 80, user, password, False, True)
    session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
    adapter = HiSourceAdapter(HiSourceClient(session, settings))
    try:
        for attempt in (1, 2):
            started = time.monotonic()
            snapshot = await adapter.async_fetch()
            print(f"refresh {attempt}: {time.monotonic() - started:.1f}s")
        identity = asdict(snapshot.identity)
        for key in ("mac", "serial", "ip_address", "gateway", "dns", "name"):
            identity[key] = "<redacted>"
        print("identity:", identity)
        print("system:", asdict(snapshot.system))
        for port in snapshot.ports:
            data = asdict(port)
            data.pop("counters")
            print(f"port {port.number}:", data)
        print(f"sections cached: {len(SECTION_PAGES)} pages")
    finally:
        await adapter.async_close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
