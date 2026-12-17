"""Read-only capture of the two MAC Manage pages of a real switch.

Logs in once, then issues GET requests only: ``security_Macaddress.html`` (MAC
configuration), ``security_Maccfg.html`` (Dynamic MAC Address Table) and the
background scan the integration already runs every refresh. No write endpoint is
called. The password comes from the environment or a hidden prompt.

    HISOURCE_URL=https://switch.example.org \
        .venv/bin/python tools/capture_mac_pages.py capture

Files are saved under the output directory (git-ignored) with MAC addresses and
serial numbers redacted by ``capture_readonly.redact``.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import sys
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.ha_hisource_managed_switches.domain.models import (  # noqa: E402
    ConnectionSettings,
)
from custom_components.ha_hisource_managed_switches.domain.validation import (  # noqa: E402
    parse_endpoint,
)
from custom_components.ha_hisource_managed_switches.infrastructure.client import (  # noqa: E402
    HiSourceClient,
)
from tools.capture_readonly import redact  # noqa: E402

PAGES = (
    ("/security_Macaddress.html", None),
    ("/security_Maccfg.html", None),
    ("/freshdynamicmac.cgi", {"firstreq": 1, "times": 4}),
    ("/dynamicmacentry.xml", None),
)


async def main() -> int:
    """Fetch the pages one at a time and save them."""
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "capture")
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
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
    client = HiSourceClient(session, settings)
    try:
        for path, params in PAGES:
            try:
                body = await client.request(path, params)
            except Exception as exc:  # noqa: BLE001
                print(f"ERR  {path}: {type(exc).__name__} <- {exc.__cause__!r}")
                continue
            name = path.strip("/").replace("/", "_")
            await asyncio.to_thread(
                (out / name).write_text, redact(body), encoding="utf-8"
            )
            print(f"ok   {len(body):6d} bytes  {path}")
            await asyncio.sleep(1)
    finally:
        await client.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
