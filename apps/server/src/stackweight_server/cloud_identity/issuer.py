"""Tokens with which a project signs in to its cloud without a stored key of that cloud.

The server is an OpenID Connect issuer for this one purpose. A cloud is told once to trust it for
one project, reads the public keys from the server's address, and gives whoever shows a token of
that project a sign-in of an hour at most. A token lasts 20 minutes, names one cloud as its
audience, and is only ever given to the scanner that runs a scan of that project.
"""

from __future__ import annotations

import asyncio
import ipaddress
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import structlog
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.crypto import SecretBox, SecretBoxError
from stackweight_server.db.models.cloud_identity import CloudIdentityKey
from stackweight_server.settings import Settings

_log = structlog.get_logger(__name__)

PATH: Final = "/api/v1/cloud-identity"
"""Where clouds read who this server is. Only this path has to be public."""
LIFETIME: Final = timedelta(minutes=20)
_SKEW: Final = 60
"""Seconds that a cloud's clock may be behind this server's."""
_REPLACED: Final = timedelta(days=90)
_SETTLED: Final = timedelta(days=1)
"""How long a new key is only shown before it signs, because clouds remember the keys they read."""
_KEYS: Final = 7_501_543
"""The advisory lock under which a new key is made."""


def subject_of(project_id: uuid.UUID, environment: str) -> str:
    """Return who a token speaks for. A cloud's trust names exactly this."""
    return f"project:{project_id}" + (f":{environment}" if environment else "")


def _host_problem(host: str) -> bool:
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        return True
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return "." not in host
    return True


class CloudIdentity:
    """Signs tokens and shows the keys to check them with.

    Args:
        db: Database session; the caller commits.
        box: Seals the private keys.
        settings: Says under which address the server is reached.
    """

    def __init__(self, db: AsyncSession, box: SecretBox, settings: Settings) -> None:
        """Keep them."""
        self._db = db
        self._box = box
        self._url = settings.public_base_url

    @property
    def issuer(self) -> str:
        """The address that names this server in its tokens."""
        return str(self._url).rstrip("/") + PATH

    @property
    def problem(self) -> str | None:
        """Why no cloud can trust this server; ``None`` when nothing speaks against it."""
        if self._url.scheme != "https":
            return "The clouds only trust an address with HTTPS, and PUBLIC_BASE_URL has none."
        if self._url.port not in (None, 443):
            return "AWS does not trust an address with a port, and PUBLIC_BASE_URL has one."
        if _host_problem(self._url.host or ""):
            return "The clouds have to reach PUBLIC_BASE_URL, and it is an address inside."
        return None

    def discovery(self) -> dict[str, Any]:
        """Return the document that a cloud reads first."""
        return {
            "issuer": self.issuer,
            "jwks_uri": f"{self.issuer}/keys",
            "response_types_supported": ["id_token"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "claims_supported": ["iss", "sub", "aud", "iat", "nbf", "exp", "jti"],
        }

    async def published(self) -> list[dict[str, Any]]:
        """Return the public keys."""
        rows = await self._rows()
        return [row.public for row in rows]

    async def ready(self) -> None:
        """Have a key, so that a cloud that looks finds one before the first scan."""
        await self._signing()

    async def token(self, subject: str, audience: str) -> str:
        """Return a token for one cloud."""
        kid, key = await self._signing()
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "sub": subject,
            "aud": audience,
            "iat": now - _SKEW,
            "nbf": now - _SKEW,
            "exp": now + int(LIFETIME.total_seconds()),
            "jti": uuid.uuid4().hex,
        }
        return jwt.encode({"alg": "RS256", "kid": kid, "typ": "JWT"}, claims, key)

    async def _rows(self) -> list[CloudIdentityKey]:
        """Return the keys, newest first."""
        newest = CloudIdentityKey.created_at.desc(), CloudIdentityKey.id.desc()
        return list(await self._db.scalars(select(CloudIdentityKey).order_by(*newest)))

    async def _signing(self) -> tuple[str, RSAKey]:
        """Return the key that signs now. A new one is made in time, and old ones go."""
        found = await self._usable()
        now = datetime.now(UTC)
        if not found or now - found[0][0].created_at > _REPLACED:
            await self._db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _KEYS})
            found = await self._usable()  # another request may have made it by now
            if not found or now - found[0][0].created_at > _REPLACED:
                await self._make()
                found = await self._usable()
        settled = [one for one in found if now - one[0].created_at >= _SETTLED]
        row, key = settled[0] if settled else found[-1]
        if now - row.created_at >= 2 * _SETTLED:
            for old in await self._rows():
                if old.created_at < row.created_at:  # its last token ran out long ago
                    await self._db.delete(old)
        return str(row.public["kid"]), key

    async def _usable(self) -> list[tuple[CloudIdentityKey, RSAKey]]:
        out = []
        for row in await self._rows():
            try:
                out.append((row, RSAKey.import_key(self._box.open(row.private_enc).decode())))
            except SecretBoxError:  # sealed with a SECRET_KEY_ENCRYPTION that is not listed
                _log.warning("cloud_identity_key_not_readable", key_id=str(row.id))
        return out

    async def _make(self) -> None:
        key = await asyncio.to_thread(RSAKey.generate_key, 2048, private=True)
        kid = uuid.uuid4().hex
        public = key.as_dict(private=False)
        row = CloudIdentityKey(
            private_enc=self._box.seal(key.as_pem(private=True)),
            public={
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": kid,
                "n": public["n"],
                "e": public["e"],
            },
        )
        self._db.add(row)
        await self._db.flush()
        await self._db.refresh(row)
        _log.info("cloud_identity_key_made", kid=kid)
