"""Read-only capture of the S21 web pages, for building parsers and fixtures.

Sends exactly one POST (the login) and then GET requests for a fixed allow-list
of read pages, one at a time, then logs out. It never calls a ``*.cgi`` write
endpoint and never reads the Account or MAC address table pages.

Usage (the password is read from the environment or a hidden prompt, never
from the command line, and is never written to disk):

    HISOURCE_HOST=switch.example.org python3 tools/capture_readonly.py OUT_DIR

MAC addresses and serial numbers are redacted in the saved files. The login goes
over plain HTTP, the only protocol of the switch, so use this on a trusted network.
"""

from __future__ import annotations

import getpass
import http.client
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

READ_PAGES = (
    "sys_SystemInfoRpm.html",
    "sys_Ipsetting.html",
    "sys_portsetting.html",
    "vlan_MTU.html",  # Port Isolate
    "vlan_PortBased.html",
    "vlan_8021q.html",
    "cfg_LoopPreventionRpm.html",
    "cfg_EEEConfig.html",
    "cfg_JumboFrame.html",
    "cfg_BandWidthControl.html",  # Port speed limit
    "security_StormControlRpm.html",
    "cfg_PortMirrorRpm.html",
    "cfg_PortTrunkRpm.html",
    "cfg_CloudConnection.html",
    "qos_BasicRpm.html",
    "security_Maccfg.html",
    "security_Monitor.html",
    "portCur.xml",
    "mibState.xml",
)
# Separated (aa-bb-.. or aa:bb:..) and bare 12-digit forms; the MAC table pages
# use the bare form. Twelve-digit decimal values are redacted too (privacy first).
MAC_RE = re.compile(
    r"\b(?:[0-9A-Fa-f]{2}([-:])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}"
    r"|[0-9A-Fa-f]{12})\b"
)
SN_RE = re.compile(r"(snStr\s*:\s*)(['\"])(.*?)\2")


def redact(body: str) -> str:
    """Hide MAC addresses and serial numbers."""
    body = MAC_RE.sub(
        lambda m: "AA-BB-CC-DD-EE-FF" if m.group(1) else "AABBCCDDEEFF", body
    )
    return SN_RE.sub(r"\1\2REDACTED\2", body)


def main() -> int:
    """Capture the allow-listed pages into the output directory."""
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "capture")
    out.mkdir(parents=True, exist_ok=True)
    host = os.environ.get("HISOURCE_HOST", "")
    if not host:
        print("Set HISOURCE_HOST to the switch address.")
        return 2
    user = os.environ.get("HISOURCE_USER", "admin")
    password = os.environ.get("HISOURCE_PASSWORD") or getpass.getpass(
        f"Password for {user}@{host}: "
    )
    cookie = None

    def call(
        method: str, path: str, body: str | None = None
    ) -> tuple[http.client.HTTPResponse, str]:
        conn = http.client.HTTPConnection(host, 80, timeout=15)
        headers = {"Cookie": cookie} if cookie else {}
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        try:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            return response, response.read().decode("utf-8", errors="replace")
        finally:
            conn.close()

    try:
        form = urlencode({"username": user, "password": password, "logon": "Login"})
        response, _ = call("POST", "/logon.cgi", form)
        for header in response.headers.get_all("Set-Cookie") or []:
            pair = header.split(";", 1)[0].strip()
            if pair.startswith("Cookies="):
                cookie = pair
        if cookie is None:
            print("Login gave no session cookie.")
            return 1
        for page in READ_PAGES:
            if (out / page).exists():
                print(f"skip {page} (already captured)")
                continue
            for attempt in (1, 2):
                try:
                    response, body = call("GET", "/" + page)
                except (OSError, http.client.HTTPException) as exc:
                    print(f"ERR  {page} attempt {attempt}: {type(exc).__name__}")
                    time.sleep(5)
                    continue
                (out / page).write_text(redact(body), encoding="utf-8")
                print(f"{response.status} {len(body):6d} {page}")
                break
            time.sleep(2)
    finally:
        if cookie:
            call("GET", "/logout.cgi")
    return 0


if __name__ == "__main__":
    sys.exit(main())
