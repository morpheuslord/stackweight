"""Limits that bound the size and cost of an expression."""

from dataclasses import dataclass, fields
from typing import Final

# The parser is recursive; about ten Python frames per nesting level keeps 64 well inside the
# default recursion limit. The CEL C++ evaluator stops at a depth of 32 by itself.
MAX_NESTING_CEILING: Final = 64


@dataclass(frozen=True, slots=True)
class ExprLimits:
    """Bounds applied when compiling and evaluating an expression.

    Attributes:
        max_source_chars: Longest accepted source text, in characters.
        max_nesting: Deepest accepted nesting of the syntax tree, parentheses included; at
            most 64.
        max_cost: Highest accepted estimated evaluation cost. One unit is about one step of
            the evaluator, such as reading a field or applying an operator; see ADR-0002 for
            the calibration.
        max_list_size: Most items accepted in any list or map passed in or returned.
    """

    max_source_chars: int = 4096
    max_nesting: int = 32
    max_cost: int = 100_000
    max_list_size: int = 10_000

    def __post_init__(self) -> None:
        """Reject limits that are not positive integers."""
        for field in fields(self):
            value = getattr(self, field.name)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                msg = f"{field.name} must be a positive integer, got {value!r}"
                raise ValueError(msg)
        if self.max_nesting > MAX_NESTING_CEILING:
            msg = f"max_nesting must be at most {MAX_NESTING_CEILING}, got {self.max_nesting}"
            raise ValueError(msg)


DEFAULT_LIMITS = ExprLimits()
