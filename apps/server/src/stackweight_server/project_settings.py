"""Project settings stored in ``projects.settings``."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Provider = Literal["aws", "azure", "gcp"]
Percent = Annotated[Decimal, Field(ge=0, le=100)]


class Commitment(BaseModel):
    """Savings plan or reserved capacity coverage for one provider.

    Attributes:
        provider: Cloud provider.
        kind: ``savings_plan`` or ``reserved``.
        coverage_percent: Share of eligible usage the commitment covers.
        term_years: Commitment term.
    """

    model_config = ConfigDict(extra="forbid")

    provider: Provider
    kind: Literal["savings_plan", "reserved"]
    coverage_percent: Percent
    term_years: Literal[1, 3]


class ProjectSettings(BaseModel):
    """Settings one project controls.

    Attributes:
        retain_uploads: Keep uploaded archives after parsing (deleted by default).
        discounts: Discount percentage per provider, shown as an adjustment in estimates.
        commitments: Commitment coverage, shown as an adjustment in estimates.
        default_definition_set_id: Definition set used for new scenarios.
    """

    model_config = ConfigDict(extra="forbid")

    retain_uploads: bool = False
    discounts: dict[Provider, Percent] = Field(default_factory=dict)
    commitments: list[Commitment] = Field(default_factory=list, max_length=20)
    default_definition_set_id: uuid.UUID | None = None

    @classmethod
    def of(cls, raw: dict[str, Any] | None) -> ProjectSettings:
        """Read stored settings, ignoring keys this version does not know."""
        known = {k: v for k, v in (raw or {}).items() if k in cls.model_fields}
        return cls.model_validate(known)
