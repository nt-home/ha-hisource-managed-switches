"""aiohttp application that behaves like the web UI of an S21-5G switch."""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass, field

from aiohttp import web

_PAD = "<!--" + "." * 200 + "-->"
# The real unit serves these two data pages without any session.
UNGATED_PATHS = frozenset({"/portCur.xml", "/mibState.xml"})
STUB_BODY = (
    '<html><head><script>window.location.href="/index.html";</script></head>'
    "<body></body>" + _PAD
)
STUB_BODY = STUB_BODY.ljust(322, " ")[:322]
assert len(STUB_BODY) == 322  # noqa: S101
assert "index.html" in STUB_BODY  # noqa: S101

SECTION_PATHS = (
    "/sys_Ipsetting.html",
    "/vlan_PortBased.html",
    "/cfg_LoopPreventionRpm.html",
    "/cfg_EEEConfig.html",
    "/cfg_JumboFrame.html",
    "/cfg_BandWidthControl.html",
    "/security_StormControlRpm.html",
    "/cfg_PortMirrorRpm.html",
    "/cfg_CloudConnection.html",
    "/security_Maccfg.html",
)
PROTECTED_PATHS = (
    *SECTION_PATHS,
    "/sys_SystemInfoRpm.html",
    "/sys_portsetting.html",
    "/portCur.xml",
    "/mibState.xml",
    "/port_setting.cgi",
    "/clear_mib_counter.cgi",
    "/freshdynamicmac.cgi",
    "/dynamicmacentry.xml",
    "/reboot.cgi",
    "/loop_prevention_set.cgi",
    "/jumboframeSet.cgi",
    "/eeeSet.cgi",
    "/logout.cgi",
)


@dataclass
class RecordedRequest:
    """One request seen by the emulator."""

    method: str
    path: str
    query: dict[str, str]
    form: dict[str, str]
    cookie: str | None
    stubbed: bool = False


