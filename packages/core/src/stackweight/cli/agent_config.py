"""Agent configuration: server URL, project, and where the agent key comes from.

The configuration file holds the server URL, the project id and connection options. It never
holds the agent key: the key comes from ``STACKWEIGHT_AGENT_KEY``, a file named by
``STACKWEIGHT_AGENT_KEY_FILE``, the operating system keyring, or a hidden prompt.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tomllib
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Protocol, cast

import platformdirs
import typer
from pydantic import BaseModel, ConfigDict, HttpUrl, ValidationError, field_validator

from stackweight.errors import StackweightError

ENV_CONFIG = "STACKWEIGHT_AGENT_CONFIG"
"""Path of the configuration file, instead of the per-user default."""
ENV_URL = "STACKWEIGHT_AGENT_URL"
ENV_PROJECT = "STACKWEIGHT_AGENT_PROJECT"
ENV_CA_BUNDLE = "STACKWEIGHT_AGENT_CA_BUNDLE"
ENV_KEY = "STACKWEIGHT_AGENT_KEY"
ENV_KEY_FILE = "STACKWEIGHT_AGENT_KEY_FILE"

KEYRING_SERVICE = "stackweight"
"""Keyring service name; the keyring user name is the server URL."""

_KEY_PATTERN = re.compile(r"swk_[A-Za-z0-9]+_[A-Za-z0-9]+")
_NEXT_DOOR = re.compile(r"[a-z][a-z0-9_-]*")
"""The name of a container on the same network. An address or a name on the internet has a dot."""
_MAX_KEY_FILE_BYTES = 4096
_LOOPBACK_NAMES = frozenset({"localhost"})


class AgentConfigError(StackweightError):
    """The agent configuration or key is missing or not valid."""

    exit_code = 2


class KeySource(StrEnum):
    """Where the agent key was found. Shown by ``agent status``; the key itself never is."""

    ENV = "environment variable STACKWEIGHT_AGENT_KEY"
    FILE = "file named by STACKWEIGHT_AGENT_KEY_FILE"
    KEYRING = "operating system keyring"
    PROMPT = "prompt"


class AgentConfig(BaseModel):
    """Where the agent sends scans.

    Attributes:
        url: Base URL of the Stackweight server, such as ``https://sw.example.com``.
        project_id: Id of the project the scans belong to.
        ca_bundle: PEM file of certificate authorities to trust instead of the system ones.
        allow_http: Allow a plain ``http://`` URL. Only loopback hosts are accepted even then.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    url: HttpUrl
    project_id: str
    ca_bundle: Path | None = None
    allow_http: bool = False
    inside: bool = False
    """Whether the server is a container next to this one, reached by its name and not from
    outside. Only :mod:`stackweight.cli.scanner_cmd` sets it, and only for such a name."""

    @field_validator("project_id")
    @classmethod
    def _project_is_uuid(cls, value: str) -> str:
        try:
            return str(uuid.UUID(value))
        except ValueError:
            msg = "project id must be a UUID, as shown on the project page"
            raise ValueError(msg) from None

    @property
    def base_url(self) -> str:
        """The URL without a trailing slash, ready to join with ``/api/v1/...``."""
        return str(self.url).rstrip("/")


def check_url(config: AgentConfig) -> None:
    """Refuse URLs that would expose the key or the payload.

    HTTPS is required. ``http://`` is accepted only with ``allow_http`` and only for a
    loopback host (``localhost``, ``127.0.0.0/8``, ``::1``). User names, passwords, query
    strings and fragments are refused.

    Raises:
        AgentConfigError: The URL is not acceptable.
    """
    url = config.url
    if url.username or url.password:
        msg = "the server URL must not contain a user name or password"
        raise AgentConfigError(msg)
    if url.query or url.fragment:
        msg = "the server URL must not contain a query string or fragment"
        raise AgentConfigError(msg)
    if url.scheme == "https" or (config.inside and _NEXT_DOOR.fullmatch(url.host or "")):
        return
    if not config.allow_http:
        msg = "the server URL must use https; use --allow-http only for a server on localhost"
        raise AgentConfigError(msg)
    if not _is_loopback(url.host or ""):
        msg = "--allow-http only applies to localhost; other servers must use https"
        raise AgentConfigError(msg)


