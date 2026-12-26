"""The parser interface every format's parser follows."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from stackweight.environments.found import Picked
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import JSONValue

UNUSED_VALUE: Final = "unknown_parameter"
"""Code of the warning about a value given for a name that the code does not have."""


def unused_value(name: str) -> str:
    """Return what to say about a value for ``name``, the same words for every format."""
    return f"nothing in the code takes a value for {name}, so the one given is not used"


class ParseOptions(BaseModel):
    """Options a user can set for one parse.

    Attributes:
        var_files: extra Terraform variable files, applied in order after the auto files.
        var_overrides: per-scan variable values that win over every file.
        workspace: value of ``terraform.workspace``.
        extra_vars: Ansible extra vars.
        clusters: what Kubernetes objects run on when the stack does not say, by the directory
            they are in; ``""`` is for every directory without an entry of its own.
        environment: the environment to read the stack for, such as ``prod``. Its value files go
            before ``var_files``, so a file named by itself still wins.
        environments: the same for single roots, by their path from the top of the stack.
        picked: what the registry found for them, by framework and root. Not for callers.
    """

    model_config = ConfigDict(extra="forbid")

    var_files: list[Path] = Field(default_factory=list)
    var_overrides: dict[str, JSONValue] = Field(default_factory=dict)
    workspace: str = "default"
    extra_vars: dict[str, JSONValue] = Field(default_factory=dict)
    clusters: dict[str, ClusterChoice] = Field(default_factory=dict)
    environment: str | None = None
    environments: dict[str, str] = Field(default_factory=dict)
    picked: dict[str, Picked] = Field(default_factory=dict, repr=False)

    def picked_for(self, framework: str, root: Path, stack_root: Path) -> Picked | None:
        """Return what the root at ``root`` is read with for its environment, if one is picked."""
        if not self.picked or not root.is_relative_to(stack_root):
            return None
        return self.picked.get(f"{framework}:{root.relative_to(stack_root).as_posix()}")


class Parser(Protocol):
    """Turns a stack directory into a ``ParsedStack``."""

    kind: str

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the stack rooted at ``root``."""
        ...


@dataclass(frozen=True, slots=True)
class RootParse:
    """The result of parsing one root of a larger stack.

    Attributes:
        stack: The parsed root, with addresses as the parser writes them.
        files_parsed: Files the parser read, relative to the stack root, so the registry can
            count a file shared by two roots once.
        secrets: Texts that must not stay in the stack, such as those of files the code reads.
            The registry replaces them.
    """

    stack: ParsedStack
    files_parsed: frozenset[str]
    secrets: frozenset[str] = field(default=frozenset(), repr=False)


class RootParser(Protocol):
    """A parser that can parse one root directory inside a larger stack."""

    kind: str

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse the root in ``root_dir`` of the stack extracted to ``stack_root``."""
        ...


@runtime_checkable
class GroupParser(Protocol):
    """A parser whose roots are deployed side by side and may refer to each other."""

    def parse_roots(
        self, roots: Sequence[tuple[Path, str]], stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse every root at once.

        Args:
            roots: Each root and what every address in it starts with.
            stack_root: The stack root; nothing outside it is read.
            options: Variable files, already resolved to files that may be read, and values.
        """
        ...
