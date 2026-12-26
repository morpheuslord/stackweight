"""The stacks a set of templates deploys: parameters, references, nested stacks and exports.

A :class:`Stack` is one template deployed once. It answers what the names in its template
stand for, evaluating lazily, so two nested stacks may use each other's outputs. References
to resources become :func:`~stackweight.parsers.mapped.build.after_apply` values holding the
address the resource gets, across nested stacks and across stacks that import each other's
exports.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import AttrValue, Origin, Source, Unknown
from stackweight.parsers.cloudformation.evaluator import Evaluator
from stackweight.parsers.cloudformation.files import StackFiles
from stackweight.parsers.cloudformation.loader import (
    Template,
    TemplateError,
    load_template,
    parse_template,
)
from stackweight.parsers.cloudformation.mappings import as_mapping
from stackweight.parsers.cloudformation.sam import SAM_TRANSFORM, expand_sam
from stackweight.parsers.cloudformation.values import (
    NO_VALUE,
    Hidden,
    deployed,
    find_unknown,
    hidden_as,
    no_parameter,
    pieces,
    plain,
    text_of,
    unknown,
)
from stackweight.parsers.mapped.build import after_apply, cast_value, snake_case

__all__ = [
    "MAX_STACKS",
    "REGION",
    "REGION_REASON",
    "STACK_TYPE",
    "Deployment",
    "Group",
    "Parameter",
    "Stack",
    "open_all",
]

REGION: Final = "AWS::Region"
REGION_REASON: Final = "the template does not name its region; give AWS::Region to price it"
STACK_TYPE: Final = "AWS::CloudFormation::Stack"
STACK_SET_TYPE: Final = "AWS::CloudFormation::StackSet"

MAX_STACKS: Final = 500
"""Most stacks one upload may deploy, nested ones and stack set instances included."""
MAX_NESTING: Final = 10
"""Deepest nesting of stacks that is followed."""
_MAX_TARGETS: Final = 100
_MAX_CHOICES: Final = 6

_LANGUAGE: Final = "AWS::LanguageExtensions"
_READ_TRANSFORMS: Final = frozenset(
    {
        *(_LANGUAGE, SAM_TRANSFORM, "AWS::Include", "AWS::SecretsManager-2020-07-23"),
        *("AWS::SecretsManager-2024-09-16", "AWS::CodeDeployBlueGreen", "AWS::CodeStar"),
    }
)
"""Transforms this version reads, or that add nothing that is charged for."""

_LIST: Final = re.compile(r"^(CommaDelimitedList|List<.*>)$")
_SSM_VALUE: Final = re.compile(r"^AWS::SSM::Parameter::Value<(.*)>$")
_ZONE: Final = re.compile(r"^((?:[a-z]{2,9}-)+\d)[a-z]$")
_ZONE_KEYS: Final = ("AvailabilityZone", "AvailabilityZones", "PreferredAvailabilityZone")


_RESOURCE_KEYS: Final = frozenset(
    {"Type", "Properties", "Condition", "DependsOn", "Metadata", "CreationPolicy", "UpdatePolicy"}
    | {"DeletionPolicy", "UpdateReplacePolicy", "Connectors", "IgnoreGlobals", "Description"}
    | {"Version"}
)
"""What stands beside the type of a resource, SAM's own keys among them."""


class Addresses(Protocol):
    """Gives the address a resource will get in the graph."""

    def address(
        self, key: str, source_type: str, properties: Mapping[str, Any], prefix: str = ""
    ) -> str | None:
        """Return the address, or ``None`` for a type that is not kept."""
        ...

    def choice_path(self, source_type: str) -> str | None:
        """Return the property a type's address depends on, if it does."""
        ...


@dataclass(frozen=True, slots=True)
class Parameter:
    """A parameter's value, where it came from and the root parameter that sets it."""

    value: Any
    source: Literal["given", "default", "missing"]
    variable: str | None = None


