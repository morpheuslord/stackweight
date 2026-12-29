"""Have cloudg read the account that the code is deployed to.

cloudg signs in the way its own documentation says: with the cloud's usual profile, role or
environment variables. Stackweight passes none of it on and never sees it. cloudg only reads.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404  # runs cloudg, found on the PATH, without a shell
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from stackweight.errors import StackweightError
from stackweight.models.parsed_stack import ParsedStack

__all__ = [
    "CLOUDG_INSTALL",
    "SCANNERS",
    "CloudgRun",
    "Scope",
    "command",
    "full_command",
    "run_cloudg",
    "scope_of",
    "write_config",
]

CLOUDG_INSTALL: Final = 'pipx install "cloudg[all]"'
_CONFIG: Final = "aws:\n  extended_network_edges: true\n  iam_policy_documents: true\n"
"""Two readings that cloudg leaves out by default: rules for other groups, and role policies."""

SCANNERS: Final = ("prowler", "checkov", "trivy", "iam")
"""What a full scan runs besides cloudg itself. cloudg leaves out what is not installed."""

_CLOUDS: Final = {"aws": "aws", "azure": "azure", "gcp": "gcp"}


class CloudgRun(StackweightError):
    """cloudg is not installed, or did not finish."""


@dataclass(frozen=True, slots=True)
class Scope:
    """What cloudg reads.

    Attributes:
        providers: ``aws``, ``azure`` and ``gcp``, those that the code uses.
        regions: The regions of the code; empty leaves the choice to cloudg.
        clusters: Whether the code has Kubernetes objects to look for in the clusters.
        account: More of cloudg's own flags: the profile, the subscription, the project.
    """

    providers: tuple[str, ...]
    regions: tuple[str, ...] = ()
    clusters: bool = False
    account: tuple[str, ...] = ()


def scope_of(stack: ParsedStack, regions: str | None, account: Sequence[str]) -> Scope:
    """Return the clouds and regions that a stack is deployed to.

    Raises:
        CloudgRun: The stack has nothing in a cloud that cloudg reads.
    """
    providers = sorted({r.provider for r in stack.resources if r.provider in _CLOUDS})
    clusters = any(r.type.startswith("kubernetes_") for r in stack.resources)
    if not providers:
        msg = "nothing in this code is on AWS, Azure or Google Cloud, which is what cloudg reads"
        raise CloudgRun(msg)
    if regions is not None:
        found = [r.strip() for r in regions.split(",") if r.strip()]
    else:
        known = {
            r.placement.region.value
            for r in stack.resources
            if r.provider in _CLOUDS and isinstance(r.placement.region.value, str)
        }
        found = sorted(str(r) for r in known)
    return Scope(tuple(providers), tuple(found), clusters, tuple(account))


def _where(scope: Scope) -> list[str]:
    line = [part for provider in scope.providers for part in ("-p", provider)]
    if scope.regions:
        line += ["--regions", ",".join(scope.regions)]
    return line


def command(program: str, scope: Scope, config: Path, out: Path) -> list[str]:
    """Return the whole command, for running it and for showing it."""
    line = [program, "-c", str(config), "map", *_where(scope)]
    line += ["--attack-paths", "--identity-paths", "--exact-reachability", "--no-cloud-control"]
    if not scope.clusters:
        line.append("--no-kubernetes")
    return [*line, *scope.account, "-o", str(out)]


def full_command(
    program: str, scope: Scope, config: Path, out: Path, images: Sequence[str]
) -> list[str]:
    """Return the command that has the other scanners look as well, after :func:`command`.

    Prowler asks the account, Checkov looks at Terraform that cloudg writes from what runs, and
    Trivy at the container images that run.
    """
    line = [program, "-c", str(config), "run", *_where(scope), "--terraform"]
    line += ["--no-ontology", "--no-rag-export", "--scanners", ",".join(SCANNERS)]
    if images:
        line += ["--images", ",".join(images)]
    return [*line, *scope.account, "-o", str(out)]


def write_config(folder: Path) -> Path:
    """Write cloudg's settings to a folder and return the file."""
    folder.mkdir(parents=True, exist_ok=True)
    config = folder / "cloudg.yaml"
    config.write_text(_CONFIG, encoding="utf-8")
    return config


def run_cloudg(scope: Scope, out: Path) -> None:
    """Run cloudg and have it write to a folder. What it prints goes to standard error.

    Raises:
        CloudgRun: It is not installed, or it failed.
    """
    program = shutil.which("cloudg")
    if program is None:
        msg = f"cloudg is not installed. Install it with: {CLOUDG_INSTALL}"
        raise CloudgRun(msg)
    line = command(program, scope, write_config(out), out)
    try:
        # The arguments are a list, and none of them is run by a shell.
        done = subprocess.run(  # noqa: S603  # nosec B603
            line, stdout=_errors(), check=False
        )
    except OSError as exc:
        msg = f"cloudg can't be started: {exc}"
        raise CloudgRun(msg) from None
    if done.returncode:
        msg = f"cloudg ended with status {done.returncode}; what it said is above"
        raise CloudgRun(msg)


def _errors() -> int:
    """Return where cloudg's words go: to the errors, so that standard output has only the map."""
    try:
        return sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):  # in a program that has no terminal
        return subprocess.DEVNULL
