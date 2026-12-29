from collections.abc import Iterator
from decimal import Decimal

import httpx
import pytest
import respx

from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.aws import (
    AwsBulkFetcher,
    attribute_key,
    edge_geography,
    parse_offer_csv,
)
from stackweight.pricing.fetchers.base import PoliteHttp
from stackweight.pricing.fetchers.textlines import iter_lines

BASE = "https://pricing.us-east-1.amazonaws.com"
INDEX = f"{BASE}/offers/v1.0/aws/AmazonEC2/current/region_index.json"
USE1_CSV = f"{BASE}/offers/v1.0/aws/AmazonEC2/20261201000000/us-east-1/index.csv"
EUW1_CSV = f"{BASE}/offers/v1.0/aws/AmazonEC2/20261201000000/eu-west-1/index.csv"


class CountingStream(httpx.SyncByteStream):
    """Serves bytes in chunks and records how many have been read so far."""

    def __init__(self, data: bytes, chunk: int = 64 * 1024) -> None:
        self.data = data
        self.chunk = chunk
        self.served = 0

    def __iter__(self) -> Iterator[bytes]:
        for start in range(0, len(self.data), self.chunk):
            piece = self.data[start : start + self.chunk]
            self.served += len(piece)
            yield piece


def fetcher(client: httpx.Client) -> AwsBulkFetcher:
    return AwsBulkFetcher(
        client, http=PoliteHttp(client, sleep=lambda _: None), sleep=lambda _: None
    )


@respx.mock
def test_aws_skips_metadata_header_lines(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    respx.get(USE1_CSV).mock(
        return_value=httpx.Response(
            200, content=(recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes()
        )
    )
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}))
    # five metadata lines and the header are not rows; the CNY row is dropped
    assert len(rows) == 7
    assert {r.provider for r in rows} == {"aws"}
    assert {r.region for r in rows} == {"us-east-1"}
    on_demand = next(
        r
        for r in rows
        if r.attributes.get("instanceType") == "x9.fictional" and r.term == "on_demand"
    )
    assert on_demand.usd_per_unit == Decimal("0.1000000000")
    assert on_demand.sku == "FIXSKU0001.JRTCKXETXF"
    assert on_demand.unit == "Hrs"
    assert on_demand.attributes["usagetype"] == "BoxUsage:x9.fictional"
    assert on_demand.attributes["productFamily"] == "Compute Instance"
    assert on_demand.attributes["vcpu"] == "4"
    assert on_demand.attributes["preInstalledSw"] == "NA"
    assert on_demand.attributes["capacitystatus"] == "Used"
    assert on_demand.attributes["regionCode"] == "us-east-1"
    assert "Currency" not in on_demand.attributes
    assert on_demand.effective_from.isoformat() == "2026-12-01"
    reserved = [r for r in rows if r.term == "reserved"]
    assert {(r.unit, r.attributes["purchaseOption"]) for r in reserved} == {
        ("Hrs", "No Upfront"),
        ("Quantity", "Partial Upfront"),
    }
    tiers = sorted((r for r in rows if r.sku.startswith("FIXSKU0003")), key=lambda r: r.tier_start)
    assert [(r.tier_start, r.tier_end) for r in tiers] == [
        (0, 10240),
        (10240, 51200),
        (51200, None),
    ]


