# Switch Interaction Instructions — HiSource S21-5G

How the Home Assistant integration talks to a HiSource managed switch that has **no API, CLI or SDK**, only a web UI.

| Item             | Value                                                                                                                                                                                                                                       |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Status           | Draft 1 (2026-12-01)                                                                                                                                                                                                                        |
| Reference device | `192.0.2.21` (example address), model string `S21-5G`, SoC `AN8855`, firmware `V2.0.1_20250416`, 5 copper ports, no PoE                                                                                                                                        |
| Evidence         | [`docs/discovery/s21-5g-discovery.md`](../discovery/s21-5g-discovery.md) (unauthenticated probes, read-only browser session, one reversible write test on port 4)                                                                           |
| Consumers        | Infrastructure layer (device adapter) of the integration, per [layer architecture](../requirements/layer.architecture.requirements.instructions.md) and [technical requirements](../requirements/technical.requirements.instructions.md.md) |

Legend: **[V]** verified on the device, **[I]** inferred from page scripts or behaviour, **[?]** unknown, must be verified before coding against it (section 10).

---

## 1. Decision summary

1. **Interface: the device's own HTTP CGI endpoints, driven by an async Python client.** Nothing else is available: only TCP 80 is open, SNMP did not answer, there is no SSH/Telnet/HTTPS/MQTT listener [V]. Browser automation (Selenium, Playwright) is rejected: it is heavy, brittle and unnecessary because the page logic is plain GET/POST requests.
2. **Client is a standalone library** (working name `hisource_s21`, pure `aiohttp`, no Home Assistant imports). The integration's infrastructure adapter wraps it. This matches the "device library adapter" in the layer requirements and allows testing against a simulated device.
3. **Poll with one coordinator**, serialised requests, fixed interval (default 30 s, user range 10 s to 600 s, per the product requirements decision A3). The device is slow and rejects parallel requests [V].
4. **Cloud Connection (MQTT) is not used.** It is disabled on the unit (`mqttd_ds.enable = 0`) [V]; its broker and payload are unknown and it would route control through a third party. Keep it off.
5. **Treat the device as hostile-to-misuse**: plaintext HTTP, state-changing GETs, no CSRF token, session kept in a script-readable cookie. See section 9 for required mitigations.

---

## 2. Capabilities map (what Home Assistant can do)

| Capability                                                                        | Readable                  | Writable       | HA entity                                                                   | Source                                                                              |
| --------------------------------------------------------------------------------- | ------------------------- | -------------- | --------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Device identity (name, MAC, serial, IP, mask, gateway, DNS, firmware, hardware)   | Yes [V]                   | Not planned    | Device registry info, diagnostic sensors                                    | `sys_SystemInfoRpm.html`                                                            |
| Port admin state (enabled/disabled)                                               | Yes [V]                   | Yes [V]        | `switch` per port                                                           | `sys_portsetting.html` `all_info.state` / `port_setting.cgi`                        |
| Port speed / duplex / flow-control **configuration**                              | Yes [V]                   | Yes [I]        | `select` per port (optional, phase 2)                                       | `all_info.spd_cfg`, `mode_cfg`, `fc_cfg`                                            |
| Port link status, negotiated speed, duplex, flow control                          | Yes [V]                   | No             | `binary_sensor` (connectivity), `sensor`                                    | `portCur.xml`                                                                       |
| Traffic counters (tx/rx bytes and packets, 64-bit)                                | Yes [V]                   | Clear only [I] | `sensor` (`total_increasing`), `button` (clear)                             | `mibState.xml`, `clear_mib_counter.cgi`                                             |
| Reboot                                                                            | n/a                       | Yes [I]        | `button` (enabled by default)                                               | `reboot.cgi?reboot_op=reboot`                                                       |
| Learned MAC addresses ("clients") and the port each one sits on                   | Yes [V]                   | No             | `sensor` Network clients, Uplink port, optional events and `device_tracker` | `security_Maccfg.html`, `freshdynamicmac.cgi`, `dynamicmacentry.xml` (section 4.1b) |
| PoE, SNMP, LLDP, cable diagnostics, IGMP                                          | **Not on this model** [V] | —              | none                                                                        | menus absent; `poeinfo_ds` undefined                                                |
| Loop Prevention, Jumbo Frame (on/off, size), per-port EEE                         | Yes [V]                   | Yes [V]        | `switch`, `select` (Configuration card)                                     | section 4.2a                                                                        |
| Account, VLAN, QoS, storm control, mirror, trunk, firmware upgrade, factory reset | Pages exist               | Out of scope   | none                                                                        | do not implement; risk of lock-out                                                  |

PoE-capable siblings share the same firmware string table, so the library must **feature-detect per device** (is `poeinfo_ds` defined? how many port columns?) rather than assume a model.

---

## 3. Transport and session

### 3.1 Base facts

- Plain HTTP on port 80, `Content-Type: text/html`, no TLS [V].
- Responses are JavaScript-flavoured text, not JSON. All parsing is by regex/split (section 5).
- The device **serialises requests**; parallel fetches timed out [V]. Use one in-flight request per device (an `asyncio.Lock`), per-request timeout 10 s, and never overlap polls.
- Every `*.html` without a valid session returns a **322-byte stub** that redirects to `index.html` [V]. This stub is the only reliable "not logged in" signal.

