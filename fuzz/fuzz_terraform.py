"""Atheris fuzz target: the Terraform parser never raises on hostile configuration text."""

import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.parsers.base import ParseOptions
    from stackweight.parsers.terraform.parser import TerraformParser

PARSER = TerraformParser()


def TestOneInput(data: bytes) -> None:
    """Parse arbitrary text as a single main.tf file."""
    text = atheris.FuzzedDataProvider(data).ConsumeUnicodeNoSurrogates(4096)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "main.tf").write_text(text, encoding="utf-8")
        PARSER.parse(root, ParseOptions()).model_dump_json()


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