def _is_loopback(host: str) -> bool:
    if host.lower() in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def config_path() -> Path:
    r"""Return the configuration file path.

    ``STACKWEIGHT_AGENT_CONFIG`` wins; otherwise ``agent.toml`` in the per-user configuration
    directory (``~/.config/stackweight`` on Linux, ``%APPDATA%\stackweight`` on Windows).
    """
    override = os.environ.get(ENV_CONFIG)
    if override:
        return Path(override)
    return platformdirs.user_config_path("stackweight", appauthor=False, roaming=True) / (
        "agent.toml"
    )


def load_config_file(path: Path) -> dict[str, object]:
    """Read the configuration file; a missing file gives an empty mapping.

    Raises:
        AgentConfigError: The file cannot be read or is not valid TOML.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        msg = f"cannot read {path}: {exc.strerror}"
        raise AgentConfigError(msg) from None
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        msg = f"{path} is not valid TOML: {exc}"
        raise AgentConfigError(msg) from None
    if "key" in data:
        msg = f"{path} contains a key entry; remove it and use the keyring or the environment"
        raise AgentConfigError(msg)
    return data


def save_config(config: AgentConfig, path: Path) -> None:
    """Write the configuration file, readable by the current user only.

    The file holds the URL, the project id and connection options, never the key.

    Raises:
        AgentConfigError: The file cannot be written.
    """
    lines = [
        "# Stackweight agent configuration. The agent key is never stored here.",
        f"url = {_toml_string(config.base_url)}",
        f"project_id = {_toml_string(config.project_id)}",
    ]
    if config.ca_bundle is not None:
        lines.append(f"ca_bundle = {_toml_string(str(config.ca_bundle))}")
    if config.allow_http:
        lines.append("allow_http = true")
    text = "\n".join(lines) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
    except OSError as exc:
        msg = f"cannot write {path}: {exc.strerror}"
        raise AgentConfigError(msg) from None


def _toml_string(value: str) -> str:
    """Quote a TOML basic string. JSON escapes are valid TOML; DEL is escaped as well."""
    return json.dumps(value).replace("\x7f", "\\u007f")


def resolve_config(
    *,
    url: str | None = None,
    project_id: str | None = None,
    ca_bundle: Path | None = None,
    allow_http: bool | None = None,
    path: Path | None = None,
) -> AgentConfig:
    """Combine command-line values, environment variables and the configuration file.

    Each value is taken from the first place that sets it, in that order.

    Raises:
        AgentConfigError: The URL or project is missing, or a value is not valid.
    """
    file_values = load_config_file(path or config_path())
    env_ca = os.environ.get(ENV_CA_BUNDLE)
    merged: dict[str, object] = {
        "url": url or os.environ.get(ENV_URL) or file_values.get("url"),
        "project_id": project_id or os.environ.get(ENV_PROJECT) or file_values.get("project_id"),
        "ca_bundle": ca_bundle or (Path(env_ca) if env_ca else file_values.get("ca_bundle")),
        "allow_http": allow_http if allow_http is not None else file_values.get("allow_http"),
    }
    if not merged["url"]:
        msg = f"no server URL: run 'stackweight agent login --url URL' or set {ENV_URL}"
        raise AgentConfigError(msg)
    if not merged["project_id"]:
        msg = f"no project: pass --project, run 'stackweight agent login' or set {ENV_PROJECT}"
        raise AgentConfigError(msg)
    values = {k: v for k, v in merged.items() if v is not None}
    try:
        config = AgentConfig.model_validate(values)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        msg = f"agent configuration is not valid: {problems}"
        raise AgentConfigError(msg) from None
    check_url(config)
    return config


class _Keyring(Protocol):
    def get_password(self, service_name: str, username: str) -> str | None: ...

    def set_password(self, service_name: str, username: str, password: str) -> None: ...


def _keyring() -> _Keyring | None:
    """Return the ``keyring`` module, or ``None`` when it cannot be imported."""
    try:
        import keyring  # imported only when a keyring is needed
    except ImportError:  # pragma: no cover - keyring is a dependency, but packagers may drop it
        return None
    return cast("_Keyring", keyring)


def _keyring_get(url: str) -> str | None:
    backend = _keyring()
    if backend is None:  # pragma: no cover - see _keyring
        return None
    try:
        return backend.get_password(KEYRING_SERVICE, url)
    # Any keyring backend failure means "no key stored here".
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def store_key(config: AgentConfig, key: str) -> None:
    """Save the agent key in the operating system keyring under the server URL.

    Raises:
        AgentConfigError: The key does not look like an agent key or no keyring is usable.
    """
    check_key_format(key)
    backend = _keyring()
    if backend is None:  # pragma: no cover - see _keyring
        msg = f"no keyring is available; set {ENV_KEY} instead"
        raise AgentConfigError(msg)
    try:
        backend.set_password(KEYRING_SERVICE, config.base_url, key)
    except Exception as exc:  # backends raise many types
        msg = f"cannot store the key in the keyring ({type(exc).__name__}); set {ENV_KEY} instead"
        raise AgentConfigError(msg) from None


def check_key_format(key: str) -> None:
    """Check that ``key`` looks like ``swk_<short>_<secret>`` without echoing it.

    Raises:
        AgentConfigError: It does not.
    """
    if not _KEY_PATTERN.fullmatch(key):
        msg = "the agent key is not in the expected format swk_<id>_<secret>"
        raise AgentConfigError(msg)


def find_key(config: AgentConfig, *, interactive: bool) -> tuple[str, KeySource]:
    """Find the agent key and say where it came from.

    Order: ``STACKWEIGHT_AGENT_KEY``, the file named by ``STACKWEIGHT_AGENT_KEY_FILE``, the
    keyring entry for the server URL, then a hidden prompt when ``interactive``. The
    configuration file is never read for a key.

    Raises:
        AgentConfigError: No key was found, or the key is not in the agent key format.
    """
    env_key = os.environ.get(ENV_KEY, "").strip()
    if env_key:
        check_key_format(env_key)
        return env_key, KeySource.ENV
    key_file = os.environ.get(ENV_KEY_FILE)
    if key_file:
        key = _read_key_file(Path(key_file))
        check_key_format(key)
        return key, KeySource.FILE
    stored = _keyring_get(config.base_url)
    if stored:
        check_key_format(stored)
        return stored, KeySource.KEYRING
    if interactive:
        prompted = str(typer.prompt("Agent key", hide_input=True)).strip()
        check_key_format(prompted)
        return prompted, KeySource.PROMPT
    msg = (
        f"no agent key: set {ENV_KEY} or {ENV_KEY_FILE}, "
        "or run 'stackweight agent login --store-key'"
    )
    raise AgentConfigError(msg)


def resolve_key(config: AgentConfig, *, interactive: bool) -> str:
    """Return the agent key; see :func:`find_key` for the order of sources.

    Raises:
        AgentConfigError: No key was found, or the key is not in the agent key format.
    """
    return find_key(config, interactive=interactive)[0]


def _read_key_file(path: Path) -> str:
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_KEY_FILE_BYTES + 1)
    except OSError as exc:
        msg = f"cannot read the key file {path}: {exc.strerror}"
        raise AgentConfigError(msg) from None
    if len(raw) > _MAX_KEY_FILE_BYTES:
        msg = f"the key file {path} is too large to be an agent key"
        raise AgentConfigError(msg)
    return raw.decode("utf-8", errors="replace").strip()
