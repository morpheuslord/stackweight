"""Functions whose result depends on the deployment they are called in."""

from __future__ import annotations

import base64
import fnmatch
import posixpath
import re
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError, has_token
from stackweight.parsers.azure.evaluator import Dynamic
from stackweight.parsers.azure.files import join_path
from stackweight.parsers.azure.functions.dates import COMPACT, write_date
from stackweight.parsers.azure.identity import Place, resource_id
from stackweight.parsers.azure.instances import InstanceList, Runtime
from stackweight.parsers.azure.modules import STACK_SCHEME
from stackweight.parsers.azure.roles import ROLES
from stackweight.yamlsafe import YamlLoadError, load_yaml

if TYPE_CHECKING:
    from stackweight.parsers.azure.deployment import Deployment, FileScope

__all__ = ["CONTEXT", "FILE_FUNCTIONS", "NEW_GUID", "list_function"]

type ContextFunction = Callable[[Any, str, list[Any]], Any]

FILE_FUNCTIONS: Final = frozenset(
    {"loadtextcontent", "loadfileasbase64", "loadjsoncontent", "loadyamlcontent"}
    | {"loaddirectoryfileinfo", "environment", "utcnow", "newguid"}
)
"""The functions that a file without a deployment may call too."""

NEW_GUID: Final = "newGuid()"
"""The key of the value ``newGuid`` gives."""

CONTEXT: Final[dict[str, ContextFunction]] = {}
"""The functions by lower-case name."""

_TYPE: Final = re.compile(r"^[A-Za-z][\w-]*(?:\.[\w-]+)*/[\w./{}-]+$")

_ROLE_IDS: Final = {name.lower(): id_ for id_, name in ROLES.items()}

_ENVIRONMENT: Final = {
    "name": "AzureCloud",
    "gallery": "https://gallery.azure.com/",
    "graph": "https://graph.windows.net/",
    "portal": "https://portal.azure.com",
    "graphAudience": "https://graph.windows.net/",
    "activeDirectoryDataLake": "https://datalake.azure.net/",
    "batch": "https://batch.core.windows.net/",
    "media": "https://rest.media.azure.net",
    "sqlManagement": "https://management.core.windows.net:8443/",
    "vmImageAliasDoc": (
        "https://raw.githubusercontent.com/Azure/azure-rest-api-specs/master/"
        "arm-compute/quickstart-templates/aliases.json"
    ),
    "resourceManager": "https://management.azure.com/",
    "authentication": {
        "loginEndpoint": "https://login.microsoftonline.com/",
        "audiences": ["https://management.core.windows.net/", "https://management.azure.com/"],
        "tenant": "common",
        "identityProvider": "AAD",
    },
    "suffixes": {
        "acrLoginServer": ".azurecr.io",
        "azureDatalakeAnalyticsCatalogAndJob": "azuredatalakeanalytics.net",
        "azureDatalakeStoreFileSystem": "azuredatalakestore.net",
        "azureFrontDoorEndpointSuffix": "azurefd.net",
        "keyvaultDns": ".vault.azure.net",
        "sqlServerHostname": ".database.windows.net",
        "storage": "core.windows.net",
    },
}
"""What ``environment()`` returns in global Azure, from
https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/bicep-functions-deployment"""


def _context(*names: str) -> Callable[[ContextFunction], ContextFunction]:
    def wrap(function: ContextFunction) -> ContextFunction:
        for name in names:
            CONTEXT[name.lower()] = function
        return function

    return wrap


def _text(dep: Deployment, value: Any) -> str:  # noqa: ANN401
    return dep.engine.evaluator.text(value)


# Scopes


@_context("resourceGroup")
def _resource_group(dep: Deployment, _name: str, args: list[Any]) -> dict[str, Any]:
    place = dep.place
    if args:
        *before, group = (_text(dep, a) for a in args)
        place = place.in_group(group, before[0] if before else None)
    elif place.group is None:
        raise EvalError("resourceGroup() is used outside a resource group")
    blanks = dep.engine.blanks
    return {
        "id": place.id,
        "name": blanks.value(place.group or ""),
        "type": "Microsoft.Resources/resourceGroups",
        "location": group_location(dep, place),
        "tags": {},
        "properties": {"provisioningState": "Succeeded"},
    }


