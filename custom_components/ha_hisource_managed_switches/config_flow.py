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
from homeassistant.data_entry_flow import section
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.selector import (
    AreaSelector,
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .application.audit import audit
from .application.credentials import (
    async_decrypt_settings,
    async_encrypt_settings,
)
from .application.onboarding import async_pin_certificate, async_probe_device
from .const import (
    CONF_AREA_ID,
    CONF_PIN_CERTIFICATE,
    CONF_SSL,
    CONF_VERIFY_SSL,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_CONSIDER_HOME,
    DEFAULT_PIN_CERTIFICATE,
    DEFAULT_PORT_HTTP,
    DEFAULT_PORT_HTTPS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SLOW_INTERVAL,
    DEFAULT_SSL,
    DEFAULT_USERNAME,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MAX_CONSIDER_HOME,
    MAX_SCAN_INTERVAL,
    MAX_SLOW_INTERVAL,
    MIN_CONSIDER_HOME,
    MIN_SCAN_INTERVAL,
    MIN_SLOW_INTERVAL,
    OPT_CLIENT_EVENTS,
    OPT_CONSIDER_HOME,
    OPT_PROTECTED_PORTS,
    OPT_SCAN_INTERVAL,
    OPT_SLOW_INTERVAL,
    OPT_TRACK_ALL,
    SECTION_CLIENTS,
    SECTION_DEVICE,
    SECTION_PORTS,
    SECTION_REFRESH,
)
from .domain.errors import (
    CannotConnectError,
    CertificateError,
    CertificateMismatchError,
    DeviceError,
    InvalidAuthError,
    InvalidHostError,
    InvalidInputError,
    MaxSessionsError,
    SecretUnavailableError,
    UnsupportedDeviceError,
)
from .domain.models import ConnectionSettings, DeviceIdentity
from .domain.validation import parse_endpoint, validate_host

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .coordinator import HiSourceConfigEntry

_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
_PORT = NumberSelector(
    NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
)
_SECONDS = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SCAN_INTERVAL,
        max=MAX_SCAN_INTERVAL,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)
_MINUTES = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SLOW_INTERVAL,
        max=MAX_SLOW_INTERVAL,
        step=1,
        unit_of_measurement="min",
        mode=NumberSelectorMode.BOX,
    )
)

_CONSIDER_HOME = NumberSelector(
    NumberSelectorConfig(
        min=MIN_CONSIDER_HOME,
        max=MAX_CONSIDER_HOME,
        step=1,
        unit_of_measurement="s",
        mode=NumberSelectorMode.BOX,
    )
)

# One page: address, login and both TLS toggles (the port is optional).
USER_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Optional(CONF_PORT): _PORT,
        probatio.Required(CONF_USERNAME, default=DEFAULT_USERNAME): TextSelector(),
        probatio.Required(probatio.Secret(CONF_PASSWORD)): _PASSWORD,
        probatio.Required(CONF_SSL, default=DEFAULT_SSL): BooleanSelector(),
        probatio.Required(
            CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL
        ): BooleanSelector(),
        probatio.Required(
            CONF_PIN_CERTIFICATE, default=DEFAULT_PIN_CERTIFICATE
        ): BooleanSelector(),
    }
)
REAUTH_SCHEMA = probatio.Schema(
    {probatio.Required(probatio.Secret(CONF_PASSWORD)): _PASSWORD}
)
# The setup fields again; an empty password keeps the stored one.
RECONFIGURE_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST): TextSelector(),
        probatio.Optional(CONF_PORT): _PORT,
        probatio.Optional(probatio.Secret(CONF_PASSWORD)): _PASSWORD,
        probatio.Required(CONF_SSL): BooleanSelector(),
        probatio.Required(CONF_VERIFY_SSL): BooleanSelector(),
        probatio.Required(CONF_PIN_CERTIFICATE): BooleanSelector(),
    }
)


