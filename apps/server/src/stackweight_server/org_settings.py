"""Organisation settings stored in ``organisations.settings``."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OrgSettings(BaseModel):
    """Settings one organisation controls.

    Attributes:
        members_can_create_projects: Members (not only owners and admins) may create projects.
        require_mfa: Members must enrol a TOTP second factor before using the organisation.
        allow_sso_signup: A person who signs in through single sign-on with no account gets
            one and joins this organisation as a member.
        display_currency: Currency code for displayed amounts (stored amounts stay in USD).
        fx_rate: Units of ``display_currency`` per US dollar, set by an admin.
        fx_date: The date the rate was taken.
        ai_explanations: Members may ask the instance's AI provider to explain results.
            Off until an organisation admin turns it on, even when the instance has a
            provider set up.
    """

    model_config = ConfigDict(extra="forbid")

    members_can_create_projects: bool = False
    require_mfa: bool = False
    allow_sso_signup: bool = False
    display_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    fx_rate: Decimal | None = Field(default=None, gt=0)
    fx_date: date | None = None
    ai_explanations: bool = False

    @classmethod
    def of(cls, raw: dict[str, Any] | None) -> OrgSettings:
        """Read stored settings, ignoring keys this version does not know."""
        known = {k: v for k, v in (raw or {}).items() if k in cls.model_fields}
        return cls.model_validate(known)
