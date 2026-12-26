"""Atheris fuzz target: the YAML loader raises only its own errors, and its data can be written."""

import contextlib
import json
import sys

import atheris

with atheris.instrument_imports():
    from stackweight.yamlsafe import YamlLoadError, compose_yaml, load_yaml_all


def TestOneInput(data: bytes) -> None:
    """Load arbitrary text as a YAML stream, and as one document's nodes."""
    text = atheris.FuzzedDataProvider(data).ConsumeUnicodeNoSurrogates(len(data))
    with contextlib.suppress(YamlLoadError):
        loaded = load_yaml_all(text)
        json.dumps(loaded, default=repr, ensure_ascii=False, skipkeys=True).encode()
    with contextlib.suppress(YamlLoadError):
        compose_yaml(text)


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