def _error_key(exc: DeviceError) -> str:
    """Map a domain error to a translation key for ``errors["base"]``."""
    mapping: tuple[tuple[type[DeviceError], str], ...] = (
        (InvalidHostError, "invalid_host"),
        (InvalidInputError, "invalid_input"),
        (InvalidAuthError, "invalid_auth"),
        (CertificateMismatchError, "certificate_changed"),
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


def _port_value(raw: Any) -> int | None:
    """Return the typed port, or None when the box was left empty."""
    if raw is None or raw == "":
        return None
    return _whole_number(raw, "port")


def _whole_number(raw: Any, field: str) -> int:
    """Return a whole number; the number box lets fractions and NaN through.

    Raises:
        InvalidInputError: The value is not a whole number.
    """
    try:
        number = int(raw)
    except (ValueError, OverflowError) as exc:
        raise InvalidInputError(field) from exc
    if number != raw:
        raise InvalidInputError(field)
    return number


def _settings_from_input(
    user_input: Mapping[str, Any], username: str, password: str
) -> ConnectionSettings:
    """Build the connection settings from the shared connection form.

    A URL in the host field decides the scheme and port; otherwise the form
    fields do, and an empty port means 80 (443 with SSL).
    """
    endpoint = parse_endpoint(user_input[CONF_HOST])
    ssl = endpoint.ssl if endpoint.ssl is not None else bool(user_input[CONF_SSL])
    port = endpoint.port
    if endpoint.ssl is None:
        port = _port_value(user_input.get(CONF_PORT))
    return ConnectionSettings(
        host=endpoint.host,
        port=_default_port(ssl, port),
        username=username,
        password=password,
        ssl=ssl,
        verify_ssl=bool(user_input[CONF_VERIFY_SSL]),
    )


async def _async_with_pin(
    settings: ConnectionSettings, *, pin: bool, keep: str | None = None
) -> ConnectionSettings:
    """Return the settings with the certificate pin the form asks for.

    A pin only applies to HTTPS without verification (verification replaces it).
    ``keep`` is an earlier pin that stays; without it the certificate the switch
    presents now is read, before any password is sent (trust on first use).
    """
    if not settings.ssl or settings.verify_ssl:
        return replace(settings, fingerprint=None)
    if keep is None and pin:
        keep = await async_pin_certificate(settings.host, settings.port)
    return replace(settings, fingerprint=keep)


def _without_password(user_input: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return the input without the password, so a form never shows it again."""
    if user_input is None:
        return None
    return {k: v for k, v in user_input.items() if k != CONF_PASSWORD}


def _audit_certificate_bypass(
    settings: ConnectionSettings, entry_id: str | None = None
) -> None:
    if settings.ssl and not settings.verify_ssl:
        outcome = "pinned" if settings.fingerprint else "disabled"
        audit("certificate_verification", outcome, entry_id)


def _target_changed(settings: ConnectionSettings, current: ConnectionSettings) -> bool:
    """Return True when the new settings point at another address or scheme."""
    return (
        settings.host.lower() != current.host.lower()
        or settings.port != current.port
        or settings.ssl != current.ssl
    )


def _trust_weakened(settings: ConnectionSettings, current: ConnectionSettings) -> bool:
    """Return True when a check that protected the password is dropped or replaced."""
    if not settings.ssl or settings.verify_ssl:
        return False
    return current.verify_ssl or (
        current.fingerprint is not None and settings.fingerprint != current.fingerprint
    )


class HiSourceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Guided setup of one switch."""

    VERSION = 1
    MINOR_VERSION = CONFIG_ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        """Initialise flow state (kept in memory only)."""
        self._title = ""
        self._mac = ""

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> HiSourceOptionsFlow:
        """Return the options flow."""
        return HiSourceOptionsFlow()

    async def _async_probe(self, settings: ConnectionSettings) -> DeviceIdentity | str:
        """Probe and return the identity or an error key."""
        try:
            identity = await async_probe_device(self.hass, settings)
        except DeviceError as exc:
            audit("setup", "failure")
            return _error_key(exc)
        return identity

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address, login and TLS options on one page."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = _settings_from_input(
                    user_input, user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
                settings = await _async_with_pin(
                    settings, pin=bool(user_input[CONF_PIN_CERTIFICATE])
                )
            except DeviceError as exc:
                errors["base"] = _error_key(exc)
            else:
                result = await self._async_connect(settings)
                if isinstance(result, str):
                    errors["base"] = result
                else:
                    return result
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, _without_password(user_input)
            ),
            errors=errors,
        )

    async def _async_connect(
        self, settings: ConnectionSettings
    ) -> ConfigFlowResult | str:
        probe = await self._async_probe(settings)
        if isinstance(probe, str):
            return probe
        self._mac = probe.mac
        await self.async_set_unique_id(self._mac)
        self._abort_if_unique_id_configured()
        # The hub title: brand, model, serial suffix.
        self._title = probe.title
        # Home Assistant's own "Name and assign" dialog asks for the name and
        # the area once the entry exists, so no area step is needed here.
        try:
            data = await async_encrypt_settings(self.hass, settings)
        except SecretUnavailableError:
            return self.async_abort(reason="secret_unavailable")
        audit("setup", "success")
        _audit_certificate_bypass(settings)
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
            except SecretUnavailableError:
                # The key store is gone: no password can fix that.
                audit("reauthentication", "failure", entry.entry_id)
                return self.async_abort(reason="secret_unavailable")
            except DeviceError as exc:
                audit("reauthentication", "failure", entry.entry_id)
                errors["base"] = _error_key(exc)
            else:
                await self._async_require_same_switch(
                    "reauthentication", entry, identity
                )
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

    async def _async_require_same_switch(
        self, event: str, entry: ConfigEntry, identity: DeviceIdentity
    ) -> None:
        """Abort the flow, with an audit record, when another switch answered."""
        await self.async_set_unique_id(identity.mac)
        if identity.mac != entry.unique_id:
            audit(event, "failure", entry.entry_id)
        self._abort_if_unique_id_mismatch()

    async def _async_probe_reconfigure(
        self, user_input: Mapping[str, Any], current: ConnectionSettings
    ) -> tuple[ConnectionSettings, DeviceIdentity] | str:
        """Probe the new settings and return them with the identity, or an error key.

        The stored password is only reused for the same address: a changed host,
        port or SSL setting needs the password typed again, so the stored secret
        is never sent to a new address unprompted. The same holds for dropping the
        certificate check and for pinning another certificate than the pinned one:
        whoever answers with it may be an impostor.
        """
        typed = user_input.get(CONF_PASSWORD) or ""
        try:
            settings = _settings_from_input(
                user_input, current.username, typed or current.password
            )
            if not typed and _target_changed(settings, current):
                return "password_required"
            # No earlier pin is kept: with the switch on this re-pins.
            settings = await _async_with_pin(
                settings, pin=bool(user_input[CONF_PIN_CERTIFICATE])
            )
            if not typed and _trust_weakened(settings, current):
                return "password_required"
            identity = await async_probe_device(self.hass, settings)
        except DeviceError as exc:
            return _error_key(exc)
        return settings, identity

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
        suggested: dict[str, Any] = {
            CONF_HOST: current.host,
            CONF_PORT: current.port,
            CONF_SSL: current.ssl,
            CONF_VERIFY_SSL: current.verify_ssl,
            CONF_PIN_CERTIFICATE: current.fingerprint is not None,
        }
        if user_input is not None:
            probe = await self._async_probe_reconfigure(user_input, current)
            if isinstance(probe, str):
                audit("reconfiguration", "failure", entry.entry_id)
                errors["base"] = probe
                suggested.update(_without_password(user_input) or {})
            else:
                settings, identity = probe
                await self._async_require_same_switch(
                    "reconfiguration", entry, identity
                )
                audit("reconfiguration", "success", entry.entry_id)
                _audit_certificate_bypass(settings, entry.entry_id)
                host = validate_host(settings.host)
                data = await async_encrypt_settings(
                    self.hass, replace(settings, host=host)
                )
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                RECONFIGURE_SCHEMA, suggested
            ),
            errors=errors,
        )


