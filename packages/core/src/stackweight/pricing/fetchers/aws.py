"""AWS prices from the Price List Bulk API, read as per-region CSV offer files.

Format sources (written from AWS's published documentation and checked against a live
download of the ap-south-1 offer files on 2026-12-23; the recorded test responses under
``tests/fixtures/pricing/recorded/aws/`` follow that layout):

- Fetching offer files: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-the-aws-price-list-bulk-api-fetching-price-list-files-manually.html
- Reading CSV offer files: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/reading-service-price-list-file-for-services.html

Flow: for each service, read ``/offers/v1.0/aws/<service>/current/region_index.json``; for each
region listed there (or each requested region), stream the region's offer file in CSV form
(the ``currentVersionUrl`` with ``.json`` replaced by ``.csv``) and parse it row by row.

The reading page (checked 2026-12-19) states that the first five rows hold metadata and the
sixth holds the column names, starting with ``SKU``, ``OfferTermCode``, ``RateCode`` and
``TermType``. A CSV offer file starts with metadata lines (``FormatVersion``, ``Disclaimer``,
``Publication Date``, ``Version``, ``OfferCode``) before the column header line, which begins
with ``SKU``. Price columns (``TermType``, ``Unit``, ``PricePerUnit``, ``StartingRange`` and so
on) are read into the row; every other non-empty column becomes an attribute. Column titles
are turned into the camel-case keys the JSON offer files use (``Instance Type`` becomes
``instanceType``), with the few keys the JSON files spell differently (``usagetype``,
``servicecode``, ``vcpu``, ``capacitystatus``, ``volumeApiName`` ...) mapped explicitly. The
live files title the capacity column ``CapacityStatus`` and the volume column
``Volume API Name``; without the explicit keys they became ``capacityStatus`` and
``volumeAPIName``, which no cost model filter matched, so every EC2 instance and EBS volume
went unpriced.

CloudFront publishes its edge prices (data out to viewers, requests) in one ``aws-other`` file,
one row per edge geography (``IN-DataTransfer-Out-Bytes`` for India), and its per-region files
hold only Origin Shield and Lambda@Edge rows. Every geography's edge rows are copied into each
fetched region that an edge geography serves, so a distribution finds them in its own region:
the rows of the geography near the region (India for ap-south-1) for viewers there, and the
others for viewers elsewhere (see :mod:`stackweight.pricing.edge`). The cost model picks a
geography by the usage type's prefix. The always-free ``Global`` rows are not copied. What has
one price everywhere, such as the runs of CloudFront Functions, stays under ``aws-other``.

Prices outside any region (a Route 53 hosted zone, a web ACL on CloudFront, a Global Accelerator)
sit in the same ``aws-other`` region file of their service. It is small and always read, even
when only some regions are asked for, because a stack in any region needs it.

A few prices under a ten-millionth of a dollar are rounded to $0 in some regions' files while
their description keeps the figure (``USD8.0E-8 per Minutes`` for AppSync connections in Cape
Town). Those rows take the price from the description.

Compute Savings Plans rates come from offer files of their own, one per region
(https://docs.aws.amazon.com/savingsplans/latest/userguide/sp-offer-file.html gives the
layout). Each row names the on-demand SKU that it discounts, kept as ``discountedSku``. They are
filed under :data:`SAVINGS_PLANS`. Only what the plans of an estimate can cover is kept: shared
machines and Fargate. Rates for one instance family (EC2 Instance Savings Plans), for unused
capacity reservations and for dedicated hosts are left out, as they would double the list.
"""

from __future__ import annotations

import codecs
import csv
import hashlib
import re
import time
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final

import httpx

from stackweight.pricing.edge import VIEWER_GEOGRAPHIES, edge_geography
from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import (
    RETRY_STATUSES,
    PoliteHttp,
    PricePart,
    PriceRow,
    require_https,
)
from stackweight.pricing.fetchers.textlines import iter_lines
from stackweight.pricing.services import SAVINGS_PLANS
from stackweight.pricing.source import Term

