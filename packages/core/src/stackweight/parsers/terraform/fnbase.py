"""Shared pieces for the built-in function modules."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from stackweight.parsers.terraform.hclvalues import EvalError, HclValue

type FunctionImpl = Callable[..., HclValue]


@dataclass(frozen=True, slots=True)
class HclFunction:
    """A callable built-in with its unknown-handling flag.

    Attributes:
        name: the Terraform function name.
        impl: the implementation; it raises ``EvalError`` for bad arguments.
        accepts_unknown: when true, the function receives arguments that contain unknowns.
        accepts_inside: when true, it receives collections with unknowns inside, but no argument
            that is unknown itself.
    """

    name: str
    impl: FunctionImpl
    accepts_unknown: bool = False
    accepts_inside: bool = False

    def __call__(self, *args: HclValue) -> HclValue:
        """Call the implementation."""
        return self.impl(*args)


def fn(
    name: str, *, accepts_unknown: bool = False, accepts_inside: bool = False
) -> Callable[[FunctionImpl], HclFunction]:
    """Decorate an implementation into an ``HclFunction``."""

    def wrap(impl: FunctionImpl) -> HclFunction:
        return HclFunction(name, impl, accepts_unknown, accepts_inside)

    return wrap


def arity(name: str, args: tuple[HclValue, ...], low: int, high: int | None = None) -> None:
    """Check the argument count.

    Raises:
        EvalError: when there are too few or too many arguments.
    """
    high = low if high is None else high
    if not low <= len(args) <= high:
        raise EvalError(f"{name}: wrong number of arguments ({len(args)})")
