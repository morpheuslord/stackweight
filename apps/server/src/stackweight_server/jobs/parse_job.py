"""The parse job: extract an uploaded archive, parse it and store the stack.

The archive is extracted with the core safe extractor into a fresh temporary directory, which
is always removed. The upload itself is deleted afterwards unless the project keeps uploads.
Failures are recorded on the scan as plain messages; the cause's type goes to the log, never a
trace or a file's contents.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Final

import structlog
from dramatiq.middleware.time_limit import TimeLimitExceeded

from stackweight.environments.reading import UnknownEnvironment, check_found
from stackweight.errors import StackweightError
from stackweight.ingest.archive import ArchiveRejected, extract_archive
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.errors import StackNotFound
from stackweight.parsers.registry import StackParser, apply_extraction
from stackweight_server.db.models import Project
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.ingest.bodies import remove_quietly
from stackweight_server.jobs.broker import is_transient
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.jobs.lost import STOPPED, Tries
from stackweight_server.jobs.runtime import JobRuntime, upload_path
from stackweight_server.project_settings import ProjectSettings
from stackweight_server.repositories.scans import ScanRepository
from stackweight_server.services.ingest import FrameworkChanged, accept_stack, fail_scan

_log = structlog.get_logger(__name__)

ARCHIVE_MESSAGES: Final[dict[str, str]] = {
    "path_traversal": "The archive holds a path that points outside it. Nothing from it was used.",
    "too_many_entries": "The archive has more entries than the server accepts.",
    "too_large": "The archive expands to more data than the server accepts.",
    "ratio": "An entry in the archive is compressed more than the server accepts.",
    "encrypted": "The archive has encrypted entries, which cannot be read.",
    "not_a_zip": "The file is not a readable zip archive.",
}
NO_STACK = "No infrastructure code was found in the archive."
PARSE_FAILED = "The stack could not be parsed. Check the files and upload them again."
TIMED_OUT = "Parsing took longer than the server allows."
_RUNNABLE: Final = frozenset({ScanStatus.QUEUED, ScanStatus.PARSING})


async def run_parse(rt: JobRuntime, scan_id: uuid.UUID) -> None:
    """Parse the uploaded archive of a queued scan and queue its baseline evaluation.

    Args:
        rt: The job runtime.
        scan_id: The scan.

    Raises:
        Exception: Only transient database or Redis errors, so the job is retried.
    """
    started = time.perf_counter()
    async with rt.sessionmaker() as db:
        scan = await ScanRepository(db).get(scan_id)
        if scan is None or scan.status not in _RUNNABLE:
            _log.info("parse_skipped", scan_id=str(scan_id))
            return
        project = await db.get(Project, scan.project_id)
        retain = ProjectSettings.of(project.settings if project else None).retain_uploads
        environment = scan.environment
        await ScanRepository(db).set_status(scan_id, ScanStatus.PARSING)
        await db.commit()
    archive = upload_path(rt.settings, scan_id)
    tries = Tries(rt.redis, f"parse:{scan_id}")
    if not await tries.begin():
        await fail_scan(rt, scan_id, STOPPED)
        remove_quietly(archive)
        return
    work = Path(tempfile.mkdtemp(prefix="sw-parse-"))
    keep_archive = retain
    outcome = "failed"
    try:
        await rt.events.publish(scan_id, ScanEvent(stage="extracting", message="Extracting"))
        extraction = extract_archive(archive, work / "stack")
        await rt.events.publish(scan_id, ScanEvent(stage="parsing", message="Parsing"))
        options = ParseOptions(environment=environment)
        stack = apply_extraction(StackParser().parse(extraction.root, options), extraction)
        check_found(stack)
        await rt.events.publish(
            scan_id, ScanEvent(stage="building_graph", message="Storing the stack")
        )
        async with rt.sessionmaker() as db:
            scan = await ScanRepository(db).get(scan_id)
            if scan is None:
                return
            baseline = await accept_stack(db, scan, stack, frameworks="never")
            await db.commit()
        await asyncio.to_thread(rt.queue.evaluate_scenario, baseline.id, with_sweep=True)
        await rt.events.publish(
            scan_id, ScanEvent(stage="evaluating", message="Estimating the baseline")
        )
        outcome = "parsed"
    except ArchiveRejected as exc:
        await fail_scan(rt, scan_id, ARCHIVE_MESSAGES.get(exc.reason, PARSE_FAILED))
    except FrameworkChanged as exc:
        await fail_scan(rt, scan_id, str(exc))
    except UnknownEnvironment as exc:
        await fail_scan(rt, scan_id, f"T{str(exc).removeprefix('t')}.")
    except StackNotFound:
        await fail_scan(rt, scan_id, NO_STACK)
    except TimeLimitExceeded:
        await fail_scan(rt, scan_id, TIMED_OUT)
        raise
    except Exception as exc:  # pylint: disable=broad-exception-caught  # fails the scan
        if is_transient(exc):
            keep_archive = True
            outcome = "retry"
            raise
        _log.warning(
            "parse_failed",
            scan_id=str(scan_id),
            error_type=type(exc).__name__,
            core_error=isinstance(exc, StackweightError),
        )
        await fail_scan(rt, scan_id, PARSE_FAILED)
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if not keep_archive:
            remove_quietly(archive)
        await tries.end()
        if rt.metrics is not None:
            rt.metrics.job_seconds.labels("parse_upload", outcome).observe(
                time.perf_counter() - started
            )
