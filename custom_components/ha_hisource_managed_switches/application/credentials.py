"""Encrypted credential vault: keys live in a private store, apart from entries."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from ..const import (
    CONF_PINNED_FINGERPRINT,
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
from ..infrastructure.tls import is_fingerprint
from .audit import audit

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

STORAGE_KEY = f"{DOMAIN}.key"
STORAGE_VERSION = 1
ROTATION_MAX_AGE = timedelta(days=365)
# Previous keys stay in the store after a rotation until the re-encrypted
# entries have certainly reached the disk (Home Assistant saves them with a delay).
KEY_RETIRE_AFTER = timedelta(days=1)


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


def _entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return the entries that hold secrets; an ignored entry has none."""
    return hass.config_entries.async_entries(DOMAIN, include_ignore=False)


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
        # A public value (a hash of a public certificate): kept plain. Always
        # written, so a reconfiguration can clear an earlier pin.
        CONF_PINNED_FINGERPRINT: settings.fingerprint or None,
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
    fingerprint = data.get(CONF_PINNED_FINGERPRINT)
    if fingerprint is not None and not is_fingerprint(fingerprint):
        # A damaged pin must never silently turn into "no pin".
        raise SecretUnavailableError
    return ConnectionSettings(
        host=plain["host"],
        port=port,
        username=plain["username"],
        password=plain["password"],
        ssl=bool(data.get(CONF_SSL, DEFAULT_SSL)),
        verify_ssl=bool(data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)),
        fingerprint=fingerprint,
    )


def _reencrypted(
    hass: HomeAssistant, cipher: SecretCipher
) -> list[tuple[ConfigEntry, dict[str, Any]]]:
    """Return every entry with its data encrypted under the newest key.

    Raises:
        SecretUnavailableError: A stored value is unreadable.
    """
    return [
        (
            entry,
            {
                **entry.data,
                **{
                    key: cipher.rotate(str(entry.data.get(key, "")))
                    for key in SENSITIVE_KEYS
                },
            },
        )
        for entry in _entries(hass)
    ]


async def _async_rotate_locked(hass: HomeAssistant, vault: _Vault) -> None:
    """Re-encrypt every entry with a new key; the caller holds the vault lock.

    Config entries are saved by Home Assistant with a delay, so all earlier keys
    are kept next to the new one until ``async_maintain_keys`` retires them; a
    crash right after a rotation can then never leave ciphertext without its key.
    """
    await _async_load(hass, vault, create=False)
    keys = [generate_key(), *vault.keys]
    cipher = SecretCipher(keys)
    # One unreadable value aborts here, before the store records a rotation.
    _reencrypted(hass, cipher)
    await _store(hass).async_save(
        {"keys": keys, "rotated_at": datetime.now(UTC).isoformat()}
    )
    vault.cipher = cipher
    vault.keys = keys
    # Again, because an entry may have changed while the store was written.
    for entry, data in _reencrypted(hass, cipher):
        hass.config_entries.async_update_entry(entry, data=data)


async def async_rotate_key(hass: HomeAssistant) -> None:
    """Re-encrypt every entry with a new key; a failure changes nothing (SR-004)."""
    vault = _vault(hass)
    async with vault.lock:
        await _async_rotate_locked(hass, vault)


def _rotated_at(data: object) -> datetime | None:
    stamp = data.get("rotated_at") if isinstance(data, dict) else None
    if not isinstance(stamp, str):
        return None
    try:
        rotated = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    return rotated if rotated.tzinfo else rotated.replace(tzinfo=UTC)


async def async_rotation_due(hass: HomeAssistant) -> bool:
    """Return True when the newest key is older than 365 days."""
    rotated = _rotated_at(await _store(hass).async_load())
    return rotated is not None and datetime.now(UTC) - rotated > ROTATION_MAX_AGE


async def async_maintain_keys(hass: HomeAssistant) -> None:
    """Rotate an old key and retire the previous ones, under the vault lock.

    The check runs inside the lock, so entries that set up at the same time rotate
    once, not once each.

    Raises:
        SecretUnavailableError: A stored secret or key is unreadable during a
            rotation.
    """
    vault = _vault(hass)
    async with vault.lock:
        data = await _store(hass).async_load()
        rotated = _rotated_at(data)
        if rotated is None:
            return
        age = datetime.now(UTC) - rotated
        if age > ROTATION_MAX_AGE:
            await _async_rotate_locked(hass, vault)
            audit("key_rotation", "success")
        elif age > KEY_RETIRE_AFTER and len(_valid_keys(data)) > 1:
            await _async_retire_locked(hass, vault, data)


async def _async_retire_locked(hass: HomeAssistant, vault: _Vault, data: Any) -> None:
    """Drop the previous keys once every entry decrypts with the newest alone.

    An entry that still needs an older key keeps all keys in place.
    """
    newest = _valid_keys(data)[0]
    cipher = SecretCipher([newest])
    try:
        for entry in _entries(hass):
            for key in SENSITIVE_KEYS:
                cipher.decrypt(str(entry.data.get(key, "")))
    except SecretUnavailableError:
        return
    await _store(hass).async_save({"keys": [newest], "rotated_at": data["rotated_at"]})
    vault.cipher = cipher
    vault.keys = [newest]
    audit("key_retirement", "success")


async def async_remove_key(hass: HomeAssistant) -> None:
    """Delete the key store (called when the last entry is removed)."""
    vault = _vault(hass)
    async with vault.lock:
        vault.cipher = None
        vault.keys = []
        await _store(hass).async_remove()
    audit("key_removal", "success")
