"""Check that every part of a macOS executable runs on a given macOS version.

Usage: ``python tools/ci/macos_versions.py EXECUTABLE VERSION``. Runs where PyInstaller is
installed, and reads the executable that it made: the program itself and every library packed in
it name the oldest macOS they run on. A Python package can raise that with an update, and nobody
would notice on the newer macOS of the build runner.
"""

from __future__ import annotations

import pathlib
import sys
import tempfile
from collections.abc import Iterator

from macholib.mach_o import LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
from macholib.MachO import MachO
from PyInstaller.archive.readers import CArchiveReader

type Version = tuple[int, int]

_MAGIC = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def oldest(path: pathlib.Path) -> Version:
    """Return the oldest macOS that a Mach-O file runs on, for the chip that needs the newest."""
    found = [(0, 0)]
    for header in MachO(str(path)).headers:
        for load, command, _ in header.commands:
            if load.cmd == LC_BUILD_VERSION:
                number = int(command.minos)
            elif load.cmd == LC_VERSION_MIN_MACOSX:
                number = int(command.version)
            else:
                continue
            found.append((number >> 16, number >> 8 & 0xFF))
    return max(found)


def parts(executable: pathlib.Path) -> Iterator[tuple[str, Version]]:
    """Yield the name and the oldest macOS of the executable and of each library in it."""
    yield executable.name, oldest(executable)
    archive = CArchiveReader(str(executable))
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / "part"
        for name, entry in archive.toc.items():
            if entry[-1] != "b":
                continue
            data = archive.extract(name)
            if data.startswith(_MAGIC):
                path.write_bytes(data)
                yield name, oldest(path)


def main(argv: list[str]) -> int:
    """Print what each part needs, and return 1 if one needs a newer macOS than allowed."""
    if len(argv) != 3:
        sys.stderr.write("usage: macos_versions.py EXECUTABLE VERSION\n")
        return 2
    major, _, minor = argv[2].partition(".")
    allowed = (int(major), int(minor or 0))
    found = sorted(parts(pathlib.Path(argv[1])), key=lambda part: part[1])
    for name, version in found:
        sys.stdout.write(f"{version[0]}.{version[1]}  {name}\n")
    if len(found) < 2:
        sys.stderr.write("found no library in the executable\n")
        return 1
    newer = [name for name, version in found if version > allowed]
    if newer:
        sys.stderr.write(f"need a newer macOS than {argv[2]}: {', '.join(newer)}\n")
    return 1 if newer else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
