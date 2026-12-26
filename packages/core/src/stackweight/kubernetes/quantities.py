"""Kubernetes resource quantities: ``500m``, ``1.5Gi``, ``2e3``.

The grammar is the API's own
(https://kubernetes.io/docs/reference/kubernetes-api/common-definitions/quantity/): a signed
decimal number followed by a binary suffix (``Ki`` to ``Ei``), a decimal suffix (``n`` to
``E``) or a decimal exponent (``e3``). ``E`` alone is exa; ``E3`` is an exponent.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["GIB", "cores", "gibibytes", "parse_quantity", "seconds"]

GIB: Final = 1024.0**3

_QUANTITY: Final = re.compile(
    r"([+-]?(?:[0-9]{1,30}(?:\.[0-9]{0,30})?|\.[0-9]{1,30}))"
    r"(?:([KMGTPE]i|[numkMGTPE])|[eE]([+-]?[0-9]{1,3}))?"
)
_SUFFIXES: Final = {
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,
    "k": 1e3,
    "M": 1e6,
    "G": 1e9,
    "T": 1e12,
    "P": 1e15,
    "E": 1e18,
    "Ki": 1024.0,
    "Mi": 1024.0**2,
    "Gi": 1024.0**3,
    "Ti": 1024.0**4,
    "Pi": 1024.0**5,
    "Ei": 1024.0**6,
}
_MAX: Final = 1e24
_SPAN: Final = re.compile(r"([0-9]{1,9}(?:\.[0-9]{1,9})?)(ms|s|m|h)")
_SPANS: Final = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def parse_quantity(value: object) -> float | None:
    """Return a quantity as a plain number, or ``None`` when it is not one.

    Negative amounts are not amounts of anything a pod can ask for, so they are refused too.

    Args:
        value: Text such as ``250m``, or a number, as YAML loads ``cpu: 2``.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value) if abs(value) <= _MAX else None
    elif isinstance(value, str):
        match = _QUANTITY.fullmatch(value.strip())
        if match is None:
            return None
        number = float(match[1])
        if match[2] is not None:
            number *= _SUFFIXES[match[2]]
        elif match[3] is not None:
            number *= 10.0 ** max(-30, min(30, int(match[3])))
    else:
        return None
    if number is None or not 0 <= number <= _MAX:
        return None
    return number


def seconds(value: object) -> float | None:
    """Return a duration as Go writes it (``10m``, ``1h30m``) in seconds; None for anything else."""
    if not isinstance(value, str) or not value or _SPAN.sub("", value):
        return None
    return sum(float(n) * _SPANS[unit] for n, unit in _SPAN.findall(value))


def cores(value: object) -> float | None:
    """Return a CPU quantity in cores, to the API's precision of one thousandth."""
    number = parse_quantity(value)
    return None if number is None else round(number, 6)


def gibibytes(value: object) -> float | None:
    """Return a memory or storage quantity (bytes) in GiB."""
    number = parse_quantity(value)
    return None if number is None else number / GIB
