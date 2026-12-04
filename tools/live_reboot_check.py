"""Restart a real switch once and time what the integration would see.

DISRUPTIVE: the switch drops off the network for about a minute. It runs the
adapter's own ``async_reboot`` (one command, never repeated), then reads the
switch every few seconds and prints a timeline: when it stopped answering, when
it answered again and whether the traffic counters started over. The password
comes from the environment or a hidden prompt and is never printed.

    HISOURCE_URL=https://switch.example.org \
        .venv/bin/python tools/live_reboot_check.py
"""

from __future__ import annotations

import asyncio
import getpass
import os
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.ha_hisource_managed_switches.domain.errors import (  # noqa: E402
    DeviceError,
)
from custom_components.ha_hisource_managed_switches.domain.models import (  # noqa: E402
    ConnectionSettings,
    Snapshot,
)
from custom_components.ha_hisource_managed_switches.domain.validation import (  # noqa: E402
    parse_endpoint,
)
from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (  # noqa: E402
    HiSourceAdapter,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (  # noqa: E402
    HiSourceClient,
)

WATCH_SECONDS = 240
POLL_SECONDS = 4


def _total(snapshot: Snapshot) -> int:
    return sum(
        c.tx_bytes + c.rx_bytes + c.tx_packets + c.rx_packets
        for c in (p.counters for p in snapshot.ports)
    )


async def main() -> int:
    """Send one restart and print the timeline."""
    endpoint = parse_endpoint(
        os.environ.get("HISOURCE_URL") or os.environ.get("HISOURCE_HOST", "")
    )
    if not endpoint.host:
        print("Set HISOURCE_URL to the switch address.")
        return 2
    ssl = bool(endpoint.ssl)
    port = endpoint.port or (443 if ssl else 80)
    user = os.environ.get("HISOURCE_USER", "admin")
    password = os.environ.get("HISOURCE_PASSWORD") or getpass.getpass(
        f"Password for {user}@{endpoint.host}: "
    )
    verify = os.environ.get("HISOURCE_VERIFY_SSL", "1") != "0"
    settings = ConnectionSettings(endpoint.host, port, user, password, ssl, verify)
    session = aiohttp.ClientSession(
        cookie_jar=aiohttp.DummyCookieJar(),
        connector=aiohttp.TCPConnector(
            resolver=aiohttp.ThreadedResolver(), ssl=None if verify else False
        ),
    )
    adapter = HiSourceAdapter(HiSourceClient(session, settings))
    try:
        before = _total(await adapter.async_fetch())
        print(f"counters before: {before}")
        start = time.monotonic()
        try:
            await adapter.async_reboot()
            print(f"+{time.monotonic() - start:5.1f}s restart command sent, no error")
        except DeviceError as exc:
            print(f"+{time.monotonic() - start:5.1f}s restart command ERROR: {exc!r}")
            return 1
        down_since: float | None = None
        while time.monotonic() - start < WATCH_SECONDS:
            await asyncio.sleep(POLL_SECONDS)
            now = time.monotonic() - start
            try:
                total = _total(await adapter.async_fetch())
            except DeviceError as exc:
                if down_since is None:
                    down_since = now
                    print(f"+{now:5.1f}s OUTAGE begins ({type(exc).__name__})")
                continue
            if down_since is not None:
                print(f"+{now:5.1f}s answering again after {now - down_since:.0f}s")
                print(
                    f"counters after: {total} (before {before}, reset={total < before})"
                )
                return 0
            print(
                f"+{now:5.1f}s still answering, counters {total} "
                f"(reset={total < before})"
            )
            if total < before:
                print("restart proven by the counters alone")
                return 0
        print("no outage and no counter reset seen: restart NOT confirmed")
        return 1
    finally:
        await adapter.async_close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
