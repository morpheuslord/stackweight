"""Tell from a machine's start script which Kubernetes it installs, and in which role.

The script is only read, never run.
"""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Final

__all__ = ["Role", "decoded_script", "install_command", "role_of"]

_MAX_SCRIPT: Final = 262_144
_BASE64: Final = re.compile(r"[A-Za-z0-9+/\s]{24,}={0,2}")

_KUBEADM: Final = re.compile(r"\bkubeadm\s+(init|join)\b([^\n]*(?:\\\n[^\n]*)*)")
_K3S: Final = re.compile(r"get\.k3s\.io|\bk3s\s+(?:server|agent)\b|\bINSTALL_K3S_")
_K3S_AGENT: Final = re.compile(r"\bK3S_URL=|\bk3s\s+agent\b|INSTALL_K3S_EXEC=[\"']?agent\b")
_RKE2: Final = re.compile(r"get\.rke2\.io|\brke2-(?:server|agent)\b|\bINSTALL_RKE2_")
_RKE2_AGENT: Final = re.compile(r"\brke2-agent\b|INSTALL_RKE2_TYPE=[\"']?agent\b")
_MICROK8S: Final = re.compile(
    r"\bsnap\s+install\s+microk8s\b|\bmicrok8s\s+(?:join|status|enable)\b"
)


@dataclass(frozen=True, slots=True)
class Role:
    """What a start script installs."""

    distribution: str
    control_plane: bool


def decoded_script(text: str) -> str:
    """Return a script; clouds take them as base64."""
    if not _BASE64.fullmatch(text.strip()):
        return text
    try:
        return base64.b64decode("".join(text.split()), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return text


def role_of(script: str) -> Role | None:
    """Return which Kubernetes a start script installs, if any."""
    text = decoded_script(script[:_MAX_SCRIPT])
    kubeadm = _KUBEADM.findall(text)
    if kubeadm:
        leads = any(word == "init" or "--control-plane" in rest for word, rest in kubeadm)
        return Role("kubeadm", leads)
    if _RKE2.search(text):
        return Role("rke2", _RKE2_AGENT.search(text) is None)
    if _K3S.search(text):
        return Role("k3s", _K3S_AGENT.search(text) is None)
    return Role("microk8s", True) if _MICROK8S.search(text) else None


def install_command(script: str) -> str | None:
    """Return the shortest command that installs the same Kubernetes in the same role."""
    role = role_of(script)
    if role is None:
        return None
    return {
        ("kubeadm", True): "kubeadm init",
        ("kubeadm", False): "kubeadm join",
        ("rke2", True): "rke2-server",
        ("rke2", False): "rke2-agent",
        ("k3s", True): "k3s server",
        ("k3s", False): "k3s agent",
    }.get((role.distribution, role.control_plane), "snap install microk8s")
