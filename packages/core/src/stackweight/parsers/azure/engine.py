"""The state shared by every deployment of one root: limits, files, traces and parameters."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from stackweight.models.values import JSONValue
from stackweight.parsers.azure.blanks import Blank, Blanks, EvalError, LimitReached
from stackweight.parsers.azure.evaluator import Evaluator
from stackweight.parsers.azure.files import StackFiles
from stackweight.parsers.azure.functions import BUILTINS
from stackweight.parsers.azure.identity import RootPlace
from stackweight.parsers.azure.limits import MAX_DEPLOYMENTS, MAX_RESOURCES
from stackweight.parsers.azure.template import DeploymentTemplate

__all__ = ["LOCATION", "NO_LOCATION", "NO_VALUE", "Engine", "Memo", "RootValue", "Trace"]

NO_VALUE: Final = "parameter has no value: "
"""Reason for a parameter nobody gave a value."""

NO_LOCATION: Final = "the resource group's location is not in the template: set location"
"""Reason for the region of what is deployed where its resource group is."""

LOCATION: Final = "location"
"""The variable that sets where the resource group is."""

type Trace = dict[str, bool]
"""The root parameters an expression read, with whether each value was its default."""


@dataclass(frozen=True, slots=True)
class RootValue:
    """A parameter value from a parameter file or from the person."""

    value: Any
    source: str


@dataclass(slots=True)
class Memo:
    """A value worked out once, with the parameters it read."""

    value: Any = None
    error: EvalError | None = None
    trace: Trace = field(default_factory=dict)
    done: bool = False


class Engine:
    """Evaluates the deployments of one root."""

    def __init__(
        self,
        files: StackFiles,
        clock: datetime,
        load: Callable[[str], DeploymentTemplate],
        overrides: Mapping[str, JSONValue],
    ) -> None:
        """Create an engine.

        Args:
            files: Reads the stack's files.
            clock: What ``utcNow()`` returns.
            load: Parses the template at a path from the stack root.
            overrides: Variable values the person set; ``location`` also sets the location
                of the resource group.
        """
        self.files = files
        self.clock = clock
        self.load = load
        self.blanks = Blanks()
        self.evaluator = Evaluator(self.blanks, BUILTINS)
        self.root_place = RootPlace(self.blanks)
        self.trace: Trace = {}
        self.instances = 0
        self.deployments = 0
        given = overrides.get(LOCATION)
        self.root_location: Any = (
            given
            if isinstance(given, str) and given
            else Blank(
                f"param:{LOCATION}",
                LOCATION,
                frozenset({NO_LOCATION}),
                frozenset({LOCATION}),
            )
        )

    def once(self, memo: Memo, compute: Callable[[], Any], what: str) -> Any:  # noqa: ANN401
        """Return a value worked out on first use, and add what it read to the open trace.

        Raises:
            EvalError: When the value has an error, or needs itself.
        """
        if not memo.done:
            if memo.error is not None:
                raise memo.error
            memo.error = EvalError(f"{what} depends on itself")
            outer, self.trace = self.trace, memo.trace
            try:
                memo.value = compute()
                memo.error = None
            except EvalError as exc:
                memo.error = exc
            except RecursionError:
                memo.error = LimitReached(f"{what} is nested too deeply")
            finally:
                self.trace = outer
                memo.done = True
        self.read(memo.trace)
        if memo.error is not None:
            raise memo.error
        return memo.value

    def read(self, trace: Trace) -> None:
        """Add parameters to the open trace."""
        for name, default in trace.items():
            self.trace[name] = self.trace.get(name, True) and default

    def traced(self, compute: Callable[[], Any]) -> tuple[Any, Trace]:
        """Return a value and the parameters it read, without touching the open trace."""
        outer, self.trace = self.trace, {}
        try:
            return compute(), self.trace
        finally:
            self.trace = outer

    def count_instance(self) -> None:
        """Count one more resource.

        Raises:
            LimitReached: When there are too many.
        """
        self.instances += 1
        if self.instances > MAX_RESOURCES:
            raise LimitReached(f"the template declares more than {MAX_RESOURCES} resources")

    def count_deployment(self) -> None:
        """Count one more nested deployment.

        Raises:
            LimitReached: When there are too many.
        """
        self.deployments += 1
        if self.deployments > MAX_DEPLOYMENTS:
            raise LimitReached(f"the template has more than {MAX_DEPLOYMENTS} deployments")
