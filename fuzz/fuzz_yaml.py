"""Atheris fuzz target: the safe YAML loader raises only its own errors."""

import contextlib
import sys

import atheris

with atheris.instrument_imports():
    from stackweight.yamlsafe import YamlLoadError, load_yaml_all


def TestOneInput(data: bytes) -> None:
    """Load arbitrary text as a YAML stream."""
    text = atheris.FuzzedDataProvider(data).ConsumeUnicodeNoSurrogates(len(data))
    with contextlib.suppress(YamlLoadError):
        load_yaml_all(text)


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
