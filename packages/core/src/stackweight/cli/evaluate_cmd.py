"""``stackweight evaluate``: cost, load and bottlenecks of a stack under one scenario.

The stack is read as ``stackweight estimate`` reads it. The load definitions say how the
application's drivers become operations and where the operations go; the benchmark library
gives capacities. The evaluator applies the scenario, runs the load engine, then prices the
stack with the usage the load produced. Usage entered with ``--usage`` replaces the load's
figure for the same address and key.

Exit codes: 0 on success, 1 when the stack, a snapshot, the catalog, the benchmarks, the
definitions or an input file cannot be used, or the output cannot be written, 2 for a usage
error.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, NamedTuple

import typer

from stackweight.benchmarks.source import (
    BenchmarkLoadError,
    BenchmarkSource,
    LibraryBenchmarks,
    benchmarks_in,
)
from stackweight.cli.estimate_table import money
from stackweight.cli.evaluate_table import DEFAULT_TOP, render_evaluation
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.progress_line import ProgressLine, Quiet
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    Also,
    CopyNames,
    InputFailure,
    OutputFormat,
    Regions,
    SystemFlags,
    load_catalog,
    load_system,
    read_file,
    read_text,
    warn_about_gaps,
    warn_about_services,
    write_output,
)
from stackweight.cli.system_table import system_lines, with_copies
from stackweight.cli.tables import percent
from stackweight.errors import StackweightError
from stackweight.estimate.files import load_adjustments, load_usage
from stackweight.graph.build import build_graph
from stackweight.history.capacity import evaluation_capacity
from stackweight.history.copies import CopyResult, evaluate_copies
from stackweight.history.system import copies, copy_stack, live_stack
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.drivers import MAX_MONTH
from stackweight.load.schema import DefinitionError
from stackweight.load.sweep import DEFAULT_HIGH, DEFAULT_LOW, DEFAULT_POINTS
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.evaluator import Evaluation, Evaluator, evaluation_json
from stackweight.scenario.files import load_scenario
from stackweight.scenario.model import Scenario
from stackweight.timeline.profiles import ProfileError, parse_profile, points_from_csv
from stackweight.timeline.schema import LoadProfileDef

__all__ = [
    "Evaluated",
    "EvaluationFiles",
    "ProfileCsv",
    "ProfileSpec",
    "evaluate_cmd",
    "read_benchmarks",
    "read_definitions",
    "read_profile",
    "read_scenario",
    "run_evaluation",
]


ProfileSpec = Annotated[
    str | None,
    typer.Option(
        "--profile",
        help=(
            "Simulate the load over time: steady, day, week, spike, ramp or launch, with "
            "settings after a colon, such as spike:to=5,rise=2m,hold=30m."
        ),
        metavar="SPEC",
    ),
]
ProfileCsv = Annotated[
    Path | None,
    typer.Option(
        "--csv",
        help="Simulate the load of a CSV file: a time and the requests per minute on each line.",
        metavar="FILE",
        exists=True,
        dir_okay=False,
    ),
]


class EvaluationFiles(NamedTuple):
    """The files an evaluation reads."""

    snapshots: list[Path]
    definitions: Path
    scenario: Path | None
    usage: Path | None
    adjustments: Path | None
    benchmarks: Path | None
    catalog: Path | None


class Evaluated(NamedTuple):
    """The live system evaluated, and each copy."""

    scenario: Scenario
    evaluation: Evaluation
    stack: ParsedStack
    definitions: CompiledDefinitions
    copies: list[CopyResult]

    def lines(self) -> list[str]:
        """Return what the tables say about deployments and copies."""
        return system_lines(
            self.stack,
            self.evaluation.estimate,
            {c.name: c.evaluation.estimate for c in self.copies},
            holds={
                c.name: evaluation_capacity(c.evaluation, self.definitions, self.scenario, c.stack)
                for c in self.copies
            },
        )

    def json(self, render: Callable[[Evaluation], str]) -> str:
        """Return the evaluation as JSON with the copies in it, each rendered the same way."""
        others = {c.name: json.loads(render(c.evaluation)) for c in self.copies}
        return with_copies(render(self.evaluation), self.stack, others)


def read_definitions(path: Path) -> CompiledDefinitions:
    """Compile a load definition file, printing what is wrong with it.

    Raises:
        InputFailure: When it has errors.
    """
    try:
        compiled = compile_definitions(read_text(path))
    except DefinitionError as exc:
        for d in exc.diagnostics:
            typer.echo(f"{d.level}: definitions {d.path or path.name}: {d.message}", err=True)
        raise InputFailure(f"definitions {path} have errors") from None
    for d in compiled.warnings:
        typer.echo(f"warning: definitions {d.path}: {d.message}", err=True)
    return compiled


def read_benchmarks(directory: Path | None) -> BenchmarkSource:
    """Return the shipped benchmark library, or the figures in ``directory``.

    Raises:
        InputFailure: When it has problems.
    """
    try:
        if directory is None:
            return LibraryBenchmarks.load_builtin()
        found = benchmarks_in(directory)
    except BenchmarkLoadError as exc:
        listed = "; ".join(f"{where}: {message}" for where, message in exc.issues[:5])
        more = f" (and {len(exc.issues) - 5} more)" if len(exc.issues) > 5 else ""
        raise InputFailure(f"benchmarks {directory} have problems: {listed}{more}") from None
    if isinstance(found, LibraryBenchmarks) and not found.entries:
        raise InputFailure(f"benchmarks {directory}: no .yaml file with figures in it")
    return found


def read_scenario(scenario_file: Path | None, adjustments_file: Path | None) -> Scenario:
    """Return the scenario a file gives, or the baseline, with other pricing if given."""
    scenario = (
        read_file(scenario_file, load_scenario)
        if scenario_file
        else Scenario(name="baseline", is_baseline=True)
    )
    if adjustments_file is not None:
        pricing = read_file(adjustments_file, load_adjustments)
        scenario = scenario.model_copy(update={"pricing": pricing})
    return scenario


def read_profile(spec: str | None, csv_file: Path | None) -> LoadProfileDef | None:
    """Return the profile the options give, or None.

    Raises:
        ProfileError: When it cannot be read.
    """
    if spec is not None and csv_file is not None:
        msg = "give --profile or --csv, not both"
        raise ProfileError(msg)
    if spec is not None:
        return parse_profile(spec)
    if csv_file is None:
        return None
    points = read_file(csv_file, points_from_csv)
    return LoadProfileDef(kind="points", points=points, unit="requests_per_minute")


def run_evaluation(
    path: Path,
    files: EvaluationFiles,
    options: ParseOptions,
    flags_given: bool,
    *,
    with_sweep: bool,
    quiet: bool,
    month: int | None = None,
    profile: str | None = None,
    profile_csv: Path | None = None,
    system: SystemFlags = SystemFlags(),  # noqa: B008  # an immutable tuple
) -> Evaluated:
    """Read every file and evaluate the scenario, on the live system and on each copy.

    Raises:
        InputFailure: When a file cannot be used.
    """
    try:
        catalog = load_catalog(files.catalog)
        prices = SnapshotPriceSource.load(files.snapshots)
        benchmarks = read_benchmarks(files.benchmarks)
        definitions = read_definitions(files.definitions)
        scenario = read_scenario(files.scenario, files.adjustments)
        changes: dict[str, object] = {}
        if month is not None:
            changes["month"] = month
        if (over_time := read_profile(profile, profile_csv)) is not None:
            changes["load_profile"] = over_time
        if changes:
            inputs = scenario.load_inputs.model_copy(update=changes)
            scenario = scenario.model_copy(update={"load_inputs": inputs})
        usage = read_file(files.usage, load_usage) if files.usage else {}
        stack = load_system(path, options, flags_given, system)
        services = definitions.doc.services
        graph, _ = apply_scenario(live_stack(stack), scenario, catalog, services)
        graphs = [graph, *(build_graph(copy_stack(stack, n), catalog) for n in copies(stack))]
        warn_about_gaps(graphs, prices, usage, catalog)
        evaluator = Evaluator(catalog, prices, benchmarks)
        with ProgressLine(quiet=quiet) as line:
            evaluation = evaluator.evaluate(
                stack,
                scenario,
                definitions,
                with_sweep=with_sweep,
                usage=usage,
                progress=line if line.enabled else None,
            )
        others = list(evaluate_copies(evaluator, stack, scenario, definitions, usage))
        found = [evaluation.estimate, *(c.evaluation.estimate for c in others)]
        warn_about_services(found, graphs, prices)
    except StackweightError as exc:
        raise InputFailure(str(exc)) from None
    return Evaluated(scenario, evaluation, stack, definitions, others)


def _summary(evaluation: Evaluation) -> str:
    text = f"total {money(evaluation.estimate.totals.total_usd)} USD per month"
    if evaluation.load is not None and evaluation.load.bottlenecks:
        top = evaluation.load.bottlenecks[0]
        text += f", top bottleneck {top.address} {top.dimension} at {percent(top.util_peak)}"
    return text


def evaluate_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
            exists=True,
        ),
    ],
    prices: Annotated[
        list[Path],
        typer.Option(
            "--prices",
            help="Price snapshot file, one per provider. Repeat for several providers.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ],
    definitions: Annotated[
        Path,
        typer.Option(
            "--definitions",
            help="Load definition file: drivers, actions and relations.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ],
    scenario: Annotated[
        Path | None,
        typer.Option(
            "--scenario",
            help="YAML or JSON scenario: overrides, toggles, fills, load inputs and pricing.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    usage: Annotated[
        Path | None,
        typer.Option(
            "--usage",
            help="YAML or JSON usage figures; each replaces the load's figure for its key.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    adjustments: Annotated[
        Path | None,
        typer.Option(
            "--adjustments",
            help="YAML or JSON pricing adjustments; replaces the scenario's pricing.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    benchmarks: Annotated[
        Path | None,
        typer.Option(
            "--benchmarks",
            help="Directory with your own benchmarks. What you measured goes before the shipped "
            "library; other figures replace it.",
            metavar="DIR",
            exists=True,
            file_okay=False,
        ),
    ] = None,
    sweep: Annotated[
        bool,
        typer.Option(
            "--sweep",
            help=(
                f"Also compute cost and peak use at {DEFAULT_POINTS} driver scales "
                f"from {DEFAULT_LOW:g}x to {DEFAULT_HIGH:g}x."
            ),
        ),
    ] = False,
    top: Annotated[
        int, typer.Option("--top", help="Bottlenecks to list in the table.", min=1)
    ] = DEFAULT_TOP,
    month: Annotated[
        int | None,
        typer.Option(
            "--month",
            help=(
                "Month of the stack's life to price: stored data is the starting figure plus the "
                "growth up to the middle of this month. Replaces the scenario's; 1 when "
                "neither says."
            ),
            min=1,
            max=MAX_MONTH,
        ),
    ] = None,
    profile: ProfileSpec = None,
    profile_csv: ProfileCsv = None,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Output format.")
    ] = OutputFormat.TABLE,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write the output to this file instead of standard output."),
    ] = None,
    catalog: Annotated[
        Path | None,
        typer.Option(
            "--catalog",
            help="Catalog directory to use instead of the one shipped with the package.",
            file_okay=False,
        ),
    ] = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
    region: Regions = None,
    also: Also = None,
    copy: CopyNames = None,
    quiet: Quiet = False,
) -> None:
    """Evaluate cost, load and bottlenecks of a stack under one scenario."""
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    flags_given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    files = EvaluationFiles(prices, definitions, scenario, usage, adjustments, benchmarks, catalog)
    try:
        found = run_evaluation(
            path,
            files,
            options,
            flags_given,
            with_sweep=sweep,
            quiet=quiet,
            month=month,
            profile=profile,
            profile_csv=profile_csv,
            system=SystemFlags(also or (), copy or (), region or ()),
        )
    except InputFailure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    text = (
        found.json(evaluation_json)
        if output_format is OutputFormat.JSON
        else render_evaluation(found.evaluation, found.scenario.name, top, found.lines())
    )
    write_output(text, out, _summary(found.evaluation))
