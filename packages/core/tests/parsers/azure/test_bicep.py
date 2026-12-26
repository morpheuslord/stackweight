"""Bicep files: the language, its modules and its parameter files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.azure import by_address, only, outputs, parse, write

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import Source
from stackweight.parsers.base import ParseOptions

STORAGE = "Microsoft.Storage/storageAccounts@2023-05-01"
ACCOUNT = """
  location: 'westeurope'
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
"""


def values(tmp_path: Path, text: str, **files: str) -> dict[str, Any]:
    """Return the outputs of a file; ``shared_bicep="..."`` adds ``shared.bicep``."""
    named = {name.replace("__", "/").replace("_", "."): body for name, body in files.items()}
    return outputs(write(tmp_path, {"main.bicep": text, **named}), "main.bicep")


def run(
    tmp_path: Path, text: str, options: ParseOptions | None = None, **files: str
) -> ParsedStack:
    named = {name.replace("__", "/").replace("_", "."): body for name, body in files.items()}
    return parse(write(tmp_path, {"main.bicep": text, **named}), "main.bicep", options)


class TestText:
    """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/data-types#strings."""

    def test_strings(self, tmp_path: Path) -> None:
        text = r"""
var name = 'Bicep'
output escapes string = 'it\'s \${x} \u{1F4AA} \\ \n'
output nested string = '${name}: ${length([1, 2])} ${'inner ${name}'}'
output dollar string = '$name costs $5'
output multi string = '''
first 'quoted'
  ${name}
'''
output interpolated string = $'''hello ${name}'''
output doubled string = $$'''hello ${name} $${name}'''
"""
        assert values(tmp_path, text) == {
            "escapes": "it's ${x} \U0001f4aa \\ \n",
            "nested": "Bicep: 2 inner Bicep",
            "dollar": "$name costs $5",
            "multi": "first 'quoted'\n  ${name}\n",
            "interpolated": "hello Bicep",
            "doubled": "hello ${name} Bicep",
        }

    def test_comments_and_line_breaks(self, tmp_path: Path) -> None:
        text = """
#disable-next-line no-unused-vars
var a = [ // one per line
  1
  2 /* and
  a long one */
  3, 4
]
/* between */ var b = {
  a: 1, 'b-c': 2
  '${'d'}e': 3
}
output o object = { a: a, b: b, last: a[
  0
] }
"""
        assert values(tmp_path, text)["o"] == {
            "a": [1, 2, 3, 4],
            "b": {"a": 1, "b-c": 2, "de": 3},
            "last": 1,
        }