DEFAULT_BASE_URL: Final = "https://pricing.us-east-1.amazonaws.com"
_OFFER_PATH: Final = re.compile(
    r"^/offers/v1\.0/aws/[A-Za-z0-9_.-]+/[0-9A-Za-z_.-]+/[a-z0-9-]+/index\.json$"
)
_SERVICE: Final = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_MAX_METADATA_LINES: Final = 20
_CLOUDFRONT: Final = "AmazonCloudFront"
_EDGE_FILE: Final = "aws-other"
_EDGE_CODES: Final = frozenset(VIEWER_GEOGRAPHIES.values())
MAX_OFFER_BYTES: Final = 32 * 1024**3
"""The largest offer file read (32 GiB). Files are streamed, so this bounds time, not memory."""

_PLAN_PATH: Final = re.compile(
    r"^/savingsPlan/v1\.0/aws/AWSComputeSavingsPlan/[0-9]+/[a-z0-9-]+/index\.json$"
)
_WHOLE_REGION: Final = re.compile(r"^[a-z]{2}(-[a-z]+)+-[0-9]$")
_PLAN_USAGE: Final = re.compile(r"^([A-Z0-9]+-)?(BoxUsage:|Fargate-)")
_PLAN_REQUIRED: Final = (
    "SKU",
    "Unit",
    "EffectiveDate",
    "DiscountedRate",
    "Currency",
    "DiscountedSKU",
    "DiscountedServiceCode",
    "DiscountedUsageType",
    "DiscountedOperation",
    "PurchaseOption",
    "LeaseContractLength",
    "Product Family",
)

_PRICE_COLUMNS: Final = frozenset(
    {
        "SKU",
        "OfferTermCode",
        "RateCode",
        "TermType",
        "EffectiveDate",
        "StartingRange",
        "EndingRange",
        "Unit",
        "PricePerUnit",
        "Currency",
        "RelatedTo",
    }
)
_REQUIRED: Final = (
    "SKU",
    "OfferTermCode",
    "TermType",
    "EffectiveDate",
    "Unit",
    "PricePerUnit",
    "Currency",
)
_TERMS: Final[dict[str, Term]] = {"OnDemand": "on_demand", "Reserved": "reserved"}
_KEY_OVERRIDES: Final = {
    "serviceCode": "servicecode",
    "serviceName": "servicename",
    "usageType": "usagetype",
    "vCPU": "vcpu",
    "Capacity Status": "capacitystatus",
    "CapacityStatus": "capacitystatus",
    "Pre Installed S/W": "preInstalledSw",
    "Volume API Name": "volumeApiName",
}
_WORD: Final = re.compile(r"[0-9A-Za-z]+")
_STATED: Final = re.compile(r"USD([0-9.]+E-[0-9]+) per ")


def attribute_key(column: str) -> str:
    """Turn a CSV column title into the attribute key used in the JSON offer files."""
    if column in _KEY_OVERRIDES:
        return _KEY_OVERRIDES[column]
    words: list[str] = _WORD.findall(column)
    if not words:
        return column
    first = words[0][0].lower() + words[0][1:]
    return first + "".join(w[0].upper() + w[1:] for w in words[1:])


