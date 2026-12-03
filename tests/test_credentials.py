"""Tests for application.credentials (the encrypted vault)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application import credentials
from custom_components.ha_hisource_managed_switches.const import (
    DEFAULT_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    SENSITIVE_KEYS,
)
from custom_components.ha_hisource_managed_switches.domain.errors import (
    SecretUnavailableError,
)
from custom_components.ha_hisource_managed_switches.infrastructure.cipher import (
    PREFIX,
    SecretCipher,
    generate_key,
)

from .conftest import PASSWORD, SETTINGS

KEY = credentials.STORAGE_KEY


def _preload(hass_storage: dict[str, Any], data: object, *, version: int = 1) -> None:
    hass_storage[KEY] = {
        "version": version,
        "minor_version": 1,
        "key": KEY,
        "data": data,
    }


def _keys(hass_storage: dict[str, Any]) -> list[str]:
    return list(hass_storage[KEY]["data"]["keys"])


async def test_round_trip_creates_key_store(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """First encrypt creates one key; decrypt returns the plaintext."""
    token = await credentials.async_encrypt_secret(hass, PASSWORD)
    assert token.startswith(PREFIX)
    assert PASSWORD not in token
    assert len(_keys(hass_storage)) == 1
    assert await credentials.async_decrypt_secret(hass, token) == PASSWORD


async def test_tamper_is_rejected(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A modified ciphertext raises SecretUnavailableError."""
    token = await credentials.async_encrypt_secret(hass, PASSWORD)
    bad = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_secret(hass, bad)


async def test_lost_key_store_never_creates_a_key(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Decrypt and rotate with no key store fail and do not write one."""
    token = SecretCipher([generate_key()]).encrypt("x")
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_secret(hass, token)
    with pytest.raises(SecretUnavailableError):
        await credentials.async_rotate_key(hass)
    assert KEY not in hass_storage


@pytest.mark.parametrize(
    "garbage",
    [None, "text", {}, {"keys": []}, {"keys": "k"}, {"keys": [1]}, {"keys": [""]}],
)
async def test_invalid_key_store_is_treated_as_lost(
    hass: HomeAssistant, hass_storage: dict[str, Any], garbage: object
) -> None:
    """A damaged key store is never silently replaced on decrypt."""
    if garbage is not None:
        _preload(hass_storage, garbage)
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_secret(hass, PREFIX + "x")


async def test_encrypt_settings_and_decrypt_settings(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Every sensitive value is ciphertext and the settings round-trip."""
    data = await credentials.async_encrypt_settings(hass, SETTINGS)
    for key in SENSITIVE_KEYS:
        assert str(data[key]).startswith(PREFIX)
    assert PASSWORD not in repr(data)
    assert await credentials.async_decrypt_settings(hass, data) == SETTINGS


async def test_decrypt_settings_defaults_and_bad_data(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Missing flags use defaults; missing, non-text and non-numeric fail."""
    data = await credentials.async_encrypt_settings(hass, SETTINGS)
    data.pop("ssl")
    data.pop("verify_ssl")
    settings = await credentials.async_decrypt_settings(hass, data)
    assert settings.ssl is DEFAULT_SSL
    assert settings.verify_ssl is DEFAULT_VERIFY_SSL

    missing = {k: v for k, v in data.items() if k != "host"}
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_settings(hass, missing)
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_settings(hass, {**data, "port": 80})
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_settings(
            hass, {**data, "port": await credentials.async_encrypt_secret(hass, "x")}
        )


async def test_repr_of_settings_hides_password() -> None:
    """ConnectionSettings never shows the password."""
    assert PASSWORD not in repr(SETTINGS)


async def test_rotation_leaves_one_key_and_reencrypts_all(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_entry: MockConfigEntry,
) -> None:
    """After rotation one new key remains and every sensitive key is re-encrypted."""
    mock_entry.add_to_hass(hass)
    other = MockConfigEntry(
        domain=DOMAIN,
        unique_id="11:22:33:44:55:66",
        data=await credentials.async_encrypt_settings(hass, SETTINGS),
    )
    other.add_to_hass(hass)
    (old_key,) = _keys(hass_storage)
    before = {e.entry_id: dict(e.data) for e in (mock_entry, other)}

    await credentials.async_rotate_key(hass)

    (new_key,) = _keys(hass_storage)
    assert new_key != old_key
    cipher = SecretCipher([new_key])
    for entry in (mock_entry, other):
        for key in SENSITIVE_KEYS:
            assert entry.data[key] != before[entry.entry_id][key]
            cipher.decrypt(entry.data[key])
        assert entry.data["ssl"] == before[entry.entry_id]["ssl"]
    assert await credentials.async_decrypt_settings(hass, mock_entry.data) == SETTINGS
    stamp = datetime.fromisoformat(hass_storage[KEY]["data"]["rotated_at"])
    assert datetime.now(UTC) - stamp < timedelta(minutes=1)


async def test_rotation_with_damaged_entry_fails_safely(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_entry: MockConfigEntry,
) -> None:
    """An entry missing a secret aborts rotation; both keys stay in the store."""
    mock_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_entry, data={k: v for k, v in mock_entry.data.items() if k != "port"}
    )
    with pytest.raises(SecretUnavailableError):
        await credentials.async_rotate_key(hass)
    assert len(_keys(hass_storage)) == 2


async def test_rotation_due(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Only a stamp older than 365 days makes rotation due."""
    assert not await credentials.async_rotation_due(hass)
    await credentials.async_encrypt_secret(hass, "x")
    assert not await credentials.async_rotation_due(hass)

    old = (datetime.now(UTC) - timedelta(days=366)).isoformat()
    hass_storage[KEY]["data"]["rotated_at"] = old
    assert await credentials.async_rotation_due(hass)

    hass_storage[KEY]["data"]["rotated_at"] = "not a date"
    assert not await credentials.async_rotation_due(hass)
    hass_storage[KEY]["data"]["rotated_at"] = 5
    assert not await credentials.async_rotation_due(hass)
    _preload(hass_storage, "text")
    assert not await credentials.async_rotation_due(hass)


async def test_remove_key(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Removing the key store makes earlier ciphertext unreadable."""
    token = await credentials.async_encrypt_secret(hass, "x")
    await credentials.async_remove_key(hass)
    assert KEY not in hass_storage
    with pytest.raises(SecretUnavailableError):
        await credentials.async_decrypt_secret(hass, token)
    assert KEY not in hass_storage


async def test_existing_key_store_is_reused(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A valid stored key decrypts old ciphertext and is not replaced."""
    key = generate_key()
    _preload(hass_storage, {"keys": [key], "rotated_at": datetime.now(UTC).isoformat()})
    token = SecretCipher([key]).encrypt("x")
    assert await credentials.async_decrypt_secret(hass, token) == "x"
    assert await credentials.async_encrypt_secret(hass, "y")
    assert _keys(hass_storage) == [key]
