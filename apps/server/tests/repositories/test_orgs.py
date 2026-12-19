from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import InviteRepository, OrgRepository, TeamRepository
from stackweight_server.repositories.users import UserRepository


async def test_membership_and_owner_count(db: AsyncSession) -> None:
    users, orgs = UserRepository(db), OrgRepository(db)
    ada = await users.add("ada@example.com")
    bob = await users.add("bob@example.com")
    org = await orgs.add("Acme", "acme")
    other = await orgs.add("Other", "other")
    await orgs.add_member(org.id, ada.id, OrgRole.OWNER)
    await orgs.add_member(org.id, bob.id, OrgRole.MEMBER)
    await orgs.add_member(other.id, bob.id, OrgRole.ADMIN)
    await db.commit()
    assert await orgs.get_by_slug("acme") == org
    assert (await orgs.get_member(org.id, bob.id)).role is OrgRole.MEMBER  # type: ignore[union-attr]
    assert await orgs.get_member(other.id, ada.id) is None
    assert await orgs.count_owners(org.id) == 1
    assert [m.user_id for m in await orgs.list_members(org.id)] == [ada.id, bob.id]
    mine = await orgs.list_for_user(bob.id)
    assert [(o.slug, role) for o, role in mine] == [
        ("acme", OrgRole.MEMBER),
        ("other", OrgRole.ADMIN),
    ]
    await orgs.remove_member(org.id, bob.id)
    assert await orgs.get_member(org.id, bob.id) is None


async def test_team_membership(db: AsyncSession) -> None:
    users, orgs, teams = UserRepository(db), OrgRepository(db), TeamRepository(db)
    ada = await users.add("ada@example.com")
    org = await orgs.add("Acme", "acme")
    other = await orgs.add("Other", "other")
    ops = await teams.add(org.id, "ops")
    dev = await teams.add(org.id, "dev")
    elsewhere = await teams.add(other.id, "ops")
    await teams.add_member(ops.id, ada.id)
    await teams.add_member(elsewhere.id, ada.id)
    await db.commit()
    assert await teams.get(ops.id) == ops
    assert [t.name for t in await teams.list_for_org(org.id)] == ["dev", "ops"]
    assert await teams.team_ids_for_user(ada.id, org.id) == {ops.id}
    assert await teams.list_member_ids(ops.id) == [ada.id]
    assert await teams.list_member_ids(dev.id) == []
    await teams.remove_member(ops.id, ada.id)
    assert await teams.team_ids_for_user(ada.id, org.id) == set()


async def test_invite_lookup_and_acceptance(db: AsyncSession) -> None:
    orgs, invites = OrgRepository(db), InviteRepository(db)
    org = await orgs.add("Acme", "acme")
    expires = datetime.now(UTC) + timedelta(days=7)
    invite = await invites.add(org.id, "new@example.com", OrgRole.MEMBER, "f" * 64, expires, None)
    await db.commit()
    assert await invites.get_by_token_hash("f" * 64) == invite
    assert [i.id for i in await invites.list_pending(org.id)] == [invite.id]
    assert await invites.mark_accepted(invite.id) is True
    assert await invites.mark_accepted(invite.id) is False
    assert await invites.list_pending(org.id) == []
    await invites.delete(invite.id)
    assert await invites.get_by_token_hash("f" * 64) is None
