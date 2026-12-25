"""Finders for the frameworks besides Terraform and Ansible: where each one's roots are.

A finder gets the :class:`Tree` of a stack and returns its roots. Finders run in the order of
:data:`FINDERS`, and one can claim files so that later finders leave them alone: the templates
that CDK writes to ``cdk.out`` belong to the CDK app and are not CloudFormation roots of
their own.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from stackweight.ingest.cloudformation import cdk_roots, template_roots
from stackweight.ingest.kubernetes import find_kubernetes
from stackweight.ingest.tree import Tree
from stackweight.models.parsed_stack import Framework
from stackweight.parsers.azure.finders import find_arm, find_bicep

__all__ = ["FINDERS", "Finder"]

type Finder = Callable[[Tree], list[Path]]

FINDERS: Final[tuple[tuple[Framework, Finder], ...]] = (
    ("cdk", cdk_roots),
    ("cloudformation", template_roots),
    ("bicep", find_bicep),
    ("arm", find_arm),
    ("kubernetes", find_kubernetes),
)
"""Each framework's finder, in the order they run."""
