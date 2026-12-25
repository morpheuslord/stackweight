from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.catalog import Catalog
from stackweight.catalog.schema import DataSourceAssumption
from stackweight.models.values import AttrValue, Source, Unknown
from stackweight.parsers.terraform.evaluator import Evaluation, TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.loader import BlockKind, load_module
from stackweight.parsers.terraform.providers import (
    DATA_LOOKUP_REASON,
    ProviderConfigs,
    attr_value,
    evaluate_data_source,
    provider_of,
)
from stackweight.parsers.terraform.scope import Provenance, Scope

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))
SCOPE = Scope(
    var={"region": "eu-west-1"},
    provenance={"var.region": Provenance(sources=frozenset({Source.VARIABLE}))},
)


def _configs(tmp_path: Path, text: str, scope: Scope = SCOPE) -> ProviderConfigs:
    (tmp_path / "providers.tf").write_text(text)
    mod = load_module(tmp_path, tmp_path)
    blocks = [b for b in mod.blocks if b.kind is BlockKind.PROVIDER]
    return ProviderConfigs.from_blocks(blocks, scope, EV)


@pytest.mark.parametrize(
    "type_,expected",
    [
        ("aws_instance", "aws"),
        ("azurerm_linux_virtual_machine", "azure"),
        ("google_compute_instance", "gcp"),
        ("random_id", None),
        ("awsx_thing", None),
    ],
)
def test_provider_of(type_, expected):
    assert provider_of(type_) == expected


def test_aws_region_from_provider(tmp_path):
    configs = _configs(tmp_path, 'provider "aws" {\n  region = var.region\n}\n')
    region = configs.region_for("aws_instance", {}, SCOPE)
    assert region.value == "eu-west-1"
    assert region.source is Source.VARIABLE
    assert region.origin.file == "providers.tf"


def test_aliased_provider_region(tmp_path):
    configs = _configs(
        tmp_path,
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'provider "aws" {\n  alias = "west"\n  region = "us-west-2"\n}\n',
    )
    assert configs.region_for("aws_s3_bucket", {"provider": "aws.west"}, SCOPE).value == "us-west-2"
    assert configs.region_for("aws_s3_bucket", {"provider": "aws"}, SCOPE).value == "us-east-1"
    assert configs.region_for("aws_s3_bucket", {}, SCOPE).value == "us-east-1"
    missing = configs.region_for("aws_s3_bucket", {"provider": "aws.nope"}, SCOPE)
    assert missing.is_unknown and missing.reason == "provider configuration not found: aws.nope"


def test_aws_resource_region_argument_wins(tmp_path):
    configs = _configs(tmp_path, 'provider "aws" {\n  region = "us-east-1"\n}\n')
    assert configs.region_for("aws_vpc", {"region": '"ap-south-1"'}, SCOPE).value == "ap-south-1"


def test_azure_location_from_resource(tmp_path):
    configs = _configs(tmp_path, 'provider "azurerm" {\n  features {}\n}\n')
    region = configs.region_for("azurerm_resource_group", {"location": '"westeurope"'}, SCOPE)
    assert region.value == "westeurope" and region.source is Source.CODE
    missing = configs.region_for("azurerm_subnet", {}, SCOPE)
    assert missing.is_unknown and missing.reason == "location not set on resource"


def test_gcp_region_zone_and_default(tmp_path):
    configs = _configs(
        tmp_path, 'provider "google" {\n  project = "demo"\n  region = "us-central1"\n}\n'
    )
    assert configs.region_for("google_compute_address", {}, SCOPE).value == "us-central1"
    zone = configs.region_for("google_compute_instance", {"zone": '"europe-west1-b"'}, SCOPE)
    assert zone.value == "europe-west1" and zone.source is Source.DERIVED
    region = configs.region_for("google_sql_database_instance", {"region": '"asia-east1"'}, SCOPE)
    assert region.value == "asia-east1"
    location = configs.region_for("google_container_cluster", {"location": '"us-east1"'}, SCOPE)
    assert location.value == "us-east1"
    zonal = configs.region_for("google_container_cluster", {"location": '"us-east1-c"'}, SCOPE)
    assert zonal.value == "us-east1" and zonal.source is Source.DERIVED


def test_gcp_region_from_provider_zone(tmp_path):
    configs = _configs(tmp_path, 'provider "google" {\n  zone = "us-west1-a"\n}\n')
    region = configs.region_for("google_compute_disk", {}, SCOPE)
    assert region.value == "us-west1" and region.source is Source.DERIVED


def test_missing_region_unknown(tmp_path):
    configs = _configs(tmp_path, 'provider "aws" {\n  profile = "x"\n}\n')
    region = configs.region_for("aws_instance", {}, SCOPE)
    assert region.is_unknown and region.reason == "provider region not set"
    none = ProviderConfigs({}).region_for("google_compute_address", {}, SCOPE)
    assert none.is_unknown and none.reason == "provider region not set"
    other = ProviderConfigs({}).region_for("random_id", {}, SCOPE)
    assert other.is_unknown


def test_unknown_region_variable(tmp_path):
    configs = _configs(tmp_path, 'provider "aws" {\n  region = var.nope\n}\n')
    region = configs.region_for("aws_instance", {}, SCOPE)
    assert region.is_unknown and region.reason == "variable has no value: nope"


def test_module_provider_mapping(tmp_path):
    configs = _configs(
        tmp_path,
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'provider "aws" {\n  alias = "west"\n  region = "us-west-2"\n}\n',
    )
    child = configs.for_module({"aws": "aws.west"})
    assert child.region_for("aws_instance", {}, SCOPE).value == "us-west-2"
    assert configs.for_module(None).region_for("aws_instance", {}, SCOPE).value == "us-east-1"
    assert (
        configs.for_module({"aws.edge": "aws"})
        .region_for("aws_instance", {"provider": "aws.edge"}, SCOPE)
        .value
        == "us-east-1"
    )


