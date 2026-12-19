"""Teams and their members."""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError

from stackweight_server.db.models import Team
from stackweight_server.problems import ConflictProblem, NotFoundProblem, UnprocessableProblem
from stackweight_server.rbac.permissions import Permission, SubjectType
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import GrantRepository
from stackweight_server.services.context import ServiceContext

_TAKEN = "A team with that name already exists."


class TeamService:
    """Team endpoints.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and its repositories."""
        self.ctx = ctx
        self.teams = TeamRepository(ctx.db)

    async def list_for_org(self, org_id: uuid.UUID) -> list[tuple[Team, list[uuid.UUID]]]:
        """Return an organisation's teams with their member ids."""
        await self._require(org_id, Permission.ORG_READ)
        members = await self.teams.member_ids_by_team(org_id)
        return [(t, members.get(t.id, [])) for t in await self.teams.list_for_org(org_id)]

    async def create(self, org_id: uuid.UUID, name: str) -> Team:
        """Create a team."""
        await self._require(org_id, Permission.ORG_TEAMS_MANAGE)
        if any(t.name == name for t in await self.teams.list_for_org(org_id)):
            raise ConflictProblem(_TAKEN)
        team = await self.teams.add(org_id, name)
        await self.ctx.audit("team.created", "team", team.id, org_id=org_id, data={"name": name})
        await self._commit()
        return team

    async def rename(self, team_id: uuid.UUID, name: str) -> Team:
        """Rename a team."""
        team = await self._team(team_id, Permission.ORG_TEAMS_MANAGE)
        if team.name != name:
            if any(t.name == name for t in await self.teams.list_for_org(team.org_id)):
                raise ConflictProblem(_TAKEN)
            team.name = name
        await self.ctx.audit(
            "team.updated", "team", team.id, org_id=team.org_id, data={"name": name}
        )
        await self._commit()
        return team

    async def delete(self, team_id: uuid.UUID) -> None:
        """Delete a team and the project grants made to it."""
        team = await self._team(team_id, Permission.ORG_TEAMS_MANAGE)
        await GrantRepository(self.ctx.db).delete_for_subject(SubjectType.TEAM, team.id)
        await self.teams.delete(team.id)
        await self.ctx.audit(
            "team.deleted", "team", team.id, org_id=team.org_id, data={"name": team.name}
        )
        await self.ctx.commit()

    async def add_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> Team:
        """Add an organisation member to a team. Adding a current member changes nothing.

        Raises:
            UnprocessableProblem: The user is not a member of the team's organisation.
        """
        team = await self._team(team_id, Permission.ORG_TEAMS_MANAGE)
        if await OrgRepository(self.ctx.db).get_member(team.org_id, user_id) is None:
            raise UnprocessableProblem(
                "Only members of the organisation can join its teams.",
                extra={"code": "not_an_org_member"},
            )
        if user_id not in await self.teams.list_member_ids(team.id):
            await self.teams.add_member(team.id, user_id)
            await self.ctx.audit(
                "team.member.added",
                "team",
                team.id,
                org_id=team.org_id,
                data={"user_id": str(user_id)},
            )
            await self._commit()
        return team

    async def remove_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Remove a user from a team."""
        team = await self._team(team_id, Permission.ORG_TEAMS_MANAGE)
        if user_id not in await self.teams.list_member_ids(team.id):
            raise NotFoundProblem("That person is not in this team.")
        await self.teams.remove_member(team.id, user_id)
        await self.ctx.audit(
            "team.member.removed",
            "team",
            team.id,
            org_id=team.org_id,
            data={"user_id": str(user_id)},
        )
        await self.ctx.commit()

    async def member_ids(self, team: Team) -> list[uuid.UUID]:
        """Return the user ids in a team."""
        return await self.teams.list_member_ids(team.id)

    async def _require(self, org_id: uuid.UUID, permission: Permission) -> None:
        await self.ctx.authorizer.require_org(self.ctx.principal, org_id, permission)

    async def _team(self, team_id: uuid.UUID, permission: Permission) -> Team:
        team = await self.teams.get(team_id)
        if team is None:
            raise NotFoundProblem("The team does not exist or you cannot see it.")
        await self._require(team.org_id, permission)
        return team

    async def _commit(self) -> None:
        try:
            await self.ctx.commit()
        except IntegrityError as exc:
            await self.ctx.db.rollback()
            raise ConflictProblem(_TAKEN) from exc