class HiSourceOptionsFlow(OptionsFlowWithReload):
    """Refresh intervals, protected ports, clients and the area of the switch."""

    def _device(self) -> dr.DeviceEntry | None:
        """Return the switch device, which exists once the entry has loaded."""
        entry = self.config_entry
        return dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, entry.unique_id or ""), entry.entry_id
        )

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show and store the options."""
        entry: HiSourceConfigEntry = self.config_entry
        device = self._device()
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                data = _flatten_options(user_input)
            except InvalidInputError:
                errors["base"] = "invalid_input"
            else:
                if device is not None:
                    self._apply_area(
                        device, user_input[SECTION_DEVICE].get(CONF_AREA_ID)
                    )
                audit("options", "success", entry.entry_id)
                return self.async_create_entry(data=data)
        count = 8
        runtime = getattr(entry, "runtime_data", None)
        if runtime is not None and runtime.data is not None:
            count = len(runtime.data.ports)
        options = entry.options
        protected = [str(port) for port in options.get(OPT_PROTECTED_PORTS, [])]
        # A stored port must stay selectable while the port count is unknown.
        count = max([count, *map(int, protected)])
        refresh = {
            probatio.Required(
                OPT_SCAN_INTERVAL,
                default=options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): _SECONDS,
            probatio.Required(
                OPT_SLOW_INTERVAL,
                default=options.get(OPT_SLOW_INTERVAL, DEFAULT_SLOW_INTERVAL),
            ): _MINUTES,
        }
        ports = {
            probatio.Optional(
                OPT_PROTECTED_PORTS,
                default=protected,
            ): SelectSelector(
                SelectSelectorConfig(
                    options=[str(n) for n in range(1, count + 1)],
                    multiple=True,
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        }
        clients = {
            probatio.Required(
                OPT_CLIENT_EVENTS, default=options.get(OPT_CLIENT_EVENTS, False)
            ): BooleanSelector(),
            probatio.Required(
                OPT_TRACK_ALL, default=options.get(OPT_TRACK_ALL, False)
            ): BooleanSelector(),
            probatio.Required(
                OPT_CONSIDER_HOME,
                default=options.get(OPT_CONSIDER_HOME, DEFAULT_CONSIDER_HOME),
            ): _CONSIDER_HOME,
        }
        # The Device section (area) comes first, then the settings.
        schema: dict[Any, Any] = {}
        if device is not None:
            # A suggested value, not a default, so the area can be cleared.
            area_key = (
                probatio.Optional(
                    CONF_AREA_ID, description={"suggested_value": device.area_id}
                )
                if device.area_id
                else probatio.Optional(CONF_AREA_ID)
            )
            schema[probatio.Required(SECTION_DEVICE)] = section(
                probatio.Schema({area_key: AreaSelector()}), {"collapsed": False}
            )
        schema.update(
            {
                probatio.Required(SECTION_REFRESH): section(
                    probatio.Schema(refresh), {"collapsed": False}
                ),
                probatio.Required(SECTION_PORTS): section(
                    probatio.Schema(ports), {"collapsed": False}
                ),
                probatio.Required(SECTION_CLIENTS): section(
                    probatio.Schema(clients), {"collapsed": True}
                ),
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=probatio.Schema(schema), errors=errors
        )

    def _apply_area(self, device: dr.DeviceEntry, area_id: str | None) -> None:
        """Move the device when the chosen area differs from its current one."""
        if area_id != device.area_id:
            dr.async_get(self.hass).async_update_device(
                device.id, area_id=area_id or None
            )


def _flatten_options(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Store the sectioned form as the flat options the coordinator reads.

    Raises:
        InvalidInputError: A number is not a whole number.
    """
    refresh = user_input[SECTION_REFRESH]
    clients = user_input[SECTION_CLIENTS]
    return {
        OPT_SCAN_INTERVAL: _whole_number(refresh[OPT_SCAN_INTERVAL], OPT_SCAN_INTERVAL),
        OPT_SLOW_INTERVAL: _whole_number(refresh[OPT_SLOW_INTERVAL], OPT_SLOW_INTERVAL),
        OPT_PROTECTED_PORTS: list(
            user_input[SECTION_PORTS].get(OPT_PROTECTED_PORTS, [])
        ),
        OPT_CLIENT_EVENTS: bool(clients[OPT_CLIENT_EVENTS]),
        OPT_TRACK_ALL: bool(clients[OPT_TRACK_ALL]),
        OPT_CONSIDER_HOME: _whole_number(clients[OPT_CONSIDER_HOME], OPT_CONSIDER_HOME),
    }
