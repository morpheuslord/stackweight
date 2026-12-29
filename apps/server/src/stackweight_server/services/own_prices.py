"""Prices people entered for a project: who may change them, and the library's view of all.

They are a setting of the project (``own_prices`` in ``projects.settings``), so a price pull
never touches them. Each change is audited and has the newest scans worked out again, as for any
setting that changes an estimate.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from stackweight_server.db.models import Organisation, Project, User
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.project_settings import MAX_OWN_PRICES, KeptPrice, ProjectSettings
from stackweight_server.rbac.permissions import Permission
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.projects import ProjectService

__all__ = ["LibraryOwnPriceOut", "OwnPriceIn", "OwnPriceOut", "OwnPriceService"]


class OwnPriceIn(BaseModel):
    """A price as a person enters it; see :class:`~stackweight.estimate.own_prices.OwnPrice`."""

    type: str
    component: str | None = None
    region: str | None = None
    amount: Decimal
    unit: str
    per: Decimal = Decimal(1)
    currency: str = "USD"
    usd_rate: Decimal | None = None
    note: str
    replaces: bool = False


class OwnPriceOut(OwnPriceIn):
    """A price a person entered, with who and when."""

    id: uuid.UUID
    entered_by: str | None
    entered_on: date | None


class LibraryOwnPriceOut(OwnPriceOut):
    """A price someone entered, with the project it is for."""

    project_id: uuid.UUID
    project_name: str
    organisation: str


class OwnPriceService:
    """The own prices of projects. Every method checks permissions first.

    Args:
        ctx: The caller, database session and authoriser.
        library: Act as an instance administrator in the price library, on any project.
    """

    def __init__(self, ctx: ServiceContext, *, library: bool = False) -> None:
        """Keep the context."""
        self.ctx = ctx
        self.library = library

    async def list_for_project(self, project_id: uuid.UUID) -> list[OwnPriceOut]:
        """Return a project's own prices, to anyone who reads the project."""
        project = await ProjectService(self.ctx).require(project_id, Permission.PROJECT_READ)
        return [_out(price) for price in ProjectSettings.of(project.settings).own_prices]

    async def list_all(self) -> list[LibraryOwnPriceOut]:
        """Return the own prices of every project, to instance administrators."""
        self._require_admin()
        rows = await self.ctx.db.execute(
            select(Project, Organisation.name)
            .join(Organisation, Organisation.id == Project.org_id)
            .where(func.jsonb_array_length(Project.settings["own_prices"]) > 0)
            .order_by(Organisation.name, Project.name)
        )
        return [
            LibraryOwnPriceOut(
                **_out(price).model_dump(),
                project_id=project.id,
                project_name=project.name,
                organisation=organisation,
            )
            for project, organisation in rows
            for price in ProjectSettings.of(project.settings).own_prices
        ]

    async def add(self, project_id: uuid.UUID, body: OwnPriceIn) -> OwnPriceOut:
        """Add a price to a project."""
        project, prices = await self._locked(project_id)
        if len(prices) >= MAX_OWN_PRICES:
            raise UnprocessableProblem(f"A project holds {MAX_OWN_PRICES} own prices at most.")
        price = await self._entered(uuid.uuid4(), body)
        await self._keep(project, [*prices, price], "added", price)
        return _out(price)

    async def change(
        self, project_id: uuid.UUID, price_id: uuid.UUID, body: OwnPriceIn
    ) -> OwnPriceOut:
        """Change a price; it is then the changer's, of today."""
        project, prices = await self._locked(project_id)
        _find(prices, price_id)
        price = await self._entered(price_id, body)
        kept = [price if p.id == price_id else p for p in prices]
        await self._keep(project, kept, "changed", price)
        return _out(price)

    async def remove(self, project_id: uuid.UUID, price_id: uuid.UUID) -> None:
        """Remove a price; the next estimate goes back to the price list."""
        project, prices = await self._locked(project_id)
        gone = _find(prices, price_id)
        await self._keep(project, [p for p in prices if p.id != price_id], "removed", gone)

    def _require_admin(self) -> None:
        self.ctx.require_user()
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_PRICING_REFRESH
        )

    async def _locked(self, project_id: uuid.UUID) -> tuple[Project, list[KeptPrice]]:
        """Return a project the caller may change, held until the commit, and its prices."""
        self.ctx.require_user()
        if self.library:
            self._require_admin()
            project = await self.ctx.db.get(Project, project_id)
            if project is None:
                raise NotFoundProblem("The project does not exist.")
        else:
            project = await ProjectService(self.ctx).require(
                project_id, Permission.PROJECT_SETTINGS_UPDATE
            )
        await self.ctx.db.refresh(project, with_for_update=True)
        return project, ProjectSettings.of(project.settings).own_prices

    async def _entered(self, price_id: uuid.UUID, body: OwnPriceIn) -> KeptPrice:
        person = await self.ctx.db.get(User, self.ctx.user_id)
        given: dict[str, Any] = body.model_dump()
        given["entered_by"] = (person.display_name or person.email) if person else None
        try:
            return KeptPrice(id=price_id, entered_on=datetime.now(UTC).date(), **given)
        except ValidationError as exc:
            errors = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
            raise UnprocessableProblem(
                exc.errors()[0]["msg"].removeprefix("Value error, "), extra={"errors": errors}
            ) from exc

    async def _keep(
        self, project: Project, prices: list[KeptPrice], change: str, price: KeptPrice
    ) -> None:
        if [p.applies_to for p in prices].count(price.applies_to) > 1:
            raise ConflictProblem(
                "There is an own price for this already. Change that one.",
                extra={"code": "own_price_exists"},
            )
        settings = ProjectSettings.of(project.settings)
        project.settings = settings.model_copy(update={"own_prices": prices}).model_dump(
            mode="json"
        )
        await self.ctx.audit(
            f"project.own_price.{change}",
            "project",
            project.id,
            org_id=project.org_id,
            data={
                "type": price.type,
                "component": price.component,
                "region": price.region,
                "amount": str(price.amount),
                "currency": price.currency,
                "unit": price.unit,
                "replaces": price.replaces,
            },
        )
        await self.ctx.commit()
        await asyncio.to_thread(self.ctx.services.jobs.refresh_project, project.id)


def _find(prices: list[KeptPrice], price_id: uuid.UUID) -> KeptPrice:
    found = next((price for price in prices if price.id == price_id), None)
    if found is None:
        raise NotFoundProblem("This own price does not exist.")
    return found


def _out(price: KeptPrice) -> OwnPriceOut:
    return OwnPriceOut.model_validate(price.model_dump())
