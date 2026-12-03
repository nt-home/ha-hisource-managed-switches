"""Run the integration's own adapter against a real switch, read-only.

``HiSourceAdapter.async_fetch`` only logs in and issues GET requests for the
read pages; no write endpoint is called. The password comes from the
environment or a hidden prompt and is never printed.

    HISOURCE_URL=https://switch.example.org \
        .venv/bin/python tools/live_readonly_check.py

``HISOURCE_URL`` takes a host or an http(s) URL (a bare host means HTTP on port
80); ``HISOURCE_HOST`` is the older spelling. ``HISOURCE_VERIFY_SSL=0`` turns the
certificate check off for a self-signed certificate. Failures print the error type and
its cause, never the password.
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

from custom_components.ha_hisource_managed_switches.domain.models import (  # noqa: E402
    ConnectionSettings,
)
from custom_components.ha_hisource_managed_switches.domain.validation import (  # noqa: E402
    parse_endpoint,
)
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (  # noqa: E402
    SECTION_PAGES,
    HiSourceAdapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (  # noqa: E402
    HiSourceClient,
)


async def main() -> int:
    """Fetch two refreshes and print a redacted summary."""
    endpoint = parse_endpoint(
        os.environ.get("HISOURCE_URL") or os.environ.get("HISOURCE_HOST", "10.7.7.21")
    )
    host = endpoint.host
    ssl = bool(endpoint.ssl)
    port = endpoint.port or (443 if ssl else 80)
    user = os.environ.get("HISOURCE_USER", "admin")
    password = os.environ.get("HISOURCE_PASSWORD") or getpass.getpass(
        f"Password for {user}@{host}: "
    )
    verify = os.environ.get("HISOURCE_VERIFY_SSL", "1") != "0"
    settings = ConnectionSettings(host, port, user, password, ssl, verify)
    session = aiohttp.ClientSession(
        cookie_jar=aiohttp.DummyCookieJar(),
        connector=aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(), ssl=None if verify else False
        ),
    )
    adapter = HiSourceAdapter(HiSourceClient(session, settings))
    try:
        print(f"target: {'https' if ssl else 'http'}://{host}:{port}")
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
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc!r} <- {exc.__cause__!r}")
        return 1
    finally:
        await adapter.async_close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
