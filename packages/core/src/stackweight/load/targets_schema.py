"""How a definition names resources: an address, a pattern, or a selector by type and tags."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["GroupDef", "SelectorDef", "Target"]


class SelectorDef(BaseModel):
    """A target chosen by resource type and tag values.

    A selector matches the resources the stack declares, never the nodes Stackweight derives
    from them, so the same selector fits a Terraform and an Ansible version of a stack.
    ``derived`` names a kind of derived node instead (``standby`` for a Multi-AZ standby,
    ``node`` for a load balancer's zone nodes): the selector then matches those nodes of the
    resources it would match.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str = Field(min_length=1)
    tags: dict[str, str] = Field(default_factory=dict)
    derived: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{0,62}$")


class GroupDef(SelectorDef):
    """Resources named one by one, which the load model makes and no definition holds.

    ``type`` is that of the first.
    """

    addresses: tuple[str, ...] = ()


type Target = str | SelectorDef
