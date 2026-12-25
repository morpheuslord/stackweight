"""Who is making a request."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stackweight_server.rbac.permissions import AgentKeyScope


class Principal(BaseModel):
    """The authenticated caller: a signed-in user or an agent key.

    Attributes:
        kind: ``user`` or ``agent_key``.
        user_id: The user, for ``user`` principals.
        agent_key_id: The key, for ``agent_key`` principals.
        agent_project_id: The one project an agent key may act on; ``None`` for a personal key.
        on_behalf_of: The person a personal key acts for. It is not ``user_id``, so what needs a
            signed-in user stays closed to keys.
        agent_scopes: The key's scopes (:class:`AgentKeyScope` values), sorted.
        is_superadmin: Whether the user holds instance administration.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["user", "agent_key"]
    user_id: uuid.UUID | None = None
    agent_key_id: uuid.UUID | None = None
    agent_project_id: uuid.UUID | None = None
    on_behalf_of: uuid.UUID | None = None
    agent_scopes: tuple[str, ...] = ()
    is_superadmin: bool = False

    @classmethod
    def for_user(cls, user_id: uuid.UUID, *, is_superadmin: bool) -> Principal:
        """Return the principal of a signed-in user."""
        return cls(kind="user", user_id=user_id, is_superadmin=is_superadmin)

    @classmethod
    def for_agent_key(
        cls,
        key_id: uuid.UUID,
        project_id: uuid.UUID | None,
        scopes: Iterable[str] = (AgentKeyScope.SCAN_SUBMIT.value,),
        *,
        on_behalf_of: uuid.UUID | None = None,
    ) -> Principal:
        """Return the principal of an agent key with its scopes (sending scans by default).

        A project key names its project, a personal key the person it acts for.
        """
        return cls(
            kind="agent_key",
            agent_key_id=key_id,
            agent_project_id=project_id,
            on_behalf_of=on_behalf_of,
            agent_scopes=tuple(sorted(set(scopes))),
        )

    @property
    def person_id(self) -> uuid.UUID | None:
        """The person behind the caller: the user, or whom a personal key acts for."""
        return self.user_id or self.on_behalf_of

    @property
    def actor_id(self) -> uuid.UUID | None:
        """The id recorded as the actor in audit events."""
        return self.user_id if self.kind == "user" else self.agent_key_id
