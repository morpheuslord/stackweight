"""``stackweight report``: write and check reports of wrong prices, and the fixes for them.

``price`` and ``bill`` write a report about your own stack and print it; nothing is sent.
``check`` reads a report and compares it with the provider's official price list, and ``fix`` checks
the files that prove a correction. The workflows on GitHub run the last two on every report and
every pull request with a fix.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.catalog import Catalog
from stackweight.cli.prices_cmd import make_fetcher
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    InputFailure,
    SystemFlags,
    load_catalog,
    load_system,
    read_file,
    write_output,
)
from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_usage
from stackweight.estimate.model import Estimate, UsageMap
from stackweight.graph.build import StackGraph, build_graph
from stackweight.history.system import live_stack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.base import PriceRow, build_client
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.reports.bill import check_bill
from stackweight.reports.check import Answer, check_price
from stackweight.reports.correction import check_correction, check_official, read_correction
from stackweight.reports.fill import FillError, bill_answers, price_answers
from stackweight.reports.forms import (
    BILL,
    BILL_TEMPLATE,
    PRICE,
    PRICE_TEMPLATE,
    form_link,
    form_of,
    read_answers,
    written,
)

report_app = typer.Typer(
    help="Write a report of a wrong price without private details, and check reports and fixes.",
    no_args_is_help=True,
)

EXIT_NOT_A_REPORT: Final = 3
"""Exit code of ``check`` for a text that no form wrote."""

StackPath = Annotated[
    Path,
    typer.Argument(
        help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
        exists=True,
    ),
]
Prices = Annotated[
    list[Path],
    typer.Option(
        "--prices",
        help="Price snapshot file, one per provider. Repeat for several providers.",
        metavar="FILE",
        exists=True,
        dir_okay=False,
    ),
]
Usage = Annotated[
    Path | None,
    typer.Option(
        "--usage",
        help="YAML or JSON file of monthly usage figures per resource address.",
        exists=True,
        dir_okay=False,
    ),
]
Region = Annotated[
    list[str] | None,
    typer.Option("--region", help="Region where the code says none, as provider=region."),
]
CatalogDir = Annotated[
    Path | None,
    typer.Option(
        "--catalog",
        help="Catalog directory to use instead of the one shipped with the package.",
        file_okay=False,
    ),
]


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=EXIT_ERROR)


def _official_rows(
    provider: str, services: set[str], regions: set[str] | None
) -> Iterator[PriceRow]:
    """Read rows of a provider's official list, or of its published pages."""
    with build_client() as client:
        yield from make_fetcher(provider, client).fetch(services, regions)


class _Priced:
    """A stack and its estimate."""

    def __init__(
        self,
        path: Path,
        prices: list[Path],
        usage: Path | None,
        catalog: Path | None,
        region: list[str] | None,
    ) -> None:
        self.catalog: Catalog = load_catalog(catalog)
        self.prices = SnapshotPriceSource.load(prices)
        self.usage: UsageMap = read_file(usage, load_usage) if usage else {}
        stack = load_system(path, ParseOptions(), False, SystemFlags((), (), region or ()))
        self.graph: StackGraph = build_graph(live_stack(stack), self.catalog)
        self.estimate: Estimate = EstimateEngine(self.catalog, self.prices).estimate(
            self.graph, self.usage, PricingAdjustments()
        )


def _show(text: str, link: str | None, notes: Iterable[str], template: str) -> None:
    typer.echo(text)
    typer.echo("Read it before you send it. Nothing has been sent.", err=True)
    for note in notes:
        typer.echo(f"- {note}", err=True)
    if link is not None:
        typer.echo(
            "- to send it, open this address: the form comes up with these answers, and you "
            f"complete and send it yourself\n  {link}",
            err=True,
        )
    else:
        typer.echo(
            f"- to send it, choose {template} under New issue and copy the answers", err=True
        )


@report_app.command("price")
def price_cmd(
    path: StackPath,
    resource: Annotated[
        str,
        typer.Option("--resource", help="Address of the resource, as stackweight estimate has it."),
    ],
    prices: Prices,
    charge: Annotated[
        str | None,
        typer.Option("--charge", help="The charge that is wrong, from the COMPONENT column."),
    ] = None,
    usage: Usage = None,
    region: Region = None,
    catalog: CatalogDir = None,
) -> None:
    """Write a report of a wrong price for one resource, and print all of it.

    Holds only the settings the price was worked out from, and of those only numbers, choices and
    names that the provider gave. Names, addresses, accounts and secrets are left out.
    Sends nothing.
    """
    try:
        priced = _Priced(path, prices, usage, catalog, region)
        filled = price_answers(
            priced.graph,
            priced.estimate,
            priced.usage,
            resource,
            priced.catalog,
            priced.prices,
            charge=charge,
        )
    except FillError as exc:
        raise _fail(f"{resource}: {exc}") from None
    except (InputFailure, StackweightError) as exc:
        raise _fail(str(exc)) from None
    _show(
        written(filled.answers, PRICE),
        form_link(filled.answers, PRICE_TEMPLATE),
        filled.notes,
        "Wrong or missing price",
    )