@respx.mock
def test_aws_region_filter_and_all_regions(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    body = (recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes()
    use1 = respx.get(USE1_CSV).mock(return_value=httpx.Response(200, content=body))
    euw1 = respx.get(EUW1_CSV).mock(return_value=httpx.Response(200, content=body))
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AmazonEC2"}, None))
    assert use1.call_count == 1
    assert euw1.call_count == 1
    assert {r.region for r in rows} == {"us-east-1", "eu-west-1"}


@respx.mock
def test_aws_streams_region_csv_without_loading_all(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    head = (recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes().split(b"\n")
    preamble = b"\n".join(head[:7]) + b"\n"  # metadata, header and the first price row
    row = head[6] + b"\n"
    copies = (8 * 1024 * 1024) // len(row)  # about 8 MiB of rows
    stream = CountingStream(preamble + row * copies)
    respx.get(USE1_CSV).mock(return_value=httpx.Response(200, stream=stream))
    peak = 0
    consumed_bytes = len(preamble) - len(row)
    count = 0
    with httpx.Client() as client:
        for _ in fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}):
            count += 1
            consumed_bytes += len(row)
            peak = max(peak, stream.served - consumed_bytes)
    assert count == copies + 1
    assert stream.served == len(preamble) + len(row) * copies
    assert peak < 1024 * 1024


@respx.mock
def test_aws_offer_file_error_status(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    respx.get(USE1_CSV).mock(return_value=httpx.Response(503))
    with httpx.Client() as client, pytest.raises(FetchError) as info:
        list(fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}))
    assert info.value.resume_from == "AmazonEC2/us-east-1"


@respx.mock
def test_aws_offer_file_cut_off(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )

    class Broken(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield (recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes()[:2000]
            raise httpx.ReadError("connection reset")

    respx.get(USE1_CSV).mock(return_value=httpx.Response(200, stream=Broken()))
    with httpx.Client() as client, pytest.raises(FetchError, match="cut off"):
        list(fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}))


@respx.mock
@pytest.mark.parametrize("ranges", [True, False])
def test_aws_goes_on_where_a_file_broke_off(recorded, ranges):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    whole = (recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes()

    class Broken(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield whole[:2000]
            raise httpx.ReadError("connection reset")

    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if len(asked) == 1:
            return httpx.Response(200, stream=Broken(), headers={"ETag": '"abc"'})
        if len(asked) == 2:
            return httpx.Response(503)
        if ranges:
            return httpx.Response(206, content=whole[2000:])
        return httpx.Response(200, content=whole)

    respx.get(USE1_CSV).mock(side_effect=answer)
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}))
    respx.get(USE1_CSV).mock(return_value=httpx.Response(200, content=whole))
    with httpx.Client() as client:
        assert rows == list(fetcher(client).fetch({"AmazonEC2"}, {"us-east-1"}))
    assert asked[2].headers["Range"] == "bytes=2000-"
    assert asked[2].headers["If-Match"] == '"abc"'


@respx.mock
def test_aws_rejects_offer_paths_off_the_api():
    index = {"regions": {"us-east-1": {"currentVersionUrl": "https://elsewhere.example/x.json"}}}
    respx.get(INDEX).mock(return_value=httpx.Response(200, json=index))
    with httpx.Client() as client, pytest.raises(FetchError, match="unexpected offer path"):
        list(fetcher(client).fetch({"AmazonEC2"}, None))


@respx.mock
@pytest.mark.parametrize("body", [b"not json", b'{"regions": []}', b"{}"])
def test_aws_bad_region_index(body):
    respx.get(INDEX).mock(return_value=httpx.Response(200, content=body))
    with httpx.Client() as client, pytest.raises(FetchError, match="region index"):
        list(fetcher(client).fetch({"AmazonEC2"}, None))


def test_aws_rejects_odd_service_codes():
    with httpx.Client() as client, pytest.raises(FetchError, match="service code"):
        list(fetcher(client).fetch({"../etc"}, None))


def _parse(text: str) -> list:
    return list(parse_offer_csv(iter_lines([text]), "AmazonEC2", "us-east-1"))


def test_parse_requires_header_and_columns():
    with pytest.raises(FetchError, match="no SKU header"):
        _parse('"FormatVersion","v1.0"\n')
    with pytest.raises(FetchError, match="lacks columns"):
        _parse('"SKU","Unit"\n"a","Hrs"\n')


def test_parse_rejects_short_rows_and_bad_prices():
    header = '"SKU","OfferTermCode","TermType","EffectiveDate","Unit","PricePerUnit","Currency"\n'
    with pytest.raises(FetchError, match="columns on line"):
        _parse(header + '"a","b"\n')
    with pytest.raises(FetchError, match="unreadable price"):
        _parse(header + '"a","b","OnDemand","2026-12-01","Hrs","abc","USD"\n')
    assert _parse(header + '"a","b","Spot","2026-12-01","Hrs","1","USD"\n') == []
    assert _parse(header + '"a","b","OnDemand","2026-12-01","Hrs","","USD"\n') == []


def test_a_price_rounded_to_zero_is_read_from_its_description():
    """AppSync's connection minutes in Cape Town: $0.0000000000, described as USD8.0E-8."""
    header = (
        '"SKU","OfferTermCode","TermType","PriceDescription","EffectiveDate","Unit",'
        '"PricePerUnit","Currency"\n'
    )
    row = '"a","b","OnDemand","{}","2026-12-01","Minutes","0.0000000000","USD"\n'
    lost = "USD8.0E-8 per Minutes for ConnectionDuration in Africa (Cape Town)"
    free = "$0.00 per request - Monthly Global Free Tier for KMS requests"
    assert [r.usd_per_unit for r in _parse(header + row.format(lost) + row.format(free))] == [
        Decimal("8.0E-8"),
        Decimal(0),
    ]


