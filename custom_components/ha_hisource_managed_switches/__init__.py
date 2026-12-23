"""HiSource Managed Switches: Home Assistant integration for HiSource S21 switches."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .application.audit import audit
from .application.credentials import (
    async_decrypt_settings,
    async_maintain_keys,
    async_remove_key,
)
from .application.factory import create_adapter
from .application.issues import sync_certificate_changed_issue, sync_certificate_issue
from .const import (
    CONF_AREA_ID,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_SLOW_INTERVAL,
    DOMAIN,
    OPT_CLIENT_EVENTS,
    OPT_SLOW_INTERVAL,
    OPT_TRACK_ALL,
    PLATFORMS,
)
from .coordinator import HiSourceConfigEntry, HiSourceCoordinator
from .domain.clients import tracker_unique_id
from .domain.errors import (
    CertificateError,
    CertificateMismatchError,
    DeviceError,
    InvalidAuthError,
    MaxSessionsError,
    SecretUnavailableError,
)
from .services import async_register_actions

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    from .domain.models import DeviceIdentity

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration actions once."""
    async_register_actions(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: HiSourceConfigEntry) -> bool:
    """Refuse a newer major version; 1.2 scopes client trackers to the switch.

    Trackers used the bare client MAC as unique id, so two switches that saw the
    same client fought over one registry entry. The entity ids are kept, and a
    repeated run changes nothing.
    """
    if entry.version > 1:
        return False
    if entry.minor_version < CONFIG_ENTRY_MINOR_VERSION:
        prefix = tracker_unique_id(entry.unique_id, "")

        def _scope(item: er.RegistryEntry) -> dict[str, str] | None:
            if item.domain != "device_tracker" or item.unique_id.startswith(prefix):
                return None
            return {"new_unique_id": tracker_unique_id(entry.unique_id, item.unique_id)}

        await er.async_migrate_entries(hass, entry.entry_id, _scope)
        hass.config_entries.async_update_entry(
            entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HiSourceConfigEntry) -> None:
    """Decrypt the settings once, connect, verify identity and set up entities."""
    try:
        await async_maintain_keys(hass)
    except SecretUnavailableError:
        # One unreadable secret must not block the other switches; the entry that
        # owns it fails on the decryption below with a re-authentication request.
        audit("key_rotation", "failure", entry.entry_id)
    try:
        settings = await async_decrypt_settings(hass, entry.data)
    except SecretUnavailableError as exc:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="secret_unavailable"
        ) from exc
    slow_minutes = int(entry.options.get(OPT_SLOW_INTERVAL, DEFAULT_SLOW_INTERVAL))
    client = create_adapter(hass, settings, slow_minutes * 60)
    del settings
    entry.async_on_unload(client.async_close)

    async def _async_logout(_event: Event) -> None:
        """Free the session slot; Home Assistant stops without unloading entries."""
        await client.async_close()

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_logout)
    )
    try:
        identity = await client.async_get_identity()
    except InvalidAuthError as exc:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_auth"
        ) from exc
    except CertificateMismatchError as exc:
        audit("certificate", "mismatch", entry.entry_id)
        sync_certificate_changed_issue(hass, entry, raised=True)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="certificate_changed"
        ) from exc
    except (CertificateError, MaxSessionsError) as exc:
        key = (
            "certificate_error" if isinstance(exc, CertificateError) else "max_sessions"
        )
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key=key
        ) from exc
    except DeviceError as exc:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        ) from exc
    if identity.mac != entry.unique_id:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN, translation_key="wrong_device"
        )
    _sync_title(hass, entry, identity)
    coordinator = HiSourceCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    sync_certificate_issue(hass, entry)
    sync_certificate_changed_issue(hass, entry, raised=False)
    _enable_default_entities(hass, entry, identity.mac)
    _prune_client_entities(hass, entry)
    _prune_replaced_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _apply_initial_area(hass, entry, identity.mac)


# Diagnostics that used to be disabled by default and are now enabled by default.
_ENABLED_BY_DEFAULT: tuple[tuple[str, str], ...] = (
    ("sensor", "mac_address"),
    ("button", "clear_counters"),
    ("button", "reboot"),
)


