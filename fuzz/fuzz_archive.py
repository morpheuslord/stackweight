"""Atheris fuzz target: the safe archive extractor must refuse or extract, never crash."""

import io
import sys
import tempfile
import zipfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.ingest.archive import ArchiveLimits, ArchiveRejected, extract_archive

LIMITS = ArchiveLimits(max_entries=200, max_extracted_bytes=1 << 20)


def TestOneInput(data: bytes) -> None:
    """Feed arbitrary bytes, and a valid zip built from them, to the extractor."""
    fdp = atheris.FuzzedDataProvider(data)
    raw = fdp.ConsumeBytes(fdp.remaining_bytes() // 2)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        candidates = [raw]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            name = fdp.ConsumeUnicodeNoSurrogates(64) or "main.tf"
            zf.writestr(name, fdp.ConsumeBytes(fdp.remaining_bytes()))
        candidates.append(buf.getvalue())
        for i, blob in enumerate(candidates):
            archive = root / f"in{i}.zip"
            archive.write_bytes(blob)
            try:
                result = extract_archive(archive, root / f"out{i}", LIMITS)
            except ArchiveRejected:
                continue
            for written in result.written:
                resolved = (result.root / written).resolve()
                assert resolved.is_relative_to(result.root.resolve()), written


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
