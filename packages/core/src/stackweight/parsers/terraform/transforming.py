"""Keep Lark from binding a rule's method again for every node it transforms.

A method decorated with ``v_args`` is a descriptor: reading it from a transformer makes a new
wrapper and copies the method's name and documentation to it. Lark reads one per tree node,
which took a fifth of the time to parse a large stack.
"""

from __future__ import annotations

from inspect import getattr_static

from lark import Transformer

__all__ = ["bind_rules"]


def bind_rules[T: Transformer](transformer: T) -> T:  # type: ignore[type-arg]
    """Keep each decorated method of ``transformer`` as bound on the instance, and return it."""
    for name in dir(type(transformer)):
        if hasattr(getattr_static(transformer, name), "visit_wrapper"):
            setattr(transformer, name, getattr(transformer, name))
    return transformer
