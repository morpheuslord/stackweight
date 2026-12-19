from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.rbac.permissions import OrgRole, ProjectRole, SubjectType
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import (
    AgentKeyRepository,
    GrantRepository,
    GrantSpec,
    ProjectRepository,
)
from stackweight_server.repositories.users import UserRepository


async def test_projects_visible_through_team_grant(db: AsyncSession) -> None:
    users, orgs, teams = UserRepository(db), OrgRepository(db), TeamRepository(db)
    projects, grants = ProjectRepository(db), GrantRepository(db)
    ada = await users.add("ada@example.com")
    org = await orgs.add("Acme", "acme")
    await orgs.add_member(org.id, ada.id, OrgRole.MEMBER)
    team = await teams.add(org.id, "ops")
    await teams.add_member(team.id, ada.id)
    via_team = await projects.add(org.id, "Billing", "billing")
    direct = await projects.add(org.id, "Api", "api")
    hidden = await projects.add(org.id, "Hidden", "hidden")
    await grants.replace(via_team.id, [GrantSpec(SubjectType.TEAM, team.id, ProjectRole.VIEWER)])
    await grants.replace(direct.id, [GrantSpec(SubjectType.USER, ada.id, ProjectRole.EDITOR)])
    await db.commit()
    visible = await projects.list_granted_to_user(org.id, ada.id)
    assert [p.slug for p in visible] == ["api", "billing"]
    assert hidden not in visible
    assert [p.slug for p in await projects.list_for_org(org.id)] == ["api", "billing", "hidden"]
    assert await projects.get_by_slug(org.id, "api") == direct


async def test_roles_for_user_union_of_direct_and_teams(db: AsyncSession) -> None:
    users, orgs, teams = UserRepository(db), OrgRepository(db), TeamRepository(db)
    projects, grants = ProjectRepository(db), GrantRepository(db)
    ada = await users.add("ada@example.com")
    org = await orgs.add("Acme", "acme")
    t1, t2 = await teams.add(org.id, "a"), await teams.add(org.id, "b")
    await teams.add_member(t1.id, ada.id)
    await teams.add_member(t2.id, ada.id)
    project = await projects.add(org.id, "Api", "api")
    await grants.replace(
        project.id,
        [
            GrantSpec(SubjectType.USER, ada.id, ProjectRole.VIEWER),
            GrantSpec(SubjectType.TEAM, t1.id, ProjectRole.EDITOR),
            GrantSpec(SubjectType.TEAM, t2.id, ProjectRole.MAINTAINER),
        ],
    )
    await db.commit()
    assert await grants.roles_for_user(project.id, ada.id) == {
        ProjectRole.VIEWER,
        ProjectRole.EDITOR,
        ProjectRole.MAINTAINER,
    }
    listed = await grants.list_for_project(project.id)
    assert len(listed) == 3
    await grants.delete(listed[0].id)
    assert len(await grants.list_for_project(project.id)) == 2


async def test_grants_replace_is_idempotent(db: AsyncSession) -> None:
    users, orgs = UserRepository(db), OrgRepository(db)
    projects, grants = ProjectRepository(db), GrantRepository(db)
    ada = await users.add("ada@example.com")
    org = await orgs.add("Acme", "acme")
    project = await projects.add(org.id, "Api", "api")
    spec = [GrantSpec(SubjectType.USER, ada.id, ProjectRole.EDITOR)]
    await grants.replace(project.id, spec)
    first = await grants.list_for_project(project.id)
    await grants.replace(project.id, spec)
    second = await grants.list_for_project(project.id)
    assert [g.id for g in first] == [g.id for g in second]
    await grants.replace(project.id, [])
    assert await grants.list_for_project(project.id) == []


async def test_agent_key_lookup_by_prefix(db: AsyncSession) -> None:
    orgs, projects, keys = OrgRepository(db), ProjectRepository(db), AgentKeyRepository(db)
    org = await orgs.add("Acme", "acme")
    project = await projects.add(org.id, "Api", "api")
    key = await keys.add(
        project.id, "ci", "swk_abc_ABCDEFGH", "e" * 64, datetime.now(UTC) + timedelta(days=90), None
    )
    await db.commit()
    assert await keys.get_by_prefix("swk_abc_ABCDEFGH") == key
    assert await keys.get(key.id) == key
    assert [k.id for k in await keys.list_for_project(project.id)] == [key.id]
    assert await keys.get_by_prefix("swk_abc_XXXXXXXX") is None
