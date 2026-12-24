# HiSource S21-5G — Discovery Notes (unauthenticated phase)

Date: 2026-12-01. Target: 192.0.2.21 (example address). No login was performed; all probes were read-only.

## Network surface

- TCP 80 open (HTTP only). TCP 22, 23, 443, 830, 8080, 8443, 502, 1883, 5683, 8000, 8081, 9000 closed.
- UDP 161: no reply to SNMP v2c `sysDescr` GET with communities `public` and `private`
  (SNMP disabled, filtered, or a non-default community). Unconfirmed either way.
- Response headers include `Cf-Team` and `Server-Timing: cfReqDur` — origin unknown, to be explained.

## Web UI

- Title `S21-5G`, copyright 2021. Login: `POST /logon.cgi` (form fields `username`, `password`, max 16 chars each).
  Language switch: `languagechange.cgi?lang_sel=`.
- Errors: wrong credentials (`spn_error1`), session timeout (`spn_error5`), **maximum connections reached** (`login_max`).
- Every `*.html` page without a session returns a 322-byte stub that redirects to `index.html`.
- Page map (from `str_info_english.js`, served unauthenticated):
  - System: `sys_SystemInfoRpm`, `sys_Ipsetting`, `sys_Account`, `sys_portsetting`, `sys_OpticalModuleStatus`
  - PoE: `cfg_POEConfig` (global "POE state"), `POECls` (classification)
  - Config: `cfg_SnmpRpm` (v1/v2c, read/write/trap community, traps), `cfg_LldpConfigRpm`, `cfg_LldpNeighborRpm`,
    `cfg_PortMirrorRpm`, `cfg_PortTrunkRpm`, `cfg_SpanningTree`, `cfg_igmpSnoopingRpm`, `cfg_LoopPreventionRpm`,
    `cfg_EEEConfig`, `cfg_JumboFrame`, `cfg_BandWidthControl`, `cfg_CloudConnection`
  - QoS / VLAN / Security: `qos_BasicRpm`, `qos_AdvanceRpm`, `vlan_PortBased`, `vlan_MTU`, `vlan_Surveillance`,
    `security_Cablediag`, `security_Macaddress`, `security_Maccfg`, `security_Monitor`,
    `security_StormControlRpm`, `security_DhcpSnooping`
  - Tools: `tools_reboot`, `tools_configuration`, `tools_FirmwareUpgrade`, `tools_RestoreToFactory`, `tools_icmpClient`

## Open questions (need an authenticated session)

1. How the session is carried (cookie name, flags, lifetime) and the maximum concurrent sessions.
2. How data pages are populated: inline JS variables vs `.cgi` XHR; the request/response formats.
3. PoE: is control per port or only a global state? What power/status data is readable?
4. Is SNMP enabled, and with which communities and MIB coverage (IF-MIB, POWER-ETHERNET-MIB)?
5. What `cfg_CloudConnection` does and whether it is on.
6. Firmware version and port count/layout (`sys_SystemInfoRpm`).

---

# Authenticated phase (read-only, user logged in via browser pane)

## Device (this unit)

- Hardware/sysname `AN8855` (Airoha switch SoC), firmware `V2.0.1_20250416`, **5 copper ports**, no PoE, no SFP in use.
- The firmware string table is shared across models. **The menu on this unit is much smaller than the string table suggests**:
  System Info, IP, Account, Port Settings, Port Isolate, Port Trunk, Loop Prevention, Port Mirror, Speed Limit,
  Jumbo Frame, EEE, Cloud Connection, Port-based VLAN, 802.1Q VLAN, QoS, MAC Manage, Storm Control,
  Traffic Monitor, Tools (upgrade, backup, reset, save, reboot). **No PoE, SNMP, LLDP, cable diag, IGMP menus.**
- `cfg_POEConfig.html` exists but its data object `poeinfo_ds` is undefined here, so PoE is not available on this model.
- Cloud Connection (`mqttd`) is **disabled** (`mqttd_ds.enable = 0`).

## Protocol facts

- Session: cookie named `Cookies` (readable from JS, i.e. not HttpOnly). Pages call `logout.cgi` to end it.
  Write calls from the cloud page append `document.cookie` to the query string, so the session token may also be accepted in the URL.
