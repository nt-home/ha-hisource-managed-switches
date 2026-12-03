"""Tests for infrastructure.cipher."""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from custom_components.ha_hisource_managed_switches.domain.errors import (
    SecretUnavailableError,
)
from custom_components.ha_hisource_managed_switches.infrastructure.cipher import (
    PREFIX,
    SecretCipher,
    generate_key,
    is_encrypted,
)


def test_generate_key_is_valid_and_unique() -> None:
    """Generated keys are accepted by the cipher and differ."""
    first, second = generate_key(), generate_key()
    assert first != second
    SecretCipher([first])


def test_round_trip_and_prefix() -> None:
    """Encrypted values carry the prefix and decrypt to the plaintext."""
    cipher = SecretCipher([generate_key()])
    token = cipher.encrypt("päss")
    assert token.startswith(PREFIX)
    assert is_encrypted(token)
    assert "päss" not in token
    assert cipher.decrypt(token) == "päss"
    assert cipher.encrypt("x") != cipher.encrypt("x")


def test_is_encrypted_false_for_plaintext() -> None:
    """Plain text is not recognised as ciphertext."""
    assert not is_encrypted("plain")


def test_tampered_token_is_rejected() -> None:
    """Any modification fails authentication."""
    cipher = SecretCipher([generate_key()])
    token = cipher.encrypt("secret")
    mid = len(token) // 2  # a mid-token character always changes decoded bytes
    flipped = token[:mid] + ("A" if token[mid] != "A" else "B") + token[mid + 1 :]
    with pytest.raises(SecretUnavailableError):
        cipher.decrypt(flipped)
    with pytest.raises(SecretUnavailableError):
        cipher.decrypt(PREFIX + "not-base64!!")


def test_wrong_key_and_unprefixed_are_rejected() -> None:
    """A different key or missing prefix cannot decrypt."""
    token = SecretCipher([generate_key()]).encrypt("secret")
    other = SecretCipher([generate_key()])
    with pytest.raises(SecretUnavailableError):
        other.decrypt(token)
    with pytest.raises(SecretUnavailableError):
        other.decrypt("secret")
    with pytest.raises(SecretUnavailableError):
        other.rotate("secret")
    with pytest.raises(SecretUnavailableError):
        other.rotate(token)


def test_non_utf8_plaintext_is_rejected() -> None:
    """A token that authenticates but is not UTF-8 text is unusable."""
    key = generate_key()
    token = PREFIX + Fernet(key.encode()).encrypt(b"\xff\xfe").decode()
    with pytest.raises(SecretUnavailableError):
        SecretCipher([key]).decrypt(token)


@pytest.mark.parametrize("keys", [[], ["short"], ["!" * 44]])
def test_invalid_keys_are_rejected(keys: list[str]) -> None:
    """Empty or malformed key lists raise SecretUnavailableError."""
    with pytest.raises(SecretUnavailableError):
        SecretCipher(keys)


def test_rotate_moves_token_to_newest_key() -> None:
    """Rotation re-encrypts with the first key; old key can then be dropped."""
    old, new = generate_key(), generate_key()
    token = SecretCipher([old]).encrypt("secret")
    rotated = SecretCipher([new, old]).rotate(token)
    assert rotated.startswith(PREFIX)
    assert rotated != token
    assert SecretCipher([new]).decrypt(rotated) == "secret"


def test_repr_never_leaks_keys() -> None:
    """The repr is constant."""
    key = generate_key()
    assert repr(SecretCipher([key])) == "SecretCipher()"
    assert key not in repr(SecretCipher([key]))
