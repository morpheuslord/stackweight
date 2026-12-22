import uuid

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.principal import Principal
from stackweight_server.problems import ForbiddenProblem, NotFoundProblem
from stackweight_server.rbac.authorizer import Authorizer
from stackweight_server.rbac.permissions import (
    AgentKeyScope,
    OrgRole,
    Permission,
    ProjectRole,
    SubjectType,
)
from stackweight_server.rbac.policy import PROJECT_ROLE_PERMISSIONS, SUPERADMIN_PERMISSIONS
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository
from stackweight_server.repositories.users import UserRepository


async def _world(db: AsyncSession, settings: dict[str, object] | None = None):  # type: ignore[no-untyped-def]
    users, orgs = UserRepository(db), OrgRepository(db)
    org = await orgs.add("Acme", "acme", settings or {})
    project = await ProjectRepository(db).add(org.id, "Api", "api")
    people = {}
    for name in ("owner", "admin", "member", "outsider"):
        people[name] = await users.add(f"{name}@example.com")
    await orgs.add_member(org.id, people["owner"].id, OrgRole.OWNER)
    await orgs.add_member(org.id, people["admin"].id, OrgRole.ADMIN)
    await orgs.add_member(org.id, people["member"].id, OrgRole.MEMBER)
    await db.commit()
    return org, project, people


def _p(user) -> Principal:  # type: ignore[no-untyped-def]
    return Principal.for_user(user.id, is_superadmin=user.is_superadmin)