### 3.2 Login

```
POST /logon.cgi
Content-Type: application/x-www-form-urlencoded

username=<admin>&password=<secret>&logon=Login
```

- Fields `username` and `password`, each max 16 characters; the `logon` submit field is sent by the browser [V]. Validate length client-side so a long password is rejected locally instead of being silently truncated by the form.
- The response is HTTP 200 whether or not the credentials are right; the HTML body carries no error marker [V]. **Success must be verified by a follow-up GET** of a protected resource (`/portCur.xml`): data means success, the 322-byte redirect stub means failure.
- A cookie named `Cookies` exists before login (23 chars) and is replaced after a successful login (32 chars) [V]. The replacement almost certainly arrives as `Set-Cookie` on the `logon.cgi` response [I]; confirm per section 10, item 1.
- The cookie is not `HttpOnly` and the cloud page appends `document.cookie` to write URLs, so the token may also be accepted as a query parameter [I]. Do **not** rely on that; use the cookie header.
- Auth is keyed on the cookie, not the client IP [V]. Several sessions can coexist, but the firmware has a "maximum connections reached" error (`login_max`) [V], limit unknown.

### 3.3 aiohttp specifics

`aiohttp` ignores cookies from IP-address hosts unless told otherwise. Use:

```python
jar = aiohttp.CookieJar(unsafe=True)          # required: host is a bare IP
session = aiohttp.ClientSession(
    cookie_jar=jar,
    timeout=aiohttp.ClientTimeout(total=10),
    headers={"User-Agent": "ha-hisource-managed-switches"},
)
```

In Home Assistant, create a **dedicated** session (not the shared one from `async_get_clientsession`) so this jar does not leak to other integrations and `unsafe=True` stays scoped to this device. Close it on unload.

### 3.3a Optional HTTPS (product requirements decision A5)

The reference unit serves plain HTTP on port 80 only [V]. The config flow still offers a "secure endpoint (SSL)" option and a "verify the certificate" option so that a TLS-terminating reverse proxy, or firmware that adds HTTPS, can be used. Rules: with SSL on, use `https://<host>:<port>`; verification defaults to on; with verification off, pass an explicit `ssl.SSLContext` (check_hostname off, verify mode none) to that switch's own connector only, keep the minimum protocol at TLS 1.2 (TLS 1.3 preferred) and raise a repair issue. HTTPS has not been tested against real HiSource hardware, so the simulated device must serve a self-signed certificate to cover both settings. The cookie jar and session stay dedicated per switch in either mode.

### 3.4 Session lifecycle rules

1. Log in lazily on the first request; keep the session across polls.
2. On any protected request that returns the stub (or a body shorter than a sanity threshold with a redirect to `index.html`): log in once, retry once, then raise `AuthError` (credentials changed) or `ConnectionError` (device down). Never loop.
3. **Check the switch on every new session.** The protected page read after a login is System Info; its MAC address must be the one the adapter already knows, otherwise the request that needed the login is not sent. Another switch may answer at the address once a session is lost.
4. **Always call `logout.cgi` on integration unload** and on config-entry removal, so the HA session does not occupy one of the limited slots [V: pages call `logout.cgi`].
5. Session timeout shows as `spn_error5` in the UI [V]; the idle lifetime is unknown [?]. Polling at the default 30 s keeps the session active if idle timeout is the mechanism; if it is an absolute lifetime, rule 2 handles it.
6. A user in the browser can lose their session if HA exhausts the slot limit, and vice versa. Document this in the integration README.

---

## 4. Endpoint reference

All paths are relative to `http://<host>`. Method column is what the web UI uses.

### 4.1 Reads

| Endpoint                  | Method | Returns                                                                                                               | Notes                                                                                        |
| ------------------------- | ------ | --------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `/sys_SystemInfoRpm.html` | GET    | inline `var data_info = {sysnameStr, macStr, snStr, ipStr, netmaskStr, gatewayStr, dnsStr, firmwareStr, hardwareStr}` | Cache; refresh rarely (e.g. every 10 min)                                                    |
| `/sys_portsetting.html`   | GET    | inline `all_info = {state, spd_cfg, mode_cfg, fc_cfg, ability, trunk_info}` (arrays, one entry per port)              | Configured (admin) state                                                                     |
| `/portCur.xml`            | GET    | 4 rows joined by `&`, 5 values per row: link state, speed code, duplex code, flow control                             | Live status. UI polls every 1.5 s. A 5th "port type" row exists on other models, absent here |
| `/mibState.xml`           | GET    | 4 rows joined by `;`, 5 values per row: tx bytes, rx bytes, tx packets, rx packets                                    | 64-bit counters; parse as Python `int`                                                       |

**Admin state vs link state are different things.** `all_info.state` is what an operator configured; `portCur.xml` row 1 is what the PHY reports. After disabling port 4, row 1 stayed `1` until the link changed [V], so never derive admin state from `portCur.xml`.

#### 4.1a System Config pages (read-only, captured 2026-12-01)

