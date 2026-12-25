"""Build the fixture price snapshots for the test stacks.

The rows hold made-up prices for tests (every SKU starts with ``FIXTURE-``). The snapshot is
written with a fixed creation time so its snapshot id, and the golden estimate that records
it, stay the same from run to run.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from stackweight.pricing.snapshot_file import read_row_lines, write_snapshot

FIXTURES = Path(__file__).parents[1] / "fixtures"
DATING_APP_ROWS = FIXTURES / "pricing" / "snapshots" / "aws_dating_app.rows.jsonl"
DATING_APP_USAGE = FIXTURES / "usage" / "aws_dating_app.yaml"
DATING_APP_STACK = FIXTURES / "stacks" / "terraform" / "aws_dating_app"
CREATED_AT = datetime(2026, 12, 1, tzinfo=UTC)
SOURCE = "fixture: made-up prices for tests"


def dating_app_snapshot(directory: Path) -> Path:
    """Write the fixture snapshot into ``directory`` and return its path."""
    path = directory / "aws-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(DATING_APP_ROWS),
        path,
        provider="aws",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path


TEST_STACK_ROWS = FIXTURES / "pricing" / "snapshots" / "aws_test_stack.rows.jsonl"
TEST_STACK_TERRAFORM = FIXTURES / "stacks" / "terraform" / "aws_test_stack"
TEST_STACK_ANSIBLE = FIXTURES / "stacks" / "ansible" / "aws_test_stack"
TEST_STACK_CLOUDFORMATION = FIXTURES / "stacks" / "cloudformation" / "aws_test_stack"
TEST_STACK_CDK = FIXTURES / "stacks" / "cdk" / "aws_test_stack"


def parity_snapshot(directory: Path) -> Path:
    """Write the ap-south-1 fixture snapshot for the aws_test_stack pair into ``directory``."""
    path = directory / "aws-test-stack-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(TEST_STACK_ROWS),
        path,
        provider="aws",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path


REALISTIC_ROWS = FIXTURES / "pricing" / "snapshots" / "aws_realistic.rows.jsonl"
REALISTIC_TERRAFORM = FIXTURES / "stacks" / "terraform" / "aws_realistic"
REALISTIC_ANSIBLE = FIXTURES / "stacks" / "ansible" / "aws_realistic"
REALISTIC_CLOUDFORMATION = FIXTURES / "stacks" / "cloudformation" / "aws_realistic"
REALISTIC_CDK = FIXTURES / "stacks" / "cdk" / "aws_realistic"
REALISTIC_DEFINITIONS = FIXTURES / "definitions" / "aws_realistic.yaml"


def realistic_snapshot(directory: Path) -> Path:
    """Write the ap-south-1 fixture snapshot for the aws_realistic pair into ``directory``."""
    path = directory / "aws-realistic-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(REALISTIC_ROWS),
        path,
        provider="aws",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path


AZURE_ROWS = FIXTURES / "pricing" / "snapshots" / "azure_stacks.rows.jsonl"


def azure_snapshot(directory: Path) -> Path:
    """Write the fixture snapshot of the Azure stacks into ``directory``."""
    path = directory / "azure-stacks-fixture.jsonl.gz"
    write_snapshot(
        read_row_lines(AZURE_ROWS),
        path,
        provider="azure",
        source=SOURCE,
        created_at=CREATED_AT,
    )
    return path


PHOTO_SHOP = FIXTURES / "systems" / "photo_shop"


def photo_shop_snapshots(directory: Path) -> list[Path]:
    """Write the made-up prices of the photo shop's two clouds into ``directory``."""
    out = []
    for provider in ("aws", "azure"):
        rows = FIXTURES / "pricing" / "snapshots" / f"photo_shop_{provider}.rows.jsonl"
        path = directory / f"{provider}-photo-shop.jsonl.gz"
        write_snapshot(
            read_row_lines(rows), path, provider=provider, source=SOURCE, created_at=CREATED_AT
        )
        out.append(path)
    return out
