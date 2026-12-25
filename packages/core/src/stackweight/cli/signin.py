"""The servers this machine is signed in to, and the key for each.

A key is kept in the operating system's keyring under the server's address, or in a file only
its owner can read when there is no keyring and the person asked for that. Beside it, in
``servers.json`` in the configuration folder, stands what is no secret: whose key it is, when it
ends and how to reach the server. A project's own files never hold a key, and cannot decide where
one is sent: a key from the environment goes only to the server that the environment names, or
to one this machine signed in to.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError

from stackweight.cli.agent_config import (
    ENV_KEY,
    ENV_KEY_FILE,
    ENV_URL,
    KEYRING_SERVICE,
    AgentConfig,
    AgentConfigError,
    check_key_format,
    check_url,
    config_path,
    load_config_file,
)
from stackweight.repo.files import read_bytes, write_atomic

__all__ = [
    "CHANGES",
    "Credentials",
    "Servers",
    "SignedIn",
    "config_for",
    "credentials_for",
    "default_server",
    "forget",
    "has_keyring",
    "own_key_file",
    "plain_url",
    "remember_key",
    "servers",
]

CHANGES: Final = "project.settings"
"""The scope that lets a person's key change projects."""
NO_PROJECT: Final = "00000000-0000-0000-0000-000000000000"
_MOST_BYTES: Final = 4096
_PORTS: Final = {"https": 443, "http": 80}


class SignedIn(BaseModel):
    """What is known about a key, without the key.

    Attributes:
        kind: ``person`` for a key that acts as somebody, ``project`` for one of a project.
        user: Whose it is.
        project_name: The project it is for, when it is a project's.
        key_id: Its id on the server, to end it there.
        key_name: What it is called there.
        expires_at: When it ends.
        ca_bundle: Certificate authorities to trust for the server.
        allow_http: ``http://`` is fine; only for a server on this machine.
        key_file: Where the key is, when it is not in the keyring.
    """

    model_config = ConfigDict(extra="ignore")

    kind: Literal["person", "project"] = "person"
    user: str | None = None
    project_name: str | None = None
    key_id: str | None = None
    key_name: str | None = None
    expires_at: datetime | None = None
    ca_bundle: str | None = None
    allow_http: bool = False
    key_file: str | None = None

    @property
    def called(self) -> str:
        """Whose key it is, for a sentence."""
        name = self.user or self.project_name or self.key_name or ""
        # The server says it, so nothing in it may move the terminal's cursor.
        return " ".join("".join(c if c.isprintable() else " " for c in name).split()) or "somebody"

    @property
    def over(self) -> bool:
        """Whether it has ended."""
        return self.expires_at is not None and self.expires_at <= datetime.now(UTC)


class Servers(BaseModel):
    """``servers.json``.

    Attributes:
        last: The server signed in to last, used when a command names none.
        servers: What is known about each key, by the server's address.
    """

    model_config = ConfigDict(extra="ignore")

    last: str | None = None
    servers: dict[str, SignedIn] = {}


@dataclass(frozen=True, slots=True)
class Credentials:
    """A key and where it was found. The key is left out when this is printed.

    Attributes:
        key: The key.
        source: Where it was found, for a person.
        known: What is known about it; ``None`` for one from the environment.
    """

    key: str = field(repr=False)
    source: str
    known: SignedIn | None = None


# -- addresses ---------------------------------------------------------------------------------


def plain_url(text: str) -> str:
    """Return a server's address in the one form it is remembered in.

    ``https://`` may be left out. Capitals, a usual port and a slash at the end make no
    difference.

    Raises:
        AgentConfigError: It is not the address of a server.
    """
    given = text.strip()
    if "://" not in given:
        given = f"https://{given}"
    try:
        parts = urlsplit(given)
        port = parts.port
    except ValueError:
        parts, port = urlsplit(""), None
    host = parts.hostname or ""
    if parts.scheme not in _PORTS or not host or not given.isprintable() or " " in given:
        msg = (
            f"{text.strip()[:80]!r} is not the address of a server, such as https://sw.example.com"
        )
        raise AgentConfigError(msg)
    if parts.username or parts.password or parts.query or parts.fragment:
        msg = "the server's address must have no user name, password, query or fragment"
        raise AgentConfigError(msg)
    shown = f"[{host}]" if ":" in host else host
    if port is not None and port != _PORTS[parts.scheme]:
        shown += f":{port}"
    return f"{parts.scheme}://{shown}{parts.path.rstrip('/')}"


def config_for(url: str, *, ca_bundle: str | None = None, allow_http: bool = False) -> AgentConfig:
    """Return how to reach a server, after checking that a key may go there.

    Raises:
        AgentConfigError: It is not reached over HTTPS, or the address is not valid.
    """
    values = {"url": url, "project_id": NO_PROJECT, "allow_http": allow_http}
    if ca_bundle is not None:
        values["ca_bundle"] = ca_bundle
    try:
        config = AgentConfig.model_validate(values)
    except ValidationError as exc:
        why = exc.errors(include_url=False)[0]["msg"]
        msg = f"{url}: {why}"
        raise AgentConfigError(msg) from None
    check_url(config)
    return config


# -- what is remembered ------------------------------------------------------------------------


def _path() -> Path:
    return config_path().parent / "servers.json"


def servers() -> Servers:
    """Return the servers this machine signed in to; none when the file cannot be read."""
    raw = read_bytes(_path())
    if raw is None:
        return Servers()
    try:
        return Servers.model_validate_json(raw)
    except ValidationError:
        return Servers()


def _save(found: Servers) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    write_atomic(path, (found.model_dump_json(indent=2, exclude_none=True) + "\n").encode())


# -- keys --------------------------------------------------------------------------------------