Captured from the reference unit with `tools/capture_readonly.py`; redacted samples live in `tests/fixtures/real/`. All are GET pages with an inline script variable, parsed by the same fail-closed rules as section 5 (hexadecimal literals such as `0x1F` and arrays with trailing commas occur).

| Section                  | Page                                                                   | Inline data                                                                                              | Meaning                                                                                                     |
| ------------------------ | ---------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------- |
| System Information       | `sys_SystemInfoRpm.html`                                               | `data_info.{macStr, snStr, ipStr, netmaskStr, gatewayStr, dnsStr, firmwareStr, hardwareStr, sysnameStr}` | each value is a one element array [V]                                                                       |
| IP settings              | `sys_Ipsetting.html`                                                   | `ip_ds.state`                                                                                            | `0` static, `>=1` DHCP client [V]                                                                           |
| Port Settings            | `sys_portsetting.html`                                                 | `all_info.{state, spd_cfg, mode_cfg, fc_cfg, ability, trunk_info}`                                       | configured values per port; `trunk_info` `0` none, `1..4` trunk group [V]                                   |
| Port Isolate / VLAN mode | `vlan_PortBased.html` (also `vlan_8021q.html`, `security_Maccfg.html`) | `vlanState`                                                                                              | `1` port-based VLAN, `2` 802.1Q, `3` Port Isolate [I]; the unit reports `3` and shows the Port Isolate menu |
| Loop Prevention          | `cfg_LoopPreventionRpm.html`                                           | `lpEn[0]`, `recTime[0]` (`"HH:MM"`), `portState[]`                                                       | enabled flag, recovery time, per port `0` normal, `1` blocked, `2` loop [V] from page constants             |
| EEE                      | `cfg_EEEConfig.html`                                                   | `eeeinfo_ds.{portNum, enable_bit}`                                                                       | bitmask, bit N-1 is port N [V]                                                                              |
| Jumbo Frame              | `cfg_JumboFrame.html`                                                  | `jumboinfo_ds.{enable, mtusize}`                                                                         | size code `2..9` = 2..9 kB, `10` = 12 kB, `11` = 15 kB, `0` none [V] from the option list                   |
| Port Speed Limit         | `cfg_BandWidthControl.html`                                            | `portspeed_info.{ingress, eggress}`                                                                      | per port, unit 32 kbit/s, `0` unlimited [V]                                                                 |
| Storm Control            | `security_StormControlRpm.html`                                        | `sc_info.{BC,MC,UC}{state,mode,speed}`                                                                   | broadcast, multicast, unknown unicast; mode `1` kbit/s, `0` packets/s [V]                                   |
| Port Mirror              | `cfg_PortMirrorRpm.html`                                               | `mirr_info.mirrEn[]`                                                                                     | one flag per session [V]                                                                                    |
| Cloud Connection         | `cfg_CloudConnection.html`                                             | `mqttd_ds.enable`                                                                                        | `0` off [V]                                                                                                 |

**`vlan_MTU.html` (the Port Isolate page) closes the connection without a reply on the reference unit** (observed twice, 2026-12-01, while the other pages answered), so the client never requests it. Port Isolate is derived from `vlanState`.

The client reads the System Config pages once at setup and then at most one page per refresh, each page at most every 10 minutes (PRQ-MON-03); a failing page keeps its last value and never fails the refresh.

#### 4.1b MAC address table ("clients", captured 2026-12-03)

The MAC Manage page (`security_Maccfg.html`) walks the learned-address table in the background. `security_Macaddress.html` answers `502` and is never requested.

| Step         | Request                                                        | Answer                                                    |
| ------------ | -------------------------------------------------------------- | --------------------------------------------------------- |
| Start a scan | `GET /freshdynamicmac.cgi?firstreq=1&times=4`                  | `1;0; ;` (scan started, no rows yet) [V]                  |
| Read rows    | `GET /dynamicmacentry.xml`                                     | `<result>;<rows>;<vid>,<mac>,0x<port bits>,<age>;...` [V] |
| Next page    | `GET /freshdynamicmac.cgi?firstreq=0&times=4`, then read again | the page script asks for it after 64 rows [I]             |

`result` is `4`/`6` while more rows follow and `5`/`7` when the table (or its last page) is complete; any other value means the scan is still running, so the client polls again [V from the page script and one live answer]. `mac` has no separators. Bit N of the port bitmap is port N, and bit 0 is the CPU port: the reference unit showed `0x2`, `0x4`, `0x8` and `0x20` for the connected ports 1, 2, 3 and 5, and never `0x10` for the unused port 4 [V]. Entries age out after the age shown (about 300 s), so a disconnected client stays listed for a few minutes.

**MAC configuration (static bindings, captured 2026-12-04).** The same page, `security_Maccfg.html`, also carries `staticinfo_ds = {sys_mac, mac_info: [{idx, vids, mac, port}], hostnum, maxhostnum}` (the "MAC configuration" table of MAC Manage) and `portinfo_ds.maxhostnums` (per port limit) [V]. A static binding stays listed whether or not the device is plugged in, so it is a client for the count but not proof of presence. The page is read as the System Config section `static_macs` (at most every 10 minutes). The Network clients count is the **unique MAC addresses of both tables** (a MAC in both counts once and keeps its learned port); while either table is unknown the count is unknown.