class TestExpressions:
    @pytest.mark.parametrize(
        ("expression", "result"),
        [
            ("2 + 3 * 4 - 6 / 2 % 4", 11),
            ("(2 + 3) * 4", 20),
            ("!false && 1 < 2 || false", True),
            ("1 < 2 ? 'a' : false ? 'b' : 'c'", "a"),
            ("1 > 2 ? 'a' : 1 > 3 ? 'b' : 'c'", "c"),
            ("null ?? null ?? 'x'", "x"),
            ("{ a: { b: [5, 6] } }.a.b[1]", 6),
            ("{ a: { b: [5, 6] } }['a'].b[?9]", None),
            ("{ a: null }.a.?b.c", None),
            ("{ a: 1 }.a!", 1),
            ("[...[1, 2], 3]", [1, 2, 3]),
            ("{ ...{ a: 1, b: 2 }, b: 3 }", {"a": 1, "b": 3}),
            ("[for i in range(0, 3): i * i]", [0, 1, 4]),
            ("[for (n, i) in ['a', 'b']: '${i}${n}']", ["0a", "1b"]),
            ("toObject([for n in ['a', 'b']: n], n => n, n => toUpper(n))", {"a": "A", "b": "B"}),
            ("sys.toLower('A')", "a"),
            ("any('x')", "x"),
        ],
    )
    def test_operators(self, tmp_path: Path, expression: str, result: object) -> None:
        # From the pages under .../azure/azure-resource-manager/bicep/operators.
        found = values(tmp_path, f"var o = {expression}\noutput o any = o")["o"]
        assert found == result
        assert type(found) is type(result)

    def test_lazy_values_and_order(self, tmp_path: Path) -> None:
        """A variable may use one declared later, and a branch not taken is not read."""
        text = """
var a = b
output o string = a == 'late' ? a : fail('no')
var b = 'late'
"""
        assert values(tmp_path, text) == {"o": "late"}

    def test_functions_and_types(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/user-defined-functions."""
        text = """
import { sizes, double as twice, sizeName } from 'shared.bicep'
import * as shared from 'shared.bicep'

type pair = {
  @description('left side')
  left: string
  right: (1 | 2 | 3)[]?
  *: string
}
type either = 'a' | 'b' | pair

@description('Joins two parts')
func join2(a string, b string) string => '${a}-${b}'
func nested(n int) object => { value: twice(n), name: join2('n', string(n)) }

param size sizeName = 'large'
output a object = nested(4)
output b int = sizes[size]
output c int = shared.double(shared.sizes.small)
"""
        shared = """
@export()
type sizeName = 'small' | 'large'
@export()
var sizes = { small: base, large: base * 8 }
var base = 2
@export()
func double(n int) int => n * factor
var factor = 2
"""
        assert values(tmp_path, text, shared_bicep=shared) == {
            "a": {"value": 8, "name": "n-4"},
            "b": 16,
            "c": 4,
        }

    def test_loaded_files(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/bicep-functions-files."""
        text = """
output a string = loadTextContent('data/a.txt')
output b object = loadJsonContent('data/b.json')
output c int = loadJsonContent('data/b.json', 'x.y[1]')
output d array = loadYamlContent('data/c.yaml').list
output e string = loadFileAsBase64('data/a.txt')
output f array = map(loadDirectoryFileInfo('./data/', '*.j?on'), file => file.relativePath)
output g object = loadDirectoryFileInfo('data')[0]
"""
        directory = write(
            tmp_path,
            {
                "main.bicep": text,
                "data/a.txt": "hello",
                "data/b.json": '{"x": {"y": [1, 2]}}',
                "data/c.yaml": "list: [a, 2, true]\n",
            },
        )
        assert outputs(directory, "main.bicep") == {
            "a": "hello",
            "b": {"x": {"y": [1, 2]}},
            "c": 2,
            "d": ["a", 2, True],
            "e": "aGVsbG8=",
            "f": ["data/b.json"],
            "g": {"relativePath": "data/a.txt", "baseName": "a.txt", "extension": ".txt"},
        }

    def test_yaml_is_read_as_version_1_2(self, tmp_path: Path) -> None:
        """``on`` and ``no`` are true and false only in YAML 1.1, which Bicep does not read."""
        text = """output a object = loadYamlContent('c.yaml')
output b array = filter(loadYamlContent('c.yaml').rows, row => row.on)
"""
        data = """on: true
country: no
time: 12:30:00
day: 2024-01-31
port: 010
mode: 0o17
empty:
rows:
  - {name: a, on: true}
  - {name: b, on: false}
"""
        directory = write(tmp_path, {"main.bicep": text, "c.yaml": data})
        found = outputs(directory, "main.bicep")
        rows = found["a"].pop("rows")
        assert found == {
            "a": {
                "on": True,
                "country": "no",
                "time": "12:30:00",
                "day": "2024-01-31",
                "port": 10,
                "mode": 15,
                "empty": None,
            },
            "b": [rows[0]],
        }

    def test_files_outside_the_stack_are_not_read(self, tmp_path: Path) -> None:
        (tmp_path / "secret.txt").write_text("top secret")
        text = f"""
resource a '{STORAGE}' = {{
  name: loadTextContent('../secret.txt')
  {ACCOUNT}
}}
"""
        stack = run(tmp_path / "stack", text)
        assert "top secret" not in stack.model_dump_json()
        name = only(stack, "azurerm_storage_account").attributes["name"]
        assert "outside the stack" in (name.reason or "")


class TestResources:
    def test_nested_parent_loops_and_conditions(self, tmp_path: Path) -> None:
        text = f"""
param extra bool = false
param names array = ['a', 'b']
resource accounts '{STORAGE}' = [for (n, i) in names: if (i < 5) {{
  name: 'st${{n}}'
  {ACCOUNT}
  resource blobs 'blobServices' = {{
    name: 'default'
    resource container 'containers' = {{ name: 'files' }}
  }}
}}]
resource logs 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {{
  name: '${{accounts[0].name}}/default/logs'
}}
resource never '{STORAGE}' = if (extra) {{
  name: 'stnever'
  {ACCOUNT}
}}
output first string = accounts[0]::blobs::container.name
"""
        stack = run(tmp_path, text)
        assert [r.address for r in stack.resources] == [
            "azurerm_storage_account.accounts[0]",
            "azurerm_storage_account.accounts[1]",
            "azurerm_storage_container.accounts/blobs/container[0]",
            "azurerm_storage_container.accounts/blobs/container[1]",
            "azurerm_storage_container.logs",
        ]
        assert {(e.source, e.target) for e in stack.edges} >= {
            (
                "azurerm_storage_container.accounts/blobs/container[1]",
                "azurerm_storage_account.accounts[1]",
            ),
            ("azurerm_storage_container.logs", "azurerm_storage_account.accounts[0]"),
        }

    def test_unknown_loop_is_one_resource_and_a_question(self, tmp_path: Path) -> None:
        text = f"""
param count int
resource a '{STORAGE}' = [for i in range(0, count): {{
  name: 'st${{i}}'
  {ACCOUNT}
}}]
"""
        stack = run(tmp_path, text)
        assert [r.address for r in stack.resources] == ["azurerm_storage_account.a[*]"]
        record = next(u for u in stack.unknowns if u.attribute == "count")
        assert (record.fillable, record.depends_on_vars) == (True, ["count"])
        stack = run(tmp_path, text, ParseOptions(var_overrides={"count": 3}))
        assert len(stack.resources) == 3
        assert not stack.unknowns

    def test_existing_resources_carry_no_cost(self, tmp_path: Path) -> None:
        text = """
resource shared 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: 'log-shared'
  scope: resourceGroup('rg-shared')
}
resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi'
  location: 'westeurope'
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: shared.id }
}
"""
        stack = run(tmp_path, text)
        found = by_address(stack)
        assert found["data.azurerm_log_analytics_workspace.shared"].mode == "data"
        assert [(e.source, e.target) for e in stack.edges] == [
            ("azurerm_application_insights.insights", "data.azurerm_log_analytics_workspace.shared")
        ]

    def test_an_existing_subnet_of_a_deployed_network_is_the_deployed_one(
        self, tmp_path: Path
    ) -> None:
        text = """
resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet'
  location: 'westeurope'
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [{ name: 'apps', properties: { addressPrefix: '10.0.0.0/24' } }]
  }
  resource apps 'subnets' existing = { name: 'apps' }
}
resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: 'nic'
  location: 'westeurope'
  properties: {
    ipConfigurations: [{ name: 'a', properties: { subnet: { id: vnet::apps.id } } }]
  }
}
"""
        stack = run(tmp_path, text)
        subnet = only(stack, "azurerm_subnet")
        assert (subnet.address, subnet.mode) == ("azurerm_subnet.vnet/apps", "managed")
        nic = only(stack, "azurerm_network_interface")
        assert nic.placement.subnet_id.value == subnet.address

    def test_sources(self, tmp_path: Path) -> None:
        text = f"""
param sku string = 'Standard_GRS'
param tier string
resource a '{STORAGE}' = {{
  name: 'st'
  location: 'westeurope'
  sku: {{ name: sku }}
  properties: {{ accessTier: tier }}
}}
"""
        stack = run(tmp_path, text, ParseOptions(var_overrides={"tier": "Cool"}))
        found = only(stack, "azurerm_storage_account").attributes
        assert found["account_replication_type"].source == Source.DEFAULT
        assert found["access_tier"].source == Source.VARIABLE
        assert found["name"].source == Source.CODE
        assert found["name"].origin is not None
        assert (found["name"].origin.file, found["name"].origin.line) == ("main.bicep", 4)


MODULE = f"""
param name string
param location string = resourceGroup().location
resource a '{STORAGE}' = {{
  name: name
  location: location
  kind: 'StorageV2'
  sku: {{ name: 'Standard_LRS' }}
}}
output id string = a.id
output name string = a.name
"""


class TestModules:
    def test_modules_scopes_and_outputs(self, tmp_path: Path) -> None:
        text = """
targetScope = 'subscription'
resource groups 'Microsoft.Resources/resourceGroups@2024-03-01' = [for r in ['north', 'west']: {
  name: 'rg-${r}'
  location: '${r}europe'
}]
module files 'modules/files.bicep' = [for (r, i) in ['north', 'west']: {
  name: 'files-${r}'
  scope: groups[i]
  params: { name: 'st${r}' }
}]
output names array = [for i in range(0, 2): files[i].outputs.name]
output id string = files[1].outputs.id
"""
        directory = write(tmp_path, {"main.bicep": text, "modules/files.bicep": MODULE})
        found = outputs(directory, "main.bicep")
        assert found["names"] == ["stnorth", "stwest"]
        assert found["id"].endswith(
            "/resourceGroups/rg-west/providers/Microsoft.Storage/storageAccounts/stwest"
        )
        stack = parse(directory, "main.bicep")
        accounts = by_address(stack)
        assert {
            f"module.files[{i}].azurerm_storage_account.a": region
            for i, region in enumerate(["northeurope", "westeurope"])
        } == {
            a: r.placement.region.value
            for a, r in accounts.items()
            if r.type == "azurerm_storage_account"
        }
        assert not stack.unknowns
        assert not stack.warnings
        assert stack.inventory.files_parsed == 2

    def test_a_json_template_as_a_module(self, tmp_path: Path) -> None:
        template = """{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "parameters": {"name": {"type": "string"}},
  "resources": [{
    "type": "Microsoft.Storage/storageAccounts", "apiVersion": "2023-05-01",
    "name": "[parameters('name')]", "location": "westeurope",
    "sku": {"name": "Standard_LRS"}, "kind": "StorageV2"
  }]
}"""
        text = "module old 'old.json' = { name: 'old', params: { name: 'stold' } }"
        stack = run(tmp_path, text, old_json=template)
        assert set(by_address(stack)) == {"module.old.azurerm_storage_account.stold"}

    @pytest.mark.parametrize(
        "source",
        [
            "br/public:avm/res/storage/storage-account:0.14.3",
            "br:contoso.azurecr.io/bicep/storage:v1",
            "ts:00000000-0000-0000-0000-000000000000/rg/storage:v1",
        ],
    )
    def test_registry_modules_are_reported_and_never_fetched(
        self, tmp_path: Path, source: str
    ) -> None:
        text = f"""
module far '{source}' = {{ name: 'far', params: {{ name: 'st' }} }}
module near 'files.bicep' = {{ name: 'near', params: {{ name: far.outputs.name }} }}
"""
        stack = run(tmp_path, text, files_bicep=MODULE)
        (found,) = stack.resources
        assert found.address == "module.near.azurerm_storage_account.a"
        assert found.attributes["name"].is_unknown
        (warning,) = [w for w in stack.warnings if w.code == "azure_module_not_in_stack"]
        assert source in warning.message
        assert warning.origin is not None
        assert warning.origin.line == 2

    def test_a_module_that_uses_itself(self, tmp_path: Path) -> None:
        text = f"""
module again 'main.bicep' = {{ name: 'again' }}
resource a '{STORAGE}' = {{
  name: 'st'
  {ACCOUNT}
}}
"""
        stack = run(tmp_path, text)
        assert "azurerm_storage_account.a" in by_address(stack)
        assert stack.warnings


class TestParameterFiles:
    """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/parameter-files."""

    TEMPLATE = f"""
param name string
param sku string = 'Standard_LRS'
resource a '{STORAGE}' = {{
  name: name
  location: 'westeurope'
  kind: 'StorageV2'
  sku: {{ name: sku }}
}}
"""

    def test_bicepparam_with_variables_and_imports(self, tmp_path: Path) -> None:
        text = """
using './main.bicep'
import { suffix } from 'shared.bicep'
var base = 'stfiles'
param name = '${base}${suffix}'
param sku = toUpper('premium') == 'PREMIUM' ? 'Premium_LRS' : 'Standard_LRS'
"""
        directory = write(
            tmp_path,
            {
                "main.bicep": self.TEMPLATE,
                "main.bicepparam": text,
                "shared.bicep": "@export()\nvar suffix = 'prod'",
            },
        )
        found = only(parse(directory, "main.bicep"), "azurerm_storage_account").attributes
        assert found["name"].value == "stfilesprod"
        assert found["account_tier"].value == "Premium"

    def test_environment_values_are_never_read_from_this_machine(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("STORAGE_NAME", "leaked")
        text = """
using 'main.bicep'
param name = readEnvironmentVariable('STORAGE_NAME')
param sku = readEnvironmentVariable('SKU', 'Standard_ZRS')
"""
        directory = write(tmp_path, {"main.bicep": self.TEMPLATE, "main.bicepparam": text})
        stack = parse(directory, "main.bicep")
        assert "leaked" not in stack.model_dump_json()
        found = only(stack, "azurerm_storage_account").attributes
        assert found["name"].is_unknown
        assert found["account_replication_type"].value == "ZRS"

    def test_a_named_file_for_one_environment(self, tmp_path: Path) -> None:
        directory = write(
            tmp_path,
            {
                "main.bicep": self.TEMPLATE,
                "main.dev.bicepparam": "using 'main.bicep'\nparam name = 'stdev'",
            },
        )
        assert any(u.fillable for u in parse(directory, "main.bicep").unknowns)
        options = ParseOptions(var_files=[Path("main.dev.bicepparam")])
        found = only(parse(directory, "main.bicep", options), "azurerm_storage_account")
        assert found.attributes["name"].value == "stdev"

    def test_a_json_parameter_file_works_too(self, tmp_path: Path) -> None:
        directory = write(
            tmp_path,
            {
                "main.bicep": self.TEMPLATE,
                "main.parameters.json": {"parameters": {"name": {"value": "stjson"}}},
            },
        )
        found = only(parse(directory, "main.bicep"), "azurerm_storage_account")
        assert found.attributes["name"].value == "stjson"


class TestBrokenFiles:
    def test_one_broken_statement(self, tmp_path: Path) -> None:
        text = f"""
param a string = 'x'
var broken = [1, 2
resource ok '{STORAGE}' = {{
  name: 'stok'
  {ACCOUNT}
}}
"""
        stack = run(tmp_path, text)
        assert only(stack, "azurerm_storage_account").attributes["name"].value == "stok"
        warning = next(w for w in stack.warnings if w.code == "bicep_syntax")
        assert warning.origin is not None
        assert warning.origin.file == "main.bicep"
        assert warning.origin.line in (3, 4)

    def test_a_string_with_no_end(self, tmp_path: Path) -> None:
        stack = run(tmp_path, "var a = 'open\nparam b string\nparam c string = 'x'\n")
        warning = next(w for w in stack.warnings if w.code == "bicep_syntax")
        assert warning.origin is not None
        assert warning.origin.line == 1

    def test_a_file_that_is_no_bicep(self, tmp_path: Path) -> None:
        stack = run(tmp_path, "\x00\x01 this { is not ] bicep ''' \n" * 20)
        assert stack.resources == []
        assert stack.warnings


def test_an_existing_resource_asks_for_nothing(tmp_path: Path) -> None:
    """The template only names it: its size and kind are not gaps a person could fill."""
    text = """resource disk 'Microsoft.Compute/disks@2024-03-02' existing = {
  name: 'made-elsewhere'
}
resource ip 'Microsoft.Network/publicIPAddresses@2024-05-01' existing = {
  name: 'made-elsewhere'
}
"""
    stack = parse(write(tmp_path, {"main.bicep": text}), "main.bicep")
    assert [u for u in stack.unknowns if u.address] == []
    assert "disk_size_gb" not in only(stack, "azurerm_managed_disk").attributes
    assert "allocation_method" not in only(stack, "azurerm_public_ip").attributes


def test_a_resource_deployed_again_is_still_one(tmp_path: Path) -> None:
    """Azure knows a resource by its id: the second deployment changes the first one's result."""
    module = """param name string
param size int
param unique string = newGuid()
resource disk 'Microsoft.Compute/disks@2024-03-02' = {
  name: name
  location: 'eastus'
  sku: { name: 'Premium_LRS' }
  properties: { diskSizeGB: size, creationData: { createOption: 'Empty' } }
}
resource other 'Microsoft.Compute/disks@2024-03-02' = {
  name: 'disk-${unique}'
  location: 'eastus'
  sku: { name: 'Premium_LRS' }
  properties: { diskSizeGB: 32, creationData: { createOption: 'Empty' } }
}
"""
    main = """module a 'disk.bicep' = { name: 'a', params: { name: 'data', size: 128 } }
module b 'disk.bicep' = { name: 'b', params: { name: 'data', size: 256 } }
module c 'disk.bicep' = {
  name: 'c'
  scope: resourceGroup('two')
  params: { name: 'data', size: 64 }
}
"""
    files = {"main.bicep": main, "disk.bicep": module}
    stack = parse(write(tmp_path, files), "main.bicep")
    sizes = [r.attributes["disk_size_gb"].value for r in stack.resources]
    assert sorted(sizes) == [32, 32, 32, 64, 256]
