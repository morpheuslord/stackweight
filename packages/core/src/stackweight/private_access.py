"""Recognise the programs that let people into a private network without opening it.

Twingate's connector, Tailscale's client and Cloudflare's ``cloudflared`` run on a machine or
in a container and connect outwards, so no rule of the stack shows them. They are told from
the image of a container, the chart of a Helm release, or the lines of a start script that
install them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final, Literal

__all__ = [
    "CLIENTS",
    "AccessService",
    "client_of_chart",
    "client_of_image",
    "clients_in_script",
    "script_note",
]

type AccessService = Literal["twingate", "tailscale", "cloudflare"]

CLIENTS: Final[Mapping[AccessService, str]] = {
    "twingate": "Twingate connector",
    "tailscale": "Tailscale client",
    "cloudflare": "cloudflared tunnel client",
}
"""Each platform and what its program is called."""

_IMAGE: Final = re.compile(
    r"(?:^|/)twingate/(?:connector|gateway|kubernetes-operator|client)(?=[:@]|$)"
    r"|(?:^|/)tailscale/(?:tailscale|k8s-operator|k8s-proxy)(?=[:@]|$)"
    r"|(?:^|/)cloudflare/cloudflared(?=[:@]|$)"
)
_CHART: Final = re.compile(
    r"twingate|tailscale|(?:^|/)(?:cloudflared|cloudflare-tunnel(?:-remote)?)$",
    re.IGNORECASE,
)
_SCRIPT: Final[Mapping[AccessService, re.Pattern[str]]] = {
    "twingate": re.compile(
        r"binaries\.twingate\.com|packages\.twingate\.com|\btwingate-connector\b"
        r"|\btwingate/connector\b"
    ),
    "tailscale": re.compile(
        r"tailscale\.com/install\.sh|pkgs\.tailscale\.com|\btailscaled?\s+(?:up|set|serve)\b"
        r"|\binstall\b[^\n]*\btailscale\b|\btailscale/tailscale\b"
    ),
    "cloudflare": re.compile(
        r"\bcloudflared\s+(?:service|tunnel)\b|\binstall\b[^\n]*\bcloudflared\b"
        r"|\bcloudflare/cloudflared\b"
    ),
}
_NOTE: Final = "private access: "
_NOTED: Final = re.compile(rf"^{_NOTE}(\w+)$", re.MULTILINE)


def _service(found: re.Match[str]) -> AccessService:
    name = found[0].lower()
    return next((s for s in ("twingate", "tailscale") if s in name), "cloudflare")


def client_of_image(image: str) -> AccessService | None:
    """Return the platform whose program a container image holds, or ``None``."""
    found = _IMAGE.search(image)
    return _service(found) if found else None


def client_of_chart(settings: Mapping[str, Any]) -> AccessService | None:
    """Return the platform whose program a Helm chart installs, from its name and repository."""
    for name in ("chart", "repository"):
        found = _CHART.search(str(settings.get(name) or "").rstrip("/"))
        if found:
            return _service(found)
    return None


def clients_in_script(script: str) -> list[AccessService]:
    """Return the platforms whose program a start script installs or starts."""
    noted = set(_NOTED.findall(script))
    return [name for name, mark in _SCRIPT.items() if name in noted or mark.search(script)]


def script_note(platform: AccessService) -> str:
    """Return the line that stands for the program once the script itself is hidden."""
    return _NOTE + platform