**Uplink port.** The switch has no LLDP or uplink setting, so the uplink is inferred: the port with a link that carries the most **learned** MAC addresses that are not static bindings (devices behind the uplink must be learned, local devices are bound). A tie, an empty table or no linked port gives "unknown" and keeps the last confirmed port; a different port must hold for two refreshes before the `uplink_changed` event fires. On the reference unit the result is port 5 [V].

Client rules: the client sends one start, then polls (about 0.25 s apart, at most 12 polls) and publishes only a **complete** table; a failed, malformed or unfinished scan keeps the last table and never fails the refresh (a partial table would look like clients that left). The switch's own MAC and entries without a front panel port are dropped. Rows are validated strictly (hexadecimal MAC, `0x` bitmap, at most 16 rows per answer, at most 512 entries in all). This is the only source of "clients": the switch has no names or IP addresses for them, so a client is identified by its MAC address.

### 4.2a Configuration writes (verified on the production unit, 2026-12-14)

The submit code of each page was read from the live pages and every write was run once against the production switch and restored afterwards (16 of 16 checks passed).

| Feature          | Request                                                       | Rules                                                                                                                                               |
| ---------------- | ------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| Loop Prevention  | `GET /loop_prevention_set.cgi?lpEn=0\|1`                      | The page refuses `1` while `stpEn` is `1` (spanning tree); the client reports a conflict instead of sending it. `recTime` has no control on the page |
| Jumbo Frame      | `GET /jumboframeSet.cgi?jumboframe_en=0\|1&mtu_size=<code>`   | Off sends `mtu_size=0`. Codes: `2`..`9` = 2..9 kB, `10` = 12 kB, `11` = 15 kB. The switch forgets the size while off, so the client remembers the last one (default 9 kB) |
| EEE (per port)   | `GET /eeeSet.cgi?state=0\|1&portBit=<mask>`                   | Bit N-1 is port N. The page sends only the bits that change (`state=1`: ports still off; `state=0`: ports still on), and so does the client      |

All three answer a page that is not the settings page, so the client **reads the settings page again** and returns what it shows; nothing is assumed. A write is skipped when the page already shows the wanted value. EEE was only toggled on a port without a link, because a link may renegotiate when EEE changes.

**Decided not to write (Configuration card review).** Port Isolate is the VLAN mode: `pvlanModeSet.cgi` switches between port-based and 802.1Q VLAN, asks for a confirmation in the page and rewrites the VLAN membership of every port, and the dedicated Port Isolate page (`vlan_MTU.html`) drops the connection on the reference unit, so a wrong write can cut the management path. Cloud connection is documented as "do not use" (section 1). DHCP changes the address the integration uses. Port mirroring and storm control need several coordinated fields per port. They stay read-only diagnostics.

### 4.2 Writes (all are GET, no token)

| Action                                         | Request                                                                         | Status                          |
| ---------------------------------------------- | ------------------------------------------------------------------------------- | ------------------------------- |
| Enable or disable port(s)                      | `GET /port_setting.cgi?port_bit=<mask>&state=<0\|1>&port_type=0&trunkBitMap=0`  | [V]                             |
| Change speed / duplex / flow control / ability | same endpoint with `speed`, `duplex`, `flowcontrol`, `ability` (encoding below) | [V] exercised on port 4 (below) |
| Clear traffic counters                         | `GET /clear_mib_counter.cgi?port_bitmap=<mask>`                                 | [I]                             |
| Reboot                                         | `GET /reboot.cgi?reboot_op=reboot`                                              | [V] 2026-12-04, see below       |
| Cloud (MQTT) on/off                            | `GET /mqttdSet.cgi?mqttd_en=0\|1`                                               | [I], **do not use**             |
| Logout                                         | `GET /logout.cgi`                                                               | [V]                             |

`port_bit` is a **bitmask**: port N = `1 << (N-1)`, so port 4 = `8`, ports 1 and 2 = `3` [V]. `port_type=0` means copper (all five ports here) and `trunkBitMap=0` means no trunks configured [V]; take both from `all_info` rather than hard-coding, because a trunked port changes the semantics.

Verified example (port 4, disabled and unused, restored afterwards): `GET /port_setting.cgi?port_bit=8&state=1&port_type=0&trunkBitMap=0` returned 200 and `all_info.state` changed `[1,1,1,0,1]` to `[1,1,1,1,1]`; the same URL with `state=0` restored it, other ports untouched [V].

Encoding taken from the UI's `do_submit()` (read, not run): the query is `port_bit=<mask>` followed by only the changed fields among `&state=<0|1>`, `&speed=<n>`, `&duplex=<n>`, `&flowcontrol=<0|1>`, `&ability=<bitmask>`, then `&port_type=<n>` and `&trunkBitMap=<mask>` (bit i set when port i+1 belongs to a trunk). `speed` and `duplex` are derived from the highest set bit of `ability`: bit0 gives speed 1/duplex 0, bit1 gives 1/1, bit2 gives 2/0, bit3 gives 2/1; with automatic negotiation the UI sends speed 0. The UI picks `port_type` from `portCur.xml` row 5 and falls back to `0`. Quirk: for a multi-port selection the UI sends the whole mask but the changed fields of the **last** differing port, so the client should send identical settings for every port in one mask, or use one call per port.

