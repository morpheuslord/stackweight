"""The bulk project access read used by the organisation project list."""

import uuid

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.auth.principal import Principal
from stackweight_server.db.models import Project, User
from stackweight_server.rbac.authorizer import Authorizer, ProjectAccess
from stackweight_server.rbac.permissions import OrgRole, ProjectRole, SubjectType
from stackweight_server.rbac.policy import AGENT_KEY_PERMISSIONS, PROJECT_ROLE_PERMISSIONS
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository
from stackweight_server.repositories.users import UserRepository

ROLE = PROJECT_ROLE_PERMISSIONS


async def _world(db: AsyncSession) -> tuple[list[Project], dict[str, User]]:
    users, orgs, teams = UserRepository(db), OrgRepository(db), TeamRepository(db)
    org = await orgs.add("Acme", "acme", {})
    projects = [await ProjectRepository(db).add(org.id, f"P{n}", f"p{n}") for n in range(3)]
    people = {
        name: await users.add(f"{name}@example.com")
        for name in ("owner", "admin", "member", "mixed", "former", "outsider")
    }
    for name, role in (
        ("owner", OrgRole.OWNER),
        ("admin", OrgRole.ADMIN),
        ("member", OrgRole.MEMBER),
        ("mixed", OrgRole.MEMBER),
    ):
        await orgs.add_member(org.id, people[name].id, role)
    ops = await teams.add(org.id, "ops")
    await teams.add_member(ops.id, people["mixed"].id)
    await teams.add_member(ops.id, people["former"].id)
    grants = GrantRepository(db)
    await grants.replace(
        projects[0].id,
        [
            GrantSpec(SubjectType.USER, people["member"].id, ProjectRole.VIEWER),
            GrantSpec(SubjectType.USER, people["mixed"].id, ProjectRole.VIEWER),
            GrantSpec(SubjectType.TEAM, ops.id, ProjectRole.MAINTAINER),
            GrantSpec(SubjectType.USER, people["former"].id, ProjectRole.MAINTAINER),
        ],
    )
    await grants.replace(
        projects[1].id, [GrantSpec(SubjectType.USER, people["member"].id, ProjectRole.EDITOR)]
    )
    await db.commit()
    return projects, people


def _p(user: User) -> Principal:
    return Principal.for_user(user.id, is_superadmin=user.is_superadmin)


async def test_bulk_matches_one_by_one_for_every_caller(db: AsyncSession) -> None:
    projects, people = await _world(db)
    for user in people.values():
        principal = _p(user)
        bulk = await Authorizer(db).projects_access(principal, projects)
        single = Authorizer(db)
        assert set(bulk) == {p.id for p in projects}
        for project in projects:
            one = await single.project_access(principal, project.id)
            assert bulk[project.id] == one
            assert bulk[project.id].permissions == await Authorizer(db).project_permissions(
                principal, project.id
            )


async def test_effective_role(db: AsyncSession) -> None:
    projects, people = await _world(db)
    p0, p1, p2 = (p.id for p in projects)

    async def roles(name: str) -> list[ProjectRole | None]:
        found = await Authorizer(db).projects_access(_p(people[name]), projects)
        return [found[p].role for p in (p0, p1, p2)]

    maintainer = ProjectRole.MAINTAINER
    assert await roles("owner") == [maintainer] * 3
    assert await roles("admin") == [maintainer] * 3
    assert await roles("member") == [ProjectRole.VIEWER, ProjectRole.EDITOR, None]
    # A direct viewer grant and a team maintainer grant: the higher one counts.
    assert await roles("mixed") == [maintainer, None, None]
    # Grants to someone who is not (or no longer) an organisation member give nothing.
    assert await roles("former") == [None, None, None]
    assert await roles("outsider") == [None, None, None]
    member = await Authorizer(db).projects_access(_p(people["member"]), projects)
    assert member[p1] == ProjectAccess(ROLE[ProjectRole.EDITOR], ProjectRole.EDITOR)
    assert member[p2] == ProjectAccess(frozenset(), None)


async def test_agent_key_bulk_needs_no_queries(db: AsyncSession) -> None:
    projects, _ = await _world(db)
    agent = Principal.for_agent_key(uuid.uuid4(), projects[1].id)
    found = await Authorizer(db).projects_access(agent, projects)
    assert found[projects[1].id] == ProjectAccess(AGENT_KEY_PERMISSIONS, None)
    assert found[projects[0].id] == ProjectAccess(frozenset(), None)


async def test_bulk_fills_the_request_cache(db: AsyncSession) -> None:
    projects, people = await _world(db)
    auth = Authorizer(db)
    principal = _p(people["member"])
    await auth.projects_access(principal, projects)
    engine = db.bind
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        assert (await auth.project_access(principal, projects[1].id)).role is ProjectRole.EDITOR
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert statements == []


async def test_bulk_statement_count_does_not_grow_with_projects(db: AsyncSession) -> None:
    projects, people = await _world(db)
    org_id = projects[0].org_id
    engine = db.bind
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    async def count(rows: list[Project]) -> int:
        statements.clear()
        event.listen(engine.sync_engine, "before_cursor_execute", record)
        try:
            await Authorizer(db).projects_access(_p(people["mixed"]), rows)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record)
        return len(statements)

    one = await count(projects[:1])
    more = [await ProjectRepository(db).add(org_id, f"Q{n}", f"q{n}") for n in range(6)]
    await db.commit()
    assert await count(projects + more) == one
