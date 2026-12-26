"""Map cloud module tasks to canonical resources.

The mapping files in ``catalog/data/ansible`` say which modules create which canonical
(Terraform) resource types and how their arguments become attributes; see
:mod:`.mapping_schema`. Tasks whose module has no mapping are configuration tasks.

Values the parser could not know stay unknown with their reason. A value read from a
registered result carries the reason ``known after apply: <address>``, which the parser
turns into a reference edge, as the Terraform parser does for ``aws_subnet.a.id``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import Any, Final

from stackweight.parsers.ansible.mapping_schema import CollectionMapping, ModuleMapping
from stackweight.parsers.ansible.models import Task
from stackweight.parsers.ansible.module_build import (
    MAX_INSTANCES,
    UNDEFINED,
    MappedTask,
    PendingReference,
    TaskBuild,
    as_flag,
    as_number,
    as_text,
    converted,
    get_path,
    is_absent,
)
from stackweight.parsers.ansible.templating import AFTER_APPLY, Rendered, Templar
from stackweight.yamlsafe import load_yaml

__all__ = [
    "AFTER_APPLY",
    "MAPPING_DIR",
    "MAX_INSTANCES",
    "UNDEFINED",
    "MappedTask",
    "ModuleMapper",
    "PendingReference",
    "get_path",
    "is_absent",
]

MAPPING_DIR: Final = Path(__file__).parents[2] / "catalog" / "data" / "ansible"
"""Where the built-in mapping files live."""


_OTHER_CLOUDS: Final = (
    "cloudscale_ch.cloud.",
    "community.digitalocean.",
    "community.general.linode",
    "community.general.scaleway_",
    "community.vmware.",
    "digitalocean.cloud.",
    "hetzner.hcloud.",
    "ibm.cloudcollection.",
    "kubernetes.core.helm",
    "kubernetes.core.k8s",
    "linode.cloud.",
    "ngine_io.",
    "openstack.cloud.",
    "oracle.oci.",
    "ovirt.ovirt.",
    "vultr.cloud.",
)
"""What the modules of clouds without a mapping file start with."""


def _collections(path: Path) -> tuple[CollectionMapping, ...]:
    return tuple(
        CollectionMapping.model_validate(load_yaml(p.read_text(encoding="utf-8")))
        for p in sorted(path.glob("*.yaml"))
    )


@cache
def _builtin_collections() -> tuple[CollectionMapping, ...]:
    return _collections(MAPPING_DIR)


class ModuleMapper:
    """Maps tasks of known cloud modules to canonical resources."""

    def __init__(
        self, collections: Sequence[CollectionMapping], templar: Templar | None = None
    ) -> None:
        """Create a mapper from loaded mapping files."""
        self.collections = list(collections)
        self.templar = templar or Templar()
        self._modules: dict[str, tuple[CollectionMapping, ModuleMapping]] = {}
        for collection in self.collections:
            for name, spec in collection.modules.items():
                self._modules[name] = (collection, spec)

    @classmethod
    def load_dir(cls, path: Path) -> ModuleMapper:
        """Load every ``*.yaml`` mapping file in ``path``."""
        return cls(_collections(path))

    @classmethod
    def load_builtin(cls) -> ModuleMapper:
        """Load the mapping files shipped with the package; they are read once."""
        return cls(_builtin_collections())

    @property
    def known_modules(self) -> frozenset[str]:
        """Every mapped module name."""
        return frozenset(self._modules)

    def mapping(self, module: str) -> ModuleMapping | None:
        """Return the mapping for ``module``, or ``None`` when it is not a cloud module."""
        found = self._modules.get(module)
        return found[1] if found else None

    def defaults_groups(self, module: str) -> list[str]:
        """``module_defaults`` group names that apply to ``module`` (``group/aws``)."""
        names = [f"group/{module.rsplit('.', 1)[0]}"]
        for collection in self.collections:
            if module.startswith(collection.collection + "."):
                for group in collection.module_defaults_groups:
                    names += [f"group/{group}", f"group/{collection.collection}.{group}"]
        return names

    def may_cost(self, module: str) -> bool:
        """Whether a module without a mapping can make something with a price.

        One of a cloud can, unless it only reads or its collection's file lists it as free.
        """
        collection, _, short = module.rpartition(".")
        if short.endswith(("_info", "_facts")):
            return False
        for known in self.collections:
            if known.collection == collection:
                return short not in known.free
        return module.startswith(_OTHER_CLOUDS)

    def map_task(
        self,
        task: Task,
        rendered_args: Mapping[str, Rendered],
        loop_item: Rendered | None = None,
        *,
        address_prefix: str = "ansible.task",
        name: str = "task",
        index: Sequence[int | str] = (),
        raw_args: Mapping[str, Any] | None = None,
    ) -> MappedTask | None:
        """Map one task, for one loop item, to resources.

        Args:
            task: The task.
            rendered_args: Its arguments, templated, with module defaults merged.
            loop_item: The loop item, used by child attributes.
            address_prefix: Address up to the canonical type, such as ``ansible.site.vpc``.
            name: The resource name, usually the task name as a slug.
            index: Loop position (an int) or key (a string) for the address.
            raw_args: Arguments before templating, to tell code from variables.

        Returns:
            The resources, or ``None`` when the module is not a mapped cloud module.
        """
        found = self._modules.get(task.module)
        if found is None:
            return None
        collection, spec = found
        args, raw = dict(rendered_args), raw_args or task.args
        for argument, others in spec.aliases.items():
            for other in others:
                if other in args and argument not in args:
                    args[argument] = args[other]
                    raw = {**raw, argument: raw.get(other)}
        kinds = ((spec.numbers, as_number), (spec.flags, as_flag), (spec.texts, as_text))
        for paths, read in kinds:
            for path in paths:
                args = converted(args, path.split("."), read)
        build = TaskBuild(self.templar, task, collection.provider, spec, args, raw)
        return build.run(address_prefix, name, list(index), loop_item)
