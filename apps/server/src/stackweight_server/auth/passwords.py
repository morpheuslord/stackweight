"""Password hashing with Argon2id."""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

#: Shortest password accepted when one is set or changed.
MIN_PASSWORD_LENGTH = 12
#: Longest password accepted, so hashing cost stays bounded.
MAX_PASSWORD_LENGTH = 1024

# Parameters, checked on 2026-12-19 against the OWASP Password Storage Cheat Sheet, which asks
# for Argon2id with at least 19 MiB of memory, 2 iterations and 1 degree of parallelism.
# argon2-cffi 25.1 defaults to the RFC 9106 low-memory profile (64 MiB, 3 iterations,
# 4 lanes, 16-byte salt, 32-byte hash), which is above that floor, so the defaults are kept.
_TIME_COST = 3
_MEMORY_COST_KIB = 65_536
_PARALLELISM = 4


class PasswordService:
    """Hashes and checks passwords.

    Args:
        time_cost: Argon2 iterations.
        memory_cost: Argon2 memory in KiB.
        parallelism: Argon2 lanes.
    """

    def __init__(
        self,
        *,
        time_cost: int = _TIME_COST,
        memory_cost: int = _MEMORY_COST_KIB,
        parallelism: int = _PARALLELISM,
    ) -> None:
        """Create a hasher with the given Argon2id parameters."""
        self._hasher = PasswordHasher(
            time_cost=time_cost, memory_cost=memory_cost, parallelism=parallelism
        )
        # A hash of a random value, verified when no user matches, so an unknown email takes
        # as long to reject as a wrong password.
        self._dummy = self._hasher.hash("stackweight-timing-equaliser")

    def hash(self, password: str) -> str:
        """Return an encoded Argon2id hash of ``password``."""
        return self._hasher.hash(password)

    def verify(self, stored: str, password: str) -> bool:
        """Return whether ``password`` matches ``stored``. Malformed hashes never match."""
        try:
            return self._hasher.verify(stored, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> None:
        """Spend the time of one verification without checking anything."""
        self.verify(self._dummy, password)

    def needs_rehash(self, stored: str) -> bool:
        """Return whether ``stored`` uses weaker parameters than the current ones."""
        try:
            return self._hasher.check_needs_rehash(stored)
        except InvalidHashError:
            return True
