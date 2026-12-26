"""Atheris fuzz target: the Ansible parser never raises on hostile playbook text."""

import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.parsers.ansible.parser import AnsibleParser
    from stackweight.parsers.base import ParseOptions

PARSER = AnsibleParser()


PLAYBOOK = """- hosts: all
  tasks:
    - import_tasks: tasks.yml
    - name: one
      amazon.aws.ec2_instance:
        name: "{{ name }}"
        instance_type: "{{ size | default('t3.micro') }}"
        region: us-east-1
      loop: "{{ many | default([1]) }}"
"""


def TestOneInput(data: bytes) -> None:
    """Parse arbitrary text as a playbook, or as a file that one uses."""
    provider = atheris.FuzzedDataProvider(data)
    kind = provider.ConsumeIntInRange(0, 3)
    text = provider.ConsumeUnicodeNoSurrogates(4096)
    files = [
        {"site.yml": text},
        {"site.yml": PLAYBOOK, "group_vars/all.yml": text},
        {"site.yml": PLAYBOOK, "tasks.yml": text},
        {"site.yml": PLAYBOOK, "inventory.ini": text},
    ][kind]
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(content, encoding="utf-8")
        PARSER.parse(Path(tmp), ParseOptions()).model_dump_json()


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
