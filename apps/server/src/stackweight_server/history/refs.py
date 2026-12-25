"""Names for versions: what a branch or tag may be called, and finding the scan a name means."""

from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import Branch, Scan, ScanTag
from stackweight_server.problems import ConflictProblem, NotFoundProblem

REF_NOT_FOUND = "There is no scan, branch or tag with this name in the project."
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._/-]*[A-Za-z0-9])?$")
_SHORT_ID = re.compile(r"^[0-9a-f]{7,64}$")
_NUMBER = re.compile(r"^#?([0-9]{1,9})$")


def check_name(value: str) -> str:
    """Return ``value`` when a branch or tag may have this name.

    Names follow git's in spirit: letters, digits, ``.``, ``_``, ``-`` and ``/``. A name of
    digits only would be read as a scan's number, and one that looks like a short id as that.

    Raises:
        ValueError: The name is not allowed.
    """
    if not _NAME.match(value) or ".." in value or "//" in value or "/." in value:
        raise ValueError(
            "use letters, digits, '.', '_', '-' and '/', starting and ending with a letter or digit"
        )
    if _NUMBER.match(value):
        raise ValueError("a name cannot be a number: numbers mean scans")
    if _SHORT_ID.match(value) and any(c.isdigit() for c in value):
        raise ValueError("this name looks like a scan's short id")
    return value


async def branch_named(db: AsyncSession, project_id: uuid.UUID, name: str) -> Branch | None:
    """Return a project's branch by name."""
    found = await db.execute(
        select(Branch).where(Branch.project_id == project_id, Branch.name == name)
    )
    return found.scalar_one_or_none()


async def _by_name(db: AsyncSession, project_id: uuid.UUID, ref: str) -> uuid.UUID | None:
    tag = await db.scalar(
        select(ScanTag.scan_id).where(ScanTag.project_id == project_id, ScanTag.name == ref)
    )
    if tag is not None:
        return tag
    branch = await branch_named(db, project_id, ref)
    if branch is not None and branch.head_scan_id is None:
        raise ConflictProblem(
            f"The branch {branch.name} has no scan yet.", extra={"code": "empty_branch"}
        )
    return branch.head_scan_id if branch is not None else None


async def resolve(db: AsyncSession, project_id: uuid.UUID, ref: str) -> Scan:
    """Return the scan that ``ref`` means in a project.

    ``ref`` is a scan's id, its number (``14`` or ``#14``), the first 7 or more digits of its
    content id, a tag, or a branch, which means its newest scan.

    Raises:
        NotFoundProblem: Nothing in the project has this name.
        ConflictProblem: Several scans start with this short id, or the branch is empty.
    """
    ref = ref.strip()
    query = select(Scan).where(Scan.project_id == project_id)
    number = _NUMBER.match(ref)
    if number is not None:
        found = (await db.execute(query.where(Scan.number == int(number.group(1))))).scalars()
        scan = found.first()
        if scan is not None:
            return scan
    try:
        scan_id: uuid.UUID | None = uuid.UUID(ref)
    except ValueError:
        scan_id = await _by_name(db, project_id, ref)
    if scan_id is not None:
        scan = (await db.execute(query.where(Scan.id == scan_id))).scalar_one_or_none()
        if scan is not None:
            return scan
    if _SHORT_ID.match(ref.lower()):
        like = ref.lower()
        near = query.where(Scan.content_id >= like, Scan.content_id < like + "g").limit(2)
        scans = list((await db.execute(near)).scalars())
        if len(scans) > 1:
            raise ConflictProblem(
                "Several scans start with this short id; use more of it.",
                extra={"code": "ambiguous_ref"},
            )
        if scans:
            return scans[0]
    raise NotFoundProblem(REF_NOT_FOUND, extra={"code": "ref_not_found"})
