"""Random tokens and their stored hashes."""

from __future__ import annotations

import hashlib
import hmac
import secrets

#: Random bytes in session, CSRF, invite and MFA tokens.
TOKEN_BYTES = 32


def new_token() -> str:
    """Return a URL-safe random token with 256 bits of entropy."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Return the SHA-256 hex digest under which a token is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(left: str, right: str) -> bool:
    """Compare two tokens in constant time."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))
