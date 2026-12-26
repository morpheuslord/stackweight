"""ARM JSON templates: what each part of a template does to the resources."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.azure import arm, by_address, only, outputs, parse, write

from stackweight.catalog.loader import Catalog
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import Source
from stackweight.parsers.azure.arm.reader import JsonError, read_json
from stackweight.parsers.base import ParseOptions
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.model import Scenario

STORAGE = "Microsoft.Storage/storageAccounts"


def account(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": STORAGE,
        "apiVersion": "2023-05-01",
        "name": name,
        "location": "westeurope",
        "sku": {"name": "Standard_LRS"},
        "kind": "StorageV2",
        **extra,
    }


def nested(
    name: str, template: dict[str, Any], *, scope: str | None = "inner", **extra: Any
) -> dict[str, Any]:
    properties: dict[str, Any] = {"mode": "Incremental", "template": template}
    if scope is not None:
        properties["expressionEvaluationOptions"] = {"scope": scope}
    properties.update(extra.pop("properties", {}))
    return {
        "type": "Microsoft.Resources/deployments",
        "apiVersion": "2022-09-01",
        "name": name,
        "properties": properties,
        **extra,
    }


def run(
    tmp_path: Path,
    template: dict[str, Any],
    options: ParseOptions | None = None,
    **files: dict[str, Any],
) -> ParsedStack:
    named = {name.replace("__", "/") + ".json": value for name, value in files.items()}
    return parse(write(tmp_path, {"t.json": template, **named}), "t.json", options)


def names(stack: ParsedStack) -> list[object]:
    return sorted(str(r.attributes["name"].value) for r in stack.resources)


class TestReader:
    def test_comments_long_strings_and_trailing_commas(self) -> None:
        text = """{
          // a comment
          "a": 1, /* another
          one */ "b": "one
two",
          "c": [1, 2,],
        }"""
        assert read_json(text) == {"a": 1, "b": "one\ntwo", "c": [1, 2]}

    def test_objects_know_their_line(self) -> None:
        assert read_json('{\n\n"a": {\n"b": {}}}')["a"].line == 3

    @pytest.mark.parametrize(
        ("text", "line"),
        [('{\n"a": \n}', 3), ('{"a": 1\n"b": 2}', 2), ('{"a": "x', 1), ("", 1), ("{} x", 1)],
    )
    def test_says_where_it_is_broken(self, text: str, line: int) -> None:
        with pytest.raises(JsonError) as caught:
            read_json(text)
        assert caught.value.line == line


class TestValues:
    def test_brackets(self, tmp_path: Path) -> None:
        """Only a whole string in single brackets is an expression."""
        template = arm(
            [],
            outputs={
                "expression": {"type": "string", "value": "[concat('a', 'b')]"},
                "escaped": {"type": "string", "value": "[[text]"},
                "part": {"type": "string", "value": "a [concat('a')]"},
                "quotes": {"type": "string", "value": "[concat('it''s')]"},
                "spaces": {"type": "string", "value": "[ concat( 'a' ,\n 'b' ) ]"},
            },
        )
        assert outputs(write(tmp_path, {"t.json": template}), "t.json") == {
            "expression": "ab",
            "escaped": "[text]",
            "part": "a [concat('a')]",
            "quotes": "it's",
            "spaces": "ab",
        }

    def test_variables_and_their_copies(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/copy-variables."""
        template = arm(
            [],
            parameters={"itemCount": {"type": "int", "defaultValue": 3}},
            variables={
                "copy": [
                    {
                        "name": "stringArray",
                        "count": "[parameters('itemCount')]",
                        "input": "[concat('item', copyIndex('stringArray', 1))]",
                    }
                ],
                "disks": {
                    "sku": "Premium_LRS",
                    "copy": [
                        {
                            "name": "list",
                            "count": 2,
                            "input": {"lun": "[copyIndex('list')]", "gb": 1023},
                        }
                    ],
                },
            },
            outputs={
                "a": {"type": "array", "value": "[variables('stringArray')]"},
                "b": {"type": "object", "value": "[variables('disks')]"},
            },
        )
        assert outputs(write(tmp_path, {"t.json": template}), "t.json") == {
            "a": ["item1", "item2", "item3"],
            "b": {"sku": "Premium_LRS", "list": [{"lun": 0, "gb": 1023}, {"lun": 1, "gb": 1023}]},
        }

    def test_output_copy(self, tmp_path: Path) -> None:
        template = arm(
            [],
            outputs={"n": {"type": "array", "copy": {"count": 2, "input": "[copyIndex(5)]"}}},
        )
        assert outputs(write(tmp_path, {"t.json": template}), "t.json") == {"n": [5, 6]}

    def test_user_functions(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/user-defined-functions."""
        template = arm(
            [],
            functions=[
                {
                    "namespace": "contoso",
                    "members": {
                        "uniqueName": {
                            "parameters": [{"name": "namePrefix", "type": "string"}],
                            "output": {
                                "type": "string",
                                "value": "[concat(toLower(parameters('namePrefix')), 'x')]",
                            },
                        }
                    },
                }
            ],
            outputs={"o": {"type": "string", "value": "[contoso.uniqueName('ST')]"}},
        )
        assert outputs(write(tmp_path, {"t.json": template}), "t.json") == {"o": "stx"}

    def test_a_cycle_is_unknown_and_the_rest_is_read(self, tmp_path: Path) -> None:
        stack = run(
            tmp_path,
            arm(
                [account("[variables('a')]"), account("fine")],
                variables={"a": "[variables('b')]", "b": "[variables('a')]"},
            ),
        )
        assert "fine" in names(stack)
        broken = next(r for r in stack.resources if r.attributes["name"].is_unknown)
        assert "itself" in (broken.attributes["name"].reason or "")


class TestParameters:
    TEMPLATE = arm(
        [account("[parameters('name')]", sku={"name": "[parameters('sku')]"})],
        parameters={
            "name": {"type": "string"},
            "sku": {
                "type": "string",
                "defaultValue": "Standard_LRS",
                "allowedValues": ["Standard_LRS", "Standard_GRS"],
            },
        },
    )

    def test_a_missing_value_can_be_filled_in(self, tmp_path: Path) -> None:
        stack = run(tmp_path, self.TEMPLATE)
        asked = [u for u in stack.unknowns if u.fillable and u.address is None]
        assert [(u.variable, u.reason) for u in asked] == [("name", "parameter has no value: name")]
        assert only(stack, "azurerm_storage_account").attributes["name"].is_unknown

    def test_where_values_come_from(self, tmp_path: Path) -> None:
        found = only(
            run(tmp_path, self.TEMPLATE, ParseOptions(var_overrides={"name": "stx"})),
            "azurerm_storage_account",
        ).attributes
        assert (found["name"].value, found["name"].source) == ("stx", Source.VARIABLE)
        assert found["account_replication_type"].value == "LRS"
        assert found["account_replication_type"].source == Source.DEFAULT

    def test_companion_parameter_file(self, tmp_path: Path) -> None:
        files = {
            "t.json": self.TEMPLATE,
            "t.parameters.json": {
                "$schema": "https://schema.management.azure.com/schemas/2019-04-01/"
                "deploymentParameters.json#",
                "contentVersion": "1.0.0.0",
                "parameters": {"name": {"value": "stfile"}, "sku": {"value": "Standard_GRS"}},
            },
            "t.parameters.dev.json": {"parameters": {"name": {"value": "never"}}},
        }
        stack = parse(write(tmp_path, files), "t.json")
        found = only(stack, "azurerm_storage_account").attributes
        assert (found["name"].value, found["account_replication_type"].value) == ("stfile", "GRS")
        assert not stack.warnings

    def test_named_parameter_files_and_values_win(self, tmp_path: Path) -> None:
        files = {
            "t.json": self.TEMPLATE,
            "t.parameters.json": {"parameters": {"name": {"value": "a"}}},
            "envs/dev.json": {
                "parameters": {"name": {"value": "b"}, "sku": {"value": "Standard_GRS"}}
            },
        }
        directory = write(tmp_path, files)
        options = ParseOptions(var_files=[Path("envs/dev.json")])
        found = only(parse(directory, "t.json", options), "azurerm_storage_account").attributes
        assert (found["name"].value, found["account_replication_type"].value) == ("b", "GRS")
        options = ParseOptions(var_files=[Path("envs/dev.json")], var_overrides={"name": "c"})
        found = only(parse(directory, "t.json", options), "azurerm_storage_account").attributes
        assert found["name"].value == "c"

    def test_a_missing_parameter_file_is_reported(self, tmp_path: Path) -> None:
        stack = run(tmp_path, self.TEMPLATE, ParseOptions(var_files=[Path("nope.json")]))
        assert [w.code for w in stack.warnings] == ["var_file_missing"]

    def test_a_value_outside_the_allowed_ones_is_not_used(self, tmp_path: Path) -> None:
        stack = run(
            tmp_path,
            self.TEMPLATE,
            ParseOptions(var_overrides={"name": "st", "sku": "Standard_ZRS"}),
        )
        found = only(stack, "azurerm_storage_account").attributes["account_replication_type"]
        assert found.is_unknown
        assert found.reason == "parameter sku does not allow the value Standard_ZRS"

    def test_secrets_are_never_shown(self, tmp_path: Path) -> None:
        template = arm(
            [
                {
                    "type": "Microsoft.Web/sites",
                    "apiVersion": "2024-04-01",
                    "name": "app",
                    "location": "westeurope",
                    "kind": "app,linux",
                    "properties": {
                        "siteConfig": {
                            "appSettings": [
                                {
                                    "name": "DB",
                                    "value": "[concat('Password=', parameters('secret'), ';')]",
                                },
                                {"name": "KEY", "value": "[parameters('all').key]"},
                            ]
                        }
                    },
                }
            ],
            parameters={
                "secret": {"type": "securestring", "defaultValue": "hunter2"},
                "all": {"type": "secureObject", "defaultValue": {"key": "swordfish"}},
            },
        )
        stack = run(tmp_path, template, ParseOptions(var_overrides={"secret": "hunter3"}))
        text = stack.model_dump_json()
        assert "DB" in text
        for secret in ("hunter2", "hunter3", "swordfish"):
            assert secret not in text


class TestResources:
    def test_copy(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/copy-resources."""
        template = arm(
            [
                account(
                    "[concat(parameters('names')[copyIndex()], copyIndex(10))]",
                    copy={"name": "c", "count": "[length(parameters('names'))]"},
                )
            ],
            parameters={"names": {"type": "array", "defaultValue": ["contoso", "fabrikam"]}},
        )
        assert names(run(tmp_path, template)) == ["contoso10", "fabrikam11"]

    def test_copy_of_an_unknown_length_is_one_resource_and_a_question(self, tmp_path: Path) -> None:
        template = arm(
            [
                account(
                    "[concat('st', copyIndex())]", copy={"name": "c", "count": "[parameters('n')]"}
                )
            ],
            parameters={"n": {"type": "int"}},
        )
        stack = run(tmp_path, template)
        (found,) = stack.resources
        assert found.address.endswith("[*]")
        count = next(u for u in stack.unknowns if u.attribute == "count")
        assert (count.address, count.fillable, count.depends_on_vars) == (
            found.address,
            True,
            ["n"],
        )

    def test_property_copy(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/copy-properties."""
        machine = {
            "type": "Microsoft.Compute/virtualMachines",
            "apiVersion": "2024-07-01",
            "name": "[concat('vm', copyIndex())]",
            "location": "westeurope",
            "copy": {"name": "vms", "count": 2},
            "properties": {
                "hardwareProfile": {"vmSize": "Standard_D2s_v5"},
                "storageProfile": {
                    "osDisk": {"osType": "Linux", "createOption": "FromImage"},
                    "copy": [
                        {
                            "name": "dataDisks",
                            "count": 3,
                            "input": {
                                "lun": "[copyIndex('dataDisks')]",
                                "createOption": "Empty",
                                "diskSizeGB": "[mul(128, add(copyIndex(), 1))]",
                            },
                        }
                    ],
                },
            },
        }
        stack = run(tmp_path, arm([machine]))
        disks = [r for r in stack.resources if r.type == "azurerm_managed_disk"]
        # Without a name, copyIndex() inside the property is the machine's own index.
        assert (
            sorted(str(d.attributes["disk_size_gb"].value) for d in disks)
            == ["128"] * 3 + ["256"] * 3
        )

    def test_condition(self, tmp_path: Path) -> None:
        template = arm(
            [
                account("on", condition=True),
                account("off", condition="[equals(parameters('env'), 'dev')]"),
                account("maybe", condition="[parameters('extra')]"),
            ],
            parameters={
                "env": {"type": "string", "defaultValue": "prod"},
                "extra": {"type": "bool"},
            },
        )
        stack = run(tmp_path, template)
        assert names(stack) == ["maybe", "on"]
        assert any(u.variable == "extra" and u.fillable for u in stack.unknowns)

    def test_child_resources_in_every_form(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/child-resource-name-type."""
        network = "Microsoft.Network/virtualNetworks"
        inner = {
            "type": "subnets",
            "apiVersion": "2024-05-01",
            "name": "inside",
            "properties": {"addressPrefix": "10.0.0.0/24"},
        }
        template = arm(
            [
                {
                    "type": network,
                    "apiVersion": "2024-05-01",
                    "name": "vnet",
                    "location": "westeurope",
                    "properties": {
                        "addressSpace": {"addressPrefixes": ["10.0.0.0/16"]},
                        "subnets": [
                            {"name": "listed", "properties": {"addressPrefix": "10.0.1.0/24"}}
                        ],
                    },
                    "resources": [inner],
                },
                {
                    "type": f"{network}/subnets",
                    "apiVersion": "2024-05-01",
                    "name": "vnet/outside",
                    "dependsOn": [f"[resourceId('{network}', 'vnet')]"],
                    "properties": {"addressPrefix": "10.0.2.0/24"},
                },
            ]
        )
        stack = run(tmp_path, template)
        assert names(stack) == ["inside", "listed", "outside", "vnet"]
        linked = {
            e.source for e in stack.edges if e.target.endswith("azurerm_virtual_network.vnet")
        }
        assert linked == {f"azurerm_subnet.vnet/{name}" for name in ("inside", "listed", "outside")}

    def test_references_become_links(self, tmp_path: Path) -> None:
        template = arm(
            [
                account("files"),
                {
                    "type": "Microsoft.Web/sites",
                    "apiVersion": "2024-04-01",
                    "name": "app",
                    "location": "westeurope",
                    "kind": "functionapp,linux",
                    "properties": {
                        "siteConfig": {
                            "appSettings": [
                                {
                                    "name": "URL",
                                    "value": f"[reference(resourceId('{STORAGE}', 'files'))"
                                    ".primaryEndpoints.blob]",
                                }
                            ]
                        }
                    },
                },
            ]
        )
        stack = run(tmp_path, template)
        assert [(e.source, e.target) for e in stack.edges] == [
            ("azurerm_linux_function_app.app", "azurerm_storage_account.files")
        ]
        assert not [u for u in stack.unknowns if u.fillable and u.variable != "location"]

    def test_language_version_2(self, tmp_path: Path) -> None:
        """Symbolic names and ``existing``, from
        https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/syntax."""
        template = arm(
            {
                "files": account("stfiles"),
                "shared": {
                    "existing": True,
                    "type": "Microsoft.OperationalInsights/workspaces",
                    "apiVersion": "2023-09-01",
                    "name": "shared",
                },
                "blobs": {
                    "type": f"{STORAGE}/blobServices/containers",
                    "apiVersion": "2023-05-01",
                    "name": "[format('stfiles/default/{0}', parameters('settings').container)]",
                    "dependsOn": ["files"],
                },
            },
            languageVersion="2.0",
            definitions={
                "settings": {
                    "type": "object",
                    "properties": {"container": {"type": "string"}},
                }
            },
            parameters={
                "settings": {
                    "$ref": "#/definitions/settings",
                    "defaultValue": {"container": "photos"},
                }
            },
            outputs={"id": {"type": "string", "value": "[resourceInfo('files').id]"}},
        )
        found = by_address(run(tmp_path, template))
        assert set(found) == {
            "azurerm_storage_account.files",
            "azurerm_storage_container.blobs",
            "data.azurerm_log_analytics_workspace.shared",
        }
        assert found["data.azurerm_log_analytics_workspace.shared"].mode == "data"
        assert found["azurerm_storage_container.blobs"].attributes["name"].value == "photos"

    def test_unmapped_types_are_counted_and_free_ones_are_not_mentioned(
        self, tmp_path: Path
    ) -> None:
        def other(type_: str, name: str) -> dict[str, Any]:
            return {"type": type_, "apiVersion": "2024-01-01", "name": name}

        template = arm(
            [
                other("Contoso.Widgets/things", "a"),
                other("Contoso.Widgets/things", "b"),
                other("microsoft.compute/SSHPUBLICKEYS", "key"),
                account("st"),
            ]
        )
        stack = run(tmp_path, template)
        (warning,) = stack.warnings
        assert warning.code == "unsupported_resource_type"
        assert warning.message.startswith("2 of type Contoso.Widgets/things")
        assert "azurerm_ssh_public_key" in {r.type for r in stack.resources}


class TestDeployments:
    INNER = arm(
        [account("[parameters('name')]")],
        parameters={"name": {"type": "string"}},
        outputs={
            "id": {"type": "string", "value": f"[resourceId('{STORAGE}', parameters('name'))]"},
            "name": {"type": "string", "value": "[toUpper(parameters('name'))]"},
        },
    )

    def test_inner_scope_and_outputs(self, tmp_path: Path) -> None:
        name = "reference('first').outputs.name.value"
        template = arm(
            [
                nested(
                    "first",
                    self.INNER,
                    properties={"parameters": {"name": {"value": "[parameters('name')]"}}},
                ),
                nested(
                    "second",
                    self.INNER,
                    properties={
                        "parameters": {"name": {"value": f"[concat(toLower({name}), 'b')]"}}
                    },
                ),
            ],
            parameters={"name": {"type": "string", "defaultValue": "stouter"}},
        )
        found = by_address(run(tmp_path, template))
        assert set(found) == {
            "module.first.azurerm_storage_account.stouter",
            "module.second.azurerm_storage_account.stouterb",
        }

    def test_outer_scope_reads_the_outer_template(self, tmp_path: Path) -> None:
        """Without ``expressionEvaluationOptions`` the outer parameters are read, see
        https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/linked-templates."""
        inside = arm([account("[variables('name')]")], variables={"name": "stinner"})
        for scope, want in ((None, "stouter"), ("outer", "stouter"), ("inner", "stinner")):
            template = arm([nested("n", inside, scope=scope)], variables={"name": "stouter"})
            assert names(run(tmp_path, template)) == [want]

    def test_linked_template_by_relative_path_and_by_address(self, tmp_path: Path) -> None:
        base = "https://raw.githubusercontent.com/contoso/templates/main/"
        links = {
            "relative": {"relativePath": "nested/storage.json"},
            "address": {"uri": "[uri(parameters('_artifactsLocation'), 'nested/storage.json')]"},
            "token": {
                "uri": "[concat(parameters('_artifactsLocation'), 'nested/storage.json', "
                "parameters('sasToken'))]"
            },
        }
        for name, link in links.items():
            template = arm(
                [
                    {
                        "type": "Microsoft.Resources/deployments",
                        "apiVersion": "2022-09-01",
                        "name": name,
                        "properties": {
                            "mode": "Incremental",
                            "templateLink": link,
                            "parameters": {"name": {"value": "stlinked"}},
                        },
                    }
                ],
                parameters={
                    "_artifactsLocation": {"type": "string", "defaultValue": base},
                    "sasToken": {"type": "string", "defaultValue": "?sv=2024&sig=abc"},
                },
            )
            stack = run(tmp_path, template, nested__storage=self.INNER)
            assert set(by_address(stack)) == {f"module.{name}.azurerm_storage_account.stlinked"}
            assert stack.inventory.files_parsed == 2

    def test_a_linked_template_that_is_not_there(self, tmp_path: Path) -> None:
        template = arm(
            [
                {
                    "type": "Microsoft.Resources/deployments",
                    "apiVersion": "2022-09-01",
                    "name": "gone",
                    "properties": {"templateLink": {"uri": "https://example.com/x/gone.json"}},
                },
                account("st"),
            ]
        )
        stack = run(tmp_path, template)
        assert names(stack) == ["st"]
        (warning,) = stack.warnings
        assert "gone.json" in warning.message
        assert warning.origin is not None
        assert warning.origin.file == "t.json"

    def test_deployments_to_other_scopes(self, tmp_path: Path) -> None:
        """From https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deploy-to-subscription."""
        inside = arm(
            [account("[parameters('name')]", location="[resourceGroup().location]")],
            parameters={"name": {"type": "string"}},
        )
        template = {
            **arm(
                [
                    {
                        "type": "Microsoft.Resources/resourceGroups",
                        "apiVersion": "2024-03-01",
                        "name": "rg",
                        "location": "North Europe",
                    },
                    nested(
                        "files",
                        inside,
                        resourceGroup="rg",
                        properties={"parameters": {"name": {"value": "st"}}},
                    ),
                ]
            ),
            "$schema": "https://schema.management.azure.com/schemas/2018-05-01/"
            "subscriptionDeploymentTemplate.json#",
        }
        stack = run(tmp_path, template)
        found = only(stack, "azurerm_storage_account")
        assert found.placement.region.value == "northeurope"
        assert found.attributes["resource_group_name"].value == "rg"
        assert [(e.source, e.target) for e in stack.edges] == [
            (found.address, "azurerm_resource_group.rg")
        ]
        assert not stack.unknowns

    def test_deployments_in_a_copy_loop(self, tmp_path: Path) -> None:
        template = arm(
            [
                nested(
                    "[concat('d', copyIndex())]",
                    self.INNER,
                    copy={"name": "c", "count": 3},
                    properties={"parameters": {"name": {"value": "[concat('st', copyIndex())]"}}},
                )
            ]
        )
        assert set(by_address(run(tmp_path, template))) == {
            f"module.d{i}.azurerm_storage_account.st{i}" for i in range(3)
        }


class TestPlace:
    def test_the_group_location_can_be_set(self, tmp_path: Path) -> None:
        template = arm([account("st", location="[resourceGroup().location]")])
        stack = run(tmp_path, template)
        assert only(stack, "azurerm_storage_account").placement.region.is_unknown
        asked = [u for u in stack.unknowns if u.address is None]
        assert [(u.variable, u.attribute, u.fillable) for u in asked] == [
            ("location", "placement.region", True)
        ]
        declared = arm(
            [account("st", location="[parameters('location')]")],
            parameters={
                "location": {"type": "string", "defaultValue": "[resourceGroup().location]"}
            },
        )
        assert [u for u in run(tmp_path, declared).unknowns if u.address is None] == asked
        stack = run(tmp_path, template, ParseOptions(var_overrides={"location": "West US 2"}))
        assert only(stack, "azurerm_storage_account").placement.region.value == "westus2"
        assert not stack.unknowns

    def test_the_region_of_the_rest_is_assumed_for_the_group(self, tmp_path: Path) -> None:
        template = arm(
            [account("a"), account("b"), account("c", location="[resourceGroup().location]")]
        )
        found = by_address(run(tmp_path, template))["azurerm_storage_account.c"].placement.region
        assert (found.value, found.source) == ("westeurope", Source.ASSUMED)
        assert "resource group's location is not in the template" in (found.reason or "")

    def test_display_names_and_zones(self, tmp_path: Path) -> None:
        disk = {
            "type": "Microsoft.Compute/disks",
            "apiVersion": "2024-03-02",
            "name": "d",
            "location": "West Europe",
            "zones": ["2"],
            "sku": {"name": "Premium_LRS"},
            "properties": {"diskSizeGB": 100},
        }
        found = only(run(tmp_path, arm([disk])), "azurerm_managed_disk")
        assert (found.placement.region.value, found.placement.zone.value) == ("westeurope", "2")

    def test_origin_is_the_line_of_the_resource(self, tmp_path: Path) -> None:
        write(tmp_path, {"t.json": arm([account("a"), account("b")])})
        lines = (tmp_path / "t.json").read_text().splitlines()
        stack = parse(tmp_path, "t.json")
        for resource in stack.resources:
            origin = resource.attributes["name"].origin
            assert origin is not None and origin.line is not None
            assert lines[origin.line - 1].strip() == "{"
            assert f'"name": "{resource.name}"' in "".join(lines[origin.line : origin.line + 4])


def test_unknown_functions_have_a_reason(tmp_path: Path) -> None:
    stack = run(tmp_path, arm([account("[thingNobodyKnows(1)]"), account("fine")]))
    broken = next(r for r in stack.resources if r.attributes["name"].is_unknown)
    assert "thingNobodyKnows is not supported" in (broken.attributes["name"].reason or "")
    assert "fine" in names(stack)


def test_a_scenario_that_fills_the_location_places_everything(tmp_path: Path) -> None:
    template = arm(
        [
            account("a", location="[resourceGroup().location]"),
            account("b", location="[resourceGroup().location]"),
        ]
    )
    stack = run(tmp_path, template)
    scenario = Scenario(name="s", variable_fills={"location": "northeurope"})
    graph, _ = apply_scenario(stack, scenario, Catalog.load_builtin())
    regions = {a: r.placement.region.value for a, r in graph.resources.items()}
    assert regions == {
        "azurerm_storage_account.a": "northeurope",
        "azurerm_storage_account.b": "northeurope",
    }


def test_a_node_disk_of_0_gb_has_the_default_size(tmp_path: Path) -> None:
    """The published AKS templates pass 0 for the default size of the machine."""
    pool = {"vmSize": "Standard_D2s_v5", "count": 1, "osDiskSizeGB": 0}
    cluster = {
        "type": "Microsoft.ContainerService/managedClusters",
        "apiVersion": "2025-01-01",
        "name": "aks",
        "location": "eastus",
        "properties": {
            "agentPoolProfiles": [
                {"name": "main", "mode": "System", **pool},
                {"name": "user", "mode": "User", **pool},
            ]
        },
    }
    stack = parse(write(tmp_path, {"main.json": arm([cluster])}), "main.json")
    main = only(stack, "azurerm_kubernetes_cluster").attributes["default_node_pool"].value[0]
    assert "os_disk_size_gb" not in main
    user = only(stack, "azurerm_kubernetes_cluster_node_pool").attributes
    assert "os_disk_size_gb" not in user
    assert user["node_count"].value == 1


@pytest.mark.parametrize("many", [False, True])
def test_a_disk_on_the_host_is_told_from_a_managed_one(tmp_path: Path, many: bool) -> None:
    """The cost model charges nothing for a system disk kept on the host itself."""
    profile = {
        "osProfile": {"linuxConfiguration": {}},
        "storageProfile": {
            "osDisk": {"createOption": "FromImage", "diffDiskSettings": {"option": "Local"}}
        },
    }
    kind = "virtualMachineScaleSets" if many else "virtualMachines"
    machine = {
        "type": f"Microsoft.Compute/{kind}",
        "apiVersion": "2024-07-01",
        "name": "vm",
        "location": "eastus",
        "properties": {"virtualMachineProfile": profile} if many else profile,
    }
    stack = parse(write(tmp_path, {"main.json": arm([machine])}), "main.json")
    type_ = "azurerm_linux_virtual_machine" + ("_scale_set" if many else "")
    disk = only(stack, type_).attributes["os_disk"].value[0]
    assert disk["diff_disk_settings"] == [{"option": "Local"}]
