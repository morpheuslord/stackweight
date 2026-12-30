#!/usr/bin/env python3
"""Hold the scanner image to its list of known holes.

    python tools/ci/scanner_holes.py trivy.json docker/scanner-holes.toml [--only-say]

Reads what ``trivy image --format json`` found. A critical hole that has a fix and is not on the
list ends with 1, and so does a line whose last day is over. Serious ones below that are counted.
With ``--only-say`` it says the same and ends with 0, for a pull request that changes no package.
"""

from __future__ import annotations

import datetime
import json
import sys
import tomllib
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any


def holes(report: Mapping[str, Any], severity: str) -> dict[str, set[str]]:
    """Return the packages of each hole of a severity that has a fix, by its id."""
    out: dict[str, set[str]] = {}
    for part in report.get("Results") or ():
        for one in part.get("Vulnerabilities") or ():
            if one["Severity"] == severity and one.get("FixedVersion"):
                name = f"{one['PkgName']} {one['InstalledVersion']} in {part['Target']}"
                out.setdefault(one["VulnerabilityID"], set()).add(name)
    return out


def listed(text: str) -> dict[str, dict[str, Any]]:
    """Return the lines of the list by the id of their hole.

    Raises:
        ValueError: A line lacks its reason or its last day.
    """
    out = {}
    for row in tomllib.loads(text).get("holes") or ():
        if len(str(row.get("reason") or "").strip()) < 10:
            msg = f"{row.get('id')} needs a reason"
            raise ValueError(msg)
        if not isinstance(row.get("until"), datetime.date):
            msg = f"{row['id']} needs a last day: until = 2027-02-01"
            raise ValueError(msg)
        out[row["id"]] = row
    return out


def wrong(
    found: Mapping[str, set[str]], known: Mapping[str, Mapping[str, Any]], today: datetime.date
) -> Iterator[str]:
    """Yield what stops a release."""
    for hole, packages in sorted(found.items()):
        row = known.get(hole)
        if row is None:
            names = ", ".join(sorted(packages))
            yield f"{hole} is critical, has a fix and is not on the list: {names}"
        elif row["until"] < today:
            yield f"{hole} was accepted until {row['until']}: {', '.join(sorted(packages))}"


def main(args: list[str]) -> int:
    """Read the files and say what is wrong."""
    only_say = "--only-say" in args
    report, known = [Path(a) for a in args if not a.startswith("--")]
    held = json.loads(report.read_text(encoding="utf-8"))
    rows = listed(known.read_text(encoding="utf-8"))
    critical, high = holes(held, "CRITICAL"), holes(held, "HIGH")
    bad = list(wrong(critical, rows, datetime.datetime.now(datetime.UTC).date()))
    gone = sorted(rows.keys() - critical.keys())
    sys.stdout.write(f"{len(critical)} critical and {len(high)} serious holes that have a fix\n")
    if gone:
        sys.stdout.write(
            f"::notice::No longer in the image, so take them off the list: {', '.join(gone)}\n"
        )
    if bad:
        sys.stdout.write(f"::{'warning' if only_say else 'error'}::{'%0A'.join(bad)}\n")
    return 1 if bad and not only_say else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
