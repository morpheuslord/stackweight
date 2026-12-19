"""Teams and their members."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Response
from pydantic import BaseModel

from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import Name, StrictModel
from stackweight_server.db.models import Team
from stackweight_server.services.teams import TeamService

router = APIRouter(tags=["teams"])


class TeamIn(StrictModel):
    """A team's name."""

    name: Name


class TeamOut(BaseModel):
    """A team and the ids of its members."""

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    member_ids: list[uuid.UUID]
    created_at: datetime

    @classmethod
    def of(cls, team: Team, member_ids: list[uuid.UUID]) -> TeamOut:
        """Build from a row and its member ids."""
        return cls(
            id=team.id,
            org_id=team.org_id,
            name=team.name,
            member_ids=member_ids,
            created_at=team.created_at,
        )


@router.get("/orgs/{org_id}/teams", summary="List teams")
async def list_teams(org_id: uuid.UUID, ctx: Context) -> list[TeamOut]:
    """Return the organisation's teams."""
    return [TeamOut.of(t, ids) for t, ids in await TeamService(ctx).list_for_org(org_id)]


@router.post("/orgs/{org_id}/teams", status_code=201, summary="Create a team")
async def create_team(org_id: uuid.UUID, body: TeamIn, ctx: Context) -> TeamOut:
    """Create a team."""
    return TeamOut.of(await TeamService(ctx).create(org_id, body.name), [])


@router.patch("/teams/{team_id}", summary="Rename a team")
async def rename_team(team_id: uuid.UUID, body: TeamIn, ctx: Context) -> TeamOut:
    """Rename a team."""
    service = TeamService(ctx)
    team = await service.rename(team_id, body.name)
    return TeamOut.of(team, await service.member_ids(team))


@router.delete("/teams/{team_id}", status_code=204, summary="Delete a team")
async def delete_team(team_id: uuid.UUID, ctx: Context) -> Response:
    """Delete a team and the project grants made to it."""
    await TeamService(ctx).delete(team_id)
    return Response(status_code=204)


@router.put("/teams/{team_id}/members/{user_id}", summary="Add a team member")
async def add_team_member(team_id: uuid.UUID, user_id: uuid.UUID, ctx: Context) -> TeamOut:
    """Add an organisation member to the team. Repeating the call changes nothing."""
    service = TeamService(ctx)
    team = await service.add_member(team_id, user_id)
    return TeamOut.of(team, await service.member_ids(team))


@router.delete(
    "/teams/{team_id}/members/{user_id}", status_code=204, summary="Remove a team member"
)
async def remove_team_member(team_id: uuid.UUID, user_id: uuid.UUID, ctx: Context) -> Response:
    """Remove a user from the team."""
    await TeamService(ctx).remove_member(team_id, user_id)
    return Response(status_code=204)
