"""``sensitive`` and ``nonsensitive``.

Terraform only marks what ``sensitive`` is given. Here the value itself is hidden at once, the way
a variable declared ``sensitive`` is: a password, a token or a key never gets into a setting, a
template or another function's result. Sizes, places and names stay, because prices need them.
"""

from __future__ import annotations

from stackweight.hiding.values import Hider
from stackweight.parsers.terraform.fnbase import HclFunction, arity
from stackweight.parsers.terraform.hclvalues import HclValue

__all__ = ["secret_functions"]


def secret_functions(hider: Hider) -> list[HclFunction]:
    """Return the two functions; ``hider`` remembers the secrets, to find their copies."""

    def sensitive(*args: HclValue) -> HclValue:
        arity("sensitive", args, 1)
        hidden: HclValue = hider.secret(args[0])
        return hidden

    def nonsensitive(*args: HclValue) -> HclValue:
        arity("nonsensitive", args, 1)
        return args[0]

    return [
        HclFunction("sensitive", sensitive, accepts_unknown=True),
        HclFunction("nonsensitive", nonsensitive, accepts_unknown=True),
    ]
