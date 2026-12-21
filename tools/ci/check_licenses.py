"""Check the licences of Stackweight's Python runtime dependencies.

Usage (from the repository root, with the environment synced)::

    uv export --all-packages --no-dev --no-emit-workspace --no-hashes \
        --format requirements-txt > requirements-runtime.txt
    uv run --no-sync python -I tools/ci/check_licenses.py requirements-runtime.txt

Each package named in the requirements file is looked up in the installed environment. Its
licence is read from the ``License-Expression`` field, then the ``License`` field, then the
licence classifiers. A package passes when every licence it names is permissive, or when it is
listed in ``WEAK_COPYLEFT`` (used unmodified as a library; see THIRD_PARTY_NOTICES.md). Any
other package, or one whose licence cannot be read, fails the check.

Only the standard library is used, so the check needs no extra tool.
"""

from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

PERMISSIVE = {
    "0BSD",
    "Apache-2.0",
    "Apache Software License",
    "BSD",
    "BSD License",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "CNRI-Python",
    "ISC",
    "ISC License",
    "ISC License (ISCL)",
    "MIT",
    "MIT License",
    "MIT-0",
    "PSF-2.0",
}
"""Licence names and SPDX ids that allow use in an Apache-2.0 project without conditions
beyond keeping notices."""

WEAK_COPYLEFT = {
    "certifi": "MPL-2.0",
    "dramatiq": "LGPL-3.0-or-later",
    "psycopg": "LGPL-3.0-only",
    "psycopg-binary": "LGPL-3.0-only",
}
"""Packages under a weak copyleft licence, reviewed and used unmodified as libraries."""

PLATFORM_ONLY: dict[str, str] = {
    # Installed only on Windows, so absent on the Linux CI runner; licences read from each
    # project's own metadata.
    "colorama": "BSD-3-Clause",
    "pywin32-ctypes": "BSD-3-Clause",
    "tzdata": "Apache-2.0",
}
"""Packages installed only on another platform, with the licence read from their project."""

_SPLIT = re.compile(r"\s+(?:OR|AND)\s+|[()]")


def _names(requirements: str) -> list[str]:
    out: list[str] = []
    for line in requirements.splitlines():
        text = line.strip()
        if not text or text.startswith(("#", "-", ".")):
            continue
        name = re.split(r"[=<>!~;\[ ]", text, maxsplit=1)[0]
        out.append(name.lower())
    return sorted(set(out))


def _licences(dist: metadata.Distribution) -> list[str]:
    md = dist.metadata
    expression = md.get("License-Expression")
    if expression:
        return [part.strip() for part in _SPLIT.split(expression) if part.strip()]
    text = (md.get("License") or "").strip()
    if text and "\n" not in text and len(text) <= 40:
        return [text]
    classifiers = [
        c.split("::")[-1].strip()
        for c in md.get_all("Classifier") or []
        if c.startswith("License ::") and c.strip() != "License :: OSI Approved"
    ]
    return classifiers


def check(names: list[str]) -> list[str]:
    """Return one problem line per package that fails the check."""
    problems: list[str] = []
    for name in names:
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            if name in PLATFORM_ONLY:
                continue
            problems.append(f"{name}: not installed, so its licence cannot be read")
            continue
        found = _licences(dist)
        if name in WEAK_COPYLEFT:
            continue
        if not found:
            problems.append(f"{name}: no licence in the package metadata")
        elif not all(item in PERMISSIVE for item in found):
            problems.append(f"{name}: {' / '.join(found)} needs review")
    return problems


def main(argv: list[str]) -> int:
    """Run the check on the requirements file named in ``argv``."""
    if len(argv) != 2:
        sys.stderr.write("usage: check_licenses.py REQUIREMENTS_FILE\n")
        return 2
    names = _names(Path(argv[1]).read_text(encoding="utf-8"))
    problems = check(names)
    for line in problems:
        sys.stderr.write(f"{line}\n")
    sys.stdout.write(f"{len(names)} packages checked, {len(problems)} problems\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
