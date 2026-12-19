from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models.enums import (
    ActorType,
    BenchmarkScope,
    PriceTerm,
    SnapshotSource,
    SnapshotStatus,
)
from stackweight_server.repositories.audit import AuditRepository
from stackweight_server.repositories.load import BenchmarkRepository, DefinitionRepository
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.pricing import PriceRepository, PriceRow
from stackweight_server.repositories.projects import ProjectRepository


async def test_definition_versions_increment(db: AsyncSession) -> None:
    org = await OrgRepository(db).add("Acme", "acme")
    project = await ProjectRepository(db).add(org.id, "Api", "api")
    repo = DefinitionRepository(db)
    dset = await repo.add_set(project.id, "default")
    v1 = await repo.add_version(dset.id, "a: 1", {"a": 1}, created_by=None)
    v2 = await repo.add_version(dset.id, "a: 2", {"a": 2}, created_by=None)
    await db.commit()
    assert (v1.version, v2.version) == (1, 2)
    assert await repo.latest_version(dset.id) == v2
    assert await repo.get_set(dset.id) == dset
    assert [s.id for s in await repo.list_sets(project.id)] == [dset.id]


async def test_benchmarks_library_and_project(db: AsyncSession) -> None:
    org = await OrgRepository(db).add("Acme", "acme")
    project = await ProjectRepository(db).add(org.id, "Api", "api")
    repo = BenchmarkRepository(db)
    common = {
        "match": {"type": "aws_db_instance"},
        "dimension": "tps",
        "capacity": Decimal("1200"),
        "unit": "tx/s",
        "method": "pgbench",
        "source": {"name": "fixture"},
    }
    await repo.add(scope=BenchmarkScope.LIBRARY, project_id=None, entry_id="lib-1", **common)
    await repo.add(scope=BenchmarkScope.PROJECT, project_id=project.id, entry_id="p-1", **common)
    await db.commit()
    assert [e.entry_id for e in await repo.list_library()] == ["lib-1"]
    assert [e.entry_id for e in await repo.list_for_project(project.id)] == ["p-1"]


async def test_active_snapshot_and_prices(db: AsyncSession) -> None:
    repo = PriceRepository(db)
    old = await repo.add_snapshot("aws", SnapshotSource.FETCH)
    new = await repo.add_snapshot("aws", SnapshotSource.IMPORT)
    assert new.status is SnapshotStatus.BUILDING
    await repo.add_prices(
        new.id,
        [
            PriceRow(
                provider="aws",
                service="AmazonEC2",
                sku="SKU1",
                region="eu-west-1",
                unit="Hrs",
                usd_per_unit=Decimal("0.0104000000"),
                term=PriceTerm.ON_DEMAND,
                attributes={"instanceType": "t3.micro"},
            )
        ],
    )
    await repo.activate(old.id)
    await repo.activate(new.id)
    await db.commit()
    active = await repo.active_snapshot("aws")
    assert active == new and active.row_count == 1 and active.activated_at is not None
    await db.refresh(old)
    assert old.status is SnapshotStatus.SUPERSEDED
    assert await repo.active_snapshot("gcp") is None


async def test_audit_filter_by_actor_and_action(db: AsyncSession) -> None:
    org = await OrgRepository(db).add("Acme", "acme")
    repo = AuditRepository(db)
    actor = org.id  # any UUID stands in for a user here
    await repo.add(
        org_id=org.id,
        actor_type=ActorType.USER,
        actor_id=actor,
        action="org.member.added",
        target_type="user",
        target_id=None,
        data={},
        ip="127.0.0.1",
        user_agent="test",
    )
    await repo.add(
        org_id=org.id,
        actor_type=ActorType.SYSTEM,
        actor_id=None,
        action="invite.created",
        target_type="invite",
        target_id=None,
        data={"email": "x@example.com"},
        ip=None,
        user_agent=None,
    )
    await db.commit()
    assert len(await repo.list_for_org(org.id)) == 2
    by_actor = await repo.list_for_org(org.id, actor_id=actor)
    assert [e.action for e in by_actor] == ["org.member.added"]
    by_action = await repo.list_for_org(org.id, action="invite.created")
    assert [e.actor_type for e in by_action] == [ActorType.SYSTEM]
    assert await repo.list_for_org(org.id, before=datetime(2000, 1, 1, tzinfo=UTC)) == []