def _sync_title(
    hass: HomeAssistant, entry: HiSourceConfigEntry, identity: DeviceIdentity
) -> None:
    """Give an entry that still has the old title the brand, model and suffix.

    Earlier versions titled the hub with the raw name of the switch (or its MAC
    suffix). A title the user chose is never touched.
    """
    legacy = {identity.name, f"HiSource {identity.mac[-5:]}"}
    if entry.title in legacy and entry.title != identity.title:
        hass.config_entries.async_update_entry(entry, title=identity.title)


def _prune_client_entities(hass: HomeAssistant, entry: HiSourceConfigEntry) -> None:
    """Remove the client entities while their option is off."""
    registry = er.async_get(hass)
    events_on = bool(entry.options.get(OPT_CLIENT_EVENTS, False))
    track_on = bool(entry.options.get(OPT_TRACK_ALL, False))
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if (
            (item.domain == "event" and item.unique_id.endswith("_client_events"))
            and (not events_on)
            or item.domain == "device_tracker"
            and not track_on
        ):
            registry.async_remove(item.entity_id)
    if not track_on:
        _prune_client_devices(hass, entry)


def _is_switch(device: dr.DeviceEntry, entry: HiSourceConfigEntry) -> bool:
    """Return True for the device of the switch itself, not one of its clients."""
    return (DOMAIN, entry.unique_id) in device.identifiers


def _prune_client_devices(hass: HomeAssistant, entry: HiSourceConfigEntry) -> None:
    """Remove the devices of clients that no tracker uses any more."""
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if not _is_switch(device, entry) and not er.async_entries_for_device(
            entities, device.id, include_disabled_entities=True
        ):
            devices.async_remove_device(device.id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: HiSourceConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Let the user delete a client that is gone, but never the switch itself."""
    return not _is_switch(device, entry)


# Entities that moved to another platform: old platform and unique id key. Read-only
# diagnostics became controls in the Configuration card, and the Connection sensor
# became the Connectivity binary sensor. The old entry must go, or it would stay
# behind as a dead entity.
_REPLACED_ENTITIES: tuple[tuple[str, str], ...] = (
    ("binary_sensor", "loop_prevention"),
    ("binary_sensor", "jumbo_frame"),
    ("binary_sensor", "port_eee"),
    ("sensor", "jumbo_mtu"),
    ("sensor", "connection_state"),
)


def _prune_replaced_entities(hass: HomeAssistant, entry: HiSourceConfigEntry) -> None:
    """Remove the entities that one on another platform now replaces."""
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if any(
            item.domain == platform and item.unique_id.endswith(f"_{key}")
            for platform, key in _REPLACED_ENTITIES
        ):
            registry.async_remove(item.entity_id)


def _enable_default_entities(
    hass: HomeAssistant, entry: HiSourceConfigEntry, mac: str
) -> None:
    """Enable entities the integration disabled before they became default-on."""
    registry = er.async_get(hass)
    for platform, key in _ENABLED_BY_DEFAULT:
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"{mac}_{key}")
        if entity_id is None:
            continue
        item = registry.async_get(entity_id)
        if (
            item is not None
            and item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        ):
            registry.async_update_entity(entity_id, disabled_by=None)


def _apply_initial_area(
    hass: HomeAssistant, entry: HiSourceConfigEntry, mac: str
) -> None:
    """Apply the area chosen during setup once, through the device ``area_id``."""
    area_id = entry.data.get(CONF_AREA_ID)
    if not area_id:
        return
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((DOMAIN, mac), entry.entry_id)
    if device is not None and device.area_id is None:
        registry.async_update_device(device.id, area_id=area_id)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_AREA_ID: None}
    )


async def async_unload_entry(hass: HomeAssistant, entry: HiSourceConfigEntry) -> bool:
    """Unload platforms; the client logs out through the unload callback."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: HiSourceConfigEntry) -> None:
    """Delete the key store together with the last entry."""
    if not hass.config_entries.async_entries(DOMAIN):
        await async_remove_key(hass)