**Verified write test (port 4, 2026-12-01).** Forcing 100M full: `port_setting.cgi?port_bit=8&speed=2&duplex=1&ability=8&port_type=0&trunkBitMap=0` changed port 4 to `spd_cfg=2, mode_cfg=1, ability=8`. Back to automatic: `...&speed=0&duplex=2&ability=31&...` restored `spd_cfg=0, mode_cfg=2, ability=31`. So: **automatic = `speed=0&duplex=2&ability=<all-modes mask>`; forced = `speed`/`duplex` of the chosen mode with `ability` = that mode's single bit**; `all_info.spd_cfg` then reads the forced speed code and `mode_cfg` the duplex (`2` = automatic).

**Hazard: omitting `state` enables the port.** That speed write carried no `state`, and port 4 (disabled) came back **enabled** (`state` 0 to 1). It was restored with `state=0`. The earlier "only send changed fields" rule is therefore unsafe: **every write must include `state=<current or desired>`, taken from the latest `all_info.state`**, otherwise a speed or flow-control change can silently bring up a disabled port. The unit has no `flowcontrol` default tested; send the current `fc_cfg` (as 0/1) explicitly too.

**Clear-counters test (port 4, 2026-12-01).** `clear_mib_counter.cgi?port_bitmap=8` returned HTTP 200 with a 43-byte body, an all-zero table in the `mibState.xml` layout (`0,0,0,0,0,;0,0,0,0,0,;0,0,0,0,0,;0,0,0,0,0,`). Port 4's counters were already `0`, so no change was observable there, and the counters of ports 1, 2, 3 and 5 kept increasing normally (the mask did not leak to other ports). Not yet shown: that the call actually zeroes a live port, and whether it clears counters on the device or only moves a display baseline. That needs a live port and loses its history, so it was not run. Do not treat the zero body as the new counter values.

**Reboot test (production unit, 2026-12-04).** One `reboot.cgi?reboot_op=reboot` was accepted without error and the switch answered again within 11 seconds with traffic counters that had started over; no outage was seen at a 4 second poll. Rules that follow: send the command exactly once after a read that proves the session (a login page or a dropped connection after it means the command was taken, and a retry would reboot the switch twice); prove the reboot by an outage **or** by counters that are lower than before; if neither shows within 180 seconds report `node_reboot_failed`; refuse a second reboot while one is pending; a `reboot_node` call that waits for a switch that went down ends only at its own timeout, never at the 180 seconds.

**The write response is the refreshed Port Settings page.** Parse `all_info` from the response and use it as the confirmed new state; this saves a request and avoids a read-after-write race.

### 4.3 Value maps (decoded from the page scripts and checked against live data, 2026-12-01)

| Field                            | Values                                                                                                                                                  | Status                                                  |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- |
| `all_info.state`                 | `0` Disable, `1` Enable                                                                                                                                 | [V]                                                     |
| `all_info.spd_cfg`               | `0` = Automatic negotiation, non-zero = forced speed (the UI shows "Automatic" when `0`)                                                                | [V]                                                     |
| `all_info.ability`               | bitmask of allowed modes: bit0 10M half, bit1 10M full, bit2 100M half, bit3 100M full, bit4 1000M, bit5 2.5G. `31` = all modes up to 1000M (this unit) | [V] from `spd_dx_to_speed_duplex` and the speed options |
| `all_info.fc_cfg`                | `0` Off, non-zero On                                                                                                                                    | [V]                                                     |
| `all_info.mode_cfg`              | `2` on every port (Automatic); `0` half, `1` full                                                                                                       | [I]                                                     |
| `portCur.xml` row 1              | `0`/`1`; the UI renders it through the Disable/Enable table and shows N/A for speed, duplex and flow control when `0`                                   | [V]                                                     |
| `portCur.xml` row 2 speed        | `0` Automatic, `1` 10M, `2` 100M, `3` 1000M, `4` 2.5G                                                                                                   | [V]                                                     |
| `portCur.xml` row 3 duplex       | `0` Half, `1` Full                                                                                                                                      | [V]                                                     |
| `portCur.xml` row 4 flow control | `0` Off, `1` On                                                                                                                                         | [V]                                                     |
| `portCur.xml` row 5 (port type)  | absent on this unit; other models send `type-serdes` pairs such as `1-1` (`0` = copper)                                                                 | [V] source comment                                      |

Live sample (all values from the unit, 5 ports): `portCur.xml` = `1,1,1,0,1,&3,3,2,1,3,&1,1,1,0,1,&1,1,1,1,1,&` and `all_info.state` = `[1,1,1,0,1]`. So ports 1, 2, 3 and 5 are up at 1000M, 1000M, 100M and 1000M, and port 4 is the disabled spare.

**Row 1 is the link state, not the admin state [V].** Test on port 4 (spare, uncabled), 2026-12-01: `all_info.state` went `[1,1,1,0,1]` to `[1,1,1,1,1]` after `port_setting.cgi?port_bit=8&state=1&port_type=0&trunkBitMap=0`, while `portCur.xml` row 1 stayed `0` three seconds later; after restoring `state=0`, both returned to the "before" values. So an enabled port with no cable reads `0` in row 1: expose row 1 as a link (connectivity) sensor and admin state only from `all_info.state`. Link was not tested on a cable plug event, so treat "1 = link up" as verified only for ports 1, 2, 3 and 5 (all connected, all `1`). (This also corrects an earlier discovery note, which attributed a stale `1` to row 1; that value was row 4, flow control.)

