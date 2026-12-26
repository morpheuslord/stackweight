"""Talking to a server about signing in: short codes, whose a key is, and ending a key."""

from __future__ import annotations

import platform
import time
from collections.abc import Callable
from datetime import datetime
from types import TracebackType
from typing import Final, Self

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from stackweight.cli.agent_client import TIMEOUT, USER_AGENT, AgentError
from stackweight.cli.agent_config import AgentConfig

__all__ = ["Codes", "Issued", "KeyOwner", "SignInServer", "machine_name"]

_SHORTEST: Final = 1
_LONGEST: Final = 60
_AWAY: Final = 5
"""How many times in a row the server may be out of reach while a person types the code."""


class _Answer(BaseModel):
    """An answer; what a newer server adds is ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Codes(_Answer):
    """The two codes of one attempt: ``user_code`` is for the person, the other one is not."""

    device_code: str
    user_code: str
    verify_url: str
    interval: int
    expires_in: int


class Issued(_Answer):
    """The key a person allowed."""

    key: str
    key_id: str
    expires_at: datetime
    user: str
    scopes: list[str] = []


class KeyOwner(_Answer):
    """Whose a key is and what it may do."""

    project_id: str | None = None
    project_name: str | None = None
    user: str | None = None
    key_id: str
    key_name: str
    expires_at: datetime
    scopes: list[str] = []


def machine_name() -> str:
    """Return the name this machine is shown by when a person is asked to let it in."""
    return (platform.node() or "a terminal")[:100]


class SignInServer:
    """One server, before and after there is a key for it.

    Args:
        config: How to reach it; checked by the caller.
        sleep: Waits between two asks.
    """

    def __init__(
        self, config: AgentConfig, *, sleep: Callable[[float], None] | None = None
    ) -> None:
        """Prepare a connection; nothing is sent yet."""
        self._sleep = sleep or time.sleep
        self._http = httpx.Client(
            base_url=config.base_url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=TIMEOUT,
            verify=str(config.ca_bundle) if config.ca_bundle else True,
            follow_redirects=False,
        )

    def __enter__(self) -> Self:
        """Use it as a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the connection."""
        self._http.close()

    def _send(
        self, method: str, path: str, *, body: object = None, key: str | None = None
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {key}"} if key is not None else {}
        try:
            return self._http.request(method, path, json=body, headers=headers)
        except httpx.TimeoutException:
            msg = "the server did not answer in time"
            raise AgentError(msg) from None
        except httpx.HTTPError as exc:
            msg = f"cannot reach the server: {str(exc) or type(exc).__name__}"
            raise AgentError(msg) from None

    def start(self, name: str, *, changes: bool = False) -> Codes:
        """Ask for the codes of a new attempt.

        With ``changes`` the person is also asked whether this terminal may change projects.

        Raises:
            AgentError: The server cannot be reached, or cannot sign in a terminal.
        """
        # An older server doesn't know the question, so it is only told when it is asked.
        body = {"client_name": name, **({"allow_changes": True} if changes else {})}
        response = self._send("POST", "/api/v1/auth/device", body=body)
        if changes and response.status_code == 422:
            msg = "this server is too old for --allow-changes; make such changes in the web app"
            raise AgentError(msg, status=422)
        if response.status_code == 404:
            msg = "this server is too old to sign in a terminal; use --key with a project's key"
            raise AgentError(msg, status=404)
        return _read(Codes, response)

    def wait(self, codes: Codes) -> Issued:
        """Ask until the person decided.

        Raises:
            AgentError: They said no, the code got too old, or the server is out of reach.
        """
        step = float(min(max(codes.interval, _SHORTEST), _LONGEST))
        end = time.monotonic() + codes.expires_in
        away = 0
        while time.monotonic() < end:
            self._sleep(step)
            try:
                response = self._send(
                    "POST", "/api/v1/auth/device/token", body={"device_code": codes.device_code}
                )
            except AgentError:
                away += 1
                if away >= _AWAY:
                    raise
                continue
            away = 0
            if response.status_code == 429:  # it asked too often: slow down, as RFC 8628 says
                step = min(step + 5, _LONGEST)
                continue
            if response.status_code == 202 or response.status_code >= 500:
                continue
            if response.status_code == 403:
                msg = "the sign-in was refused in the browser"
                raise AgentError(msg, status=403)
            if response.status_code == 410:
                break
            return _read(Issued, response)
        msg = "nobody typed the code in time; run stackweight login again"
        raise AgentError(msg, status=410)

    def owner(self, key: str) -> KeyOwner:
        """Return whose a key is.

        Raises:
            AgentError: The server does not accept it, or cannot be reached.
        """
        response = self._send("GET", "/api/v1/agent/whoami", key=key)
        if response.status_code == 401:
            msg = "the server doesn't accept this key; it may be wrong, expired or disconnected"
            raise AgentError(msg, status=401)
        return _read(KeyOwner, response)

    def end(self, key: str, key_id: str) -> None:
        """End a person's own key on the server.

        Raises:
            AgentError: It could not be ended.
        """
        response = self._send("DELETE", f"/api/v1/auth/agent-keys/{key_id}", key=key)
        # 401 is a key that has ended already.
        if response.status_code not in (204, 401, 404):
            msg = f"the server answered {response.status_code}"
            raise AgentError(msg, status=response.status_code)


def _read[M: BaseModel](kind: type[M], response: httpx.Response) -> M:
    if response.is_success:
        try:
            return kind.model_validate_json(response.content)
        except ValidationError:
            msg = f"the server's answer was not understood (HTTP {response.status_code})"
            raise AgentError(msg, status=response.status_code) from None
    if 300 <= response.status_code < 400:
        msg = "the server answered with a redirect; check the address"
    elif response.status_code == 429:
        msg = "too many tries from here; wait a few minutes"
    else:
        msg = f"the server answered {response.status_code}; is this a Stackweight server?"
    raise AgentError(msg, status=response.status_code)