@dataclass
class SwitchEmulator:
    """Mutable state and fault switches of the emulated switch."""

    username: str = "admin"
    password: str = "example-pass"  # noqa: S105
    state: list[int] = field(default_factory=lambda: [1, 1, 1, 0, 1])
    link: list[int] = field(default_factory=lambda: [1, 1, 1, 0, 1])
    speed: list[int] = field(default_factory=lambda: [3, 3, 2, 1, 3])
    duplex: list[int] = field(default_factory=lambda: [1, 1, 1, 0, 1])
    flow: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    trunk: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    tx_bytes: list[int] = field(default_factory=lambda: [2**63, 20, 300, 0, 2**64 - 1])
    # System Config (values of the reference unit).
    eee_bits: int = 0x1F
    loop_enabled: int = 1
    loop_states: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    stp: int = 0
    vlan_state: int = 3
    jumbo: tuple[int, int] = (1, 9)
    ingress: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    egress: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    storm_state: list[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    mirror: list[int] = field(default_factory=lambda: [0, 0])
    cloud: int = 0
    dhcp: int = 0
    # Learned MAC addresses: (mac without separators, port number).
    macs: list[tuple[str, int]] = field(
        default_factory=lambda: [
            ("001234339a88", 3),
            ("0050561a00ab", 5),
            ("001300037f84", 2),
        ]
    )
    # MAC configuration (static bindings): (mac without separators, port number).
    static_macs: list[tuple[str, int]] = field(default_factory=list)
    # Number of entry polls that answer "still scanning" after a scan start.
    scan_polls: int = 0
    _scan_left: int = 0
    # Fault injection.
    delay: float = 0.0
    login_max: bool = False
    mac: str = "AA-BB-CC-DD-EE-FF"
    # Paths that act on the request and then drop the connection without an answer.
    drop_paths: set[str] = field(default_factory=set)
    stub_paths: set[str] = field(default_factory=set)
    cookie_suffix: str = ""
    chunked_paths: set[str] = field(default_factory=set)
    redirect_paths: set[str] = field(default_factory=set)
    redirect_target: str = "/index.html"
    overrides: dict[str, str | bytes] = field(default_factory=dict)
    # Observations.
    requests: list[RecordedRequest] = field(default_factory=list)
    sessions: set[str] = field(default_factory=set)
    max_concurrent: int = 0
    _in_flight: int = 0

    # ----------------------------------------------------------------- helpers
    def paths(self) -> list[str]:
        """Return the paths requested so far, in order."""
        return [request.path for request in self.requests]

    def calls(self, path: str) -> list[RecordedRequest]:
        """Return the recorded requests for one path."""
        return [request for request in self.requests if request.path == path]

    def expire_sessions(self) -> None:
        """Forget every session, as after a switch reboot or timeout."""
        self.sessions.clear()

    @property
    def stub_count(self) -> int:
        """Number of requests that were answered with the redirect stub."""
        return sum(request.stubbed for request in self.requests)

    # ------------------------------------------------------------- page bodies
    def _array(self, values: list[int]) -> str:
        return "[" + ",".join(str(v) for v in values) + "]"

    def system_info(self) -> str:
        """Return the System Info page."""
        return (
            "<html><script>\n"
            f"var data_info = {{sysnameStr:'Lab switch',macStr:'{self.mac}',"
            "snStr:'SN0001',ipStr:'192.0.2.21',netmaskStr:'255.255.255.0',"
            "gatewayStr:'192.0.2.1',dnsStr:'192.0.2.1',"
            "firmwareStr:'V2.0.1_20250416',hardwareStr:'AN8855'};\n"
            "</script></html>"
        )

    def port_settings(self) -> str:
        """Return the Port Settings page (also the write response)."""
        count = len(self.state)
        return (
            "<html><script>\n"
            f"var all_info = {{state:{self._array(self.state)},"
            f"spd_cfg:{self._array([0] * count)},"
            f"mode_cfg:{self._array([2] * count)},"
            f"fc_cfg:{self._array(self.flow)},"
            f"ability:{self._array([31] * count)},"
            f"trunk_info:{self._array(self.trunk)}}};\n"
            "</script></html>"
        )

    def section(self, path: str) -> str:
        """Return one System Config page (script data block only)."""
        arr = self._array
        zeros = arr([0] * len(self.state))
        bodies = {
            "/sys_Ipsetting.html": (
                f"var ip_ds={{state:{self.dhcp},vlan:1,maxVlan:4094,autodnsstate:0,"
                "ipStr:['192.0.2.21'],netmaskStr:['255.255.255.0'],"
                "gatewayStr:['192.0.2.1'],dnsStr:['192.0.2.1'],};"
            ),
            "/vlan_PortBased.html": f"var vlanState = {self.vlan_state};",
            "/cfg_LoopPreventionRpm.html": (
                f'var lpEn = [{self.loop_enabled}];var recTime = ["00:00"];'
                f"var portState = {arr(self.loop_states)[:-1]},];"
                f"var stpEn = {self.stp};"
            ),
            "/cfg_EEEConfig.html": (
                f"var eeeinfo_ds = {{ portNum:{len(self.state)}, "
                f"enable_bit:0x{self.eee_bits:X},}};"
            ),
            "/cfg_JumboFrame.html": (
                f"var jumboinfo_ds = {{ enable:{self.jumbo[0]},"
                f" mtusize:{self.jumbo[1]}}};"
            ),
            "/cfg_BandWidthControl.html": (
                f"var portspeed_info = {{ingress:{arr(self.ingress)}, "
                f"eggress:{arr(self.egress)}}};"
            ),
            "/security_StormControlRpm.html": (
                f"var sc_info={{BCstate:{arr(self.storm_state)},UCstate:{zeros},"
                f"MCstate:{zeros},BCmode:{zeros},MCmode:{zeros},UCmode:{zeros},"
                f"BCspeed:{zeros},MCspeed:{zeros},UCspeed:{zeros},}}</script>"
            ),
            "/cfg_PortMirrorRpm.html": (
                f"var mirr_info = {{mirrEn:{arr(self.mirror)}}};"
            ),
            "/cfg_CloudConnection.html": f"var mqttd_ds = {{ enable:{self.cloud}}};",
            "/security_Maccfg.html": self.static_page(),
        }
        return f"<html><script>\n{bodies[path]}\n</script></html>"

    def static_page(self) -> str:
        """Return the data blocks of security_Maccfg.html (MAC configuration)."""
        rows = "".join(
            f"{{idx:{i},vids:1,mac:'{mac}',port:{port}}},"
            for i, (mac, port) in enumerate(self.static_macs, 1)
        )
        return (
            "</script><script>var staticinfo_ds={sys_mac:'0a0b0c0d0e0f',"
            f"mac_info:[{rows}],hostnum:{len(self.static_macs)},maxhostnum:32,}};"
        )

    def mac_table(self) -> str:
        """Return dynamicmacentry.xml: ``result;rows;vid,mac,0x<bits>,age;...``."""
        if self._scan_left > 0:
            self._scan_left -= 1
            return "1;0; ;"
        rows = "".join(f"1,{mac},0x{1 << port:x},300;" for mac, port in self.macs)
        return f"5;{len(self.macs)};{rows}"

    def port_status(self) -> str:
        """Return portCur.xml."""
        rows = (self.link, self.speed, self.duplex, self.flow)
        return "".join("".join(f"{v}," for v in row) + "&" for row in rows)

    def counters(self) -> str:
        """Return mibState.xml."""
        count = len(self.state)
        rows = (
            self.tx_bytes,
            [200 * (i + 1) for i in range(count)],
            [i + 1 for i in range(count)],
            [i + 2 for i in range(count)],
        )
        return ";".join("".join(f"{v}," for v in row) for row in rows)

    # ---------------------------------------------------------------- handlers
    async def _login(self, request: web.Request) -> web.Response:
        form = {k: str(v) for k, v in (await request.post()).items()}
        self._record(request, form)
        if self.login_max:
            return web.Response(text="<html><script>login_max();</script></html>")
        response = web.Response(text="<html>login</html>")
        if form.get("username") == self.username and (
            form.get("password") == self.password
        ):
            token = secrets.token_hex(16)
            token += self.cookie_suffix
            self.sessions.add(token)
            # Raw header like the real switch (no quoting of special characters).
            response.headers.add("Set-Cookie", f"Cookies={token}")
        return response

    def _record(
        self, request: web.Request, form: dict[str, str] | None = None
    ) -> RecordedRequest:
        recorded = RecordedRequest(
            method=request.method,
            path=request.path,
            query=dict(request.query),
            form=form or {},
            cookie=request.cookies.get("Cookies"),
        )
        self.requests.append(recorded)
        return recorded

    async def _protected(self, request: web.Request) -> web.StreamResponse:
        recorded = self._record(request)
        self._in_flight += 1
        self.max_concurrent = max(self.max_concurrent, self._in_flight)
        try:
            await asyncio.sleep(self.delay or 0.002)
            path = request.path
            gated = path not in UNGATED_PATHS
            if (gated and recorded.cookie not in self.sessions) or (
                path in self.stub_paths
            ):
                recorded.stubbed = True
                return web.Response(text=STUB_BODY)
            if path in self.drop_paths:
                assert request.transport is not None  # noqa: S101
                request.transport.abort()
            if path in self.redirect_paths:
                raise web.HTTPFound(self.redirect_target)
            if path in self.chunked_paths:
                return await self._stream(request, self._dispatch(request))
            if path in self.overrides:
                body = self.overrides[path]
                if isinstance(body, bytes):
                    return web.Response(body=body)
                return web.Response(text=body)
            return web.Response(text=self._dispatch(request))
        finally:
            self._in_flight -= 1

    async def _stream(self, request: web.Request, text: str) -> web.StreamResponse:
        """Answer in small chunks with pauses, like a slow chunked device."""
        response = web.StreamResponse()
        response.enable_chunked_encoding()
        await response.prepare(request)
        for start in range(0, len(text), 25):
            await response.write(text[start : start + 25].encode())
            await asyncio.sleep(0.005)
        await response.write_eof()
        return response

    def _dispatch(self, request: web.Request) -> str:
        path = request.path
        if path == "/sys_SystemInfoRpm.html":
            return self.system_info()
        if path == "/sys_portsetting.html":
            return self.port_settings()
        if path in SECTION_PATHS:
            return self.section(path)
        if path == "/portCur.xml":
            return self.port_status()
        if path == "/mibState.xml":
            return self.counters()
        if path == "/port_setting.cgi":
            return self._write(request)
        if path == "/freshdynamicmac.cgi":
            self._scan_left = self.scan_polls
            return "1;0; ;"
        if path == "/dynamicmacentry.xml":
            return self.mac_table()
        if path in ("/loop_prevention_set.cgi", "/jumboframeSet.cgi", "/eeeSet.cgi"):
            return self._write_feature(request)
        if path == "/clear_mib_counter.cgi":
            return "0,0,0,0,0,;0,0,0,0,0,;0,0,0,0,0,;0,0,0,0,0,"
        if path == "/reboot.cgi":
            self.sessions.clear()
            return "<html>rebooting</html>"
        self.sessions.discard(request.cookies.get("Cookies", ""))
        return "<html>bye</html>"

    def _write(self, request: web.Request) -> str:
        query = request.query
        mask = int(query["port_bit"])
        for index in range(len(self.state)):
            if mask & (1 << index):
                if "state" in query:
                    self.state[index] = int(query["state"])
                if "flowcontrol" in query:
                    self.flow[index] = int(query["flowcontrol"])
        return self.port_settings()

    def _write_feature(self, request: web.Request) -> str:
        """Apply a feature write like the switch: the answer is not the page."""
        query = request.query
        if request.path == "/loop_prevention_set.cgi":
            if int(query["lpEn"]) == 1 and self.stp:
                return "<html>refused</html>"
            self.loop_enabled = int(query["lpEn"])
        elif request.path == "/jumboframeSet.cgi":
            self.jumbo = (int(query["jumboframe_en"]), int(query["mtu_size"]))
        else:
            bits = int(query["portBit"])
            self.eee_bits = (
                self.eee_bits | bits if query["state"] == "1" else self.eee_bits & ~bits
            )
        return "<html>ok</html>"

    def make_app(self) -> web.Application:
        """Build the aiohttp application."""
        app = web.Application()
        app.router.add_post("/logon.cgi", self._login)
        for path in PROTECTED_PATHS:
            app.router.add_get(path, self._protected)
        return app