Unknown codes must be exposed as raw integers in attributes and never raise.

---|---|---|
| `state` (config) | `0` disabled, `1` enabled | [V] |
| `portCur` row 1 link | `1` up, `0` down | [I] |
| `portCur` row 2 speed | codes `1`, `2`, `3` seen on connected ports | [?] map from UI (item 3) |
| `portCur` row 3 duplex | codes only | [?] |
| `spd_cfg`, `mode_cfg`, `fc_cfg` | numeric | [?] |

Until mapped, expose unknown codes as the raw integer in an attribute and never raise.

---

## 5. Parsing rules

Write the parsers as pure functions with fixtures captured from the real device (store them under `tests/fixtures/`, with MAC, serial and IP redacted).

```python
import re

_VAR = r"var\s+{name}\s*=\s*(\{{.*?\}}|\[.*?\])\s*;"

def parse_js_object(html: str, name: str) -> dict | list:
    """Extract `var <name> = {...};` and convert JS literal to JSON-ish."""
    m = re.search(_VAR.format(name=re.escape(name)), html, re.S)
    if not m:
        raise ParseError(name)
    raw = re.sub(r"([{,]\s*)([A-Za-z_]\w*)\s*:", r'\1"\2":', m.group(1))  # quote keys
    raw = raw.replace("'", '"')
    return json.loads(raw)

def parse_port_cur(text: str, ports: int) -> list[dict]:
    # portCur.xml: rows joined and terminated by "&"; values comma-separated with a trailing comma
    # "1,1,1,0,1,&3,3,2,1,3,&1,1,1,0,1,&1,1,1,1,1,&"  -> drop empty tokens
    rows = [[v for v in r.split(",") if v != ""] for r in text.strip().split("&") if r]
    # mibState.xml: same, but rows separated by ";" (no trailing ";"), values may be 12+ digit ints
    ...
```

Rules:

- Do not use `eval`/`exec` on device output. Quote-and-`json.loads` only; reject on any failure.
- The inline variable is `all_info` on the port page and `data_info` on the system page; both names come from the page source and may differ per firmware, so isolate them in constants.
- Fail closed: a short or malformed body raises `ParseError`, which the coordinator maps to "update failed", not to all-ports-off.
- The number of ports is derived from `len(all_info["state"])`, not configured.
- Treat any response under the sanity threshold as the logged-out stub (section 3.4), before parsing.

---

## 6. Library design (`hisource_s21`)

```
hisource_s21/
  client.py      # HiSourceClient: login, logout, request(), serialisation, retry
  parsers.py     # pure parsing functions (section 5)
  models.py      # frozen dataclasses: DeviceInfo, PortConfig, PortStatus, PortCounters, Snapshot
  errors.py      # AuthError, ConnectionError, ParseError, DeviceBusy, UnsupportedFeature
  const.py       # endpoint paths, regex names, code maps
```

Public API (async):

```python
class HiSourceClient:
    def __init__(self, host: str, username: str, password: str, *, session=None, timeout=10.0): ...
    async def async_login(self) -> None
    async def async_logout(self) -> None
    async def async_get_device_info(self) -> DeviceInfo
    async def async_get_snapshot(self) -> Snapshot          # config + status + counters, sequential
    async def async_set_port_enabled(self, ports: Iterable[int], enabled: bool) -> list[PortConfig]
    async def async_clear_counters(self, ports: Iterable[int] | None = None) -> None
    async def async_reboot(self) -> None
```

Behavioural rules:

1. **One lock per client.** Snapshot reads (3 requests: `sys_portsetting.html`, `portCur.xml`, `mibState.xml`) and writes are all serialised. Coordinator refresh and entity actions can therefore never overlap.
2. **Every write carries `state` and `flowcontrol` explicitly** (a write without `state` enabled a disabled port, section 4.2), plus only the changed speed/duplex/ability fields. Take the current values from a fresh `all_info`, never from a stale snapshot.
3. **Coalesce**: multiple `switch` toggles arriving together become one `port_setting.cgi` call with a combined `port_bit` mask.
4. **No blind retry on writes.** Enable/disable is idempotent (one retry is fine); reboot and counter-clear are not retried. aiohttp itself repeats a GET when the connection drops, so every `.cgi` request passes a client middleware that refuses a second attempt; without it one reboot command arrived twice.
5. **Self-lockout guard**: the library refuses `async_set_port_enabled` for the port that carries the management traffic if the caller marks it as protected (config option "protected ports"). Disabling the uplink from HA severs HA's own control path and can only be undone physically or from the console. Default protected set: none, but the config flow should warn and let the user pick the uplink port.
6. **Reboot** takes the device offline for tens of seconds [?]; the coordinator must mark entities unavailable and re-login afterwards rather than treating it as an auth failure.
7. All requests have a timeout and raise typed errors; no bare `except`.