@pytest.mark.parametrize(
    ("column", "key"),
    [
        ("Instance Type", "instanceType"),
        ("Product Family", "productFamily"),
        ("Region Code", "regionCode"),
        ("usageType", "usagetype"),
        ("operation", "operation"),
        ("vCPU", "vcpu"),
        ("CapacityStatus", "capacitystatus"),
        ("Capacity Status", "capacitystatus"),
        ("Volume API Name", "volumeApiName"),
        ("Pre Installed S/W", "preInstalledSw"),
        ("---", "---"),
    ],
)
def test_attribute_keys(column, key):
    assert attribute_key(column) == key


# Column titles of the live AmazonEC2 ap-south-1 CSV offer file (2026-12-23), price columns
# left out.
LIVE_EC2_COLUMNS = [
    "Product Family",
    "serviceCode",
    "Location",
    "Location Type",
    "Instance Type",
    "Current Generation",
    "Instance Family",
    "vCPU",
    "Physical Processor",
    "Clock Speed",
    "Memory",
    "Storage",
    "Network Performance",
    "Processor Architecture",
    "Storage Media",
    "Volume Type",
    "Max Volume Size",
    "Max IOPS/volume",
    "Max IOPS Burst Performance",
    "Max throughput/volume",
    "Provisioned",
    "Tenancy",
    "Operating System",
    "License Model",
    "Group",
    "Group Description",
    "To Location",
    "usageType",
    "operation",
    "AvailabilityZone",
    "CapacityStatus",
    "ClassicNetworkingSupport",
    "Dedicated EBS Throughput",
    "Dedicated EBS Throughput Description",
    "EBS AZ Configuration",
    "ECU",
    "Enhanced Networking Supported",
    "GPU",
    "GPU Memory",
    "Instance",
    "Instance Family Category",
    "instanceSKU",
    "MarketOption",
    "Normalization Size Factor",
    "Physical Cores",
    "Pre Installed S/W",
    "Processor Features",
    "Product Type",
    "Region Code",
    "Resource Type",
    "serviceName",
    "SnapshotArchiveFeeType",
    "To Region Code",
    "Volume API Name",
    "VPCNetworkingSupport",
    "",
]


def test_live_ec2_columns_cover_every_catalog_filter_key():
    """Every AmazonEC2 filter key in the AWS catalog is a key the live CSV columns produce."""
    from stackweight.catalog import Catalog

    catalog = Catalog.load_builtin()
    keys = {attribute_key(c) for c in LIVE_EC2_COLUMNS}
    components = [c for m in catalog.cost_models() if m.provider == "aws" for c in m.components]
    components += [c for r in catalog.hidden_rules("aws") for c in r.components]
    wanted = set()
    for component in components:
        if component.price.service != "AmazonEC2":
            continue
        for key in component.price.filters:
            for op in ("_not_contains", "_suffix", "_prefix", "_contains", "_name"):
                key = key.removesuffix(op)
            wanted.add(key)
    assert wanted <= keys, sorted(wanted - keys)


def test_iter_lines_caps_line_length():
    assert list(iter_lines(["a\nb", "c\n", "", "d"])) == ["a\n", "bc\n", "d"]
    with pytest.raises(FetchError, match="longer than"):
        list(iter_lines(["x" * 50, "y" * 60], max_line_chars=100))


@respx.mock
def test_aws_offer_file_size_cap(recorded):
    respx.get(INDEX).mock(
        return_value=httpx.Response(200, content=(recorded / "aws/region_index.json").read_bytes())
    )
    body = (recorded / "aws/AmazonEC2-us-east-1.csv").read_bytes()
    respx.get(USE1_CSV).mock(return_value=httpx.Response(200, content=body))
    with httpx.Client() as client:
        small = AwsBulkFetcher(
            client, http=PoliteHttp(client, sleep=lambda _: None), max_offer_bytes=100
        )
        with pytest.raises(FetchError, match="larger than 100 bytes") as info:
            list(small.fetch({"AmazonEC2"}, {"us-east-1"}))
    assert info.value.resume_from == "AmazonEC2/us-east-1"


