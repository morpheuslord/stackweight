"""Read usage figures and pricing adjustments from YAML or JSON files.

The command line takes both as files; the server keeps them in the scenario instead. JSON is
read as YAML, so either works.

A usage file maps resource addresses to usage keys to monthly figures::

    aws_s3_bucket.media:
      stored_bytes: 500 GiB          # keys about bytes also take size literals
      get_requests_per_month: 2000000

An adjustments file holds the fields of
:class:`~stackweight.estimate.adjustments.PricingAdjustments`. Numbers written with a
decimal point are read as exact decimals, so ``7.1`` stays ``7.1``.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from typing import Any, Final

from pydantic import ValidationError

from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.model import UsageMap
from stackweight.providers import PLATFORMS
from stackweight.units import UnitError, parse_size
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = [
    "InputFileError",
    "exact_decimals",
    "load_adjustments",
    "load_data",
    "load_usage",
    "validation_problems",
]

_USAGE_KEY: Final = re.compile(r"^[a-z][a-z0-9_]*$")


class InputFileError(StackweightError):
    """A usage or adjustments file cannot be used. The message says where and why."""


def load_data(text: str) -> object:
    """Read YAML or JSON text into plain data.

    Raises:
        InputFileError: When the text is not valid YAML or JSON.
    """
    try:
        return load_yaml(text)
    except YamlLoadError as exc:
        msg = f"not valid YAML or JSON: {exc}"
        raise InputFileError(msg) from None


def load_usage(text: str) -> UsageMap:
    """Read a usage file.

    Args:
        text: The file's text.

    Returns:
        Figures per resource address and usage key. Sizes are in bytes.

    Raises:
        InputFileError: When the text is not a mapping of addresses to mappings of usage
            keys to non-negative numbers, or a size literal cannot be read.
    """
    data = load_data(text)
    if data is None:
        return {}
    if not isinstance(data, dict) or not all(isinstance(k, str) for k in data):
        msg = "a usage file must map resource addresses to usage figures"
        raise InputFileError(msg)
    usage: UsageMap = {}
    for address, figures in data.items():
        if not isinstance(figures, dict):
            msg = f"{address}: must map usage keys to monthly figures"
            raise InputFileError(msg)
        usage[address] = {str(key): _figure(address, key, value) for key, value in figures.items()}
    return usage


def _figure(address: str, key: object, value: object) -> float:
    if not isinstance(key, str) or not _USAGE_KEY.match(key):
        msg = f"{address}: usage key {key!r} must be lower case letters, digits and _"
        raise InputFileError(msg)
    where = f"{address}.{key}"
    if isinstance(value, str):
        if "bytes" not in key:
            msg = f"{where}: size literals are allowed only for keys about bytes; give a number"
            raise InputFileError(msg)
        try:
            return _finite(where, parse_size(value))
        except UnitError as exc:
            raise InputFileError(f"{where}: {exc}") from None
    if isinstance(value, bool) or not isinstance(value, int | float):
        msg = f"{where} must be a number"
        raise InputFileError(msg)
    number = _finite(where, value)
    if number < 0:
        msg = f"{where} must not be negative"
        raise InputFileError(msg)
    return number


def _finite(where: str, value: int | float) -> float:
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        msg = f"{where} is too large, or not a number"
        raise InputFileError(msg)
    return number


def load_adjustments(text: str) -> PricingAdjustments:
    """Read a pricing adjustments file.

    Args:
        text: The file's text.

    Returns:
        The adjustments; the defaults for an empty file.

    Raises:
        InputFileError: When the text is not a mapping or does not validate.
    """
    data = load_data(text)
    if data is None:
        return PricingAdjustments()
    if not isinstance(data, dict):
        msg = "an adjustments file must be a mapping"
        raise InputFileError(msg)
    try:
        adjustments = PricingAdjustments.model_validate(exact_decimals(data))
    except ValidationError as exc:
        raise InputFileError(validation_problems(exc)) from None
    for name in ("discount_pct", "credits_usd"):
        for provider in getattr(adjustments, name):
            if provider not in PLATFORMS:
                msg = f"{name}: {provider} is not one of {', '.join(sorted(PLATFORMS))}"
                raise InputFileError(msg)
    return adjustments


def validation_problems(exc: ValidationError) -> str:
    """Return a validation error's problems on one line, each with its location."""
    return "; ".join(
        f"{'.'.join(str(p) for p in err['loc']) or 'file'}: {err['msg']}" for err in exc.errors()
    )


def exact_decimals(value: Any) -> Any:  # noqa: ANN401 - walks plain YAML data
    """Return ``value`` with every float replaced by the exact decimal it was written as."""
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, dict):
        return {k: exact_decimals(v) for k, v in value.items()}
    if isinstance(value, list):
        return [exact_decimals(v) for v in value]
    return value
