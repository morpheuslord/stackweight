"""Atheris fuzz target: the ARM and Bicep parsers never raise on hostile templates."""

import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.parsers.azure.parser import ArmParser, BicepParser
    from stackweight.parsers.base import ParseOptions

ARM = ArmParser()
BICEP = BicepParser()


def TestOneInput(data: bytes) -> None:
    """Parse arbitrary text as one template with a parameter file, in one of the languages."""
    provider = atheris.FuzzedDataProvider(data)
    bicep = provider.ConsumeBool()
    parameters = provider.ConsumeUnicodeNoSurrogates(512)
    text = provider.ConsumeUnicodeNoSurrogates(4096)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        name = "main.bicep" if bicep else "main.json"
        (root / name).write_text(text, encoding="utf-8")
        given = "main.bicepparam" if bicep else "main.parameters.json"
        (root / given).write_text(parameters, encoding="utf-8")
        (BICEP if bicep else ARM).parse(root / name, ParseOptions())


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