def group_location(dep: Deployment, place: Place) -> Any:  # noqa: ANN401
    """Return where a resource group is: as declared in the stack, or as the person says."""
    if place.group is not None and place.group != dep.engine.root_place.group:
        declared = dep.declared_group(place)
        if declared is not None:
            location = declared.property("location")
            if isinstance(location, str | Blank):
                return location
    return dep.engine.root_location


@_context("subscription")
def _subscription(dep: Deployment, _name: str, args: list[Any]) -> dict[str, Any]:
    root = dep.engine.root_place
    number = _text(dep, args[0]) if args else (dep.place.subscription or root.subscription)
    value = dep.engine.blanks.value
    return {
        "id": f"/subscriptions/{number}",
        "subscriptionId": value(number),
        "tenantId": value(root.tenant),
        "displayName": value(number),
    }


@_context("tenant")
def _tenant(dep: Deployment, _name: str, _args: list[Any]) -> dict[str, Any]:
    tenant = dep.engine.blanks.value(dep.engine.root_place.tenant)
    return {"id": "/", "tenantId": tenant, "displayName": tenant, "countryCode": None}


@_context("managementGroup")
def _management_group(dep: Deployment, _name: str, args: list[Any]) -> dict[str, Any]:
    group = (
        _text(dep, args[0])
        if args
        else (dep.place.management_group or dep.engine.root_place.management_group)
    )
    place = Place(None, None, group)
    return {
        "id": place.id,
        "name": dep.engine.blanks.value(group),
        "type": "/providers/Microsoft.Management/managementGroups",
        "properties": {"displayName": dep.engine.blanks.value(group)},
    }


@_context("deployment")
def _deployment(dep: Deployment, _name: str, _args: list[Any]) -> dict[str, Any]:
    uri = f"{STACK_SCHEME}{dep.template.file}"
    return {
        "name": dep.engine.blanks.value(dep.name),
        "location": dep.engine.root_location,
        "properties": {
            "templateLink": {"uri": uri, "id": "", "contentVersion": "1.0.0.0"},
            "template": {"contentVersion": "1.0.0.0"},
            "mode": "Incremental",
        },
    }


@_context("deployer")
def _deployer(dep: Deployment, _name: str, _args: list[Any]) -> dict[str, Any]:
    tenant = dep.engine.blanks.value(dep.engine.root_place.tenant)
    who = Blank(
        "deployer",
        "{deployer}",
        frozenset({"who deploys the template is not known"}),
        identity=True,
    )
    return {"objectId": who, "tenantId": tenant, "userPrincipalName": who}


@_context("environment")
def _environment(_dep: FileScope, _name: str, _args: list[Any]) -> dict[str, Any]:
    return dict(_ENVIRONMENT)


# Ids


