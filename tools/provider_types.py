"""Write the list of resource types of a Terraform provider that the page What is missing uses.

The names come from the pages of the provider's documentation, in a checkout of its repository. A
page about IAM of a Google Cloud resource describes several types, so those pages are read.

    cd ~/src/terraform-provider-aws
    git log -1 --format='%h %cs' | python ~/stackweight/tools/provider_types.py .

Then run ``stackweight catalog missing --out docs/benchmarks/missing.md``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

_NAMES = {"aws": "aws", "azurerm": "azure", "google": "gcp"}
_PAGES = "website/docs/r/"
_TARGET = Path(__file__).parents[1] / "packages/core/src/stackweight/catalog/provider_types"
_IAM_TYPE = re.compile(r'^resource "(google_\w+_iam_\w+)"', re.MULTILINE)


def types_of(repo: Path, prefix: str) -> list[str]:
    """Return the resource types that the documentation in ``repo`` has pages for."""
    found: set[str] = set()
    for page in sorted((repo / _PAGES).iterdir()):
        name = re.sub(r"(\.html)?\.(markdown|md)$", "", page.name)
        name = name if name.startswith(prefix) else prefix + name
        if prefix == "google_" and name.endswith("_iam"):
            found.update(_IAM_TYPE.findall(page.read_text(encoding="utf-8")))
        else:
            found.add(name)
    return sorted(found)


def main(repo: Path, checked_out: str) -> None:
    """Write the list for the provider checked out at ``repo``, at the commit and day given."""
    short = repo.name.removeprefix("terraform-provider-")
    changes = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## (\d+\.\d+\.\d+) \((?!Unreleased)", changes, re.MULTILINE)
    commit, day = checked_out.split()
    data = {
        "provider": f"hashicorp/{short}",
        "version": released[0],
        "commit": commit,
        "date": day,
        "types": types_of(repo, f"{short}_"),
    }
    path = _TARGET / f"{_NAMES[short]}.json"
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    sys.stdout.write(f"wrote {path}: {len(data['types'])} types\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]).expanduser().resolve(), sys.stdin.read())
