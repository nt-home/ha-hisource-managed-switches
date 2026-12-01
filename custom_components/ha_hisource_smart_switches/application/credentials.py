"""Encrypted credential vault: keys live in a private store, apart from entries."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from ..const import (
    CONF_SSL,
    CONF_VERIFY_SSL,
    DEFAULT_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    SENSITIVE_KEYS,
)
from ..domain.errors import SecretUnavailableError
from ..domain.models import ConnectionSettings
from ..infrastructure.cipher import SecretCipher, generate_key

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.core import HomeAssistant

STORAGE_KEY = f"{DOMAIN}.key"
STORAGE_VERSION = 1
ROTATION_MAX_AGE = timedelta(days=365)


@dataclass
class _Vault:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    cipher: SecretCipher | None = None
    keys: list[str] = field(default_factory=list)


_VAULT: HassKey[_Vault] = HassKey(f"{DOMAIN}_vault")


def _vault(hass: HomeAssistant) -> _Vault:
    return hass.data.setdefault(_VAULT, _Vault())


def _store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, STORAGE_KEY, private=True)


def _valid_keys(data: object) -> list[str]:
    if not isinstance(data, dict):
        return []
    keys = data.get("keys")
    if (
        isinstance(keys, list)
        and keys
        and all(isinstance(key, str) and key for key in keys)
    ):
        return list(keys)
    return []


async def _async_load(hass: HomeAssistant, vault: _Vault, *, create: bool) -> None:
    if vault.cipher is not None:
        return
    store = _store(hass)
    keys = _valid_keys(await store.async_load())
    if not keys:
        if not create:
            raise SecretUnavailableError
        keys = [generate_key()]
        await store.async_save(
            {"keys": keys, "rotated_at": datetime.now(UTC).isoformat()}
        )
    vault.cipher = SecretCipher(keys)
    vault.keys = keys


async def async_encrypt_secret(hass: HomeAssistant, secret: str) -> str:
    """Encrypt a value, creating the key store when it does not exist yet."""
    vault = _vault(hass)
    async with vault.lock:
        await _async_load(hass, vault, create=True)
        assert vault.cipher is not None  # noqa: S101
        return vault.cipher.encrypt(secret)


async def async_decrypt_secret(hass: HomeAssistant, stored: str) -> str:
    """Decrypt a value; a missing key store never creates a new key."""
    vault = _vault(hass)
    async with vault.lock:
        await _async_load(hass, vault, create=False)
        assert vault.cipher is not None  # noqa: S101
        return vault.cipher.decrypt(stored)


async def async_encrypt_settings(
    hass: HomeAssistant, settings: ConnectionSettings
) -> dict[str, Any]:
    """Return config entry data holding ciphertext for every sensitive value."""
    return {
        "host": await async_encrypt_secret(hass, settings.host),
        "port": await async_encrypt_secret(hass, str(settings.port)),
        "username": await async_encrypt_secret(hass, settings.username),
        "password": await async_encrypt_secret(hass, settings.password),
        CONF_SSL: settings.ssl,
        CONF_VERIFY_SSL: settings.verify_ssl,
    }


async def async_decrypt_settings(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> ConnectionSettings:
    """Decrypt the connection settings of one config entry (setup only)."""
    plain: dict[str, str] = {}
    for key in SENSITIVE_KEYS:
        stored = data.get(key)
        if not isinstance(stored, str):
            raise SecretUnavailableError
        plain[key] = await async_decrypt_secret(hass, stored)
    try:
        port = int(plain["port"])
    except ValueError as exc:
        raise SecretUnavailableError from exc
    return ConnectionSettings(
        host=plain["host"],
        port=port,
        username=plain["username"],
        password=plain["password"],
        ssl=bool(data.get(CONF_SSL, DEFAULT_SSL)),
        verify_ssl=bool(data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)),
    )


async def async_rotate_key(hass: HomeAssistant) -> None:
    """Re-encrypt every entry with a new key; both saves keep the order of SR-004."""
    vault = _vault(hass)
    async with vault.lock:
        await _async_load(hass, vault, create=False)
        assert vault.cipher is not None  # noqa: S101
        newest = generate_key()
        keys = [newest, *vault.keys]
        store = _store(hass)
        await store.async_save(
            {"keys": keys, "rotated_at": datetime.now(UTC).isoformat()}
        )
        vault.cipher = SecretCipher(keys)
        for entry in hass.config_entries.async_entries(DOMAIN):
            updated = dict(entry.data)
            for key in SENSITIVE_KEYS:
                updated[key] = vault.cipher.rotate(str(entry.data.get(key, "")))
            hass.config_entries.async_update_entry(entry, data=updated)
        await store.async_save(
            {"keys": [newest], "rotated_at": datetime.now(UTC).isoformat()}
        )
        vault.cipher = SecretCipher([newest])
        vault.keys = [newest]


async def async_rotation_due(hass: HomeAssistant) -> bool:
    """Return True when the newest key is older than 365 days."""
    data = await _store(hass).async_load()
    stamp = data.get("rotated_at") if isinstance(data, dict) else None
    if not isinstance(stamp, str):
        return False
    try:
        rotated = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    return datetime.now(UTC) - rotated > ROTATION_MAX_AGE


async def async_remove_key(hass: HomeAssistant) -> None:
    """Delete the key store (called when the last entry is removed)."""
    vault = _vault(hass)
    async with vault.lock:
        vault.cipher = None
        vault.keys = []
        await _store(hass).async_remove()
