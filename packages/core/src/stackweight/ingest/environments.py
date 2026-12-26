"""Find the environments of a stack, and what to read for the one that is picked.

One code base is often deployed several times with other values: ``prod.tfvars`` and
``staging.tfvars``, ``values-prod.yaml``, ``overlays/prod``, ``main.prod.bicepparam``, a section of
``samconfig.toml``, an Ansible inventory. No tool loads those by itself, because a person names
them on the command line. :func:`find_environments` lists them, and :func:`choose` says what each
root of the stack is read with when one name is picked for all of them.

Files are read as text only and nothing is run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from stackweight.environments.ansible import ansible_environments
from stackweight.environments.azure import azure_environments
from stackweight.environments.cloudformation import cdk_environments, template_environments
from stackweight.environments.folders import folder_environments, roots_of
from stackweight.environments.found import Found, Picked, Place, unique
from stackweight.environments.kubernetes import helm_environments
from stackweight.environments.names import folder_environment, main_first, matches, spread
from stackweight.environments.terraform import terraform_environments
from stackweight.environments.unread import wrapper_environments
from stackweight.ingest.inventory import StackInventory, detect_stack, walk_files
from stackweight.ingest.tree import Tree
from stackweight.models.parsed_stack import Framework

__all__ = ["Environments", "find_environments"]

_LARGEST: Final = 1_000_000


@dataclass(frozen=True, slots=True)
class Environments:
    """The environments of a stack.

    Attributes:
        base: The top of the stack.
        inventory: Its roots.
        found: Every environment of every root.
    """

    base: Path
    inventory: StackInventory
    found: tuple[Found, ...]

    def names(self) -> list[str]:
        """Return each environment that can be picked once, production first."""
        return spread(f.name for f in self.found if f.way != "unread" and f.name != "default")

    def has(self, wanted: str) -> bool:
        """Whether there is something to read for an environment."""
        return any(matches(f.name, wanted) for f in self.found if f.way != "unread")

    def of(self, place: Place, wanted: str) -> list[Found]:
        """Return what there is for one environment of one root."""
        return [f for f in self.found if f.place == place and matches(f.name, wanted)]

    def roots(self, wanted: str) -> dict[Framework, list[Path]]:
        """Return the roots to read for an environment."""
        return roots_of(self.inventory.roots, wanted)

    def picked(self, place: Place, wanted: str) -> Picked | None:
        """Return what to read a root with, or ``None`` when it has no such environment."""
        found = [f for f in self.of(place, wanted) if f.way != "unread"]
        if not found:
            return None
        files = [n for f in found if f.way == "files" for n in f.files]
        by_way = {f.way: f for f in found}
        texts = [self._text(n) for n in files]
        settings = {
            f.setting: f.name
            for f in found
            if f.way == "setting" and not any(_gives(t, f.setting) for t in texts)
        }
        inventory = by_way.get("inventory")
        return Picked(
            name=found[0].name,
            files=tuple(self.base / n for n in dict.fromkeys(files)),
            settings=settings,
            workspace=by_way["workspace"].name if "workspace" in by_way else None,
            section=by_way["section"].name if "section" in by_way else None,
            stage=by_way["stage"].name if "stage" in by_way else None,
            inventory=self.base / inventory.setting if inventory is not None else None,
            group=by_way["group"].name if "group" in by_way else None,
        )

    def _text(self, name: str) -> str:
        path = self.base / name
        try:
            return path.read_text(encoding="utf-8") if path.stat().st_size < _LARGEST else ""
        except (OSError, UnicodeDecodeError):
            return ""


def _gives(text: str, name: str) -> bool:
    """Whether a value file has a value for ``name`` itself."""
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def _own_folder(found: Iterable[Found]) -> Iterable[Found]:
    """Leave out values of one environment for the root of another one."""
    for item in found:
        if item.place is not None and item.way == "files":
            home = folder_environment(Path(item.place.root).parts)
            if home is not None and not matches(home[1], item.name):
                continue
        yield item


def find_environments(base: Path, inventory: StackInventory | None = None) -> Environments:
    """Find every environment of the stack in ``base``.

    Args:
        base: The top of the stack, an extracted upload or a folder.
        inventory: Its roots, when they are known already.
    """
    top = base.resolve()
    inventory = inventory or detect_stack(top)
    tree = Tree(top)
    for _, files in walk_files(top):
        tree.add(files)

    def roots(framework: Framework) -> Sequence[str]:
        return [r.as_posix() for r in inventory.roots.get(framework, ())]

    found = [
        *folder_environments(inventory.roots),
        *terraform_environments(tree, roots("terraform")),
        *ansible_environments(tree, roots("ansible")),
        *template_environments(tree, roots("cloudformation")),
        *cdk_environments(tree, roots("cdk")),
        *azure_environments(tree, "arm", roots("arm")),
        *azure_environments(tree, "bicep", roots("bicep")),
        *helm_environments(tree, roots("kubernetes")),
        *wrapper_environments(tree),
    ]
    kept = unique(_own_folder(found))
    kept.sort(key=lambda f: (f.place.key if f.place else "~", *main_first(f.name)))
    return Environments(top, inventory, tuple(kept))