async def test_org_roles_reach_every_project(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    auth = Authorizer(db)
    owner_perms = await auth.project_permissions(_p(people["owner"]), project.id)
    assert owner_perms == PROJECT_ROLE_PERMISSIONS[ProjectRole.MAINTAINER]
    assert await auth.project_permissions(_p(people["admin"]), project.id) == owner_perms
    assert await auth.project_permissions(_p(people["member"]), project.id) == frozenset()
    assert Permission.ORG_DELETE in await auth.org_permissions(_p(people["owner"]), org.id)
    assert Permission.ORG_DELETE not in await auth.org_permissions(_p(people["admin"]), org.id)
    assert await auth.org_permissions(_p(people["member"]), org.id) == {Permission.ORG_READ}
    assert await auth.org_permissions(_p(people["outsider"]), org.id) == frozenset()


async def test_team_grant_reaches_member(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    team = await TeamRepository(db).add(org.id, "ops")
    await TeamRepository(db).add_member(team.id, people["member"].id)
    await GrantRepository(db).replace(
        project.id, [GrantSpec(SubjectType.TEAM, team.id, ProjectRole.EDITOR)]
    )
    await db.commit()
    perms = await Authorizer(db).project_permissions(_p(people["member"]), project.id)
    assert perms == PROJECT_ROLE_PERMISSIONS[ProjectRole.EDITOR]


async def test_grants_union(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    team = await TeamRepository(db).add(org.id, "ops")
    await TeamRepository(db).add_member(team.id, people["member"].id)
    await GrantRepository(db).replace(
        project.id,
        [
            GrantSpec(SubjectType.USER, people["member"].id, ProjectRole.VIEWER),
            GrantSpec(SubjectType.TEAM, team.id, ProjectRole.MAINTAINER),
        ],
    )
    await db.commit()
    perms = await Authorizer(db).project_permissions(_p(people["member"]), project.id)
    assert perms == PROJECT_ROLE_PERMISSIONS[ProjectRole.MAINTAINER]


async def test_grant_to_non_member_does_not_count(db: AsyncSession) -> None:
    # A grant left behind after someone leaves the organisation gives nothing.
    _, project, people = await _world(db)
    await GrantRepository(db).replace(
        project.id, [GrantSpec(SubjectType.USER, people["outsider"].id, ProjectRole.MAINTAINER)]
    )
    await db.commit()
    assert await Authorizer(db).project_permissions(_p(people["outsider"]), project.id) == set()


async def test_no_read_gives_404_not_403(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    auth = Authorizer(db)
    with pytest.raises(NotFoundProblem):
        await auth.require_project(_p(people["member"]), project.id, Permission.SCAN_CREATE)
    with pytest.raises(NotFoundProblem):
        await auth.require_org(_p(people["outsider"]), org.id, Permission.ORG_MEMBERS_MANAGE)
    with pytest.raises(NotFoundProblem):
        await auth.require_project(_p(people["owner"]), uuid.uuid4(), Permission.PROJECT_READ)
    with pytest.raises(NotFoundProblem):
        await auth.require_org(_p(people["owner"]), uuid.uuid4(), Permission.ORG_READ)


async def test_read_without_action_gives_403(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    await GrantRepository(db).replace(
        project.id, [GrantSpec(SubjectType.USER, people["member"].id, ProjectRole.VIEWER)]
    )
    await db.commit()
    auth = Authorizer(db)
    await auth.require_project(_p(people["member"]), project.id, Permission.SCAN_READ)
    with pytest.raises(ForbiddenProblem):
        await auth.require_project(_p(people["member"]), project.id, Permission.SCAN_CREATE)
    with pytest.raises(ForbiddenProblem):
        await auth.require_org(_p(people["member"]), org.id, Permission.ORG_TEAMS_MANAGE)
    await auth.require_org(_p(people["admin"]), org.id, Permission.ORG_TEAMS_MANAGE)


async def test_agent_key_only_scan_submit_on_own_project(db: AsyncSession) -> None:
    org, project, _ = await _world(db)
    other = await ProjectRepository(db).add(org.id, "Other", "other")
    await db.commit()
    agent = Principal.for_agent_key(uuid.uuid4(), project.id)
    auth = Authorizer(db)
    assert await auth.project_permissions(agent, project.id) == {Permission.SCAN_SUBMIT}
    assert await auth.project_permissions(agent, other.id) == frozenset()
    assert await auth.org_permissions(agent, org.id) == frozenset()
    await auth.require_project(agent, project.id, Permission.SCAN_SUBMIT)
    for permission in (Permission.SCAN_READ, Permission.PROJECT_READ):
        with pytest.raises(ForbiddenProblem) as refused:
            await auth.require_project(agent, project.id, permission)
        assert refused.value.extra["code"] == "agent_key_scope_missing"
    with pytest.raises(NotFoundProblem):
        await auth.require_project(agent, other.id, Permission.SCAN_SUBMIT)
    with pytest.raises(NotFoundProblem):
        await auth.require_org(agent, org.id, Permission.ORG_READ)


async def test_agent_key_results_scope_reads_own_project_only(db: AsyncSession) -> None:
    org, project, _ = await _world(db)
    other = await ProjectRepository(db).add(org.id, "Other", "other")
    await db.commit()
    reader = Principal.for_agent_key(uuid.uuid4(), project.id, [AgentKeyScope.RESULTS_READ])
    both = Principal.for_agent_key(
        uuid.uuid4(), project.id, [AgentKeyScope.SCAN_SUBMIT, AgentKeyScope.RESULTS_READ]
    )
    auth = Authorizer(db)
    assert await auth.project_permissions(reader, project.id) == {
        Permission.PROJECT_READ,
        Permission.SCAN_READ,
    }
    assert await auth.project_permissions(both, project.id) == {
        Permission.PROJECT_READ,
        Permission.SCAN_READ,
        Permission.SCAN_SUBMIT,
    }
    await auth.require_project(reader, project.id, Permission.SCAN_READ)
    for permission in (
        Permission.SCAN_SUBMIT,
        Permission.SCAN_CREATE,
        Permission.SCENARIO_WRITE,
        Permission.PROJECT_SETTINGS_UPDATE,
        Permission.AGENTKEY_MANAGE,
    ):
        with pytest.raises(ForbiddenProblem):
            await auth.require_project(reader, project.id, permission)
    assert await auth.project_permissions(reader, other.id) == frozenset()
    with pytest.raises(NotFoundProblem):
        await auth.require_project(reader, other.id, Permission.SCAN_READ)
    with pytest.raises(NotFoundProblem):
        await auth.require_org(reader, org.id, Permission.ORG_READ)


async def test_member_project_create_setting(db: AsyncSession) -> None:
    closed_org, _, people = await _world(db)
    open_org = await OrgRepository(db).add("Open", "open", {"members_can_create_projects": True})
    await OrgRepository(db).add_member(open_org.id, people["member"].id, OrgRole.MEMBER)
    await db.commit()
    auth = Authorizer(db)
    member = _p(people["member"])
    assert Permission.PROJECT_CREATE not in await auth.org_permissions(member, closed_org.id)
    assert Permission.PROJECT_CREATE in await auth.org_permissions(member, open_org.id)
    with pytest.raises(ForbiddenProblem):
        await auth.require_org(member, closed_org.id, Permission.PROJECT_CREATE)
    await auth.require_org(member, open_org.id, Permission.PROJECT_CREATE)


async def test_superadmin_instance_permissions_only(db: AsyncSession) -> None:
    org, project, _ = await _world(db)
    root = await UserRepository(db).add("root@example.com", is_superadmin=True)
    await db.commit()
    auth = Authorizer(db)
    principal = _p(root)
    assert auth.instance_permissions(principal) == SUPERADMIN_PERMISSIONS
    auth.require_instance(principal, Permission.INSTANCE_PRICING_REFRESH)
    assert await auth.org_permissions(principal, org.id) == frozenset()
    with pytest.raises(NotFoundProblem):
        await auth.require_project(principal, project.id, Permission.PROJECT_READ)
    user = await UserRepository(db).add("plain@example.com")
    assert auth.instance_permissions(_p(user)) == frozenset()
    with pytest.raises(ForbiddenProblem):
        auth.require_instance(_p(user), Permission.INSTANCE_ORGS_CREATE)


async def test_results_cached_per_request(db: AsyncSession) -> None:
    org, project, people = await _world(db)
    auth = Authorizer(db)
    principal = _p(people["owner"])
    first = await auth.project_permissions(principal, project.id)
    await OrgRepository(db).remove_member(org.id, people["owner"].id)
    await db.commit()
    assert await auth.project_permissions(principal, project.id) == first
    assert await Authorizer(db).project_permissions(principal, project.id) == frozenset()


async def test_org_requiring_mfa_blocks_unenrolled_reader(db: AsyncSession) -> None:
    org, _, people = await _world(db, {"require_mfa": True})
    auth = Authorizer(db)
    with pytest.raises(ForbiddenProblem) as caught:
        await auth.require_org(_p(people["member"]), org.id, Permission.ORG_READ)
    assert caught.value.extra["code"] == "mfa_enrolment_required"
    with pytest.raises(NotFoundProblem):
        await auth.require_org(_p(people["outsider"]), org.id, Permission.ORG_READ)