def has_keyring() -> bool:
    """Whether the operating system has somewhere to keep a key."""
    try:
        import keyring  # only when a key is needed: it takes a while to look around
        from keyring.backends import fail

        return not isinstance(keyring.get_keyring(), fail.Keyring)
    except Exception:  # pylint: disable=broad-exception-caught  # a backend may raise anything
        return False


def own_key_file(url: str) -> Path:
    """Return where a server's key goes when it is kept in a file and none was named."""
    name = re.sub(r"[^a-z0-9.-]+", "_", url.partition("://")[2].lower())
    return config_path().parent / "keys" / name


def _write_key(path: Path, key: str) -> None:
    """Write a key to a file that only its owner can read."""
    part = path.with_name(f".{path.name}.new")
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        part.unlink(missing_ok=True)
        handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(f"{key}\n")
        os.replace(part, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        msg = f"cannot write the key file {path}: {exc.strerror}"
        raise AgentConfigError(msg) from None


def _read_key(path: Path, *, own: bool) -> str:
    """Read a key file.

    Raises:
        AgentConfigError: It cannot be read, or others can read one this program wrote.
    """
    try:
        with path.open("rb") as handle:
            mode = os.fstat(handle.fileno()).st_mode
            raw = handle.read(_MOST_BYTES + 1)
    except OSError as exc:
        msg = f"cannot read the key file {path}: {exc.strerror}"
        raise AgentConfigError(msg) from None
    if own and os.name == "posix" and mode & (stat.S_IRWXG | stat.S_IRWXO):
        msg = f"others can read the key file {path}; run chmod 600 on it, or sign in again"
        raise AgentConfigError(msg)
    if len(raw) > _MOST_BYTES:
        msg = f"the key file {path} is too large to be a key"
        raise AgentConfigError(msg)
    key = raw.decode("utf-8", errors="replace").strip()
    check_key_format(key)
    return key


def remember_key(url: str, key: str, known: SignedIn) -> None:
    """Keep a key, in the keyring or in the file ``known`` names, and what is known about it.

    Raises:
        AgentConfigError: It cannot be kept.
    """
    check_key_format(key)
    if known.key_file is not None:
        _write_key(Path(known.key_file), key)
    else:
        try:
            import keyring

            keyring.set_password(KEYRING_SERVICE, url, key)
        except Exception as exc:  # backends raise many types
            msg = f"the keyring didn't take the key ({type(exc).__name__})"
            raise AgentConfigError(msg) from None
    found = servers()
    old = found.servers.get(url)
    found.servers[url] = known
    found.last = url
    _save(found)
    if old is not None and old.key_file not in (None, known.key_file):
        with contextlib.suppress(OSError):
            Path(str(old.key_file)).unlink(missing_ok=True)


def forget(url: str) -> None:
    """Remove a server's key from this machine and what is known about it."""
    found = servers()
    known = found.servers.pop(url, None)
    with contextlib.suppress(Exception):  # nothing there, or no keyring at all
        import keyring

        keyring.delete_password(KEYRING_SERVICE, url)
    if known is not None and known.key_file is not None:
        with contextlib.suppress(OSError):
            Path(known.key_file).unlink(missing_ok=True)
    if found.last == url:
        found.last = next(reversed(found.servers), None)
    _save(found)


def _from_keyring(url: str) -> str | None:
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, url) or None
    except Exception:  # pylint: disable=broad-exception-caught  # any failure means no key
        return None


def _from_environment(url: str) -> Credentials | None:
    """Return the key the environment gives, when it may go to this server.

    Raises:
        AgentConfigError: There is a key, and nothing but a project's file names the server.
    """
    key, file = os.environ.get(ENV_KEY, "").strip(), os.environ.get(ENV_KEY_FILE)
    if not key and not file:
        return None
    meant = os.environ.get(ENV_URL)
    if meant:
        if plain_url(meant) != url:
            return None
    elif url not in servers().servers:
        given = ENV_KEY if key else ENV_KEY_FILE
        msg = (
            f"{given} is set, but not for which server; set {ENV_URL}={url} as well. "
            "A project's files alone don't decide where a key is sent"
        )
        raise AgentConfigError(msg)
    if key:
        check_key_format(key)
        return Credentials(key, f"environment variable {ENV_KEY}")
    return Credentials(_read_key(Path(str(file)), own=False), f"file named by {ENV_KEY_FILE}")


def credentials_for(server_url: str) -> Credentials | None:
    """Return the key for a server, or ``None`` when this machine has none.

    The environment comes first, for CI, then the file or the keyring that ``stackweight login``
    used.

    Raises:
        AgentConfigError: A key was given and is not in the form of one, or its server is not
            certain.
    """
    url = plain_url(server_url)
    found = _from_environment(url)
    if found is not None:
        return found
    known = servers().servers.get(url)
    if known is not None and known.key_file is not None:
        key = _read_key(Path(known.key_file), own=True)
        return Credentials(key, f"file {known.key_file}", known)
    stored = _from_keyring(url) or _from_keyring(server_url.strip().rstrip("/"))
    if stored is None:
        return None
    check_key_format(stored)
    return Credentials(stored, "operating system keyring", known)


def default_server() -> str | None:
    """Return the server to use when nothing names one: the environment's, or the last one."""
    found = os.environ.get(ENV_URL) or servers().last
    if found is not None:
        return found
    old = load_config_file(config_path()).get("url")  # what "stackweight agent login" saved
    return old if isinstance(old, str) else None


def as_json(url: str, known: SignedIn, source: str) -> str:
    """Return what is known about a key for a script; the key itself is never in it."""
    data = {
        "server": url,
        "key_from": source,
        **known.model_dump(mode="json", exclude={"key_file"}),
    }
    return json.dumps(data, indent=2, ensure_ascii=False)
