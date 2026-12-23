"""CloudFront edge geographies: which one serves viewers near a region, and their names.

CloudFront prices data out, requests and data sent to the origin by the edge geography that
serves the viewer, not by the origin's region. Its price list names each geography by a code,
the first part of the usage type (``IN-DataTransfer-Out-Bytes`` for India). A stack's viewers
are near its region unless a definition or scenario says where they are
(:data:`VIEWER_GEOGRAPHIES`).
"""

from __future__ import annotations

from typing import Final

__all__ = ["EDGE_GEOGRAPHY", "VIEWER_GEOGRAPHIES", "check_viewers", "edge_geography"]

EDGE_GEOGRAPHY: Final = (
    ("ap-northeast-1", "JP"),
    ("ap-northeast-3", "JP"),
    ("ap-southeast-2", "AU"),
    ("ap-southeast-4", "AU"),
    ("ap-southeast-6", "AU"),
    ("ap-south-", "IN"),
    ("ap-", "AP"),
    ("us-gov-", ""),
    ("us-", "US"),
    ("ca-", "CA"),
    ("eu-", "EU"),
    ("me-", "ME"),
    ("il-", "ME"),
    ("af-", "ZA"),
    ("sa-", "SA"),
)
"""Region prefix to edge geography code. Longer prefixes come first; ``""`` means none."""

VIEWER_GEOGRAPHIES: Final[dict[str, str]] = {
    "united_states": "US",
    "canada": "CA",
    "europe": "EU",
    "india": "IN",
    "japan": "JP",
    "australia": "AU",
    "asia_pacific": "AP",
    "middle_east": "ME",
    "south_africa": "ZA",
    "south_america": "SA",
}
"""Names a definition or scenario uses for where viewers are, with CloudFront's code for each.

``asia_pacific`` is the rest of Asia Pacific (Hong Kong, Singapore, Korea, Taiwan and so on);
``middle_east`` includes Israel; ``south_africa`` covers Africa.
"""


def edge_geography(region: str) -> str:
    """Return the CloudFront edge geography code for viewers near ``region``, or ``""``."""
    for prefix, code in EDGE_GEOGRAPHY:
        if region.startswith(prefix):
            return code
    return ""


_SHARE_TOLERANCE: Final = 1e-3


def check_viewers(viewers: dict[str, float] | None) -> dict[str, float] | None:
    """Check a viewer mix: known geography names, shares of zero or more adding up to 1.

    Raises:
        ValueError: When a name is unknown, a share is negative or the shares do not add up
            to 1 (within 0.001).
    """
    if viewers is None:
        return None
    unknown = sorted(set(viewers) - VIEWER_GEOGRAPHIES.keys())
    if unknown:
        names = ", ".join(VIEWER_GEOGRAPHIES)
        msg = f"unknown viewer geography {unknown[0]!r}; use one of {names}"
        raise ValueError(msg)
    if any(not 0 <= share <= 1 for share in viewers.values()):
        msg = "each viewer share is between 0 and 1"
        raise ValueError(msg)
    total = sum(viewers.values())
    if abs(total - 1.0) > _SHARE_TOLERANCE:
        msg = f"viewer shares must add up to 1, got {total:.4g}"
        raise ValueError(msg)
    return viewers