@pytest.mark.parametrize("make", ["aws", "azure", "gcp"])
def test_fetchers_refuse_plain_http_endpoints(make):
    from stackweight.pricing.fetchers.azure import AzureRetailFetcher
    from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher

    with httpx.Client() as client, pytest.raises(FetchError, match="HTTPS"):
        if make == "aws":
            AwsBulkFetcher(client, base_url="http://pricing.example.test")
        elif make == "azure":
            AzureRetailFetcher(client, url="http://prices.example.test/api")
        else:
            GcpCatalogFetcher(client, "key", base_url="http://billing.example.test/v1")


CF = f"{BASE}/offers/v1.0/aws/AmazonCloudFront"
CF_INDEX = f"{CF}/current/region_index.json"
_CF_META = (
    '"FormatVersion","v1.0"\n"Disclaimer","test"\n"Publication Date","2026-12-23T00:00:00Z"\n'
    '"Version","1"\n"OfferCode","AmazonCloudFront"\n'
    '"SKU","OfferTermCode","RateCode","TermType","PriceDescription","EffectiveDate",'
    '"StartingRange","EndingRange","Unit","PricePerUnit","Currency","Product Family",'
    '"Transfer Type","From Location","usageType"\n'
)
CF_EDGE = _CF_META + (
    '"XVZY","JRTCKXETXF","XVZY.JRTCKXETXF.6YS6EN2CT7","OnDemand","in","2026-12-01","0","10240",'
    '"GB","0.109","USD","Data Transfer","CloudFront Outbound","India",'
    '"IN-DataTransfer-Out-Bytes"\n'
    '"GV2W","JRTCKXETXF","GV2W.JRTCKXETXF.6YS6EN2CT7","OnDemand","us","2026-12-01","0","10240",'
    '"GB","0.085","USD","Data Transfer","CloudFront Outbound","United States",'
    '"US-DataTransfer-Out-Bytes"\n'
    '"GLOB","JRTCKXETXF","GLOB.JRTCKXETXF.6YS6EN2CT7","OnDemand","free","2026-12-01","0","1024",'
    '"GB","0","USD","Data Transfer","CloudFront Outbound","Global",'
    '"Global-DataTransfer-Out-Bytes"\n'
    '"EXEC","JRTCKXETXF","EXEC.JRTCKXETXF.6YS6EN2CT7","OnDemand","runs","2026-12-01","2000000","Inf",'
    '"FunctionExecutions","0.0000001","USD","Request","","Any",'
    '"Executions-CloudFrontFunctions"\n'
)
CF_APS3 = _CF_META + (
    '"SHLD","JRTCKXETXF","SHLD.JRTCKXETXF.6YS6EN2CT7","OnDemand","shield","2026-12-01","0","Inf",'
    '"GB","0","USD","Data Transfer","Origin Shield to origin","Asia Pacific (Mumbai)",'
    '"APS3-OBytes-OriginShield"\n'
)


def _cf_routes() -> None:
    regions = {
        r: {"currentVersionUrl": f"/offers/v1.0/aws/AmazonCloudFront/20261201000000/{r}/index.json"}
        for r in ("ap-south-1", "aws-other", "us-east-1")
    }
    respx.get(CF_INDEX).mock(return_value=httpx.Response(200, json={"regions": regions}))
    respx.get(f"{CF}/20261201000000/aws-other/index.csv").mock(
        return_value=httpx.Response(200, content=CF_EDGE.encode())
    )
    respx.get(f"{CF}/20261201000000/ap-south-1/index.csv").mock(
        return_value=httpx.Response(200, content=CF_APS3.encode())
    )
    respx.get(f"{CF}/20261201000000/us-east-1/index.csv").mock(
        return_value=httpx.Response(200, content=_CF_META.encode())
    )


@respx.mock
def test_cloudfront_edge_rows_are_copied_into_the_regions_they_serve():
    """CloudFront edge prices sit in the aws-other file; each region gets every geography's.

    Viewers near the region use their own geography's rows, viewers elsewhere the others';
    the always-free Global rows are not copied. What has one price everywhere stays apart.
    """
    _cf_routes()
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AmazonCloudFront"}, {"ap-south-1"}))
    assert sorted((r.region, r.sku) for r in rows) == [
        ("ap-south-1", "GV2W.JRTCKXETXF"),
        ("ap-south-1", "SHLD.JRTCKXETXF"),
        ("ap-south-1", "XVZY.JRTCKXETXF"),
        ("aws-other", "EXEC.JRTCKXETXF"),
    ]


