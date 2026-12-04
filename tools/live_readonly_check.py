"""Run the integration's own adapter against a real switch, read-only.

``HiSourceAdapter.async_fetch`` only logs in and issues GET requests for the
read pages; no write endpoint is called. The password comes from the
environment or a hidden prompt and is never printed.

    HISOURCE_URL=https://switch.example.org \
        .venv/bin/python tools/live_readonly_check.py

``HISOURCE_URL`` takes a host or an http(s) URL (a bare host means HTTP on port
80); ``HISOURCE_HOST`` is the older spelling. ``HISOURCE_VERIFY_SSL=0`` turns the
certificate check off for a self-signed certificate. ``HISOURCE_PIN=1`` pins the
certificate the switch presents (read before the
password is sent) and, with verification off, runs the check against that pin;
``HISOURCE_PIN=wrong`` uses a wrong pin and expects the login to be refused with
no password sent. ``HISOURCE_CYCLES=N`` repeats
login, two reads and logout N times to prove that no session slot leaks. Failures
print the error type and its cause, never the password.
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
from custom_components.ha_hisource_managed_switches.infrastructure.tls import (  # noqa: E402
    async_fetch_fingerprint,
)


async def main() -> int:
    """Fetch two refreshes and print a redacted summary."""
    endpoint = parse_endpoint(
        os.environ.get("HISOURCE_URL") or os.environ.get("HISOURCE_HOST", "")
    )
    host = endpoint.host
    if not host:
        print("Set HISOURCE_URL (or HISOURCE_HOST) to the switch address.")
        return 2
    ssl = bool(endpoint.ssl)
    port = endpoint.port or (443 if ssl else 80)
    user = os.environ.get("HISOURCE_USER", "admin")
    password = os.environ.get("HISOURCE_PASSWORD") or getpass.getpass(
        f"Password for {user}@{host}: "
    )
    verify = os.environ.get("HISOURCE_VERIFY_SSL", "1") != "0"
    cycles = max(1, int(os.environ.get("HISOURCE_CYCLES", "1")))
    pin = os.environ.get("HISOURCE_PIN", "")
    fingerprint = None
    if pin and ssl and not verify:
        fingerprint = (
            "0" * 64 if pin == "wrong" else await async_fetch_fingerprint(host, port)
        )
        print(
            "pin:",
            "wrong (expect a refusal)" if pin == "wrong" else "read from the switch",
        )
    settings = ConnectionSettings(host, port, user, password, ssl, verify, fingerprint)
    print(f"target: {'https' if ssl else 'http'}://{host}:{port} (verify={verify})")
    snapshot = None
    try:
        # Each cycle logs in, reads twice and logs out again; a leaked session
        # slot would show up as a refused login after a few cycles.
        for cycle in range(1, cycles + 1):
            session = aiohttp.ClientSession(
                cookie_jar=aiohttp.DummyCookieJar(),
                connector=aiohttp.TCPConnector(
                    resolver=aiohttp.ThreadedResolver(), ssl=None if verify else False
                ),
            )
            adapter = HiSourceAdapter(HiSourceClient(session, settings))
            try:
                for attempt in (1, 2):
                    started = time.monotonic()
                    snapshot = await adapter.async_fetch()
                    elapsed = time.monotonic() - started
                    print(f"cycle {cycle} refresh {attempt}: {elapsed:.1f}s")
            finally:
                await adapter.async_close()
        if snapshot is None:
            return 1
        identity = asdict(snapshot.identity)
        for key in ("mac", "serial", "ip_address", "gateway", "dns", "name"):
            identity[key] = "<redacted>"
        print("identity:", identity)
        print("system:", asdict(snapshot.system))
        clients = snapshot.clients
        print(
            "clients:",
            "unknown" if clients is None else len(clients),
            "by port:",
            None
            if clients is None
            else {n: sum(c.port == n for c in clients) for n in range(1, 9)},
        )
        print("uplink port:", snapshot.uplink_port)
        print("hub title:", snapshot.identity.title.rsplit(" ", 1)[0], "<suffix>")
        for port_data in snapshot.ports:
            data = asdict(port_data)
            data.pop("counters")
            print(f"port {port_data.number}:", data)
        print(f"sections cached: {len(SECTION_PAGES)} pages")
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED: {type(exc).__name__}: {exc!r} <- {exc.__cause__!r}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
