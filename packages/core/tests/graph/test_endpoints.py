"""Hosts a cloud gave to managed services, matched to the resources that have them."""

from __future__ import annotations

import pytest
from support.estimating import resource

from stackweight.graph.endpoints import Endpoints

STACK = [
    resource("aws_db_instance.shop", attrs={"identifier": "shop-db"}),
    resource("aws_db_instance.old", attrs={"identifier": "old"}),
    resource("aws_rds_cluster.main", attrs={"cluster_identifier": "main"}),
    resource("aws_db_proxy.main", attrs={"name": "main"}),
    resource("aws_elasticache_replication_group.c", attrs={"replication_group_id": "sessions"}),
    resource("aws_s3_bucket.photos", attrs={"bucket": "shop.photos"}),
    resource("aws_opensearch_domain.search", attrs={"domain_name": "shop-search"}),
    resource("aws_msk_cluster.events", attrs={"cluster_name": "events"}),
    resource("azurerm_postgresql_flexible_server.pg", attrs={"name": "shop-pg"}),
    resource("azurerm_storage_account.files"),
]


@pytest.mark.parametrize(
    ("host", "address"),
    [
        ("shop-db.c9akciq32.ap-south-1.rds.amazonaws.com", "aws_db_instance.shop"),
        ("SHOP-DB.c9akciq32.ap-south-1.rds.amazonaws.com.", "aws_db_instance.shop"),
        ("main.cluster-c9ak.eu-west-1.rds.amazonaws.com", "aws_rds_cluster.main"),
        ("main.cluster-ro-c9ak.eu-west-1.rds.amazonaws.com", "aws_rds_cluster.main"),
        ("main.proxy-c9ak.eu-west-1.rds.amazonaws.com", "aws_db_proxy.main"),
        (
            "master.sessions.x1y2.aps1.cache.amazonaws.com",
            "aws_elasticache_replication_group.c",
        ),
        (
            "sessions-001.x1y2.0001.aps1.cache.amazonaws.com",
            "aws_elasticache_replication_group.c",
        ),
        ("shop.photos.s3.ap-south-1.amazonaws.com", "aws_s3_bucket.photos"),
        ("vpc-shop-search-abc123.eu-west-1.es.amazonaws.com", "aws_opensearch_domain.search"),
        ("b-2.events.ab12cd.c3.kafka.eu-west-1.amazonaws.com", "aws_msk_cluster.events"),
        ("shop-pg.postgres.database.azure.com", "azurerm_postgresql_flexible_server.pg"),
        # The code gives the account no fixed name, and there is only one.
        ("shopfiles123.blob.core.windows.net", "azurerm_storage_account.files"),
        # A database that exists already, not one of these.
        ("billing.c9akciq32.ap-south-1.rds.amazonaws.com", None),
        ("sts.ap-south-1.amazonaws.com", None),
        ("shop-db.example.com", None),
    ],
)
def test_host_to_resource(host: str, address: str | None) -> None:
    assert Endpoints(STACK).find(host) == address


def test_two_that_fit_are_not_guessed() -> None:
    twins = [
        resource("aws_db_instance.a", attrs={"identifier": "shop"}),
        resource("aws_db_instance.b", attrs={"identifier": "shop"}),
    ]
    assert Endpoints(twins).find("shop.x.eu-west-1.rds.amazonaws.com") is None
    nameless = [resource("aws_db_instance.a"), resource("aws_db_instance.b")]
    assert Endpoints(nameless).find("shop.x.eu-west-1.rds.amazonaws.com") is None
