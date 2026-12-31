"""The sign-ins that projects have, as rows."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from typing import Final

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.security.sign_in import SignInDetails
from stackweight_server.db.models import CloudSignIn

_DETAILS: Final[TypeAdapter[SignInDetails]] = TypeAdapter(SignInDetails)


def details_of(row: CloudSignIn) -> SignInDetails:
    """Return a kept sign-in without its secret."""
    return _DETAILS.validate_python(row.details)


async def signed_in(db: AsyncSession, project_id: uuid.UUID, environment: str) -> list[CloudSignIn]:
    """Return the sign-ins that a project has for an environment."""
    rows = await db.scalars(
        select(CloudSignIn)
        .where(CloudSignIn.project_id == project_id, CloudSignIn.environment == environment)
        .order_by(CloudSignIn.cloud)
    )
    return list(rows)


def accounts_of(rows: Iterable[CloudSignIn], clouds: Sequence[str]) -> set[str]:
    """Return the accounts that a scan reads with the project's own sign-ins."""
    return {details_of(r).account for r in rows if r.cloud in clouds}
