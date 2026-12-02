"""Config, reauthentication, reconfiguration and options flows."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.helpers.selector import (
    AreaSelector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .application.audit import audit
from .application.credentials import (
    async_decrypt_settings,
    async_encrypt_settings,
)
from .application.onboarding import async_probe_device
from .const import (
    CONF_AREA_ID,
    CONF_SSL,
    CONF_VERIFY_SSL,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_PORT_HTTP,
    DEFAULT_PORT_HTTPS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SSL,
    DEFAULT_USERNAME,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    OPT_PROTECTED_PORTS,
    OPT_SCAN_INTERVAL,
)
from .domain.errors import (
    CannotConnectError,
    CertificateError,
    DeviceError,
    InvalidAuthError,
    InvalidHostError,
    InvalidInputError,
    MaxSessionsError,
    UnsupportedDeviceError,
)
from .domain.models import ConnectionSettings
from .domain.validation import parse_endpoint, validate_host

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .coordinator import HiSourceConfigEntry

USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Optional(CONF_PORT): int,
        probatio.Required(CONF_USERNAME, default=DEFAULT_USERNAME): str,
        probatio.Required(probatio.Secret(CONF_PASSWORD)): str,
        probatio.Required(CONF_SSL, default=DEFAULT_SSL): bool,
    }
)
TLS_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL): bool}
)
AREA_SCHEMA = probatio.Schema({probatio.Optional(CONF_AREA_ID): AreaSelector()})
REAUTH_SCHEMA = probatio.Schema(
    {probatio.Required(probatio.Secret(CONF_PASSWORD)): str}
)
RECONFIGURE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): str,
        probatio.Required(CONF_PORT): int,
        probatio.Required(CONF_SSL): bool,
        probatio.Required(CONF_VERIFY_SSL): bool,
        probatio.Required(probatio.Secret(CONF_PASSWORD)): str,
    }
)


def _error_key(exc: DeviceError) -> str:
    """Map a domain error to a translation key for ``errors["base"]``."""
    mapping: tuple[tuple[type[DeviceError], str], ...] = (
        (InvalidHostError, "invalid_host"),
        (InvalidInputError, "invalid_input"),
        (InvalidAuthError, "invalid_auth"),
        (CertificateError, "certificate_error"),
        (MaxSessionsError, "max_sessions"),
        (UnsupportedDeviceError, "unsupported_device"),
        (CannotConnectError, "cannot_connect"),
    )
    for error_type, key in mapping:
        if isinstance(exc, error_type):
            return key
    return "unknown"


def _default_port(ssl: bool, port: int | None) -> int:
    if port is not None:
        return port
    return DEFAULT_PORT_HTTPS if ssl else DEFAULT_PORT_HTTP


class HiSourceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Guided setup of one switch."""

    VERSION = 1
    MINOR_VERSION = CONFIG_ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        """Initialise flow state (kept in memory only)."""
        self._settings: ConnectionSettings | None = None
        self._title = ""
        self._mac = ""

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> HiSourceOptionsFlow:
        """Return the options flow."""
        return HiSourceOptionsFlow()

    async def _async_probe(self, settings: ConnectionSettings) -> tuple[str, str] | str:
        """Probe and return (mac, name) or an error key."""
        try:
            identity = await async_probe_device(self.hass, settings)
        except DeviceError as exc:
            audit("setup", "failure")
            return _error_key(exc)
        return identity.mac, identity.name

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the connection details."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                endpoint = parse_endpoint(user_input[CONF_HOST])
            except InvalidHostError:
                errors["base"] = "invalid_host"
            else:
                # A URL decides the scheme and port; otherwise the form fields do.
                ssl = (
                    endpoint.ssl
                    if endpoint.ssl is not None
                    else bool(user_input[CONF_SSL])
                )
                port = endpoint.port or user_input.get(CONF_PORT)
                settings = ConnectionSettings(
                    host=endpoint.host,
                    port=_default_port(ssl, port),
                    username=user_input[CONF_USERNAME],
                    password=user_input[CONF_PASSWORD],
                    ssl=ssl,
                    verify_ssl=DEFAULT_VERIFY_SSL,
                )
                if ssl:
                    self._settings = settings
                    return await self.async_step_tls()
                result = await self._async_connect(settings)
                if isinstance(result, str):
                    errors["base"] = result
                else:
                    return result
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA,
                user_input
                and {k: v for k, v in user_input.items() if k != CONF_PASSWORD},
            ),
            errors=errors,
        )

    async def async_step_tls(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask whether to verify the certificate (shown only when SSL is on)."""
        errors: dict[str, str] = {}
        assert self._settings is not None  # noqa: S101
        if user_input is not None:
            settings = replace(self._settings, verify_ssl=user_input[CONF_VERIFY_SSL])
            result = await self._async_connect(settings)
            if isinstance(result, str):
                errors["base"] = result
            else:
                return result
        return self.async_show_form(
            step_id="tls", data_schema=TLS_SCHEMA, errors=errors
        )

    async def _async_connect(
        self, settings: ConnectionSettings
    ) -> ConfigFlowResult | str:
        probe = await self._async_probe(settings)
        if isinstance(probe, str):
            return probe
        self._mac, name = probe
        await self.async_set_unique_id(self._mac)
        self._abort_if_unique_id_configured()
        self._settings = settings
        self._title = name or f"HiSource {self._mac[-5:]}"
        audit("setup", "success")
        return await self.async_step_area()

    async def async_step_area(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for an area and create the entry."""
        assert self._settings is not None  # noqa: S101
        if user_input is None:
            return self.async_show_form(step_id="area", data_schema=AREA_SCHEMA)
        data = await async_encrypt_settings(self.hass, self._settings)
        data[CONF_AREA_ID] = user_input.get(CONF_AREA_ID)
        return self.async_create_entry(title=self._title, data=data)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password only."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                current = await async_decrypt_settings(self.hass, entry.data)
                identity = await async_probe_device(
                    self.hass, replace(current, password=user_input[CONF_PASSWORD])
                )
            except DeviceError as exc:
                errors["base"] = _error_key(exc)
            else:
                await self.async_set_unique_id(identity.mac)
                self._abort_if_unique_id_mismatch()
                audit("reauthentication", "success", entry.entry_id)
                fresh = await async_encrypt_settings(
                    self.hass, replace(current, password=user_input[CONF_PASSWORD])
                )
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: fresh[CONF_PASSWORD]}
                )
        return self.async_show_form(
            step_id="reauth_confirm", data_schema=REAUTH_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change address, port and TLS options; the MAC must stay the same."""
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        try:
            current = await async_decrypt_settings(self.hass, entry.data)
        except DeviceError:
            return self.async_abort(reason="secret_unavailable")
        if user_input is not None:
            try:
                endpoint = parse_endpoint(user_input[CONF_HOST])
                settings = replace(
                    current,
                    host=endpoint.host,
                    port=endpoint.port or user_input[CONF_PORT],
                    ssl=(
                        endpoint.ssl
                        if endpoint.ssl is not None
                        else user_input[CONF_SSL]
                    ),
                    verify_ssl=user_input[CONF_VERIFY_SSL],
                    password=user_input[CONF_PASSWORD],
                )
                identity = await async_probe_device(self.hass, settings)
            except DeviceError as exc:
                errors["base"] = _error_key(exc)
            else:
                await self.async_set_unique_id(identity.mac)
                self._abort_if_unique_id_mismatch()
                audit("reconfiguration", "success", entry.entry_id)
                host = validate_host(settings.host)
                data = await async_encrypt_settings(
                    self.hass, replace(settings, host=host)
                )
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA,
                {
                    CONF_HOST: current.host,
                    CONF_PORT: current.port,
                    CONF_SSL: current.ssl,
                    CONF_VERIFY_SSL: current.verify_ssl,
                },
            ),
            errors=errors,
        )


class HiSourceOptionsFlow(OptionsFlowWithReload):
    """Refresh interval and protected ports."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and store the options."""
        entry: HiSourceConfigEntry = self.config_entry
        if user_input is not None:
            audit("options", "success", entry.entry_id)
            return self.async_create_entry(data=user_input)
        count = 8
        runtime = getattr(entry, "runtime_data", None)
        if runtime is not None and runtime.data is not None:
            count = len(runtime.data.ports)
        schema = probatio.Schema(
            {
                probatio.Required(
                    OPT_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
                ): probatio.All(
                    int, probatio.Range(MIN_SCAN_INTERVAL, MAX_SCAN_INTERVAL)
                ),
                probatio.Optional(OPT_PROTECTED_PORTS, default=[]): SelectSelector(
                    SelectSelectorConfig(
                        options=[str(n) for n in range(1, count + 1)],
                        multiple=True,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                schema, dict(entry.options)
            ),
        )