@dataclass(frozen=True, slots=True)
class Deployment:
    """What is known about how one stack is deployed.

    Attributes:
        region: Its region with its source, unknown when nothing names it.
        name: The stack's name, when known.
        account: The account id, when known.
        parameters: Raw parameter values; expressions of the parent for a nested stack.
        keys: Gives the name a logical id has in addresses.
        assets: Templates by the hash that the last part of their URL is.
    """

    region: AttrValue = field(default_factory=lambda: AttrValue.unknown(REGION_REASON))
    name: str | None = None
    account: str | None = None
    parameters: Mapping[str, Any] = field(default_factory=dict)
    keys: Callable[[Stack, str], str] | None = None
    assets: Mapping[str, Path] = field(default_factory=dict)


class Group:
    """Every stack of one upload, with the exports they share."""

    def __init__(self, files: StackFiles, addresses: Addresses) -> None:
        """Start an empty group that reads ``files``."""
        self.files = files
        self.addresses = addresses
        self.stacks: list[Stack] = []
        self.warnings: list[StackWarning] = []
        self.files_read: set[str] = set()
        self.complete = False
        """Set once every stack is open, so that all exports are known."""
        self._templates: dict[Path, Template | TemplateError] = {}
        self._exports: list[tuple[str | Unknown, Stack, str]] | None = None

    def warn(
        self, code: str, message: str, origin: Origin | None = None, what: str | None = None
    ) -> None:
        """Add a warning; ``what`` is the short name of the thing it is about."""
        self.warnings.append(StackWarning(code=code, message=message, origin=origin, what=what))

    def template(self, path: Path) -> Template | None:
        """Load a template once; a problem gives one warning naming the file and line."""
        if path not in self._templates:
            file = path.relative_to(self.files.root).as_posix()
            try:
                read = load_template(path, self.files.root)
                self._templates[path] = read
                for name, again in read.twice:
                    self.warn(
                        "declared_twice",
                        f"{file}: {name} is declared twice, and only the last one is counted. "
                        "Rename or remove one",
                        Origin(file=file, line=again),
                        what=name,
                    )
            except (TemplateError, OSError) as exc:
                line = exc.line if isinstance(exc, TemplateError) else None
                error = exc if isinstance(exc, TemplateError) else TemplateError("cannot be read")
                self._templates[path] = error
                self.warn(
                    "template_unreadable",
                    f"{file} was not read: {error}",
                    Origin(file=file, line=line),
                )
            self.files_read.add(file)
        found = self._templates[path]
        return found if isinstance(found, Template) else None

    def inline(self, body: str | Mapping[str, Any], holder: Template, name: str) -> Template | None:
        """Read a template written inside another one (a stack set's ``TemplateBody``)."""
        origin = holder.origin("Resources", name)
        try:
            document = body if isinstance(body, Mapping) else parse_template(body)[0]
        except TemplateError as exc:
            self.warn("template_unreadable", f"the template in {name} was not read: {exc}", origin)
            return None
        names = as_mapping(document.get("Resources"))
        lines = {("Resources", n): origin.line for n in names if origin.line is not None}
        return Template(file=holder.file, path=holder.path, document=document, lines=lines)

    def add(self, stack: Stack) -> bool:
        """Count a stack in; ``False`` when there are too many."""
        if len(self.stacks) >= MAX_STACKS:
            if len(self.stacks) == MAX_STACKS:
                self.warn("too_many_stacks", f"more than {MAX_STACKS} stacks; the rest is left out")
            return False
        self.stacks.append(stack)
        return True

    @contextmanager
    def exports_kept(self) -> Iterator[None]:
        """Look the exports up once while asking for many of them."""
        self.complete = True
        try:
            yield
        finally:
            self.complete, self._exports = False, None

    def exported(self, name: str | Unknown, importer: Stack) -> tuple[Stack, str] | None:
        """Return the stack and output that export ``name``.

        A name built from a stack name (``${AWS::StackName}-VpcId``) is not known before the
        stack is deployed. It matches when exactly one export fits what is known of both.
        """
        if self._exports is None:
            found = [(e, stack, o) for stack in self.stacks for o, e in stack.exports()]
            if self.complete:
                self._exports = found
        else:
            found = self._exports
        others = [e for e in found if e[1] is not importer]
        exact = [e for e in others if isinstance(name, str) and e[0] == name]
        if not exact:
            exact = [e for e in others if _same_name(e[0], name)]
        distinct = {(id(stack), output): (stack, output) for _, stack, output in exact}
        return next(iter(distinct.values())) if len(distinct) == 1 else None


