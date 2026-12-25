"""The key this machine signs in to a server with."""

from __future__ import annotations

from dataclasses import dataclass, field

from stackweight.cli.agent_config import (
    AgentConfig,
    AgentConfigError,
    config_path,
    find_key,
    load_config_file,
)

__all__ = ["Credentials", "credentials_for", "default_server"]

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


def default_server() -> str | None:
    """Return the server this machine signed in to last, if it did."""
    found = load_config_file(config_path()).get("url")
    return found if isinstance(found, str) else None
