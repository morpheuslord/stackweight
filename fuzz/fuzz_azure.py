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


ARM_TEMPLATE = """{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "parameters": {"name": {"type": "string", "defaultValue": "a"}},
  "resources": [{"type": "Microsoft.Storage/storageAccounts", "apiVersion": "2023-01-01",
    "name": "[parameters('name')]", "location": "eastus", "sku": {"name": "Standard_LRS"}}]
}"""
BICEP_TEMPLATE = """param name string = 'a'
resource store 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: name
  location: 'eastus'
  sku: { name: 'Standard_LRS' }
}
"""


def TestOneInput(data: bytes) -> None:
    """Parse arbitrary text as a template, or as the parameter file of one that is right."""
    provider = atheris.FuzzedDataProvider(data)
    kind = provider.ConsumeIntInRange(0, 3)
    text = provider.ConsumeUnicodeNoSurrogates(4096)
    files = [
        {"main.json": text},
        {"main.bicep": text},
        {"main.json": ARM_TEMPLATE, "main.parameters.json": text},
        {"main.bicep": BICEP_TEMPLATE, "main.bicepparam": text},
    ][kind]
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in files.items():
            (Path(tmp) / name).write_text(content, encoding="utf-8")
        parser = BICEP if "main.bicep" in files else ARM
        parser.parse(Path(tmp) / next(iter(files)), ParseOptions()).model_dump_json()


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