@respx.mock
def test_cloudfront_every_region_keeps_the_edge_file_too():
    _cf_routes()
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AmazonCloudFront"}, None))
    by_region: dict[str, set[str]] = {}
    for r in rows:
        by_region.setdefault(r.region, set()).add(r.sku)
    assert by_region == {
        "ap-south-1": {"SHLD.JRTCKXETXF", "XVZY.JRTCKXETXF", "GV2W.JRTCKXETXF"},
        "us-east-1": {"XVZY.JRTCKXETXF", "GV2W.JRTCKXETXF"},
        "aws-other": {
            "XVZY.JRTCKXETXF",
            "GV2W.JRTCKXETXF",
            "GLOB.JRTCKXETXF",
            "EXEC.JRTCKXETXF",
        },
    }


@pytest.mark.parametrize(
    ("region", "code"),
    [
        ("ap-south-1", "IN"),
        ("ap-south-2", "IN"),
        ("us-east-1", "US"),
        ("us-gov-west-1", ""),
        ("eu-west-1", "EU"),
        ("ap-northeast-1", "JP"),
        ("ap-southeast-2", "AU"),
        ("ap-southeast-1", "AP"),
        ("sa-east-1", "SA"),
        ("af-south-1", "ZA"),
        ("me-central-1", "ME"),
        ("ca-central-1", "CA"),
        ("cn-north-1", ""),
    ],
)
def test_edge_geography(region: str, code: str) -> None:
    assert edge_geography(region) == code


PLANS = "https://pricing.us-east-1.amazonaws.com/savingsPlan/v1.0/aws/AWSComputeSavingsPlan"
PLAN_HEADER = (
    "FormatVersion,v1.0\nVersion,20261228193900\nOfferCode,AmazonComputeSavingsPlan\n"
    "SKU,RateCode,Unit,EffectiveDate,DiscountedRate,Currency,DiscountedSKU,DiscountedServiceCode,"
    "DiscountedUsageType,DiscountedOperation,PurchaseOption,LeaseContractLength,Product Family\n"
)


def _plan(usage: str, family: str = "ComputeSavingsPlans", rate: str = "0.07") -> str:
    return (
        f"PLAN9,PLAN9.OD9,Hrs,2025-10-15T14:37:17Z,{rate},USD,OD9,AmazonEC2,{usage},RunInstances,"
        f"No Upfront,1,{family}\n"
    )


@respx.mock
def test_aws_savings_plans_keep_what_a_plan_can_cover():
    def entry(code: str) -> dict[str, str]:
        path = f"/savingsPlan/v1.0/aws/AWSComputeSavingsPlan/20261228193900/{code}/index.json"
        return {"regionCode": code, "versionUrl": path}

    index = {"regions": [entry(r) for r in ("us-west-2", "us-west-2-den-1", "us-gov-west-1")]}
    respx.get(f"{PLANS}/current/region_index.json").mock(
        return_value=httpx.Response(200, json=index)
    )
    body = (
        PLAN_HEADER
        + _plan("USW2-BoxUsage:t9.large")
        + _plan("USW2-BoxUsage:t9.large", "EC2InstanceSavingsPlans", "0.06")
        + _plan("USW2-UnusedBox:t9.large")
        + _plan("USW2-DedicatedUsage:t9.large")
        + _plan("USW2-Fargate-GB-Hours")
    )
    for code in ("us-west-2", "us-gov-west-1"):
        respx.get(f"{PLANS}/20261228193900/{code}/index.csv").mock(
            return_value=httpx.Response(200, text=body)
        )
    with httpx.Client() as client:
        rows = list(fetcher(client).fetch({"AWSComputeSavingsPlan"}, None))
        one = list(fetcher(client).fetch({"AWSComputeSavingsPlan"}, {"us-west-2"}))
    assert {r.region for r in rows} == {"us-west-2", "us-gov-west-1"}
    assert [r.attributes["usagetype"] for r in one] == [
        "USW2-BoxUsage:t9.large",
        "USW2-Fargate-GB-Hours",
    ]
    assert (one[0].sku, one[0].term, one[0].usd_per_unit) == (
        "OD9.PLAN9",
        "savings_plan",
        Decimal("0.07"),
    )
    assert one[0].attributes["leaseContractLength"] == "1yr"
