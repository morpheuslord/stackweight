"""Organisations, members, teams and invitations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import (
    Invite,
    Organisation,
    OrgMember,
    Team,
    TeamMember,
    User,
)
from stackweight_server.rbac.permissions import OrgRole


class OrgRepository:
    """Reads and writes organisations and their members."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, org_id: uuid.UUID) -> Organisation | None:
        """Return the organisation with this id."""
        return await self.session.get(Organisation, org_id)

    async def get_by_slug(self, slug: str) -> Organisation | None:
        """Return the organisation with this slug."""
        result = await self.session.execute(select(Organisation).where(Organisation.slug == slug))
        return result.scalar_one_or_none()

    async def add(
        self, name: str, slug: str, settings: dict[str, Any] | None = None
    ) -> Organisation:
        """Create an organisation."""
        org = Organisation(name=name, slug=slug, settings=dict(settings or {}))
        self.session.add(org)
        await self.session.flush()
        return org

    async def delete(self, org_id: uuid.UUID) -> None:
        """Delete an organisation and, through cascades, everything in it."""
        await self.session.execute(
            delete(Organisation)
            .execution_options(synchronize_session="fetch")
            .where(Organisation.id == org_id)
        )

    async def list_members_with_users(self, org_id: uuid.UUID) -> list[tuple[OrgMember, User]]:
        """Return an organisation's members with their user rows, by email."""
        result = await self.session.execute(
            select(OrgMember, User)
            .join(User, User.id == OrgMember.user_id)
            .where(OrgMember.org_id == org_id)
            .order_by(User.email)
        )
        return [(member, user) for member, user in result.all()]

    async def get_member(self, org_id: uuid.UUID, user_id: uuid.UUID) -> OrgMember | None:
        """Return a user's membership of an organisation."""
        result = await self.session.execute(
            select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user_id)
        )
        return result.scalar_one_or_none()

    async def add_member(self, org_id: uuid.UUID, user_id: uuid.UUID, role: OrgRole) -> OrgMember:
        """Add a user to an organisation with a role."""
        member = OrgMember(org_id=org_id, user_id=user_id, role=role)
        self.session.add(member)
        await self.session.flush()
        return member

    async def remove_member(self, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Remove a user from an organisation."""
        await self.session.execute(
            delete(OrgMember)
            .execution_options(synchronize_session="fetch")
            .where(OrgMember.org_id == org_id, OrgMember.user_id == user_id)
        )

    async def list_members(self, org_id: uuid.UUID) -> list[OrgMember]:
        """Return the members of an organisation, oldest first."""
        result = await self.session.execute(
            select(OrgMember).where(OrgMember.org_id == org_id).order_by(OrgMember.id)
        )
        return list(result.scalars())

    async def count_owners(self, org_id: uuid.UUID) -> int:
        """Return how many owners an organisation has."""
        result = await self.session.execute(
            select(func.count())
            .select_from(OrgMember)
            .where(OrgMember.org_id == org_id, OrgMember.role == OrgRole.OWNER)
        )
        return int(result.scalar_one())

    async def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Organisation, OrgRole]]:
        """Return the organisations a user belongs to, with their role, by name."""
        result = await self.session.execute(
            select(Organisation, OrgMember.role)
            .join(OrgMember, OrgMember.org_id == Organisation.id)
            .where(OrgMember.user_id == user_id)
            .order_by(Organisation.name)
        )
        return [(org, role) for org, role in result.all()]

    async def any_requires_mfa(self, user_id: uuid.UUID) -> bool:
        """Return whether an organisation the user belongs to requires a second factor."""
        result = await self.session.execute(
            select(func.count())
            .select_from(OrgMember)
            .join(Organisation, Organisation.id == OrgMember.org_id)
            .where(
                OrgMember.user_id == user_id,
                Organisation.settings["require_mfa"].as_boolean().is_(True),
            )
        )
        return int(result.scalar_one()) > 0

    async def list_allowing_sso_signup(self) -> list[Organisation]:
        """Return the organisations whose setting lets single sign-on create accounts."""
        result = await self.session.execute(
            select(Organisation)
            .where(Organisation.settings["allow_sso_signup"].as_boolean().is_(True))
            .order_by(Organisation.id)
        )
        return list(result.scalars())


class TeamRepository:
    """Reads and writes teams and their members."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def get(self, team_id: uuid.UUID) -> Team | None:
        """Return the team with this id."""
        return await self.session.get(Team, team_id)

    async def add(self, org_id: uuid.UUID, name: str) -> Team:
        """Create a team in an organisation."""
        team = Team(org_id=org_id, name=name)
        self.session.add(team)
        await self.session.flush()
        return team

    async def list_for_org(self, org_id: uuid.UUID) -> list[Team]:
        """Return an organisation's teams by name."""
        result = await self.session.execute(
            select(Team).where(Team.org_id == org_id).order_by(Team.name)
        )
        return list(result.scalars())

    async def add_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamMember:
        """Add a user to a team."""
        member = TeamMember(team_id=team_id, user_id=user_id)
        self.session.add(member)
        await self.session.flush()
        return member

    async def remove_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Remove a user from a team."""
        await self.session.execute(
            delete(TeamMember)
            .execution_options(synchronize_session="fetch")
            .where(TeamMember.team_id == team_id, TeamMember.user_id == user_id)
        )

    async def delete(self, team_id: uuid.UUID) -> None:
        """Delete a team and its memberships."""
        await self.session.execute(
            delete(Team).execution_options(synchronize_session="fetch").where(Team.id == team_id)
        )

    async def remove_user_from_org_teams(self, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
        """Remove a user from every team of one organisation."""
        await self.session.execute(
            delete(TeamMember)
            .execution_options(synchronize_session="fetch")
            .where(
                TeamMember.user_id == user_id,
                TeamMember.team_id.in_(select(Team.id).where(Team.org_id == org_id)),
            )
        )

    async def member_ids_by_team(self, org_id: uuid.UUID) -> dict[uuid.UUID, list[uuid.UUID]]:
        """Return the user ids of every team in an organisation, keyed by team id."""
        result = await self.session.execute(
            select(TeamMember.team_id, TeamMember.user_id)
            .join(Team, Team.id == TeamMember.team_id)
            .where(Team.org_id == org_id)
            .order_by(TeamMember.id)
        )
        members: dict[uuid.UUID, list[uuid.UUID]] = {}
        for team_id, user_id in result.all():
            members.setdefault(team_id, []).append(user_id)
        return members

    async def list_member_ids(self, team_id: uuid.UUID) -> list[uuid.UUID]:
        """Return the user ids in a team, oldest membership first."""
        result = await self.session.execute(
            select(TeamMember.user_id).where(TeamMember.team_id == team_id).order_by(TeamMember.id)
        )
        return list(result.scalars())

    async def team_ids_for_user(self, user_id: uuid.UUID, org_id: uuid.UUID) -> set[uuid.UUID]:
        """Return the ids of a user's teams in one organisation."""
        result = await self.session.execute(
            select(Team.id)
            .join(TeamMember, TeamMember.team_id == Team.id)
            .where(TeamMember.user_id == user_id, Team.org_id == org_id)
        )
        return set(result.scalars())


class InviteRepository:
    """Reads and writes invitations."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def add(
        self,
        org_id: uuid.UUID,
        email: str,
        role: OrgRole,
        token_hash: str,
        expires_at: datetime,
        created_by: uuid.UUID | None,
    ) -> Invite:
        """Create an invitation. Only the hash of its token is stored."""
        invite = Invite(
            org_id=org_id,
            email=email,
            role=role,
            token_hash=token_hash,
            expires_at=expires_at,
            created_by=created_by,
        )
        self.session.add(invite)
        await self.session.flush()
        return invite

    async def get(self, invite_id: uuid.UUID) -> Invite | None:
        """Return the invitation with this id."""
        return await self.session.get(Invite, invite_id)

    async def get_by_token_hash(self, token_hash: str) -> Invite | None:
        """Return the invitation whose token hashes to ``token_hash``."""
        result = await self.session.execute(select(Invite).where(Invite.token_hash == token_hash))
        return result.scalar_one_or_none()

    async def list_pending(self, org_id: uuid.UUID) -> list[Invite]:
        """Return invitations not yet accepted, oldest first."""
        result = await self.session.execute(
            select(Invite)
            .where(Invite.org_id == org_id, Invite.accepted_at.is_(None))
            .order_by(Invite.id)
        )
        return list(result.scalars())

    async def mark_accepted(self, invite_id: uuid.UUID) -> bool:
        """Mark an invitation accepted; return ``False`` when it already was."""
        result = await self.session.execute(
            update(Invite)
            .execution_options(synchronize_session="fetch")
            .where(Invite.id == invite_id, Invite.accepted_at.is_(None))
            .values(accepted_at=func.now())
            .returning(Invite.id)
        )
        return result.scalar_one_or_none() is not None

    async def delete(self, invite_id: uuid.UUID) -> None:
        """Delete an invitation."""
        await self.session.execute(
            delete(Invite)
            .execution_options(synchronize_session="fetch")
            .where(Invite.id == invite_id)
        )
