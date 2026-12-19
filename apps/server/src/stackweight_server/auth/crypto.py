"""Encryption of secrets kept at rest, such as TOTP seeds."""

from __future__ import annotations

from collections.abc import Sequence

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from stackweight_server.errors import ServerError


class SecretBoxError(ServerError):
    """A sealed value could not be opened with any configured key."""


class SecretBox:
    """Seals and opens small secrets with Fernet (AES-128-CBC with HMAC-SHA256).

    Args:
        keys: Fernet keys from ``SECRET_KEY_ENCRYPTION``, primary first. New values are sealed
            with the first key; values sealed with any listed key can be opened, so keys can be
            rotated by putting the new key first.
    """

    def __init__(self, keys: Sequence[bytes]) -> None:
        """Build the key ring."""
        if not keys:
            raise SecretBoxError("at least one encryption key is needed")
        self._fernet = MultiFernet([Fernet(k) for k in keys])

    def seal(self, plaintext: bytes) -> bytes:
        """Encrypt and authenticate ``plaintext``."""
        return self._fernet.encrypt(plaintext)

    def open(self, token: bytes) -> bytes:
        """Decrypt a sealed value.

        Raises:
            SecretBoxError: The value was altered or sealed with an unknown key.
        """
        try:
            return self._fernet.decrypt(token)
        except InvalidToken as exc:
            raise SecretBoxError("the sealed value cannot be opened") from exc
