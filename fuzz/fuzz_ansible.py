"""Atheris fuzz target: the Ansible parser never raises on hostile playbook text."""

import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.parsers.ansible.parser import AnsibleParser
    from stackweight.parsers.base import ParseOptions

PARSER = AnsibleParser()


def TestOneInput(data: bytes) -> None:
    """Parse arbitrary text as a playbook and as a group_vars file."""
    provider = atheris.FuzzedDataProvider(data)
    playbook = provider.ConsumeUnicodeNoSurrogates(4096)
    variables = provider.ConsumeUnicodeNoSurrogates(1024)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "site.yml").write_text(playbook, encoding="utf-8")
        (root / "group_vars").mkdir()
        (root / "group_vars" / "all.yml").write_text(variables, encoding="utf-8")
        PARSER.parse(root, ParseOptions())


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