@report_app.command("bill")
def bill_cmd(
    path: StackPath,
    prices: Prices,
    usage: Usage = None,
    region: Region = None,
    catalog: CatalogDir = None,
) -> None:
    """Write a comparison with a real bill: one line for each service, for you to complete.

    Holds the names of the provider's services and their totals, and nothing about your stack but
    its size. Sends nothing.
    """
    try:
        priced = _Priced(path, prices, usage, catalog, region)
    except (InputFailure, StackweightError) as exc:
        raise _fail(str(exc)) from None
    answers = bill_answers(priced.estimate, priced.prices)
    _show(
        written(answers, BILL),
        form_link(answers, BILL_TEMPLATE),
        ["write what the bill says behind each service"],
        "Compare with a real bill",
    )


def _checked(text: str, catalog: Path | None) -> Answer | None:
    form = form_of(text)
    if form is None:
        return None
    answers = read_answers(text, form)
    if form is BILL:
        return check_bill(answers)
    return check_price(answers, load_catalog(catalog), _official_rows)


@report_app.command("check")
def check_cmd(
    report: Annotated[
        Path, typer.Argument(help="The report: the text of the issue.", exists=True, dir_okay=False)
    ],
    json_out: Annotated[
        Path | None,
        typer.Option("--json", help="Also write the answer and its label to this JSON file."),
    ] = None,
    fix_out: Annotated[
        Path | None,
        typer.Option("--fix", help="Write a correction file to start from, when there is one."),
    ] = None,
    catalog: CatalogDir = None,
) -> None:
    """Check a report against the provider's official price list and print the answer.

    Reads the parts of the list that the case needs over HTTPS. Google Cloud needs an API key in
    GCP_PRICING_API_KEY. An address in the report is never opened. Exit code 3 means that the
    text is not a report.
    """
    try:
        answer = _checked(report.read_text(encoding="utf-8", errors="replace"), catalog)
    except (InputFailure, StackweightError) as exc:
        raise _fail(str(exc)) from None
    except OSError as exc:
        raise _fail(f"cannot read {report}: {exc.strerror}") from None
    if answer is None:
        typer.echo("this text was not written with one of the report forms", err=True)
        raise typer.Exit(code=EXIT_NOT_A_REPORT)
    if json_out is not None:
        data = json.dumps({"label": answer.verdict.value, "comment": answer.text})
        write_output(data + "\n", json_out, answer.verdict.value)
    typer.echo(answer.text, nl=False)
    if fix_out is not None:
        if answer.correction is None:
            typer.echo("there is not enough in the report for a correction file", err=True)
        else:
            write_output(answer.correction, fix_out, "complete it, then run stackweight report fix")


def _corrections(paths: list[Path], older_than: Path | None) -> list[Path]:
    """Return the files to check; those that are the same in ``older_than`` are left out."""
    files: list[Path] = []
    for path in paths:
        files.extend(sorted(path.glob("*.yaml")) if path.is_dir() else [path])
    if older_than is None:
        return files
    old = {p.name: p.read_bytes() for p in older_than.glob("*.yaml")} if older_than.is_dir() else {}
    return [p for p in files if old.get(p.name) != p.read_bytes()]


@report_app.command("fix")
def fix_cmd(
    paths: Annotated[
        list[Path],
        typer.Argument(help="Correction files, or a directory of them.", exists=True),
    ],
    official: Annotated[
        bool,
        typer.Option("--official", help="Also compare with the official price list of today."),
    ] = False,
    uncorrected: Annotated[
        bool,
        typer.Option(
            "--uncorrected",
            help="This version lacks the fix: it has to give the wrong amount the file names.",
        ),
    ] = False,
    changed_since: Annotated[
        Path | None,
        typer.Option(
            "--changed-since", help="Leave out files that are the same in this directory."
        ),
    ] = None,
    catalog: CatalogDir = None,
) -> None:
    """Check correction files: the catalog as it is now has to give the right amount."""
    failed = False
    try:
        now = load_catalog(catalog)
        files = _corrections(paths, changed_since)
    except (InputFailure, OSError) as exc:
        raise _fail(str(exc)) from None
    for path in files:
        try:
            correction = read_correction(path.read_text(encoding="utf-8"))
            problems = check_correction(correction, now, uncorrected=uncorrected)
            if official and not problems:
                problems = check_official(correction, now, _official_rows)
        except PricingError as exc:
            problems = [f"the official price list could not be read: {exc}"]
        except (StackweightError, OSError, UnicodeDecodeError) as exc:
            problems = [str(exc)]
        typer.echo(f"{path.name}: {'not as the file says' if problems else 'as the file says'}")
        for problem in problems:
            typer.echo(f"  {problem}")
        failed = failed or bool(problems)
    if not files:
        typer.echo("no correction files to check")
    if failed:
        raise typer.Exit(code=EXIT_ERROR)