@_context("resourceId")
def _resource_id(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    before, type_, names = _id_parts(dep, name, args)
    if isinstance(type_, Blank):
        return dep.engine.evaluator.unknown(name, args, [type_])
    place = dep.place
    if len(before) == 2:
        place = place.in_group(before[1], before[0])
    elif before:
        # One value before the type is a resource group, or a subscription's id.
        whole = re.fullmatch(r"[0-9a-fA-F-]{36}", before[0])
        place = place.at_subscription(before[0]) if whole else place.in_group(before[0])
    return resource_id(place.id, type_, names)


def _id_parts(dep: Deployment, name: str, args: list[Any]) -> tuple[list[str], str | Blank, str]:
    """Split the arguments of an id function at the resource type."""
    texts = [_text(dep, a) for a in args]
    at = next((i for i, t in enumerate(texts) if _TYPE.match(t) and "." in t.split("/")[0]), None)
    if at is None:
        blank = next((a for a in args if isinstance(a, Blank)), None)
        if blank is None:
            raise EvalError(f"{name} needs a resource type")
        return [], blank, ""
    if at == len(texts) - 1:
        raise EvalError(f"{name} needs a name after the type")
    return texts[:at], texts[at].strip("/"), "/".join(t.strip("/") for t in texts[at + 1 :])


@_context("subscriptionResourceId")
def _subscription_resource_id(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    before, type_, names = _id_parts(dep, name, args)
    if isinstance(type_, Blank):
        return dep.engine.evaluator.unknown(name, args, [type_])
    subscription = dep.place.subscription or dep.engine.root_place.subscription
    place = Place(before[0] if before else subscription)
    return resource_id(place.id, type_, names)


@_context("tenantResourceId")
def _tenant_resource_id(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    _, type_, names = _id_parts(dep, name, args)
    if isinstance(type_, Blank):
        return dep.engine.evaluator.unknown(name, args, [type_])
    return resource_id("", type_, names)


@_context("managementGroupResourceId")
def _group_resource_id(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    before, type_, names = _id_parts(dep, name, args)
    if isinstance(type_, Blank):
        return dep.engine.evaluator.unknown(name, args, [type_])
    group = (
        before[0]
        if before
        else (dep.place.management_group or dep.engine.root_place.management_group)
    )
    return resource_id(Place(None, None, group).id, type_, names)


@_context("extensionResourceId")
def _extension_resource_id(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    if len(args) < 3:
        raise EvalError("extensionResourceId needs an id, a type and a name")
    _, type_, names = _id_parts(dep, name, args[1:])
    if isinstance(type_, Blank):
        return dep.engine.evaluator.unknown(name, args, [type_])
    return resource_id(_text(dep, args[0]).rstrip("/"), type_, names)


# Deployed resources


@_context("reference")
def _reference(dep: Deployment, _name: str, args: list[Any]) -> Any:  # noqa: ANN401
    """Return a resource: its ``properties``, or all of it with ``'Full'``."""
    if isinstance(args[0], Runtime):
        found: Any = args[0]
    else:
        text = _text(dep, args[0])
        instance = dep.find(text)
        if instance is None:
            return _deployed(text, "properties")
        found = Runtime(instance)
    full = len(args) > 2 and isinstance(args[2], str) and args[2].lower() == "full"
    if full or found.instance.declared.module is not None:
        return found
    return found.member("properties")


@_context("references")
def _references(dep: Deployment, _name: str, args: list[Any]) -> Any:  # noqa: ANN401
    declared = next(
        (d for d in dep.template.resources if d.symbol == args[0] and d.loop is not None), None
    )
    if declared is None:
        raise EvalError("references needs the name of a resource loop")
    return InstanceList(dep.expansion(declared))


def _deployed(id_: str, attribute: str) -> Blank:
    """Return the value of a resource that this deployment does not declare."""
    last = id_.rstrip("/").rpartition("/")[2]
    return Blank(
        f"ref({id_}).{attribute}",
        f"{last}.{attribute}" if not has_token(last) else attribute,
        refs=frozenset({(id_, attribute)}),
    )


def list_function(dep: Deployment, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    """Return the keys or secrets a ``list...`` function reads after deployment."""
    if not args:
        raise EvalError(f"{name} needs a resource")
    if isinstance(args[0], Runtime):
        return args[0].invoke(name, args[1:])
    text = _text(dep, args[0])
    instance = dep.find(text)
    return _deployed(text, name) if instance is None else Runtime(instance).invoke(name, [])


@_context("getSecret")
def _get_secret(_dep: Deployment, _name: str, _args: list[Any]) -> Blank:
    return Blank("secret:keyvault", "secret", frozenset({"the value is a key vault secret"}))


@_context("roleDefinitions")
def _role_definitions(dep: Deployment, _name: str, args: list[Any]) -> dict[str, Any]:
    role = _text(dep, args[0])
    known = _ROLE_IDS.get(role.lower(), role)
    type_ = "Microsoft.Authorization/roleDefinitions"
    subscription = dep.place.subscription or dep.engine.root_place.subscription
    return {"id": resource_id(f"/subscriptions/{subscription}", type_, known), "name": role}


@_context(
    "pickZones",
    "toLogicalZone",
    "toLogicalZones",
    "toPhysicalZone",
    "toPhysicalZones",
    "providers",
)
def _zones(dep: Deployment, name: str, args: list[Any]) -> Blank:
    known = [a.plain() if isinstance(a, Dynamic) else a for a in args]
    reason = f"{name} asks Azure what the region offers"
    blank = Blank(name, name, frozenset({reason}))
    return dep.engine.evaluator.unknown(name, known, [blank])


# Values of one deployment


@_context("utcNow")
def _utc_now(dep: FileScope, _name: str, args: list[Any]) -> str:
    style = args[0] if args and isinstance(args[0], str) else COMPACT
    return write_date(dep.engine.clock, style)


@_context("newGuid")
def _new_guid(_dep: FileScope, _name: str, _args: list[Any]) -> Blank:
    reason = "newGuid() gives another value at every deployment"
    return Blank(NEW_GUID, "{newGuid}", frozenset({reason}), identity=True)


# Files loaded when Bicep compiles


def _file(dep: FileScope, name: str, args: list[Any]) -> str:
    if not args or not isinstance(args[0], str) or has_token(args[0]):
        raise EvalError(f"{name} needs a path that is known")
    return join_path(dep.template.file, args[0])


@_context("loadTextContent")
def _load_text(dep: FileScope, name: str, args: list[Any]) -> str:
    return dep.engine.files.text(_file(dep, name, args))


@_context("loadFileAsBase64")
def _load_base64(dep: FileScope, name: str, args: list[Any]) -> str:
    return base64.b64encode(dep.engine.files.data(_file(dep, name, args))).decode("ascii")


@_context("loadJsonContent")
def _load_json(dep: FileScope, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    from stackweight.parsers.azure.arm.reader import JsonError, read_json

    path = _file(dep, name, args)
    try:
        value = read_json(dep.engine.files.text(path))
    except JsonError as exc:
        raise EvalError(f"{path} is not valid JSON: {exc}") from None
    return _part(value, args)


@_context("loadYamlContent")
def _load_yaml(dep: FileScope, name: str, args: list[Any]) -> Any:  # noqa: ANN401
    path = _file(dep, name, args)
    try:
        # Bicep reads YAML 1.2, where ``on`` and ``yes`` are text.
        value = load_yaml(dep.engine.files.text(path), core_schema=True)
    except YamlLoadError as exc:
        raise EvalError(f"{path} is not valid YAML: {exc}") from None
    return _part(value, args)


@_context("loadDirectoryFileInfo")
def _load_directory(dep: FileScope, name: str, args: list[Any]) -> list[dict[str, str]]:
    folder = _file(dep, name, args)
    pattern = args[1] if len(args) > 1 and isinstance(args[1], str) else "*"
    here = PurePosixPath(dep.template.file).parent
    return [
        {
            "relativePath": posixpath.relpath(f"{folder}/{file}", here),
            "baseName": file,
            "extension": PurePosixPath(file).suffix,
        }
        for file in dep.engine.files.names(folder)
        if fnmatch.fnmatchcase(file, pattern.replace("[", "[[]"))
    ]


def _part(value: Any, args: list[Any]) -> Any:  # noqa: ANN401
    """Apply the simple form of the path argument (``$.a.b[0]``)."""
    if len(args) < 2 or not isinstance(args[1], str):
        return value
    path = args[1].removeprefix("$").lstrip(".")
    for part in filter(None, re.split(r"[.\[\]]+", path)):
        if isinstance(value, Mapping) and part.strip("'\"") in value:
            value = value[part.strip("'\"")]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise EvalError(f"there is nothing at {args[1]} in the file")
    return value
