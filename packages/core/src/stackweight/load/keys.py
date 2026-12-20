"""Text keys for ``(address, dimension)`` pairs in JSON.

Load results key many figures by an address and a dimension. In Python they are tuples; in
JSON they are ``"<address>|<dimension>"``, split again at the last ``|`` when read back
(dimensions never hold a ``|``).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import BeforeValidator

__all__ = ["PairDict", "pair_key", "split_pair_key", "tuple_keys"]


def pair_key(address: str, dimension: str) -> str:
    """Return the JSON key for ``(address, dimension)``."""
    return f"{address}|{dimension}"


def split_pair_key(key: str) -> tuple[str, str]:
    """Split a key made by :func:`pair_key`.

    Raises:
        ValueError: When ``key`` has no ``|``.
    """
    address, sep, dimension = key.rpartition("|")
    if not sep or not address or not dimension:
        msg = f"expected '<address>|<dimension>', got {key!r}"
        raise ValueError(msg)
    return address, dimension


def tuple_keys(value: Any) -> Any:  # noqa: ANN401 - validator input is untyped
    """Turn text keys back into tuples; leave tuple keys and other input unchanged."""
    if isinstance(value, Mapping):
        return {split_pair_key(k) if isinstance(k, str) else k: v for k, v in value.items()}
    return value


def text_keys[V](value: Mapping[tuple[str, str], V]) -> dict[str, V]:
    """Return ``value`` with each tuple key written as :func:`pair_key` text."""
    return {pair_key(a, d): v for (a, d), v in value.items()}


type PairDict[V] = Annotated[dict[tuple[str, str], V], BeforeValidator(tuple_keys)]
"""A dict keyed by ``(address, dimension)``, read from text keys too."""
