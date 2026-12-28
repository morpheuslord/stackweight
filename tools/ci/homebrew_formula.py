"""Write the Homebrew formula of a release from its checksums.

Usage: ``python tools/ci/homebrew_formula.py SHA256SUMS BASE_URL``. ``SHA256SUMS`` is the output
of ``sha256sum`` over the release assets, and ``BASE_URL`` is the address they are downloaded
from, which ends in the tag, such as
``https://github.com/morpheuslord/stackweight/releases/download/v1.2.0``. Homebrew reads the
version from it. The formula goes to standard output.

The release workflow attaches the result to the release as ``stackweight.rb``, and the tap takes
it from there (``packaging/homebrew/tap``).
"""

from __future__ import annotations

import pathlib
import re
import sys
from collections.abc import Mapping

ASSETS = {"arm": "stackweight-agent-macos-arm64", "intel": "stackweight-agent-macos-x86_64"}

_LINE = re.compile(r"^(?P<digest>[0-9a-f]{64}) [ *](?P<name>\S+)$")
_BASE_URL = re.compile(r"^(https|file)://[A-Za-z0-9._/~-]+/v[0-9][A-Za-z0-9.-]*$")

_FORMULA = """\
# Written by Stackweight's release workflow. The next release replaces this file; change
# tools/ci/homebrew_formula.py in https://github.com/morpheuslord/stackweight instead.
class Stackweight < Formula
  desc "Estimate cost, load and bottlenecks from infrastructure code"
  homepage "https://morpheuslord.github.io/stackweight/"
  license "Apache-2.0"

  livecheck do
    url :stable
    strategy :github_latest
  end

  depends_on :macos

  # The rule allows no download per chip, since Homebrew's own formulae build from source.
  # rubocop:disable FormulaAudit/ComponentsOrder
  on_arm do
    url "{base_url}/{arm}"
    sha256 "{arm_digest}"
  end

  on_intel do
    url "{base_url}/{intel}"
    sha256 "{intel_digest}"
  end
  # rubocop:enable FormulaAudit/ComponentsOrder

  def install
    executable = Dir["stackweight-agent-macos-*"].first
    chmod 0755, executable
    bin.install executable => "stackweight"
    generate_completions_from_executable(bin/"stackweight", "completion")
  end

  test do
    assert_equal "stackweight #{{version}}", shell_output("#{{bin}}/stackweight --version").strip

    (testpath/"main.tf").write <<~HCL
      resource "aws_instance" "web" {{
        instance_type = "t3.micro"
        ami           = "ami-12345678"
      }}
    HCL
    system bin/"stackweight", "parse", testpath, "--out", testpath/"stack.json"
    assert_match "aws_instance.web", (testpath/"stack.json").read
  end
end
"""


def checksums(text: str) -> dict[str, str]:
    """Return the digest of each file in the output of ``sha256sum``."""
    found = (_LINE.match(line) for line in text.splitlines())
    return {match["name"]: match["digest"] for match in found if match}


def formula(digests: Mapping[str, str], base_url: str) -> str:
    """Return the formula for the assets at ``base_url``.

    Raises:
        ValueError: An executable has no checksum, or the address names no tag.
    """
    if not _BASE_URL.match(base_url):
        raise ValueError(f"{base_url!r} is not an https or file address that ends in a tag")
    missing = [name for name in ASSETS.values() if name not in digests]
    if missing:
        raise ValueError(f"no checksum for {', '.join(missing)}")
    return _FORMULA.format(
        base_url=base_url,
        arm=ASSETS["arm"],
        arm_digest=digests[ASSETS["arm"]],
        intel=ASSETS["intel"],
        intel_digest=digests[ASSETS["intel"]],
    )


def main(argv: list[str]) -> int:
    """Write the formula for the checksums and address in ``argv``."""
    if len(argv) != 3:
        sys.stderr.write("usage: homebrew_formula.py SHA256SUMS BASE_URL\n")
        return 2
    try:
        text = formula(checksums(pathlib.Path(argv[1]).read_text(encoding="utf-8")), argv[2])
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
