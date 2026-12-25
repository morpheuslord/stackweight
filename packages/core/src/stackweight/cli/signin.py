"""The key this machine signs in to a server with."""

from __future__ import annotations

from dataclasses import dataclass, field

from stackweight.cli.agent_config import AgentConfig, AgentConfigError, find_key

__all__ = ["Credentials", "credentials_for"]

_NO_PROJECT = "00000000-0000-0000-0000-000000000000"


@dataclass(frozen=True, slots=True)
class Credentials:
    """A key and where it was found. The key is left out when this is printed."""

    key: str = field(repr=False)
    source: str


def credentials_for(server_url: str) -> Credentials | None:
    """Return the key for a server, or ``None`` when this machine has none.

    Raises:
        AgentConfigError: A key was given and is not in the form of one.
    """
    config = AgentConfig.model_validate(
        {"url": server_url, "project_id": _NO_PROJECT, "allow_http": True}
    )
    try:
        key, source = find_key(config, interactive=False)
    except AgentConfigError as exc:
        if str(exc).startswith("no agent key"):
            return None
        raise
    return Credentials(key, source.value)
