"""Authenticated encryption of stored secrets."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from ..domain.errors import SecretUnavailableError

if TYPE_CHECKING:
    from collections.abc import Sequence

PREFIX = "enc:v1:"


def generate_key() -> str:
    """Return a new Fernet key."""
    return Fernet.generate_key().decode()


def is_encrypted(value: str) -> bool:
    """Return True when the value carries the cipher prefix."""
    return value.startswith(PREFIX)


class SecretCipher:
    """Encrypt and decrypt values with a newest-first list of keys."""

    def __init__(self, keys: Sequence[str]) -> None:
        """Create the cipher; the first key is the newest."""
        try:
            self._multi = MultiFernet([Fernet(key.encode()) for key in keys])
        except ValueError as exc:
            raise SecretUnavailableError from exc

    def __repr__(self) -> str:
        """Return a representation that never exposes keys."""
        return "SecretCipher()"

    def encrypt(self, plaintext: str) -> str:
        """Return the tagged ciphertext of the plaintext."""
        return PREFIX + self._multi.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        """Return the plaintext of a tagged token."""
        if not is_encrypted(token):
            raise SecretUnavailableError
        try:
            return self._multi.decrypt(token.removeprefix(PREFIX).encode()).decode()
        except (InvalidToken, ValueError) as exc:
            raise SecretUnavailableError from exc

    def rotate(self, token: str) -> str:
        """Re-encrypt a tagged token with the newest key."""
        if not is_encrypted(token):
            raise SecretUnavailableError
        try:
            fresh = self._multi.rotate(token.removeprefix(PREFIX).encode())
        except (InvalidToken, ValueError) as exc:
            raise SecretUnavailableError from exc
        return PREFIX + fresh.decode()
