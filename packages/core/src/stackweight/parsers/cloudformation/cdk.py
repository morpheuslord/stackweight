"""``CdkParser``: read the cloud assembly that ``cdk synth`` writes.

An app's code is never run. ``cdk synth`` runs it on the person's own machine and writes
``cdk.out``: a manifest, one CloudFormation template per stack, and a folder per stage. The
manifest gives each stack's account and region, and the templates' metadata the path of the
construct each resource comes from, so addresses read like the app's code:
``cdk.aws_lambda_function.Shop/Api/Handler``. The format is described at
https://docs.aws.amazon.com/cdk/v2/guide/configure-synth.html and in
https://github.com/aws/aws-cdk-cli/tree/main/packages/%40aws-cdk/cloud-assembly-schema.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from stackweight.characters import load_json
from stackweight.environments.cloudformation import stage_of
from stackweight.environments.names import matches
from stackweight.ingest.tree import MAX_TEMPLATE_BYTES
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Origin, Source
from stackweight.parsers.base import ParseOptions, RootParse
from stackweight.parsers.cloudformation.assemble import assemble, new_builder
from stackweight.parsers.cloudformation.files import StackFiles
from stackweight.parsers.cloudformation.mappings import as_mapping, builtin_mappings
from stackweight.parsers.cloudformation.parser import Given, given_values
from stackweight.parsers.cloudformation.stacks import Group, Stack, open_all
from stackweight.parsers.mapped.build import Mappings

__all__ = ["SYNTH_HELP", "CdkParser"]

SYNTH_HELP: Final = (
    "run 'npx cdk synth' in the app's folder, then read or upload the folder again with the "
    "cdk.out folder it writes (it is often left out by .gitignore); the app's code is never run "
    "here"
)
_MANIFEST: Final = "manifest.json"
_OUTPUT: Final = "cdk.out"
_ENVIRONMENT: Final = re.compile(r"^aws://([^/]+)/([^/]+)$")
_UNSAFE: Final = re.compile(r"[\[\]{}#;]")
_HIDDEN: Final = ("Resource", "Default")
_MAX_STAGES: Final = 100


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class _Artifact:
    """One stack of an assembly: its template, name and settings, and the manifest's place.

    ``assets`` gives the file behind each asset hash, nested templates among them.
    """

    template: Path
    name: str
    environment: str
    parameters: Mapping[str, Any]
    manifest: str
    assets: Mapping[str, Path]


class CdkParser:
    """Parses synthesised CDK apps without running their code or calling AWS."""

    kind = "cdk"

    def __init__(
        self, *, clock: Callable[[], datetime] = _utc_now, mappings: Mappings | None = None
    ) -> None:
        """Create a parser; see :class:`~.parser.CloudFormationParser`."""
        self.clock = clock
        self._mappings = mappings

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the app in ``root``; no file outside it is read."""
        return self.parse_root_with_files(root, root, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse one app of the stack extracted to ``stack_root``."""
        return self.parse_roots([(root_dir, "")], stack_root, options)

    def parse_roots(
        self, roots: Sequence[tuple[Path, str]], stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse apps side by side, linking exports to imports across their stacks."""
        builder = new_builder(self._mappings or builtin_mappings())
        base = stack_root.resolve()
        group = Group(StackFiles(base), builder)
        opened: list[Stack] = []
        for root, prefix in roots:
            directory = root.resolve()
            assembly = _assembly_of(group, directory)
            if assembly is None:
                where = directory.relative_to(base).as_posix()
                what = "The CDK app" if where == "." else f"The CDK app in {where}"
                origin = Origin(file=(directory / "cdk.json").relative_to(base).as_posix())
                group.warn("cdk_not_synthesised", f"{what} has no cdk.out: {SYNTH_HELP}", origin)
                continue
            picked = options.picked_for("cdk", directory, base)
            for artifact in _stacks(group, assembly, 0, picked.stage if picked else None):
                stack = _open(group, artifact, prefix, options)
                if stack is not None and group.add(stack):
                    opened.append(stack)
        open_all(group, opened)
        return assemble(group, builder, "cdk", self.clock())


def _assembly_of(group: Group, directory: Path) -> Path | None:
    """Return the assembly of the app in ``directory``: where cdk.json says, or cdk.out."""
    places = [directory / _OUTPUT, directory]
    config = group.files.local(directory / "cdk.json")
    if config is not None:
        output = as_mapping(_json(group, config)).get("output")
        if isinstance(output, str) and output:
            places.insert(0, directory / output)
    for place in places:
        if group.files.local(place / _MANIFEST) is not None:
            return place
    return None


def _json(group: Group, path: Path) -> Any:  # noqa: ANN401
    file = path.relative_to(group.files.root).as_posix()
    group.files_read.add(file)
    try:
        if path.stat().st_size <= MAX_TEMPLATE_BYTES:
            text = path.read_text(encoding="utf-8-sig")
            return load_json(text)
        problem = "it is too large"
    except (OSError, ValueError, RecursionError):
        problem = "it is not valid JSON"
    group.warn("cdk_manifest_unreadable", f"{file} was not read: {problem}", Origin(file=file))
    return None


def _other_stage(name: str, artifact: Mapping[str, Any], wanted: str | None) -> bool:
    """Whether an artifact belongs to another environment than the one that is read."""
    stage = stage_of(name, artifact) if wanted is not None else None
    return stage is not None and wanted is not None and not matches(stage, wanted)


def _stacks(group: Group, assembly: Path, depth: int, wanted: str | None = None) -> list[_Artifact]:
    """Return the stacks of an assembly and of the stages inside it, in name order.

    Those of other environments than ``wanted`` are left out.
    """
    path = group.files.local(assembly / _MANIFEST)
    if path is None or depth > _MAX_STAGES:
        return []
    manifest = as_mapping(_json(group, path))
    file = path.relative_to(group.files.root).as_posix()
    artifacts = [
        as_mapping(a)
        for name, a in sorted(as_mapping(manifest.get("artifacts")).items())
        if not _other_stage(name, as_mapping(a), wanted)
    ]
    assets = _assets(group, assembly, artifacts)
    out: list[_Artifact] = []
    for artifact in artifacts:
        properties = as_mapping(artifact.get("properties"))
        if artifact.get("type") == "cdk:cloud-assembly":
            inner = properties.get("directoryName")
            if isinstance(inner, str) and inner not in ("", "."):
                out += _stacks(group, assembly / inner, depth + 1, wanted)
            continue
        template = properties.get("templateFile")
        if artifact.get("type") != "aws:cloudformation:stack" or not isinstance(template, str):
            continue
        found = group.files.local(assembly / template)
        if found is None:
            group.warn("template_missing", f"{file} names {template}, which is not in the upload")
            continue
        name = properties.get("stackName") or artifact.get("displayName") or _stem(found)
        out.append(
            _Artifact(
                template=found,
                name=str(name),
                environment=str(artifact.get("environment", "")),
                parameters=as_mapping(properties.get("parameters")),
                manifest=file,
                assets=assets,
            )
        )
    _missing_context(group, manifest, file)
    return out


def _assets(
    group: Group, assembly: Path, artifacts: Sequence[Mapping[str, Any]]
) -> dict[str, Path]:
    """Return the templates among an assembly's assets by their hash, as their URLs end."""
    out: dict[str, Path] = {}
    for artifact in artifacts:
        name = as_mapping(artifact.get("properties")).get("file")
        if artifact.get("type") != "cdk:asset-manifest" or not isinstance(name, str):
            continue
        path = group.files.local(assembly / name)
        files = as_mapping(as_mapping(_json(group, path)).get("files")) if path else {}
        for key, body in files.items():
            source = as_mapping(as_mapping(body).get("source")).get("path")
            if isinstance(source, str) and source.endswith(".json"):
                found = group.files.local(assembly / source)
                if found is not None:
                    out[key] = found
    return out


def _missing_context(group: Group, manifest: Mapping[str, Any], file: str) -> None:
    missing = manifest.get("missing")
    kinds = (
        Counter(
            str(as_mapping(m).get("provider", "lookup"))
            for m in missing or []
            if isinstance(m, Mapping)
        )
        if isinstance(missing, list)
        else Counter[str]()
    )
    if kinds:
        shown = ", ".join(sorted(kinds))
        group.warn(
            "cdk_context_missing",
            f"cdk synth had no answer for {sum(kinds.values())} lookups ({shown}) and wrote "
            "stand-in values; run it again with AWS credentials so that cdk.context.json is filled",
            Origin(file=file),
        )


def _open(group: Group, artifact: _Artifact, prefix: str, options: ParseOptions) -> Stack | None:
    template = group.template(artifact.template)
    if template is None:
        return None
    given = Given()
    given.add(artifact.parameters, Source.CODE, artifact.manifest)
    given_values(group, options, given)
    deployment = replace(
        given.deployment(), name=artifact.name, keys=_construct_key, assets=artifact.assets
    )
    match = _ENVIRONMENT.match(artifact.environment)
    if match is not None:
        account, region = match.groups()
        if not account.startswith("unknown-"):
            deployment = replace(deployment, account=account)
        if not region.startswith("unknown-"):
            origin = Origin(file=artifact.manifest)
            named = AttrValue(value=region, source=Source.CODE, origin=origin)
            deployment = replace(deployment, region=named)
    return Stack(group, template, deployment, prefix=prefix)


def _construct_key(stack: Stack, name: str) -> str:
    """Return the construct path of a resource, without CDK's own ``Resource`` at its end."""
    if stack.keys is None:
        stack.keys = _construct_keys(stack)
    return stack.keys[name]


def _construct_keys(stack: Stack) -> dict[str, str]:
    short: dict[str, str] = {}
    full: dict[str, str] = {}
    for name, body in stack.resources.items():
        path = as_mapping(body.get("Metadata")).get("aws:cdk:path")
        if not isinstance(path, str) or not path:
            path = f"{_stem(stack.template.path)}/{name}"
        parts = path.split("/")
        full[name] = _UNSAFE.sub("_", path)
        shown = parts[:-1] if len(parts) > 2 and parts[-1] in _HIDDEN else parts
        short[name] = _UNSAFE.sub("_", "/".join(shown))
    used = Counter((stack.resources[n]["Type"], key) for n, key in short.items())
    return {
        n: key if used[stack.resources[n]["Type"], key] == 1 else full[n]
        for n, key in short.items()
    }


def _stem(path: Path) -> str:
    return path.name.removesuffix(".json").removesuffix(".template").removesuffix(".nested")