def _same_name(export: str | Unknown, wanted: str | Unknown) -> bool:
    if isinstance(export, str) and isinstance(wanted, str):
        return export == wanted
    parts = [re.split(r"\$\{[^{}]*\}", str(plain(side))) for side in (export, wanted)]
    known = [max(p, key=len) for p in parts if len(p) > 1]
    if not all(len(k.strip("-:_/")) > 1 for k in known):
        return False
    first, second = (re.compile(".+".join(map(re.escape, p))) for p in parts)
    if isinstance(wanted, str):
        return first.fullmatch(wanted) is not None
    if isinstance(export, str):
        return second.fullmatch(export) is not None
    return parts[0][-1] == parts[1][-1] and parts[0][0] == parts[1][0]


class Stack:
    """One template deployed once."""

    def __init__(
        self,
        group: Group,
        template: Template,
        deployment: Deployment,
        *,
        prefix: str = "",
        parent: Stack | None = None,
        conditional: bool = False,
    ) -> None:
        """Prepare a stack whose addresses start with ``prefix``.

        Args:
            group: The upload's stacks.
            template: Its template.
            deployment: Region, name, account and parameter values.
            prefix: What its addresses start with.
            parent: The stack that nests this one; its values are the parameters' scope.
            conditional: Whether a condition can leave the whole stack out.
        """
        self.group = group
        self.template = template
        self.deployment = deployment
        self.prefix = prefix
        self.parent = parent
        self.conditional = conditional
        self.keys: dict[str, str] | None = None
        """Names in addresses worked out once, for :attr:`Deployment.keys` to use."""
        self.children: dict[str, Stack] = {}
        self._warned: set[tuple[str, str]] = set()
        self._reset(deployment.region)
        self.resources: dict[str, Mapping[str, Any]] = {}
        self.outputs: Mapping[str, Any] = {}

    def _reset(self, region: AttrValue) -> None:
        self.region_value = region
        known = region.value if not region.is_unknown and isinstance(region.value, str) else None
        self.region: str | Unknown = known or deployed(
            "AWS::Region, which the template leaves open", "${aws.region}"
        )
        self.evaluator = Evaluator(
            self, self.template.section("Mappings"), self.template.section("Conditions")
        )
        self._parameters: dict[str, Parameter] = {}
        self._resolving: set[tuple[str, str]] = set()
        self._addresses: dict[str, str | None] = {}
        self._outputs: dict[str, Any] = {}

    # Building

    def open(self) -> None:
        """Unroll loops, expand SAM, find the region and create the nested stacks."""
        self.read()
        self.nest()

    def read(self) -> None:
        """Unroll loops, expand SAM and look for the region in the zones it names."""
        self._transforms()
        self._sections()
        if self.region_value.is_unknown and self.parent is None:
            self._derive_region(self._region_of_zones())

    def region_of_imports(self) -> None:
        """Take the region of the stack it imports a value from: exports stay in one region."""
        if not self.region_value.is_unknown:
            return
        for name in _imports(self.resources):
            found = self.group.exported(self.evaluator.text(name), self)
            if found is not None and isinstance(found[0].region, str):
                self._derive_region(found[0].region)
                return

    def _derive_region(self, region: str | None) -> None:
        if region is not None:
            self._reset(AttrValue(value=region, source=Source.DERIVED))
            self._sections()

    def nest(self) -> None:
        """Create the stacks it nests and the stack sets it deploys."""
        for name, body in self.resources.items():
            if body.get("Type") in (STACK_TYPE, STACK_SET_TYPE) and self.present(name) is not False:
                self._nest(name, body)

    def _transforms(self) -> None:
        for name in self.template.transforms():
            if name not in _READ_TRANSFORMS:
                self.group.warn(
                    "macro_not_run",
                    f"{self.template.file}: macro {name} is not run, so what it adds or changes "
                    "is not counted",
                    Origin(file=self.template.file),
                )
        if isinstance(self.template.document.get("Modules"), Mapping):
            self.group.warn(
                "modules_not_read",
                f"{self.template.file}: its Modules are not read; upload the packaged template, "
                "in which they are in place",
                Origin(file=self.template.file),
            )

    def _sections(self) -> None:
        document = self.template.document
        dynamic = {"AWS::Include", _LANGUAGE} & set(self.template.transforms()) or any(
            isinstance(s, Mapping) and any(k.startswith("Fn::") for k in s)
            for s in document.values()
        )
        wanted = ("Mappings", "Conditions", "Resources", "Outputs")
        whole = self._included(document)
        dynamic = dynamic or bool(whole)
        sections = {n: {**as_mapping(whole.get(n)), **self.template.section(n)} for n in wanted}
        if dynamic or _mentions(sections["Resources"], "Fn::Transform", "Fn::ForEach"):
            sections = {n: self.evaluator.expanded(s) for n, s in sections.items()}
            for code, message in self.evaluator.skipped:
                warning = (code, f"{self.label}: {message}")
                if warning not in self._warned:
                    self._warned.add(warning)
                    self.group.warn(*warning, Origin(file=self.template.file))
            self.evaluator = Evaluator(self, sections["Mappings"], sections["Conditions"])
        resources = sections["Resources"]
        if SAM_TRANSFORM in self.template.transforms() or _mentions_type(resources):
            resources, conditions = expand_sam(resources, self.template.section("Globals"))
            if conditions:
                own = {**sections["Conditions"], **conditions}
                self.evaluator = Evaluator(self, sections["Mappings"], own)
        self.resources = {
            name: body
            for name, body in resources.items()
            if isinstance(body, Mapping) and isinstance(body.get("Type"), str)
        }
        for name in resources.keys() - self.resources.keys():
            if not name.startswith("Fn::") and ("resource_without_type", name) not in self._warned:
                self._warned.add(("resource_without_type", name))
                self.group.warn(
                    "resource_without_type",
                    f"{self.template.file}: {name} has no Type, so it is not counted. "
                    "CloudFormation refuses such a template",
                    self.origin(name),
                    what=name,
                )
        for name, body in self.resources.items():
            for key in body:
                if key not in _RESOURCE_KEYS and not str(key).startswith("Fn::"):
                    self._odd_key(name, str(key))
        self.outputs = sections["Outputs"]

    def _odd_key(self, name: str, key: str) -> None:
        """Warn about a key that no resource has: mostly another resource, indented too far."""
        if ("resource_key_unknown", f"{name}.{key}") in self._warned:
            return
        self._warned.add(("resource_key_unknown", f"{name}.{key}"))
        self.group.warn(
            "resource_key_unknown",
            f"{self.template.file}: {name} has {key} beside its Type, which CloudFormation "
            "refuses. It is not read, so check the indentation and the quotes there",
            self.origin(name),
            what=f"{key} in {name}",
        )

    def _included(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """Return the sections of the files that ``AWS::Include`` puts at the template's top."""
        transforms = document.get("Transform")
        items = transforms if isinstance(transforms, list) else [transforms]
        out: dict[str, Any] = {}
        for item in (*items, document.get("Fn::Transform")):
            if not isinstance(item, Mapping) or item.get("Name") != "AWS::Include":
                continue
            location = as_mapping(item.get("Parameters")).get("Location")
            for name, section in as_mapping(self.include(self.evaluator.text(location))).items():
                own = as_mapping(out.get(name))
                out[name] = {**own, **as_mapping(section)}
        return out

    def _region_of_zones(self) -> str | None:
        """Return the region that every zone named in the template belongs to."""
        found: set[str] = set()
        for body in self.resources.values():
            properties = body.get("Properties")
            if not isinstance(properties, Mapping):
                continue
            for key in _ZONE_KEYS:
                if key in properties:
                    value = self.evaluator.value(properties[key])
                    for zone in value if isinstance(value, list) else [value]:
                        match = _ZONE.match(zone) if isinstance(zone, str) else None
                        if match:
                            found.add(match[1])
        return found.pop() if len(found) == 1 else None

    def _nest(self, name: str, body: Mapping[str, Any]) -> None:
        properties = body.get("Properties")
        properties = properties if isinstance(properties, Mapping) else {}
        origin = self.origin(name)
        inline = self.evaluator.value(properties.get("TemplateBody"))
        if isinstance(inline, str | Mapping):
            template = self.group.inline(inline, self.template, name)
        else:
            path = self._template_of(name, body, properties)
            template = self.group.template(path) if path is not None else None
        if template is None:
            return
        depth = 0
        ancestor: Stack | None = self
        while ancestor is not None:
            depth += 1
            if ancestor.template is template or depth > MAX_NESTING:
                why = "nests itself" if depth <= MAX_NESTING else f"is over {MAX_NESTING} deep"
                message = f"nested stack {name} {why}"
                self.group.warn("nested_template_skipped", message, origin, f"nested stack {name}")
                return
            ancestor = ancestor.parent
        parameters = _given(properties.get("Parameters"))
        if body.get("Type") == STACK_SET_TYPE:
            self._stack_set(name, properties, template, parameters)
            return
        deployment = Deployment(
            region=self.region_value,
            account=self.deployment.account,
            parameters=parameters,
            keys=self.deployment.keys,
            assets=self.deployment.assets,
        )
        self._open_child(name, name, template, deployment)

    def _open_child(
        self, name: str, label: str, template: Template, deployment: Deployment
    ) -> None:
        child = Stack(
            self.group,
            template,
            deployment,
            # A construct path already starts with the stack it is in.
            prefix=self.prefix if self.deployment.keys else f"{self.prefix}{label}.",
            parent=self,
            conditional=self.conditional or self.present(name) is not True,
        )
        if self.group.add(child):
            self.children[label] = child
            child.open()

    def _template_of(
        self, name: str, body: Mapping[str, Any], properties: Mapping[str, Any]
    ) -> Path | None:
        directory = self.template.path.parent
        metadata = body.get("Metadata")
        asset = metadata.get("aws:asset:path") if isinstance(metadata, Mapping) else None
        if isinstance(asset, str):
            found = self.group.files.local(directory / asset)
            if found is not None:
                return found
        location = self.evaluator.value(properties.get("TemplateURL"))
        if isinstance(location, str | Unknown):
            stem = str(plain(location)).rpartition("/")[2].partition(".")[0]
            found = self.deployment.assets.get(stem) or self.group.files.find(location, directory)
            if found is not None:
                return found
        shown = f" ({plain(location)})" if isinstance(location, str | Unknown) else ""
        self.group.warn(
            "nested_template_missing",
            f"the template of nested stack {name}{shown} is not in the upload, so its resources "
            "are not counted; add the file and scan again",
            self.origin(name),
            f"nested stack {name}",
        )
        return None

    def _stack_set(
        self, name: str, properties: Mapping[str, Any], template: Template, given: dict[str, Any]
    ) -> None:
        """Deploy a stack set to each account and region it names."""
        groups = self.evaluator.value(properties.get("StackInstancesGroup"))
        targets: list[tuple[str | None, str, Mapping[str, Any]]] = []
        for item in groups if isinstance(groups, list) else []:
            if not isinstance(item, Mapping):
                continue
            where = item.get("DeploymentTargets")
            where = where if isinstance(where, Mapping) else {}
            accounts = where.get("Accounts") or [None]
            regions = item.get("Regions")
            if find_unknown([accounts, regions]) or not isinstance(regions, list):
                continue
            if accounts == [None]:
                self.group.warn(
                    "stack_set_accounts",
                    f"stack set {name} goes to every account of an organisation unit; one "
                    "account is counted",
                    self.origin(name),
                )
            own = {**given, **_given(item.get("ParameterOverrides"))}
            targets += [(a and str(a), str(r), own) for a in accounts for r in regions]
        if not targets:
            self.group.warn(
                "stack_set_targets",
                f"stack set {name} names no accounts and regions, so its stacks are not counted",
                self.origin(name),
                f"stack set {name}",
            )
        for account, region, values in targets[:_MAX_TARGETS]:
            label = f'{name}["{account}/{region}"]' if account else f'{name}["{region}"]'
            deployment = Deployment(
                region=AttrValue(value=region, source=Source.CODE, origin=self.origin(name)),
                account=account,
                parameters=values,
                keys=self.deployment.keys,
                assets=self.deployment.assets,
            )
            self._open_child(name, label, template, deployment)

    def origin(self, name: str) -> Origin:
        """Return where a resource is declared; one SAM makes is where its maker is."""
        lines = self.template.lines
        for length in (len(name), *range(len(name) - 1, 2, -1)):
            if ("Resources", name[:length]) in lines:
                return self.template.origin("Resources", name[:length])
        return Origin(file=self.template.file)

    # Resources

    def present(self, name: str) -> bool | Unknown:
        """Return whether a resource's condition lets it be created."""
        condition = self.resources[name].get("Condition")
        return self.evaluator.condition(condition) if isinstance(condition, str) else True

    @property
    def label(self) -> str:
        """Its name for messages: the nested stacks it is in, then its own."""
        return self.prefix.rstrip(".").partition(".")[2] or self.template.file

    def key_of(self, name: str) -> str:
        """Return the name a resource has in its address."""
        return self.deployment.keys(self, name) if self.deployment.keys else name

    def address_of(self, name: str) -> str | None:
        """Return the address of a resource, or ``None`` when its type is not kept."""
        if name not in self._addresses:
            self._addresses[name] = None  # while its own type is being decided
            body = self.resources[name]
            path = self.group.addresses.choice_path(body["Type"])
            properties = body.get("Properties")
            deciding: dict[str, Any] = {}
            if path is not None and isinstance(properties, Mapping):
                head = path.split(".", 1)[0]
                if head in properties:
                    deciding[head] = self.evaluator.value(properties[head])
            self._addresses[name] = self.group.addresses.address(
                self.key_of(name), body["Type"], deciding, self.prefix
            )
        return self._addresses[name]

    def _resource(self, name: str, attribute: str, shown: str) -> Any:  # noqa: ANN401
        body = self.resources[name]
        if self.present(name) is False:
            return unknown(f"{name} is left out by its condition {body.get('Condition')}")
        address = self.address_of(name)
        if address is None:
            return deployed(f"{name} ({body['Type']})", f"${{{name}.{snake_case(shown)}}}")
        return after_apply(address, attribute)

    # Names, for the evaluator

    def ref(self, name: str) -> Any:  # noqa: ANN401
        """Return what ``Ref`` gives for ``name``."""
        if name.startswith("AWS::"):
            return self._pseudo(name)
        if name in self.template.section("Parameters"):
            return self.parameter(name).value
        # SAM lets Ref name a function's version or alias: "Api.Version".
        head = name.partition(".")[0]
        if head in self.resources:
            return self._resource(head, "id", "id")
        return unknown(f"{name} is neither a parameter nor a resource of the template")

    def _pseudo(self, name: str) -> Any:  # noqa: ANN401
        region = self.region if isinstance(self.region, str) else ""
        account = self.deployment.account
        match name:
            case "AWS::NoValue":
                return NO_VALUE
            case "AWS::Region":
                return self.region
            case "AWS::AccountId":
                return account or deployed("the account id", "${aws.account_id}")
            case "AWS::StackName":
                return self.deployment.name or deployed("the stack name", "${aws.stack_name}")
            case "AWS::Partition":
                chinese = "aws-cn" if region.startswith("cn-") else "aws"
                return "aws-us-gov" if region.startswith("us-gov-") else chinese
            case "AWS::URLSuffix":
                return "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"
        return deployed(name, f"${{aws.{snake_case(name.removeprefix('AWS::'))}}}")

    def get_att(self, name: str, attribute: str) -> Any:  # noqa: ANN401
        """Return what ``Fn::GetAtt`` gives for an attribute of ``name``."""
        if name not in self.resources:
            return unknown(f"{name} is not a resource of the template")
        body = self.resources[name]
        head, _, rest = attribute.partition(".")
        if head == "Outputs" and body["Type"] == STACK_TYPE:
            child = self.children.get(name)
            if child is None:
                shown = f"${{{name}.outputs.{rest}}}"
                return deployed(f"output {rest} of nested stack {name}", shown)
            return child.output(rest)
        properties = body.get("Properties")
        if isinstance(properties, Mapping) and attribute in properties:
            # An attribute that repeats a property, such as a VPC's CidrBlock.
            found = self.evaluator.value(properties[attribute])
            if isinstance(found, str | int | list | Unknown):
                return found
        return self._resource(name, snake_case(attribute), attribute)

    def output(self, name: str) -> Any:  # noqa: ANN401
        """Return the value of an output."""
        if name in self._outputs:
            return self._outputs[name]
        body = self.outputs.get(name)
        if not isinstance(body, Mapping) or "Value" not in body:
            return unknown(f"{self.template.file} has no output {name}")
        condition = body.get("Condition")
        if isinstance(condition, str) and self.evaluator.condition(condition) is False:
            return unknown(f"output {name} is left out by its condition {condition}")
        with self._guard("output", name) as free:
            if not free:
                return unknown(f"output {name} depends on itself")
            self._outputs[name] = self.evaluator.value(body["Value"])
        return self._outputs[name]

    def exports(self) -> Iterator[tuple[str, str | Unknown]]:
        """Yield each output that is exported, with the export's name."""
        for name, body in self.outputs.items():
            export = body.get("Export") if isinstance(body, Mapping) else None
            if isinstance(export, Mapping) and "Name" in export:
                yield name, text_of(self.evaluator.value(export["Name"]))

    def import_value(self, name: str | Unknown) -> Any:  # noqa: ANN401
        """Return the value another stack of the upload exports as ``name``."""
        found = self.group.exported(name, self)
        if found is not None:
            stack, output = found
            return stack.output(output)
        shown = plain(name)
        return unknown(f"exported by another stack as {shown}, which is not in the upload")

    def stack_output(self, stack: str | Unknown, output: str | Unknown) -> Any:  # noqa: ANN401
        """Return an output of another stack of the upload, found by the stack's name."""
        for other in self.group.stacks:
            if isinstance(stack, str) and other.deployment.name == stack and other is not self:
                return other.output(str(plain(output)))
        return unknown(
            f"output {plain(output)} of stack {plain(stack)}, which is not in the upload"
        )

    def include(self, location: str | Unknown) -> Any:  # noqa: ANN401
        """Return the content of a local file that ``AWS::Include`` names."""
        path = self.group.files.find(location, self.template.path.parent)
        fragment = self.group.template(path) if path is not None else None
        if path is None:
            self.group.warn(
                "included_file_missing",
                f"{self.template.file} includes {plain(location)}, which is not in the upload",
                Origin(file=self.template.file),
            )
        return fragment.document if fragment is not None else None

    # Parameters

    def parameter(self, name: str) -> Parameter:
        """Return a parameter's value and where it came from."""
        if name not in self._parameters:
            with self._guard("parameter", name) as free:
                if not free:
                    return Parameter(unknown(f"parameter {name} depends on itself"), "given")
                self._parameters[name] = self._read_parameter(name)
        return self._parameters[name]

    def _read_parameter(self, name: str) -> Parameter:
        spec = self.template.section("Parameters")[name]
        spec = spec if isinstance(spec, Mapping) else {}
        kind = str(spec.get("Type", "String"))
        variable: str | None = name if self.parent is None else None
        source: Literal["given", "default", "missing"] = "missing"
        value: Any = None
        if name in self.deployment.parameters:
            raw = self.deployment.parameters[name]
            value, source = raw, "given"
            if self.parent is not None:
                value = self.parent.evaluator.value(raw)
                source, variable = self.parent.origin_of(raw)
            if value is NO_VALUE:
                value, source = None, "missing"
        if value is None and "Default" in spec:
            value, source = spec["Default"], "default"
        hidden = str(spec.get("NoEcho", "")).lower() == "true"
        if value is None:
            if hidden:
                return Parameter(Hidden(), "missing", variable)
            if self.parent is not None:
                reason = f"nested stack {self.label} gets no value for {name}"
                return Parameter(unknown(reason, f"${{param.{name}}}"), "missing")
            return Parameter(no_parameter(name, _choices(spec)), "missing", variable)
        if hidden:
            return Parameter(Hidden(value) if isinstance(value, str) else Hidden(), source)
        if (shown := hidden_as(value, name)) != value:
            return Parameter(shown, source)
        return Parameter(self._typed(kind, value), source, variable)

    def _typed(self, kind: str, value: Any) -> Any:  # noqa: ANN401
        if isinstance(value, Unknown):
            return (pieces(value, ",") if _LIST.match(kind) else None) or value
        if _SSM_VALUE.match(kind):
            return deployed(f"Parameter Store's {value}", f"${{resolve:ssm:{value}}}")
        if _LIST.match(kind):
            items = value if isinstance(value, list) else str(text_of(value)).split(",")
            stripped = [i.strip() if isinstance(i, str) else i for i in items]
            return [i for i in stripped if i != ""]
        if kind == "Number":
            return cast_value(value, "number")
        return value if isinstance(value, str) else text_of(value)

    def origin_of(self, raw: Any) -> tuple[Literal["given", "default", "missing"], str | None]:  # noqa: ANN401
        """Return where a raw value comes from when it is just a parameter of this stack."""
        name = raw.get("Ref") if isinstance(raw, Mapping) and len(raw) == 1 else None
        if isinstance(name, str) and name in self.template.section("Parameters"):
            found = self.parameter(name)
            return found.source, found.variable
        return "given", None

    def _guard(self, kind: str, name: str) -> _Guard:
        return _Guard(self._resolving, (kind, name))


class _Guard:
    """Marks a name while it is resolved; entering tells whether it was free."""

    def __init__(self, held: set[tuple[str, str]], key: tuple[str, str]) -> None:
        self.held = held
        self.key = key
        self.free = key not in held

    def __enter__(self) -> bool:
        if self.free:
            self.held.add(self.key)
        return self.free

    def __exit__(self, *_: object) -> None:
        if self.free:
            self.held.discard(self.key)


def _choices(spec: Mapping[str, Any]) -> str:
    allowed = spec.get("AllowedValues")
    if not isinstance(allowed, list) or not allowed:
        return ""
    shown = ", ".join(str(a) for a in allowed[:_MAX_CHOICES])
    more = f" and {len(allowed) - _MAX_CHOICES} more" if len(allowed) > _MAX_CHOICES else ""
    return f" (one of {shown}{more})"


def _given(parameters: Any) -> dict[str, Any]:  # noqa: ANN401
    """Return the parameters given to a nested stack: a map, or the list stack sets use."""
    if isinstance(parameters, Mapping):
        return dict(parameters)
    items: Sequence[Any] = parameters if isinstance(parameters, list) else []
    return {
        str(i["ParameterKey"]): i["ParameterValue"]
        for i in items
        if isinstance(i, Mapping) and "ParameterKey" in i and "ParameterValue" in i
    }


def _mentions(node: Any, *names: str) -> bool:  # noqa: ANN401
    """Whether a key in ``node`` starts with one of ``names``."""
    pending = [node]
    while pending:
        item = pending.pop()
        if isinstance(item, Mapping):
            if any(k.startswith(names) for k in item):
                return True
            pending.extend(v for v in item.values() if isinstance(v, Mapping | list))
        elif isinstance(item, list):
            pending.extend(v for v in item if isinstance(v, Mapping | list))
    return False


def _mentions_type(resources: Mapping[str, Any]) -> bool:
    return any(
        isinstance(b, Mapping) and str(b.get("Type", "")).startswith("AWS::Serverless::")
        for b in resources.values()
    )


def open_all(group: Group, stacks: Sequence[Stack]) -> None:
    """Open stacks that are deployed side by side and may import each other's exports."""
    for stack in stacks:
        stack.read()
    if any(stack.region_value.is_unknown for stack in stacks):
        with group.exports_kept():
            for stack in stacks:
                stack.region_of_imports()
    for stack in stacks:
        stack.nest()


def _imports(node: Any) -> Iterator[Any]:  # noqa: ANN401
    """Yield the argument of every ``Fn::ImportValue`` inside raw template data."""
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key == "Fn::ImportValue":
                yield value
            else:
                yield from _imports(value)
    elif isinstance(node, list):
        for value in node:
            yield from _imports(value)