- Reads are plain GETs, returned as simple strings or inline JS:
  | Endpoint | Content |
  |---|---|
  | `/sys_SystemInfoRpm.html` | inline `var data_info = {sysnameStr, macStr, snStr, ipStr, netmaskStr, gatewayStr, dnsStr, firmwareStr, hardwareStr}` |
  | `/portCur.xml` | 4 `&`-separated rows x 5 ports: state, speed, duplex, flow-control (the page's 5th `port type` row is absent here). Page polls it every 1.5 s |
  | `/mibState.xml` | 4 `;`-separated rows x 5 ports: tx bytes, rx bytes, tx packets, rx packets (64-bit counters) |
  | `/sys_portsetting.html` | inline `all_info = {state, spd_cfg, mode_cfg, fc_cfg, ability, trunk_info}` (per-port configuration) |
- Writes are GETs (no CSRF token, no POST):
  - `port_setting.cgi?port_bit=...&trunkBitMap=...` (port enable/speed/duplex/flow control; exact parameter format not yet captured)
  - `clear_mib_counter.cgi?port_bitmap=`
  - `mqttdSet.cgi?mqttd_en=0|1`
  - `reboot.cgi?reboot_op=reboot`
- The device is slow and serialises requests: several parallel fetches timed out; single sequential requests succeed. `cfg_SnmpRpm.html` timed out once.

## Not yet verified

- Exact `port_setting.cgi` parameter encoding and the numeric meaning of state/speed/duplex values (need one observed change).
- Session lifetime, max concurrent sessions, and how login (`logon.cgi` POST) returns the cookie.
- Account page deliberately not read (may expose credentials).

---

# Write test (2026-12-01, port 4, disabled and unused, restored afterwards)

- Enable: `GET /port_setting.cgi?port_bit=8&state=1&port_type=0&trunkBitMap=0` -> HTTP 200. `all_info.state` changed `[1,1,1,0,1]` -> `[1,1,1,1,1]`.
- Disable (restore): same URL with `state=0` -> HTTP 200. `all_info.state` back to `[1,1,1,0,1]`. Other ports untouched.
- `port_bit` is a **bitmask** (port N = `1 << (N-1)`; port 4 = 8); several ports can be set in one call.
- Only changed fields are sent (`state`, `speed`, `duplex`, `flowcontrol`, `ability`). For a pure enable/disable, `state` is enough.
- `port_type=0` (copper) for all five ports; `trunkBitMap=0` (no trunks configured).
- The write response is the refreshed Port Settings page, so **configured state is read from the inline `all_info.state`**, not from `/portCur.xml`.
- `/portCur.xml` rows are **live status** (row 1 link state, row 2 speed code, row 3 duplex code, row 4 flow-control). Its 4th row for port 4 stayed `1` after the restore (stale until link changes), so do not infer admin state from it.
- Speed codes seen: 3 and 2 and 1 for the connected ports (meaning of each value still to be mapped from the UI).

---

# Login capture (2026-12-01)

- Browser network log: login is `POST /logon.cgi` -> HTTP 200 (form fields `username`, `password`, `logon`; urlencoded). Response headers/body were not exposed by the pane.
- A script hook meant to record the response was lost when the page navigated (should have used `sessionStorage`); not repeated.
- **Cookie behaviour:** a cookie named `Cookies` already exists on the login page _before_ login (value length 23) and is
  **replaced after a successful login (value length 32)**. No `Set-Cookie` header appeared on unauthenticated GETs (`/`, `logout.cgi`)
  and no page script sets cookies, so the new cookie most likely arrives as `Set-Cookie` on the `logon.cgi` response (unconfirmed).
- **Auth is keyed on the cookie, not the client IP:** cookie-less `curl` requests from the same machine (a dummy-credential login
  and `logout.cgi`) did not affect the logged-in browser session.
- A login with dummy credentials returned HTTP 200 and the normal login page with no extra error marker in the HTML
  (`logonInfo = new Array(0, 0, 0)`), so **login failure cannot be detected from the status code or that array**; the client must
  verify success by fetching a protected page (e.g. `/portCur.xml` returns data vs the 322-byte redirect stub).
