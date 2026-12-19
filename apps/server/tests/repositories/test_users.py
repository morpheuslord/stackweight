import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.repositories.users import UserRepository


async def test_get_by_email_is_case_insensitive(db: AsyncSession) -> None:
    repo = UserRepository(db)
    user = await repo.add("Ada@Example.com", password_hash="h", display_name="Ada")
    await db.commit()
    assert (await repo.get_by_email("ada@example.COM")) == user
    assert await repo.get(user.id) == user
    assert await repo.get_by_email("nobody@example.com") is None
    assert user.id.version == 7


async def test_email_unique_ignoring_case(db: AsyncSession) -> None:
    repo = UserRepository(db)
    await repo.add("ada@example.com")
    await db.commit()
    with pytest.raises(IntegrityError):
        await repo.add("ADA@example.com")


async def test_identity_lookup(db: AsyncSession) -> None:
    repo = UserRepository(db)
    user = await repo.add("grace@example.com")
    await repo.add_identity(user.id, "oidc", "sub-123")
    await db.commit()
    assert await repo.get_by_identity("oidc", "sub-123") == user
    assert await repo.get_by_identity("oidc", "other") is None
    assert await repo.get_by_identity("other", "sub-123") is None


async def test_recovery_codes_single_use(db: AsyncSession) -> None:
    repo = UserRepository(db)
    user = await repo.add("linus@example.com")
    await repo.replace_recovery_codes(user.id, ["a" * 64, "b" * 64])
    await db.commit()
    assert await repo.count_unused_recovery_codes(user.id) == 2
    assert await repo.use_recovery_code(user.id, "a" * 64) is True
    assert await repo.use_recovery_code(user.id, "a" * 64) is False
    assert await repo.use_recovery_code(user.id, "c" * 64) is False
    await repo.replace_recovery_codes(user.id, ["d" * 64])
    assert await repo.count_unused_recovery_codes(user.id) == 1
    assert await repo.use_recovery_code(user.id, "b" * 64) is False


async def test_superadmin_count(db: AsyncSession) -> None:
    repo = UserRepository(db)
    assert await repo.count_superadmins() == 0
    await repo.add("root@example.com", is_superadmin=True)
    assert await repo.count_superadmins() == 1
