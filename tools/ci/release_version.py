"""Check a release tag against the package version and print the release's outputs.

Usage: ``python tools/ci/release_version.py TAG``. The tag and ``stackweight.__version__`` are
compared as PEP 440 versions, so ``v1.0.0-dev-1`` matches ``1.0.0.dev1``. On a match it prints
``version=<package version>`` and ``prerelease=true|false`` (a, b, rc and dev releases are
pre-releases) for ``$GITHUB_OUTPUT``; otherwise it explains the mismatch and exits 1.
"""

from __future__ import annotations

import sys

from packaging.version import InvalidVersion, Version

from stackweight import __version__


def check(tag: str, version: str) -> tuple[str, bool]:
    """Return the package version and whether it is a pre-release, if the tag matches it.

    Raises:
        ValueError: The tag is not a version, or it names another version.
    """
    raw = tag.removeprefix("v")
    try:
        tagged = Version(raw)
    except InvalidVersion as exc:
        raise ValueError(f"tag {tag} is not a PEP 440 version") from exc
    package = Version(version)
    if tagged != package:
        raise ValueError(
            f"tag {tag} is version {tagged}, but stackweight.__version__ is {package}; "
            f"tag v{package} instead, or set __version__ in "
            f"packages/core/src/stackweight/version.py to {tagged} and tag that commit"
        )
    return version, package.is_prerelease


def main(argv: list[str]) -> int:
    """Run the check for the tag in ``argv``."""
    if len(argv) != 2:
        sys.stderr.write("usage: release_version.py TAG\n")
        return 2
    try:
        version, prerelease = check(argv[1], __version__)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    sys.stdout.write(f"version={version}\nprerelease={'true' if prerelease else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
