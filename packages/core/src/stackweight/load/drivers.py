"""Driver values and action rates (design section 10.1).

:func:`resolve_drivers` turns each driver into a number the rate expressions use: counts as
plain numbers (multiplied by the input ``scale``), rates normalised to per second, per entity
of their ``per`` driver (``20 per users per day`` is ``20 / 86400`` per user per second).
:func:`action_rates` then evaluates each action's ``rate`` expression to events per second at
average load. Both record every value in a :class:`~stackweight.load.trace.TraceStore`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Annotated, Final, Self, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from stackweight.expr import ExpressionError
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.schema import (
    HOURS_PER_DAY,
    PEAK_FACTOR_DRIVER,
    DefinitionError,
    Diagnostic,
    DriverDef,
    check_time_profile,
)
from stackweight.load.trace import TraceStore
from stackweight.models.values import Unknown
from stackweight.pricing.edge import check_viewers
from stackweight.timeline.schema import LoadProfileDef
from stackweight.units import Every, per_second

__all__ = [
    "HOURS_PER_DAY",
    "MAX_MONTH",
    "LoadInputs",
    "action_rates",
    "resolve_drivers",
    "resolve_peak_factor",
]


def _finite_non_negative(value: float) -> float:
    if not math.isfinite(value) or value < 0:
        msg = f"must be a finite number of zero or more, got {value!r}"
        raise ValueError(msg)
    return value


type _NonNegative = Annotated[float, AfterValidator(_finite_non_negative)]


MAX_RATE: Final = 1e15
"""Most events per second an action may have, so that no figure worked out from it overflows."""

MAX_MONTH: Final = 120
"""The latest month a scenario can price: ten years."""


class LoadInputs(BaseModel):
    """Inputs a scenario gives the load engine.

    Attributes:
        driver_values: Driver values that replace the definition's, in each driver's own
            units (a rate driver's value is per its ``every``).
        peak_factor: Peak load as a multiple of average. When None, the ``peak_factor``
            driver is used if defined, else 1.0.
        scale: Multiplies every count driver except ``peak_factor``; used by sweeps and
            saturation search.
        time_profile: 24 hourly multipliers of average load, whose mean must be 1.0.
        viewers: Where the users are, as a share per geography adding up to 1 (see
            :attr:`~stackweight.load.schema.DefinitionDoc.viewers`); replaces the
            definitions' own.
        month: Which month of the stack's life to price, from 1. Stored data is the starting
            figure plus the growth up to the middle of that month (see
            :mod:`stackweight.estimate.derived`). ``None`` means month 1 (a server uses
            the project's setting).
        load_profile: How the load changes over time; replaces the definitions' own. With one,
            an evaluation has a :attr:`~stackweight.scenario.evaluator.Evaluation.timeline`.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    driver_values: dict[str, _NonNegative] = Field(default_factory=dict)
    peak_factor: Annotated[float, Field(gt=0, allow_inf_nan=False)] | None = None
    scale: Annotated[float, Field(gt=0, allow_inf_nan=False)] = 1.0
    time_profile: list[_NonNegative] | None = None
    viewers: dict[str, _NonNegative] | None = None
    month: Annotated[int, Field(ge=1, le=MAX_MONTH)] | None = None
    load_profile: LoadProfileDef | None = None

    @model_validator(mode="after")
    def _profile(self) -> Self:
        check_time_profile(self.time_profile)
        check_viewers(self.viewers)
        return self


def _driver_unit(driver: DriverDef) -> str:
    if driver.kind == "count":
        return driver.unit or "count"
    return f"/s per {driver.per}" if driver.per else "/s"


def _driver_label(name: str, driver: DriverDef, value: float, overridden: bool) -> str:
    source = "scenario value" if overridden else "definition"
    if driver.kind == "count":
        return f"driver {name}: {value:g} ({source})"
    per = f" per {driver.per}" if driver.per else ""
    return f"driver {name}: {value:g}{per} per {driver.every} ({source})"


def resolve_drivers(
    defs: CompiledDefinitions, inputs: LoadInputs, trace: TraceStore
) -> dict[str, tuple[float, str]]:
    """Return every driver's value as rate expressions see it.

    Args:
        defs: The compiled definitions.
        inputs: Driver overrides and scale.
        trace: Where each driver's node is added.

    Returns:
        Driver name to ``(value, trace id)``. Counts are scaled; rates are per second, per
        entity of their ``per`` driver.

    Raises:
        DefinitionError: When ``driver_values`` names a driver the definitions lack.
    """
    drivers = defs.doc.drivers
    stray = sorted(inputs.driver_values.keys() - drivers.keys())
    if stray:
        raise DefinitionError(
            [
                Diagnostic(level="error", path=f"driver_values.{name}", message="no such driver")
                for name in stray
            ]
        )
    scale_id: str | None = None
    out: dict[str, tuple[float, str]] = {}
    for name, driver in drivers.items():
        overridden = name in inputs.driver_values
        given = inputs.driver_values.get(name, driver.value)
        label = _driver_label(name, driver, given, overridden)
        if driver.kind == "rate":
            # DriverDef requires ``every`` on rate drivers.
            value = per_second(given, cast(Every, driver.every))
            node = trace.add(label, value, _driver_unit(driver))
        elif name == PEAK_FACTOR_DRIVER or inputs.scale == 1.0:
            value = given
            node = trace.add(label, value, _driver_unit(driver))
        else:
            if scale_id is None:
                scale_id = trace.add("driver scale", inputs.scale, "x")
            base = trace.add(label, given, _driver_unit(driver))
            value = given * inputs.scale
            node = trace.add(
                f"driver {name} at scale {inputs.scale:g}",
                value,
                _driver_unit(driver),
                expression=f"{name} * scale",
                children=(base, scale_id),
            )
        out[name] = (value, node)
    return out


def resolve_peak_factor(defs: CompiledDefinitions, inputs: LoadInputs) -> float:
    """Return the peak factor: the input's, else the ``peak_factor`` driver's, else 1.0."""
    if inputs.peak_factor is not None:
        return inputs.peak_factor
    driver = defs.doc.drivers.get(PEAK_FACTOR_DRIVER)
    if driver is None:
        return 1.0
    value = inputs.driver_values.get(PEAK_FACTOR_DRIVER, driver.value)
    return value if value > 0 else 1.0


def _rate_error(name: str, message: str) -> DefinitionError:
    return DefinitionError(
        [Diagnostic(level="error", path=f"actions.{name}.rate", message=message)]
    )


def action_rates(
    defs: CompiledDefinitions,
    drivers: Mapping[str, tuple[float, str]],
    trace: TraceStore,
) -> dict[str, tuple[float, str]]:
    """Evaluate each action's rate at average load.

    Args:
        defs: The compiled definitions.
        drivers: The result of :func:`resolve_drivers`.
        trace: Where each action's node is added; its children are the drivers it reads.

    Returns:
        Action name to ``(events per second, trace id)``.

    Raises:
        DefinitionError: When a rate fails to evaluate or is not a number of zero or more.
    """
    activation = {"drivers": {name: value for name, (value, _) in drivers.items()}}
    out: dict[str, tuple[float, str]] = {}
    for name, expression in defs.rates.items():
        try:
            result = expression.evaluate(activation)
        except ExpressionError as e:
            raise _rate_error(name, e.message) from None
        if isinstance(result, Unknown):
            raise _rate_error(name, f"rate is unknown: {result.reason_text()}")
        if isinstance(result, bool) or not isinstance(result, int | float):
            raise _rate_error(name, f"rate must be a number, got {result!r}")
        if result < 0:
            raise _rate_error(name, f"rate must be zero or more, got {result!r}")
        if result > MAX_RATE:
            message = (
                f"{result:.3g} events a second is more than any system gets; check the drivers"
            )
            raise _rate_error(name, message)
        part = defs.parts.get(name)
        share = part.rate_share if part is not None else 1.0
        names = sorted({ref.split(".", 1)[1] for ref in expression.references})
        children = [drivers[driver][1] for driver in names]
        node = trace.add(
            f"action {name} rate",
            float(result) * share,
            "events/s",
            expression=expression.source if share == 1 else f"({expression.source}) * {share:g}",
            children=children,
        )
        out[name] = (float(result) * share, node)
    return _handed_over(defs, out, trace)


def _handed_over(
    defs: CompiledDefinitions, rates: dict[str, tuple[float, str]], trace: TraceStore
) -> dict[str, tuple[float, str]]:
    """Add to each action what the actions before it hand over.

    Actions are taken in the order the work moves, so a chain of any length adds up.
    """
    if not defs.handoffs:
        return rates
    for name in defs.order:
        coming = [h for h in defs.handoffs if h.target == name]
        if not coming or name not in rates:
            continue
        own, node = rates[name]
        parts, children = [], [node] if own else []
        for h in coming:
            before, source = rates.get(h.source, (0.0, None))
            parts.append(before * h.runs + h.per_s)
            if source is not None:
                children.append(source)
        total = own + sum(parts)
        text = " + ".join(
            f"{h.source} rate * {h.runs:g}" if h.source else f"{h.per_s:g} scheduled"
            for h in coming
        )
        label = f"action {name} rate, with the work it is handed"
        rates[name] = (
            total,
            trace.add(label, total, "events/s", expression=text, children=children),
        )
    return rates
