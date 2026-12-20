"""Steps shared by uploads and agent submissions once a ``ParsedStack`` exists."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight.catalog import Catalog
from stackweight.models.parsed_stack import ParsedStack, StackWarning
from stackweight_server.db.models import Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.evaluation.evaluator import UNKNOWN_TYPE
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.repositories.scans import ScanRepository, ScenarioRepository

if TYPE_CHECKING:
    from stackweight_server.jobs.runtime import JobRuntime

BASELINE_NAME = "Baseline"
MAX_UNKNOWN_TYPE_WARNINGS = 200


def flag_unknown_types(stack: ParsedStack, catalog: Catalog) -> ParsedStack:
    """Add an ``unknown_type`` warning for each resource type the catalog does not know.

    Used for agent payloads: such resources are kept so they appear on the diagram, and the
    evaluator reports them as unpriced instead of trusting them for pricing.
    """
    known = catalog.known_types()
    unknown = sorted({r.type for r in stack.resources if r.mode == "managed"} - known)
    if not unknown:
        return stack
    shown = unknown[:MAX_UNKNOWN_TYPE_WARNINGS]
    extra = [
        StackWarning(
            code=UNKNOWN_TYPE,
            message=f"resource type {t[:200]} is not in the catalog; it is shown but not priced",
        )
        for t in shown
    ]
    if len(unknown) > len(shown):
        extra.append(
            StackWarning(
                code=UNKNOWN_TYPE,
                message=f"{len(unknown) - len(shown)} more resource types are not in the catalog",
            )
        )
    return stack.model_copy(update={"warnings": [*stack.warnings, *extra]})


def stack_stats(stack: ParsedStack, size_bytes: int) -> dict[str, int]:
    """Return the counts shown on a scan."""
    return {
        "resources": len(stack.resources),
        "edges": len(stack.edges),
        "unknowns": len(stack.unknowns),
        "warnings": len(stack.warnings),
        "files_total": stack.inventory.files_total,
        "files_parsed": stack.inventory.files_parsed,
        "files_skipped": stack.inventory.files_skipped,
        "size_bytes": size_bytes,
    }


async def accept_stack(db: AsyncSession, scan: Scan, stack: ParsedStack) -> ScenarioRecord:
    """Store a scan's parsed stack, create its baseline scenario and mark it evaluating.

    Args:
        db: Database session; the caller commits.
        scan: The scan the stack belongs to.
        stack: The validated stack.

    Returns:
        The baseline scenario.
    """
    size = len(stack.to_canonical_json())
    await ScanRepository(db).store_parsed_stack(
        scan.id, stack.model_dump(mode="json"), size_bytes=size
    )
    scan.tool_version = stack.tool_version[:64]
    scan.schema_version = stack.schema_version
    scan.stack_kind = stack.stack_kind
    scan.stats = stack_stats(stack, size)
    scan.status = ScanStatus.EVALUATING
    scan.error = None
    baseline = await ScenarioRepository(db).add(scan.id, BASELINE_NAME, is_baseline=True)
    await db.flush()
    return baseline


async def fail_scan(rt: JobRuntime, scan_id: uuid.UUID, message: str) -> None:
    """Mark a scan failed with a plain message and tell its subscribers."""
    async with rt.sessionmaker() as db:
        await ScanRepository(db).set_status(scan_id, ScanStatus.FAILED, error=message)
        await db.commit()
    await rt.events.publish(scan_id, ScanEvent(stage="failed", message=message))