class AwsBulkFetcher:
    """Streams AWS prices from the Price List Bulk API.

    Args:
        client: The HTTP client.
        base_url: The bulk API origin; tests and mirrors may change it.
        http: Optional pre-built :class:`PoliteHttp` (rate limit and retries) for the index
            requests; built from ``client`` when omitted.
        max_offer_bytes: The largest offer file read before giving up.
        max_resumes: How often in a row a file is asked for again without a byte arriving.
        sleep: Called to wait between those; injected so tests do not sleep.

    Raises:
        FetchError: When ``base_url`` is not HTTPS.
    """

    provider: Final = "aws"  # pylint: disable=invalid-name  # PriceFetcher protocol name

    def __init__(
        self,
        client: httpx.Client,
        *,
        base_url: str = DEFAULT_BASE_URL,
        http: PoliteHttp | None = None,
        max_offer_bytes: int = MAX_OFFER_BYTES,
        max_resumes: int = 5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Keep the client; nothing is fetched until :meth:`fetch`."""
        self._client = client
        self._base = require_https(base_url).rstrip("/")
        self._max_offer_bytes = max_offer_bytes
        self._max_resumes = max_resumes
        self._sleep = sleep
        self._http = http or PoliteHttp(client)

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        """Yield every USD price row of ``services`` in ``regions`` (all regions when ``None``).

        Raises:
            FetchError: When an index or offer file cannot be read.
        """
        for service in sorted(services):
            if not _SERVICE.match(service):
                msg = f"not an AWS service code: {service!r}"
                raise FetchError(msg)
            for part in self.parts(service, regions):
                yield from part.read(None)

    def parts(self, service: str, regions: set[str] | None) -> list[PricePart]:
        """Return one piece for each region file of ``service``.

        A file's address names the edition of the price list, so it serves as the version.
        CloudFront is one piece, since its edge prices are copied into every region.

        Raises:
            FetchError: When the service's region index cannot be read.
        """
        if not _SERVICE.match(service):
            msg = f"not an AWS service code: {service!r}"
            raise FetchError(msg)
        if service == SAVINGS_PLANS:
            return self._savings_plans(regions)
        if service == _CLOUDFRONT:
            files = self._region_files(service, None)
            asked = [*(path for _, path in files), *sorted(regions or ())]
            edition = hashlib.sha256("\n".join(asked).encode()).hexdigest()
            return [PricePart(service, None, lambda _: self._cloudfront(regions), edition[:32])]

        def part(region: str, path: str) -> PricePart:
            return PricePart(
                service, region, lambda _: self._read_region(service, region, path), path
            )

        wanted = None if regions is None else regions | {_EDGE_FILE}
        return [part(region, path) for region, path in self._region_files(service, wanted)]

    def _savings_plans(self, regions: set[str] | None) -> list[PricePart]:
        """Return one piece for each region's Compute Savings Plans rates, without local zones."""
        url = f"{self._base}/savingsPlan/v1.0/aws/{SAVINGS_PLANS}/current/region_index.json"
        try:
            listed = {
                e["regionCode"]: e["versionUrl"] for e in self._http.get(url).json()["regions"]
            }
        except (ValueError, KeyError, TypeError) as exc:
            msg = "the region index of the savings plans is not in the expected format"
            raise FetchError(msg) from exc

        def part(region: str, path: str) -> PricePart:
            def read(_: str | None) -> Iterator[PriceRow]:
                address = f"{self._base}{path.removesuffix('.json')}.csv"
                chunks = _decoded(self._download(SAVINGS_PLANS, region, address))
                text = _capped(chunks, self._max_offer_bytes, SAVINGS_PLANS, region)
                return parse_savings_plans(iter_lines(text), region)

            return PricePart(SAVINGS_PLANS, region, read, path)

        out = []
        for region, path in sorted(listed.items()):
            if region not in regions if regions is not None else not _WHOLE_REGION.match(region):
                continue
            if not isinstance(path, str) or not _PLAN_PATH.match(path):
                msg = f"the savings plans index has an unexpected path for {region}"
                raise FetchError(msg)
            out.append(part(region, path))
        return out

    def _cloudfront(self, regions: set[str] | None) -> Iterator[PriceRow]:
        files = self._region_files(_CLOUDFRONT, None)
        listed = {region for region, _ in files}
        targets = sorted(listed - {_EDGE_FILE} if regions is None else regions - {_EDGE_FILE})
        for region, path in files:
            if region != _EDGE_FILE and region in targets:
                yield from self._read_region(_CLOUDFRONT, region, path)
        edge = [path for region, path in files if region == _EDGE_FILE]
        if not edge:
            return
        keep_edge_file = regions is None or _EDGE_FILE in regions
        served = [region for region in targets if edge_geography(region)]
        for row in self._read_region(_CLOUDFRONT, _EDGE_FILE, edge[0]):
            code = row.attributes.get("usagetype", "").split("-", 1)[0]
            if keep_edge_file or code not in {*_EDGE_CODES, "Global"}:
                yield row
            if code not in _EDGE_CODES:
                continue
            for region in served:
                yield row.model_copy(update={"region": region})

    def _region_files(self, service: str, regions: set[str] | None) -> list[tuple[str, str]]:
        url = f"{self._base}/offers/v1.0/aws/{service}/current/region_index.json"
        try:
            index = self._http.get(url).json()
            entries = index["regions"]
        except (ValueError, KeyError, TypeError) as exc:
            msg = f"region index for {service} is not in the expected format"
            raise FetchError(msg) from exc
        if not isinstance(entries, dict):
            msg = f"region index for {service} has no region map"
            raise FetchError(msg)
        out: list[tuple[str, str]] = []
        for region in sorted(entries):
            if regions is not None and region not in regions:
                continue
            path = (
                entries[region].get("currentVersionUrl")
                if isinstance(entries[region], dict)
                else None
            )
            if not isinstance(path, str) or not _OFFER_PATH.match(path):
                msg = f"region index for {service} has an unexpected offer path for {region}"
                raise FetchError(msg)
            out.append((region, path.removesuffix(".json") + ".csv"))
        return out

    def _read_region(self, service: str, region: str, path: str) -> Iterator[PriceRow]:
        chunks = _decoded(self._download(service, region, f"{self._base}{path}"))
        text = _capped(chunks, self._max_offer_bytes, service, region)
        yield from parse_offer_csv(iter_lines(text), service, region)

    def _download(self, service: str, region: str, url: str) -> Iterator[bytes]:
        """Yield the file's bytes, going on where a connection that breaks off left it.

        The files are up to several hundred megabytes. They never change once published, and
        the entity tag sent with each continued request makes sure of it.
        """
        where = f"{service}/{region}"
        got = tries = 0
        tag: str | None = None
        while True:
            headers = {"Accept-Encoding": "identity"}
            if got:
                headers |= {"Range": f"bytes={got}-"} | ({"If-Match": tag} if tag else {})
            try:
                with self._client.stream("GET", url, headers=headers) as response:
                    status = response.status_code
                    if status == 200 or (got and status == 206):
                        tag = response.headers.get("ETag") or tag
                        # An answer in full to a continued request starts over: skip what is read.
                        skip = got if status == 200 else 0
                        for chunk in response.iter_bytes():
                            fresh = chunk[skip:]
                            skip -= len(chunk) - len(fresh)
                            if fresh:
                                got += len(fresh)
                                tries = 0
                                yield fresh
                        return
                    problem = f"answered HTTP {status}"
                    again = status in RETRY_STATUSES
            except httpx.TransportError:
                problem, again = "was cut off", True
            tries += 1
            if not again or tries > self._max_resumes:
                retry = " (try again later)" if again and "HTTP" in problem else ""
                msg = f"offer file for {service} in {region} {problem}{retry}"
                raise FetchError(msg, resume_from=where, final=not again)
            self._sleep(min(2.0**tries, 60.0))


def _decoded(chunks: Iterator[bytes]) -> Iterator[str]:
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    for chunk in chunks:
        yield decoder.decode(chunk)
    yield decoder.decode(b"", final=True)


def _capped(chunks: Iterator[str], limit: int, service: str, region: str) -> Iterator[str]:
    """Pass text chunks through, raising once more than ``limit`` characters have arrived."""
    seen = 0
    for chunk in chunks:
        seen += len(chunk)
        if seen > limit:
            msg = f"offer file for {service} in {region} is larger than {limit} bytes"
            raise FetchError(msg, resume_from=f"{service}/{region}")
        yield chunk


def _header(
    reader: Iterator[list[str]], service: str, region: str, required: tuple[str, ...]
) -> list[str]:
    """Skip the metadata lines and return the column names, all of ``required`` among them."""
    for _ in range(_MAX_METADATA_LINES):
        first = next(reader, None)
        if first is None:
            break
        if first and first[0] == "SKU":
            missing = [c for c in required if c not in first]
            if missing:
                msg = f"offer file for {service} in {region} lacks columns: {', '.join(missing)}"
                raise FetchError(msg)
            return first
    msg = f"offer file for {service} in {region} has no SKU header line"
    raise FetchError(msg)


def parse_savings_plans(lines: Iterator[str], region: str) -> Iterator[PriceRow]:
    """Parse a Compute Savings Plans offer file into the rates of shared machines and Fargate.

    Raises:
        FetchError: When the header is missing or a row cannot be read.
    """
    reader = csv.reader(lines)
    header = _header(reader, SAVINGS_PLANS, region, _PLAN_REQUIRED)
    at = {name: header.index(name) for name in _PLAN_REQUIRED}
    family, usage, currency = at["Product Family"], at["DiscountedUsageType"], at["Currency"]
    for row in reader:
        if len(row) != len(header):
            msg = f"savings plans file for {region} is cut off on line {reader.line_num}"
            raise FetchError(msg)
        if row[family] != "ComputeSavingsPlans" or row[currency] != "USD":
            continue
        if not _PLAN_USAGE.match(row[usage]):
            continue
        try:
            yield PriceRow(
                provider="aws",
                service=SAVINGS_PLANS,
                sku=f"{row[at['DiscountedSKU']]}.{row[at['SKU']]}",
                region=region,
                unit=row[at["Unit"]],
                usd_per_unit=Decimal(row[at["DiscountedRate"]]),
                term="savings_plan",
                attributes={
                    "discountedSku": row[at["DiscountedSKU"]],
                    "discountedService": row[at["DiscountedServiceCode"]],
                    "usagetype": row[usage],
                    "operation": row[at["DiscountedOperation"]],
                    "leaseContractLength": f"{row[at['LeaseContractLength']]}yr",
                    "purchaseOption": row[at["PurchaseOption"]],
                },
                effective_from=date.fromisoformat(row[at["EffectiveDate"]][:10]),
            )
        except (InvalidOperation, ValueError) as exc:
            msg = (
                f"savings plans file for {region} has an unreadable rate on line {reader.line_num}"
            )
            raise FetchError(msg) from exc


def parse_offer_csv(lines: Iterator[str], service: str, region: str) -> Iterator[PriceRow]:
    """Parse a CSV offer file's lines into rows, skipping the metadata lines first.

    Args:
        lines: The file's lines, each ending in a newline.
        service: The service code the file is for.
        region: The region the file is for.

    Raises:
        FetchError: When the header is missing or a row cannot be read.
    """
    reader = csv.reader(lines)
    header = _header(reader, service, region, _REQUIRED)
    index = {name: i for i, name in enumerate(header)}
    attribute_columns = [
        (i, attribute_key(n)) for i, n in enumerate(header) if n not in _PRICE_COLUMNS
    ]
    for row in reader:
        if len(row) != len(header):
            msg = (
                f"offer file for {service} in {region} has {len(row)} columns on line "
                f"{reader.line_num}; the header has {len(header)}"
            )
            raise FetchError(msg)
        priced = _row(row, index, attribute_columns, service, region, reader.line_num)
        if priced is not None:
            yield priced


def _row(
    row: list[str],
    index: dict[str, int],
    attribute_columns: list[tuple[int, str]],
    service: str,
    region: str,
    line: int,
) -> PriceRow | None:
    def cell(name: str) -> str:
        i = index.get(name)
        return row[i].strip() if i is not None else ""

    term = _TERMS.get(cell("TermType"))
    if term is None or cell("Currency") != "USD" or not cell("PricePerUnit"):
        return None
    attributes = {key: row[i] for i, key in attribute_columns if row[i]}
    if cell("RateCode"):
        attributes["rateCode"] = cell("RateCode")
    ending = cell("EndingRange")
    try:
        price = Decimal(cell("PricePerUnit"))
        stated = _STATED.match(cell("PriceDescription")) if price == 0 else None
        return PriceRow(
            provider="aws",
            service=service,
            sku=f"{cell('SKU')}.{cell('OfferTermCode')}",
            region=region,
            unit=cell("Unit"),
            usd_per_unit=price if stated is None else Decimal(stated.group(1)),
            tier_start=Decimal(cell("StartingRange") or 0),
            tier_end=None if ending in ("", "Inf") else Decimal(ending),
            term=term,
            attributes=attributes,
            effective_from=date.fromisoformat(cell("EffectiveDate")[:10]),
        )
    except (InvalidOperation, ValueError) as exc:
        msg = f"offer file for {service} in {region} has an unreadable price on line {line}"
        raise FetchError(msg) from exc
