"""Read JSON API pages with exact decimals."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import httpx

from stackweight.pricing.errors import FetchError


def decode_json_object(response: httpx.Response, what: str) -> dict[str, Any]:
    """Decode a JSON object, reading every non-integer number as ``Decimal``.

    Prices in provider JSON are written as JSON numbers; reading them as ``float`` would
    change their value, so they are parsed straight into ``Decimal``.

    Raises:
        FetchError: When the body is not a JSON object.
    """
    try:
        data = json.loads(response.text, parse_float=Decimal)
    except ValueError as exc:
        msg = f"{what} is not valid JSON"
        raise FetchError(msg) from exc
    if not isinstance(data, dict):
        msg = f"{what} is not a JSON object"
        raise FetchError(msg)
    return data


def text(value: object) -> str:
    """Render a JSON scalar as an attribute string (``true``/``false`` for booleans)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)
