"""Numbers as Terraform counts with them: rounded to 512 bits, not to the 53 of a ``float``.

``100 * 1.1`` is 110 in Terraform and 110.00000000000001 in floats, so ``ceil`` of it would be
111. Whole numbers are ``int``. The others are ``Precise``, a ``float`` that also carries the
number it stands for; every result here is rounded as Terraform's own numbers are, so a result
that Terraform gets slightly wrong (``25 * 0.04`` is just under 1) comes out the same.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from fractions import Fraction
from typing import Final

_BITS: Final = 512
_MAX_EXPONENT: Final = 300
_MAX_BITS: Final = 2 * 1024
_NUMBER: Final = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]{1,9})?")
_WHOLE: Final = re.compile(r"[+-]?[0-9]+")


class Precise(float):
    """A number that is not whole: the nearest ``float``, and the number itself in ``exact``."""

    __slots__ = ("exact",)
    exact: Fraction

    def __new__(cls, value: Fraction) -> Precise:
        """Hold ``value``, which was rounded already."""
        self = super().__new__(cls, value)
        self.exact = value
        return self


def _rounded(value: Fraction) -> Fraction:
    """Round to 512 bits, to the even one of two that are as near."""
    top, bottom = abs(value.numerator), value.denominator
    if bottom == 1 and top.bit_length() <= _BITS:
        return value
    shift = _BITS - (top.bit_length() - bottom.bit_length())
    scaled = Fraction(top << shift, bottom) if shift >= 0 else Fraction(top, bottom << -shift)
    if scaled >= 1 << _BITS:
        shift, scaled = shift - 1, scaled / 2
    whole = round(scaled)
    near = Fraction(whole, 1 << shift) if shift >= 0 else Fraction(whole << -shift)
    return near if value > 0 else -near


def number(value: Fraction) -> int | float:
    """Return a result rounded, as an ``int`` when it is whole."""
    value = _rounded(value)
    checked_size(value.numerator)
    return value.numerator if value.denominator == 1 else Precise(value)


def checked_size(value: int) -> None:
    """Refuse a whole number that no size or count can be, and that takes long to write out.

    Raises:
        ValueError: when it is too large.
    """
    if value.bit_length() > _MAX_BITS:
        raise ValueError("the number is too large")


def exact(value: int | float) -> Fraction:
    """Return the number a value stands for; a plain ``float`` stands for the digits it shows.

    Raises:
        ValueError: when it is infinite or not a number.
    """
    if isinstance(value, Precise):
        return value.exact
    if isinstance(value, int):
        return Fraction(value)
    if not math.isfinite(value):
        raise ValueError("the number is too large")
    return _rounded(Fraction(repr(value)))


def read_number(text: str) -> int | float:
    """Read a decimal number written as text.

    Raises:
        ValueError: when the text is no number, or one too large to count with.
    """
    if _WHOLE.fullmatch(text):
        whole = int(text)
        checked_size(whole)
        return whole
    if not _NUMBER.fullmatch(text):
        raise ValueError("not a number")
    if abs(Decimal(text).adjusted()) > _MAX_EXPONENT:
        raise ValueError("the number is too large or too small")
    return number(Fraction(text))