---

## 7. Home Assistant mapping

- **Integration type:** `device` (as in `manifest.json`) with one config entry per switch, where the ports are entities of that one device (product requirements decision A4); `iot_class: local_polling`; requirement pins the library.
- **Config flow:** host, username, password. Validate by login plus a protected fetch. Unique ID from the device MAC (`macStr`). Support reauth (credentials changed) and reconfigure (new IP). Zeroconf/DHCP discovery is not available from the device, so the flow is manual.
- **Coordinator:** one `DataUpdateCoordinator[Snapshot]`, interval 30 s default (user-adjustable 10–600 s), raises `ConfigEntryAuthFailed` on `AuthError`, `UpdateFailed` on `ConnectionError`/`ParseError`. Device info is fetched once at setup.
- **Entities per port N** (`unique_id = f"{mac}_port{N}_<key>"`, names "Port N ..."):

| Platform                                   | Key                        | State from               | Default  |
| ------------------------------------------ | -------------------------- | ------------------------ | -------- |
| `switch`                                   | `enabled`                  | `all_info.state[N-1]`    | enabled  |
| `binary_sensor` (connectivity)             | `link`                     | `portCur` row 1          | enabled  |
| `sensor`                                   | `speed`                    | `portCur` row 2 (mapped) | enabled  |
| `sensor`                                   | `duplex`, `flow_control`   | `portCur` rows 3, 4      | disabled |
| `sensor` (`data_size`, `total_increasing`) | `rx_bytes`, `tx_bytes`     | `mibState`               | disabled |
| `sensor` (`total_increasing`)              | `rx_packets`, `tx_packets` | `mibState`               | disabled |

- **Configuration card (entity category `config`):** `switch` loop prevention, `switch` jumbo frame, `select` jumbo frame MTU and a `switch` EEE per port (section 4.2a). Writes need an administrator, are audited and publish the confirmed value into the shared snapshot, which fires the events.
- **Device-level:** `binary_sensor` (connectivity) "Connectivity" (on while the last refresh succeeded), `sensor` "Availability", `button` "Reboot" (enabled by default, administrator only, audit logged), the action `reboot_node` (same command, optionally waits for the switch to return) and `button` "Purge counters" (enabled by default), diagnostic sensors for firmware and IP.
- **Hub naming**: the config entry title is `HiSource <model> <last 4 characters of the serial>` (`model` is `hardwareStr`, else `S21-5G`; the MAC suffix replaces an empty serial). The device name is the name set on the switch (`sysnameStr`), else `<model> <suffix>`. Entries that still carry the old automatic title are renamed once; a title the user chose is never changed.
- **Clients** (section 4.1b): the `sensor` "Network clients" counts the unique MAC addresses of the MAC configuration and the learned table and is always on; the `sensor` "Uplink port" shows the inferred uplink. The options flow has a collapsed **Clients** section, all off by default: _Client join and leave events_ (`client_joined` / `client_left` on the "Network client activity" event entity and on the bus, with `client_mac`, `client_name` (the MAC) and `port`; a change must hold for two refreshes and the first table fires nothing), _Track all clients_ (one `device_tracker` per client, disabled by default) and _Consider home_ (seconds, default 180).
- **Counters** are cumulative since device boot or last clear; use `state_class: total_increasing` so HA handles resets.
- **Switch behaviour:** after a successful write use the page returned by the write as the new state (section 4.2) and request a coordinator refresh only for status/counters, to keep within the request budget.
- **Diagnostics:** redact host, MAC, serial, username, password, cookie.

---

## 8. Reliability and performance

- Request budget per poll: 3 GETs (config, status, counters) plus the MAC table scan (one start and normally one read), sequential, about 1–3 s on this device [I]; a refresh that also renews the identity or reads one System Config page stays within 6 requests. Keep the refresh duration under 50 % of the interval, as the technical requirements demand. If the device is slow, poll the counters on a slower cadence than link status.
- Back-off on failure: exponential, 10 s up to 5 min, reset on success. No back-off (a fixed 10 s) while a `reboot_node` call waits for a switch that went down. Entities become `unavailable`, not off.
- Do not poll at the UI's 1.5 s rate.
- Detect "device busy": a timeout during a poll must not trigger re-login (that would burn a session slot); only the stub body does.
- Log request duration at debug level; never log the password or cookie.

---

## 9. Security considerations

These follow the [security architecture requirements](../requirements/security.architecture.requirements.instructions.md); the device itself cannot be hardened, so controls are on the HA side and the network.

