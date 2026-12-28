"""Templates written to break the reader must end quickly, with a warning or a reason."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from support.azure import SCHEMA, arm, parse, write

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

SECONDS = 8
"""Processor time no template may take more of, on a slow machine too."""


def account(name: Any, **extra: Any) -> dict[str, Any]:
    return {
        "type": "Microsoft.Storage/storageAccounts",
        "apiVersion": "2023-05-01",
        "name": name,
        "location": "westeurope",
        **extra,
    }


def timed(directory: Path, root: str) -> ParsedStack:
    start = time.process_time()
    stack = parse(directory, root)
    assert time.process_time() - start < SECONDS
    return stack


def reasons(stack: ParsedStack) -> str:
    found = [w.message for w in stack.warnings] + [u.reason for u in stack.unknowns]
    for resource in stack.resources:
        found += [v.reason or "" for v in resource.attributes.values()]
    return " | ".join(found)


def doubling(times: int) -> dict[str, str]:
    """Variables that each hold the one before twice: 2 to the power of ``times`` characters."""
    out = {"v0": "x"}
    for i in range(1, times):
        out[f"v{i}"] = f"[concat(variables('v{i - 1}'), variables('v{i - 1}'))]"
    return out


def lists(times: int) -> dict[str, Any]:
    out: dict[str, Any] = {"v0": ["x"]}
    for i in range(1, times):
        out[f"v{i}"] = [f"[variables('v{i - 1}')]"] * 10
    return out


ARM: dict[str, dict[str, Any]] = {
    "text bomb": arm([account("[variables('v63')]")], variables=doubling(64)),
    "list bomb": arm(
        [account("[length(string(variables('v11')))]")],
        variables=lists(12),
    ),
    "deep call": arm([account("[" + "concat(" * 3000 + "'a'" + ")" * 3000 + "]")]),
    "long chain": arm(
        [account("[variables('v2999')]")],
        variables={
            "v0": "a",
            **{f"v{i}": f"[concat(variables('v{i - 1}'))]" for i in range(1, 3000)},
        },
    ),
    "huge copy": arm(
        [account("[concat('s', copyIndex())]", copy={"name": "c", "count": 2_000_000_000})]
    ),
    "huge variable copy": arm(
        [account("[variables('x')[0]]")],
        variables={"copy": [{"name": "x", "count": 999_999_999, "input": "a"}]},
    ),
    "copy in copy": arm(
        [
            account(
                "[concat('s', copyIndex())]",
                copy={"name": "c", "count": 800},
                properties={
                    "copy": [
                        {
                            "name": "a",
                            "count": 800,
                            "input": {
                                "copy": [{"name": "b", "count": 800, "input": "[copyIndex('b')]"}]
                            },
                        }
                    ]
                },
            )
        ]
    ),
    "range bomb": arm([account("[string(range(0, 10000))]")]),
    "padding": arm([account("[padLeft('a', 2000000000)]")]),
    "replace bomb": arm(
        [account("[replace(variables('v19'), 'x', variables('v19'))]")], variables=doubling(20)
    ),
    "negative count": arm([account("s", copy={"name": "c", "count": -5})]),
    "wrong shapes": {
        "$schema": SCHEMA,
        "parameters": [1, 2],
        "variables": "x",
        "functions": {"a": 1},
        "outputs": 7,
        "resources": [None, 5, [], {"type": 9}, {"name": {}}, account(["a"]), account({"b": 1})],
    },
}


@pytest.mark.no_cover
@pytest.mark.parametrize("name", ARM)
def test_arm(tmp_path: Path, name: str) -> None:
    stack = timed(write(tmp_path, {"t.json": ARM[name]}), "t.json")
    assert len(stack.resources) <= 10_000
    size = len(stack.model_dump_json())
    assert size < 20_000_000


@pytest.mark.no_cover
def test_a_limit_gives_its_reason(tmp_path: Path) -> None:
    for name in ("text bomb", "list bomb", "deep call", "huge copy", "padding"):
        directory = write(tmp_path / name.replace(" ", "-"), {"t.json": ARM[name]})
        assert reasons(timed(directory, "t.json")).strip(" |"), name


@pytest.mark.no_cover
def test_deeply_nested_json(tmp_path: Path) -> None:
    text = '{"$schema": "' + SCHEMA + '", "resources": ' + "[" * 100_000 + "]" * 100_000 + "}"
    stack = timed(write(tmp_path, {"t.json": text}), "t.json")
    assert stack.resources == []
    assert stack.warnings


@pytest.mark.no_cover
def test_deployments_that_multiply(tmp_path: Path) -> None:
    """Six levels of ten nested deployments each would be a million deployments."""
    template = arm([account("st")])
    for _ in range(6):
        template = arm(
            [
                {
                    "type": "Microsoft.Resources/deployments",
                    "apiVersion": "2022-09-01",
                    "name": "[concat('d', copyIndex())]",
                    "copy": {"name": "c", "count": 10},
                    "properties": {
                        "expressionEvaluationOptions": {"scope": "inner"},
                        "template": template,
                    },
                }
            ]
        )
    stack = timed(write(tmp_path, {"t.json": template}), "t.json")
    assert "more than 5000 deployments" in reasons(stack)
    assert len(stack.warnings) < 10


@pytest.mark.no_cover
def test_templates_that_link_to_each_other(tmp_path: Path) -> None:
    def link(path: str) -> dict[str, Any]:
        return {
            "type": "Microsoft.Resources/deployments",
            "apiVersion": "2022-09-01",
            "name": "d",
            "properties": {"templateLink": {"relativePath": path}},
        }

    write(
        tmp_path, {"a.json": arm([link("b.json"), account("sta")]), "b.json": arm([link("a.json")])}
    )
    stack = timed(tmp_path, "a.json")
    assert any(r.name == "sta" for r in stack.resources)
    assert stack.warnings


def test_a_link_out_of_the_stack_is_not_followed(tmp_path: Path) -> None:
    write(tmp_path, {"outside.json": arm([account("stolen")])})
    for path in ("../outside.json", str(tmp_path / "outside.json"), "x/../../outside.json"):
        inside = arm(
            [
                {
                    "type": "Microsoft.Resources/deployments",
                    "apiVersion": "2022-09-01",
                    "name": "d",
                    "properties": {"templateLink": {"relativePath": path}},
                }
            ]
        )
        stack = parse(write(tmp_path / "stack", {"t.json": inside}), "t.json")
        assert stack.resources == []


def test_a_symbolic_link_out_of_the_stack_is_not_followed(tmp_path: Path) -> None:
    write(
        tmp_path,
        {"outside.bicep": "resource a 'Microsoft.Storage/storageAccounts@2023-05-01' = {}"},
    )
    directory = write(tmp_path / "stack", {"main.bicep": "module m 'link.bicep' = { name: 'm' }"})
    (directory / "link.bicep").symlink_to(tmp_path / "outside.bicep")
    assert parse(directory, "main.bicep").resources == []


BICEP = {
    "deep brackets": "var a = " + "[" * 5000 + "]" * 5000,
    "deep parentheses": "var a = " + "(" * 5000 + "1" + ")" * 5000,
    "deep strings": "var a = " + "'${" * 3000 + "1" + "}'" * 3000,
    "long operators": "var a = " + "1 + " * 20_000 + "1\noutput b int = a",
    "many minus signs": "var a = " + "-" * 20_000 + "1\noutput b int = a",
    "nested loops": "var a = "
    + "[for i in range(0, 10000): " * 4
    + "i"
    + "]" * 4
    + "\nresource r 'Microsoft.Storage/storageAccounts@2023-05-01' = { name: string(length(a)) }",
    "endless function": "func f(n int) int => f(n + 1)\n"
    "resource r 'Microsoft.Storage/storageAccounts@2023-05-01' = { name: string(f(1)) }",
    "growing reduce": "var a = reduce(range(0, 10000), 'x', (c, n) => '${c}${c}')\n"
    "resource r 'Microsoft.Storage/storageAccounts@2023-05-01' = { name: a }",
    "deep types": "type a = " + "(" * 5000 + "int" + ")" * 5000,
    "many marks in a type": "type a = " + "!" * 50_000 + "int",
    "a sign without a number": "type a = -string\nparam b string = 'x'",
    "deep conditions": "var a = " + "true ? 1 : " * 20_000 + "2",
    "deep objects": "var a = " + "{ a: " * 5000 + "1" + " }" * 5000,
    "deep lambdas": "var a = " + "map([1], x => " * 3000 + "1" + ")" * 3000,
    "deep imports": "import " + "{ a as b, " * 30_000,
    "only quotes": "'" * 50_000,
    "open comment": "/*" * 50_000,
    "backslashes": "var a = '" + "\\" * 50_001,
    "decorators": "@a()\n" * 20_000,
}


@pytest.mark.no_cover
@pytest.mark.parametrize("name", BICEP)
def test_bicep(tmp_path: Path, name: str) -> None:
    stack = timed(write(tmp_path, {"main.bicep": BICEP[name]}), "main.bicep")
    assert len(stack.model_dump_json()) < 5_000_000


@pytest.mark.no_cover
def test_finding_roots_in_hostile_files(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "a.bicep": "import {" * 60_000,
            "b.bicep": "module x " * 60_000,
            "c.json": '{"$schema": "deploymentTemplate.json", "a": "' + "a/" * 200_000 + '"}',
            "d.json": "[" * 200_000 + "deploymentTemplate.json",
            "f.bicep": "/*" * 100_000,
            "g.bicep": "\n" * 200_000 + "import {\n" * 50_000,
            "h.bicep": "resource x 'a@1' = {\n b: '/*'\n}\n" * 10_000,
            "e.bicep": "resource a 'Microsoft.Storage/storageAccounts@2023-05-01' = { name: 'a' }",
        },
    )
    start = time.process_time()
    stack = parse_stack(tmp_path, ParseOptions())
    assert time.process_time() - start < SECONDS
    assert any(r.name.endswith("a") for r in stack.resources)


def test_random_damage_never_raises(tmp_path: Path) -> None:
    """Cutting a real template anywhere gives a result or a warning, never an error."""
    fixture = Path(__file__).parents[2] / "fixtures" / "stacks"
    for name in ("bicep/azure_web/web.bicep", "arm/azure_events/azuredeploy.json"):
        source = (fixture / name).read_text(encoding="utf-8")
        for at in range(1, len(source), max(1, len(source) // 60)):
            root = f"cut{at}{Path(name).suffix}"
            for text in (source[:at], source[:at] + source[at + 7 :]):
                (tmp_path / root).write_text(text, encoding="utf-8")
                json.loads(parse(tmp_path, root).model_dump_json())


def test_a_parameter_file_that_is_not_text_is_told_and_ends_nothing(tmp_path: Path) -> None:
    template = arm(
        [account("kept", sku={"name": "[parameters('kind')]"})],
        parameters={"kind": {"type": "string", "defaultValue": "Standard_LRS"}},
    )
    write(tmp_path, {"azuredeploy.json": template})
    broken = tmp_path / "azuredeploy.parameters.json"
    broken.write_bytes('{"parameters": {"kind": {"value": "Premium_ZRSé"}}}'.encode("latin-1"))
    for options in (ParseOptions(), ParseOptions(var_files=[Path(broken.name)])):
        stack = parse_stack(tmp_path, options)
        assert len(stack.resources) == 1
        (warning,) = [w for w in stack.warnings if w.code == "azure_parameters"]
        assert warning.origin is not None
        assert warning.origin.file == broken.name
        assert "is not text" in warning.message


def test_an_import_that_cannot_be_read_is_told(tmp_path: Path) -> None:
    """What hangs on it is counted: nobody can say whether its condition holds."""
    use = (
        "import { small } from 'shared.bicep'\n"
        "resource d 'Microsoft.Compute/disks@2024-03-02' = if (small) {\n"
        "  name: 'd'\n  location: 'eastus'\n  sku: { name: 'Premium_LRS' }\n"
        "  properties: { diskSizeGB: 64, creationData: { createOption: 'Empty' } }\n}\n"
    )
    write(tmp_path, {"main.bicep": use})
    (tmp_path / "shared.bicep").write_bytes("@export()\nvar small = false // é\n".encode("latin-1"))
    stack = parse_stack(tmp_path, ParseOptions())
    assert len(stack.resources) == 1
    (warning,) = stack.warnings
    assert (warning.code, warning.what) == ("azure_module_not_read", "shared.bicep")


def test_a_resource_named_after_itself_is_read(tmp_path: Path) -> None:
    text = (
        "resource a 'Microsoft.Storage/storageAccounts@2023-01-01' = {\n"
        "  name: a\n  location: a\n  sku: { name: 'Standard_LRS' }\n}\n"
    )
    write(tmp_path, {"main.bicep": text})
    stack = timed(tmp_path, "main.bicep")
    assert len(stack.resources) == 1
    assert "its name depends on itself" in reasons(stack)


def test_a_file_that_ends_in_the_word_resource_is_told(tmp_path: Path) -> None:
    text = "resource a 'Microsoft.Storage/storageAccounts@2023-01-01' = {\n  name: 'a'\n  resource"
    write(tmp_path, {"main.bicep": text})
    assert timed(tmp_path, "main.bicep").warnings
