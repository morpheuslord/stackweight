"""Write packages/core/README.md, the project page on PyPI, from the README.md at the root.

PyPI shows the README of the package that is uploaded and has no copy of the repository, so
links and images that are relative to the repository do not work there. This script makes them
absolute: images load from raw.githubusercontent.com, other files open on github.com.

    python tools/ci/pypi_readme.py           # write the file
    python tools/ci/pypi_readme.py --check   # exit 1 when it is out of date
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "README.md"
TARGET = ROOT / "packages" / "core" / "README.md"

REPOSITORY = "https://github.com/morpheuslord/stackweight"
RAW = "https://raw.githubusercontent.com/morpheuslord/stackweight/main"
HEADER = "<!-- Written by tools/ci/pypi_readme.py from the README.md at the root. -->\n\n"

_ABSOLUTE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//|#)", re.IGNORECASE)
_FENCE = re.compile(r"^(```|~~~)")
_MARKDOWN = re.compile(r"(?P<image>!?)\[(?P<text>(?:[^\[\]]|\[[^\]]*\])*)\]\((?P<url>[^()\s]+)\)")
_ATTRIBUTE = re.compile(r'(?P<name>src|srcset|href)="(?P<url>[^"]+)"')


def absolute(url: str, *, image: bool) -> str:
    """Return the address of a repository path on the web; absolute addresses are kept."""
    if _ABSOLUTE.match(url):
        return url
    path, separator, fragment = url.partition("#")
    if image:
        return f"{RAW}/{path}"
    kind = "tree" if (ROOT / path).is_dir() else "blob"
    return f"{REPOSITORY}/{kind}/main/{path}{separator}{fragment}"


def _markdown_link(match: re.Match[str]) -> str:
    image = bool(match["image"])
    text = match["text"] if image else _MARKDOWN.sub(_markdown_link, match["text"])
    return f"{match['image']}[{text}]({absolute(match['url'], image=image)})"


def _attribute(match: re.Match[str]) -> str:
    image = match["name"] != "href"
    return f'{match["name"]}="{absolute(match["url"], image=image)}"'


def _rewrite(text: str) -> str:
    return _ATTRIBUTE.sub(_attribute, _MARKDOWN.sub(_markdown_link, text))


def render(source: str) -> str:
    """Return the PyPI version of a README; fenced code blocks are left as they are.

    Text between code blocks is rewritten as a whole, because a link's text can run over a
    line break.
    """
    output: list[str] = []
    block: list[str] = []
    fenced = False
    for line in source.splitlines(keepends=True):
        if _FENCE.match(line):
            output.append("".join(block) if fenced else _rewrite("".join(block)))
            output.append(line)
            block = []
            fenced = not fenced
        else:
            block.append(line)
    output.append("".join(block) if fenced else _rewrite("".join(block)))
    return HEADER + "".join(output)


def main(argv: list[str]) -> int:
    """Write the file, or with ``--check`` report whether it matches."""
    text = render(SOURCE.read_text(encoding="utf-8"))
    if "--check" not in argv:
        TARGET.write_text(text, encoding="utf-8")
        return 0
    if TARGET.read_text(encoding="utf-8") == text:
        return 0
    sys.stderr.write("packages/core/README.md is out of date: run tools/ci/pypi_readme.py\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