| Risk                                                     | Detail                                                              | Mitigation                                                                                                                                                               |
| -------------------------------------------------------- | ------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Cleartext credentials and session                        | HTTP only, password in POST body, cookie in headers                 | Put the switch management interface on an isolated management VLAN; HA reaches it over that VLAN only; document it as a deployment requirement                           |
| State-changing GETs, no CSRF token                       | Any page on the LAN can make a browser fire `reboot.cgi`            | Not fixable on the device. Keep the admin browser session logged out when idle; never browse untrusted sites while logged in; HA must never expose the raw URLs          |
| Session cookie readable by JS                            | Cookie not `HttpOnly`; may be accepted in the URL                   | Never put the token in a URL or log; use the cookie jar only                                                                                                             |
| Credential storage                                       | Needs the admin password                                            | Store only in the config entry (encrypted at rest by the platform), redact in diagnostics; recommend a dedicated account if the Account page allows additional users [?] |
| 16-character credential limit, no lockout info           | Weak brute-force resistance [?]                                     | Use a long random 16-character password; HA must not retry bad credentials in a loop (section 3.4 rule 2)                                                                |
| Self-lockout / outage                                    | Disabling the uplink or rebooting from automations                  | Protected-port guard (section 6, rule 5); reboot disabled by default; no service that accepts arbitrary raw CGI paths                                                    |
| Dangerous pages                                          | Firmware upgrade, factory reset, config restore, account change     | Explicitly out of scope; the library has no method for them                                                                                                              |
| Unverified `Cf-Team` / `Server-Timing: cfReqDur` headers | Look like a Cloudflare artefact on a LAN device; origin unexplained | Confirm whether traffic is being proxied or the device is cloud-connected; do not send credentials until understood                                                      |

Input validation: `port` must be an integer in `1..port_count`; masks are built from validated ports only, never from raw user text; host is validated as an IP or hostname; no user text is ever concatenated into a CGI query without `urlencode`.

---

## 10. Open items to verify (needs an authenticated session)

I did not log in from this session: the `admin` credentials were not supplied and typing a password into the device is something you should do yourself or authorise explicitly. All existing authenticated evidence came from a browser session you had already opened. Please provide the credentials through an environment variable for local testing (never commit them), or run the captures below yourself. Verify, in order:

1. **Login response.** _Partly done:_ after a browser login `document.cookie` holds a 32-character `Cookies` value and protected fetches return data, but `fetch` cannot expose `Set-Cookie`, so the attributes and header remain unconfirmed. Capture the raw `Set-Cookie` of `POST /logon.cgi` (attributes, lifetime, 32-char format), e.g. with `curl -i -c jar.txt -d 'username=admin&password=...&logon=Login' http://192.0.2.21/logon.cgi`, then a `GET /portCur.xml -b jar.txt`.
2. **Session limits.** Maximum concurrent sessions (provoke `login_max`), idle timeout, and whether `logout.cgi` frees the slot immediately.
3. **Value encodings.** _Done (2026-12-01):_ delimiters and code tables (section 4.3) and the speed/duplex write encoding (section 4.2) were decoded from the page scripts. _Still open:_ run one speed/duplex change on a spare port to confirm the decoded query, tell `portCur` row 1 (link vs admin) apart using an enabled, uncabled port, and `reboot.cgi` only on a lab unit. `clear_mib_counter.cgi` is accepted (section 4.2); confirm the effect on a live port if the Clear counters button is shipped.
4. **Parser fixtures.** _Sample captured above for `portCur.xml`, `mibState.xml` and `all_info`; still save_ raw bodies of the four read endpoints (redacted) as test fixtures.
5. **Account page.** Is there a second, lower-privilege account usable for HA? Do not read credential fields from that page without need.
6. **Reboot recovery time**, and whether the cookie survives a reboot (expected no).
7. **`Cf-Team` / `Server-Timing` headers**: identify what generates them (section 9).
8. **Other models** (PoE, SFP): collect `data_info`/`all_info`/`poeinfo_ds` shapes if more units exist, to feed feature detection.

Safe test discipline carried over from discovery: use a spare, disabled, unused port; restore state afterwards; one request at a time.

---

## 11. Testing strategy

- **Unit:** parsers against recorded fixtures; bitmask builder (`ports -> mask`); value maps; error classification (stub body to `AuthError`).
- **Simulated device:** a small `aiohttp` test server that implements `logon.cgi`, the four read endpoints, `port_setting.cgi`, `logout.cgi`, serialises requests, returns the stub when the cookie is missing, and can inject: slow responses, `login_max`, session expiry, malformed bodies. Library and integration tests run against it in CI; no real device in CI.
- **Integration (Home Assistant fixtures):** config flow (success, bad credentials, device unreachable, duplicate MAC), reauth, coordinator back-off, switch toggle coalescing, unload calls `logout.cgi`.
- **Hardware smoke test (manual, opt-in, lab unit only):** read snapshot, toggle a spare port and restore, with credentials supplied via environment variables.

---

## 12. Implementation order

1. Capture fixtures and close items 1–3 of section 10.
2. Library: `parsers.py` and `models.py` with tests.
3. Library: `client.py` (login, protected-fetch verification, lock, relogin), simulated device server.
4. Read-only integration: config flow, coordinator, diagnostics, `binary_sensor`/`sensor`.
5. `switch` per port with protected-port option.
6. Optional: speed/duplex `select`, clear counters, reboot button.

---

## References

- Discovery notes: [`docs/discovery/s21-5g-discovery.md`](../discovery/s21-5g-discovery.md)
- Home Assistant developer documentation: integration file structure, config flow, `DataUpdateCoordinator` (https://developers.home-assistant.io/)
- Integration quality scale (https://developers.home-assistant.io/docs/core/integration-quality-scale/)
- aiohttp client reference, `CookieJar(unsafe=True)` (https://docs.aiohttp.org/en/stable/client_reference.html)