def test_module_own_provider_blocks_override(tmp_path):
    configs = _configs(tmp_path, 'provider "aws" {\n  region = "us-east-1"\n}\n')
    (tmp_path / "child").mkdir()
    own = _configs(tmp_path / "child", 'provider "aws" {\n  region = "eu-north-1"\n}\n')
    merged = configs.for_module(None).with_own(own)
    assert merged.region_for("aws_instance", {}, SCOPE).value == "eu-north-1"


def test_unknown_data_source_unknown():
    attrs = evaluate_data_source(
        "aws_ami", {"most_recent": AttrValue(value=True, source=Source.CODE)}, {}
    )
    assert attrs["most_recent"].value is True
    assert attrs["id"].is_unknown
    assert attrs["id"].reason == DATA_LOOKUP_REASON.format(type="aws_ami")


REF = "https://docs.aws.amazon.com/global-infrastructure/latest/regions/aws-availability-zones.html"
ZONES = DataSourceAssumption(
    type="aws_availability_zones",
    regions={"us-east-2": {"names": ["us-east-2a", "us-east-2b", "us-east-2c"]}},
    skip_if_set=["exclude_names"],
    reason="zone names stated by AWS",
    reference=REF,
)
REGION = DataSourceAssumption(
    type="aws_region",
    attributes={"region": "{region}", "name": "{region}"},
    skip_if_set=["name"],
    reason="the provider's region",
    reference=REF,
)
CATALOG = {"aws_availability_zones": ZONES, "aws_region": REGION}


def _region(name: str) -> AttrValue:
    return AttrValue(value=name, source=Source.CODE)


def test_listed_data_source_assumed():
    attrs = evaluate_data_source("aws_availability_zones", {}, CATALOG, _region("us-east-2"))
    assert attrs["names"].value == ["us-east-2a", "us-east-2b", "us-east-2c"]
    assert attrs["names"].source is Source.ASSUMED
    assert attrs["names"].reason == (
        "catalog assumption for aws_availability_zones: zone names stated by AWS"
    )
    assert "id" not in attrs


def test_listed_data_source_in_unlisted_region_unknown():
    attrs = evaluate_data_source("aws_availability_zones", {}, CATALOG, _region("eu-west-1"))
    assert "names" not in attrs
    assert attrs["id"].reason == (
        "data source requires live lookup: aws_availability_zones "
        "(no assumed values for region eu-west-1)"
    )


def test_listed_data_source_without_region_unknown():
    unknown = AttrValue.unknown("provider region not set")
    for region in (None, unknown):
        attrs = evaluate_data_source("aws_region", {}, CATALOG, region)
        assert attrs["id"].reason == (
            "data source requires live lookup: aws_region (region not known)"
        )


def test_skip_if_set_argument_turns_assumption_off():
    body = {"exclude_names": AttrValue(value=["us-east-2c"], source=Source.CODE)}
    attrs = evaluate_data_source("aws_availability_zones", body, CATALOG, _region("us-east-2"))
    assert attrs["exclude_names"].value == ["us-east-2c"]
    assert "names" not in attrs
    assert attrs["id"].reason.endswith("(configuration sets exclude_names)")


def test_region_placeholder_filled_and_configured_value_kept():
    attrs = evaluate_data_source("aws_region", {}, CATALOG, _region("ap-south-1"))
    assert attrs["region"].value == attrs["name"].value == "ap-south-1"
    assert attrs["region"].source is Source.ASSUMED
    body = {"region": AttrValue(value="eu-north-1", source=Source.CODE)}
    attrs = evaluate_data_source("aws_region", body, CATALOG, _region("eu-north-1"))
    assert attrs["region"].source is Source.CODE
    assert attrs["name"].value == "eu-north-1" and attrs["name"].source is Source.ASSUMED


def test_attr_value_sources():
    def ev(value, **prov):
        return Evaluation(value, Provenance(**prov))

    assert attr_value(ev(1), None).source is Source.CODE
    assert attr_value(ev(1, sources=frozenset({Source.DEFAULT})), None).source is Source.DEFAULT
    both = frozenset({Source.DEFAULT, Source.VARIABLE, Source.OVERRIDE})
    assert attr_value(ev(1, sources=both), None).source is Source.OVERRIDE
    assumed = attr_value(ev(1, assumptions=frozenset({"b", "a"})), None)
    assert assumed.source is Source.ASSUMED and assumed.reason == "a; b"
    unknown = attr_value(ev([1, Unknown.of("x")]), None)
    assert unknown.source is Source.UNKNOWN and unknown.value == [1, None]
    assert unknown.reason == "x"


def test_an_image_family_says_which_system_the_machine_gets() -> None:
    body = {
        "project": AttrValue(value="windows-cloud", source=Source.CODE),
        "family": AttrValue(value="windows-2022", source=Source.CODE),
        "name": AttrValue(value=None, source=Source.CODE),
    }
    assumptions = Catalog.load_builtin().data_source_assumptions()
    attrs = evaluate_data_source("google_compute_image", body, assumptions)
    assert attrs["self_link"].value == ("projects/windows-cloud/global/images/family/windows-2022")
    assert attrs["self_link"].source is Source.ASSUMED

    body["name"] = AttrValue(value="windows-server-2022-dc-v1", source=Source.CODE)
    attrs = evaluate_data_source("google_compute_image", body, assumptions)
    assert "configuration sets name" in (attrs["id"].reason or "")
