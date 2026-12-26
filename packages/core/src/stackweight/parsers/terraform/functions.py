"""The registry of Terraform built-in functions Stackweight can evaluate.

Each function takes evaluated arguments and returns a value or raises ``EvalError``. Unless a
function is registered with ``accepts_unknown=True`` the evaluator returns ``Unknown`` before
calling it when any argument contains an unknown value, or, with ``accepts_inside=True``, when
an argument is unknown itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from stackweight.parsers.terraform import (
    fn_collection,
    fn_encoding,
    fn_format,
    fn_network,
    fn_numeric,
    fn_string,
    fn_types,
)
from stackweight.parsers.terraform.fn_filesystem import FILE_FUNCTIONS, Sandbox, clock_functions
from stackweight.parsers.terraform.fnbase import HclFunction

# Evaluated by the evaluator itself: they need lazy arguments or the module directory.
SPECIAL_FORMS = frozenset({"try", "can"})


class FunctionRegistry:
    """Built-in functions by name, plus the file sandbox used by ``file`` and friends."""

    def __init__(
        self, functions: Iterable[HclFunction] = (), sandbox: Sandbox | None = None
    ) -> None:
        """Create a registry holding ``functions``.

        Args:
            functions: the plain functions.
            sandbox: enables ``file``, ``fileexists`` and ``templatefile`` inside its root.
        """
        self._functions = {f.name: f for f in functions}
        self.sandbox = sandbox

    def get(self, name: str) -> HclFunction | None:
        """Return the function called ``name``, or ``None`` when it is not supported."""
        return self._functions.get(name)

    def names(self) -> frozenset[str]:
        """Return the names of every supported function, special forms included."""
        files = FILE_FUNCTIONS if self.sandbox is not None else frozenset()
        return frozenset(self._functions) | SPECIAL_FORMS | files

    def register(self, function: HclFunction) -> None:
        """Add or replace a function."""
        self._functions[function.name] = function


def default_registry(sandbox_root: Path, scan_time: datetime) -> FunctionRegistry:
    """Build the registry with the function subset from the design (Part 1, section 6.2).

    Args:
        sandbox_root: ``file``, ``fileexists`` and ``templatefile`` may only read inside this
            directory.
        scan_time: the value ``timestamp()`` returns, marked as assumed.
    """
    registry = FunctionRegistry(sandbox=Sandbox(sandbox_root))
    for module in (
        fn_numeric,
        fn_string,
        fn_format,
        fn_collection,
        fn_types,
        fn_encoding,
        fn_network,
    ):
        for function in module.FUNCTIONS:
            registry.register(function)
    for function in clock_functions(scan_time):
        registry.register(function)
    return registry
