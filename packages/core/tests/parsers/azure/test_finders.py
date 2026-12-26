"""Which files of a stack are templates of their own."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from support.azure import arm, write

from stackweight.ingest.inventory import detect_stack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STORAGE = """resource a 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'a'
  location: 'westeurope'
  sku: { name: 'Standard_LRS' }
}
"""
GENERATED = {"metadata": {"_generator": {"name": "bicep", "version": "0.30.0"}}}


def roots(directory: Path) -> dict[str, list[str]]:
    found = detect_stack(directory).roots
    return {framework: [p.as_posix() for p in paths] for framework, paths in found.items()}


def template(name: str = "a", **sections: Any) -> dict[str, Any]:
    account = {
        "type": "Microsoft.Storage/storageAccounts",
        "apiVersion": "2023-05-01",
        "name": name,
        "location": "westeurope",
    }
    return arm([account], **sections)


def test_modules_shared_files_and_parameters_are_not_roots(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "main.bicep": "import { x } from 'shared/types.bicep'\n"
            "module a './modules/a.bicep' = { name: 'a' }\n",
            "modules/a.bicep": "module b '../modules/deep/b.bicep' = { name: 'b' }\n",
            "modules/deep/b.bicep": STORAGE,
            "shared/types.bicep": "@export()\nvar x = 1\n",
            "main.bicepparam": "using 'main.bicep'\n",
            "bicepconfig.json": "{}",
            "main.parameters.json": {"parameters": {}},
        },
    )
    assert roots(tmp_path) == {"bicep": ["main.bicep"]}


def test_comments_and_strings_do_not_confuse_the_finder(tmp_path: Path) -> None:
    text = """// module x 'gone.bicep' = {}
/* module y 'gone.bicep' = {} */
var pattern = '/*' // a string, not a comment
module a 'a.bicep' = { name: 'a' }
var other = '*/'
"""
    write(tmp_path, {"main.bicep": text, "a.bicep": STORAGE, "gone.bicep": STORAGE})
    assert roots(tmp_path) == {"bicep": ["gone.bicep", "main.bicep"]}


def test_two_deployments_of_one_module(tmp_path: Path) -> None:
    use = "module a '../modules/a.bicep' = { name: 'a' }\n"
    write(
        tmp_path,
        {"dev/main.bicep": use, "prod/main.bicep": use, "modules/a.bicep": STORAGE},
    )
    assert roots(tmp_path) == {"bicep": ["dev/main.bicep", "prod/main.bicep"]}
    stack = parse_stack(tmp_path, ParseOptions())
    assert {r.address for r in stack.resources} == {
        "bicep.dev/main.bicep:module.a.azurerm_storage_account.a",
        "bicep.prod/main.bicep:module.a.azurerm_storage_account.a",
    }


def test_the_compiled_template_is_skipped_and_the_scan_says_so(tmp_path: Path) -> None:
    write(tmp_path, {"main.bicep": STORAGE, "azuredeploy.json": template(**GENERATED)})
    assert roots(tmp_path) == {"bicep": ["main.bicep"]}
    stack = parse_stack(tmp_path, ParseOptions())
    assert [r.address for r in stack.resources] == ["bicep.azurerm_storage_account.a"]
    (warning,) = stack.warnings
    assert warning.code == "azure_compiled_skipped"
    assert "azuredeploy.json" in warning.message


def test_a_template_of_its_own_next_to_a_bicep_file_is_read(tmp_path: Path) -> None:
    write(tmp_path, {"main.bicep": STORAGE, "other.json": template("b")})
    assert roots(tmp_path) == {"bicep": ["main.bicep"], "arm": ["other.json"]}


def test_the_same_name_is_the_same_template(tmp_path: Path) -> None:
    """Output that was cleaned of its metadata must not count everything twice."""
    write(tmp_path, {"site.bicep": STORAGE, "site.json": template()})
    assert roots(tmp_path) == {"bicep": ["site.bicep"]}


def test_the_compiled_template_stands_in_for_missing_modules(tmp_path: Path) -> None:
    source = "module a 'br/public:avm/res/storage/storage-account:0.14.3' = { name: 'a' }\n"
    write(tmp_path, {"main.bicep": source, "main.json": template(**GENERATED)})
    stack = parse_stack(tmp_path, ParseOptions())
    assert [r.address for r in stack.resources] == ["bicep.azurerm_storage_account.a"]
    assert [w.code for w in stack.warnings] == ["azure_compiled_used"]


def test_linked_templates_are_not_roots(tmp_path: Path) -> None:
    def link(uri: str) -> dict[str, Any]:
        return {
            "type": "Microsoft.Resources/deployments",
            "apiVersion": "2022-09-01",
            "name": "d",
            "properties": {"templateLink": {"uri": uri}},
        }

    write(
        tmp_path,
        {
            "one/azuredeploy.json": arm([link("[uri(parameters('base'), 'nested/a.json')]")]),
            "one/nested/a.json": template(),
            "two/azuredeploy.json": arm(
                [link("[concat(parameters('base'), '/nestedtemplates/', parameters('kind'))]")]
            ),
            "two/nestedtemplates/b.json": template(),
            "two/createUiDefinition.json": {"$schema": "https://x/createUIDefinition.json#"},
            "package.json": {"name": "x"},
        },
    )
    assert roots(tmp_path) == {"arm": ["one/azuredeploy.json", "two/azuredeploy.json"]}


def test_a_broken_template_is_still_reported(tmp_path: Path) -> None:
    text = json.dumps(template(), indent=2).replace('"resources": [', '"resources": [,')
    write(tmp_path, {"azuredeploy.json": text, "good.json": template("b")})
    stack = parse_stack(tmp_path, ParseOptions())
    assert [r.name for r in stack.resources] == ["b"]
    warning = next(w for w in stack.warnings if w.code == "json_syntax")
    assert warning.origin is not None
    assert warning.origin.file == "azuredeploy.json"
    line = next(i for i, x in enumerate(text.splitlines(), 1) if "[," in x)
    assert warning.origin.line == line


def test_a_template_used_as_a_bicep_module_is_not_a_root(tmp_path: Path) -> None:
    link = {
        "type": "Microsoft.Resources/deployments",
        "apiVersion": "2022-09-01",
        "name": "linked",
        "properties": {"mode": "Incremental", "templateLink": {"relativePath": "more.json"}},
    }
    used = template("[parameters('name')]", parameters={"name": {"type": "string"}})
    used["resources"].append(link)
    write(
        tmp_path,
        {
            "main.bicep": "module a './modules/a.json' = { name: 'a', params: { name: 'one' } }\n",
            "modules/a.json": used,
            "modules/more.json": template("two"),
            "other.json": template("three"),
        },
    )
    assert roots(tmp_path) == {"bicep": ["main.bicep"], "arm": ["other.json"]}
    names = sorted(str(r.name) for r in parse_stack(tmp_path, ParseOptions()).resources)
    assert len(names) == 3
