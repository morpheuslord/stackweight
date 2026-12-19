"""Who is making a request."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Principal(BaseModel):
    """The authenticated caller: a signed-in user or an agent key.

    Attributes:
        kind: ``user`` or ``agent_key``.
        user_id: The user, for ``user`` principals.
        agent_key_id: The key, for ``agent_key`` principals.
        agent_project_id: The one project an agent key may submit to.
        is_superadmin: Whether the user holds instance administration.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["user", "agent_key"]
    user_id: uuid.UUID | None = None
    agent_key_id: uuid.UUID | None = None
    agent_project_id: uuid.UUID | None = None
    is_superadmin: bool = False

    @classmethod
    def for_user(cls, user_id: uuid.UUID, *, is_superadmin: bool) -> Principal:
        """Return the principal of a signed-in user."""
        return cls(kind="user", user_id=user_id, is_superadmin=is_superadmin)

    @classmethod
    def for_agent_key(cls, key_id: uuid.UUID, project_id: uuid.UUID) -> Principal:
        """Return the principal of an agent key."""
        return cls(kind="agent_key", agent_key_id=key_id, agent_project_id=project_id)

    @property
    def actor_id(self) -> uuid.UUID | None:
        """The id recorded as the actor in audit events."""
        return self.user_id if self.kind == "user" else self.agent_key_id
