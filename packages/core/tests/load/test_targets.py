from __future__ import annotations

from stackweight.load.schema import SelectorDef
from stackweight.load.targets import resolve_target, target_key
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source


def res(address: str, type_: str, tags: object = None, mode: str = "managed") -> Resource:
    attrs = {}
    if tags is not None:
        attrs["tags"] = (
            AttrValue.unknown("tags unknown")
            if tags == "unknown"
            else AttrValue(value=tags, source=Source.CODE)  # type: ignore[arg-type]
        )
    return Resource.model_validate(
        {
            "address": address,
            "provider": "aws",
            "type": type_,
            "name": "x",
            "mode": mode,
            "attributes": attrs,
        }
    )


RESOURCES = {
    r.address: r
    for r in [
        res("aws_instance.api[0]", "aws_instance", {"Role": "api"}),
        res("aws_instance.api[1]", "aws_instance", {"Role": "api"}),
        res('aws_instance.api["x"]', "aws_instance", {"Role": "worker"}),
        res("aws_instance.apix", "aws_instance", "unknown"),
        res("aws_db_instance.main", "aws_db_instance"),
        res("aws_db_instance.main#standby", "aws_db_instance"),
        res("module.a.aws_s3_bucket.logs", "aws_s3_bucket"),
        res("data.aws_ami.ubuntu", "aws_ami", mode="data"),
    ]
}


def test_exact_and_derived_addresses() -> None:
    assert resolve_target("aws_db_instance.main", RESOURCES) == ["aws_db_instance.main"]
    assert resolve_target("aws_db_instance.main#standby", RESOURCES) == [
        "aws_db_instance.main#standby"
    ]


def test_bare_address_matches_instances() -> None:
    assert resolve_target("aws_instance.api", RESOURCES) == [
        'aws_instance.api["x"]',
        "aws_instance.api[0]",
        "aws_instance.api[1]",
    ]


def test_patterns() -> None:
    assert len(resolve_target("aws_instance.api[*]", RESOURCES)) == 3
    assert resolve_target("aws_instance.*", RESOURCES) == ["aws_instance.apix"]
    assert resolve_target("module.*.aws_s3_bucket.*", RESOURCES) == ["module.a.aws_s3_bucket.logs"]
    assert resolve_target("aws_db_instance.*", RESOURCES) == ["aws_db_instance.main"]


def test_data_sources_never_match() -> None:
    assert resolve_target("data.aws_ami.ubuntu", RESOURCES) == []
    assert resolve_target(SelectorDef(type="aws_ami"), RESOURCES) == []


def test_selectors() -> None:
    assert resolve_target(SelectorDef(type="aws_instance", tags={"Role": "api"}), RESOURCES) == [
        "aws_instance.api[0]",
        "aws_instance.api[1]",
    ]
    assert len(resolve_target(SelectorDef(type="aws_instance"), RESOURCES)) == 4
    assert resolve_target(SelectorDef(type="aws_db_instance", tags={"a": "b"}), RESOURCES) == []


def test_target_key() -> None:
    assert target_key("a.b") == "a.b"
    assert target_key(SelectorDef(type="t")) == "{type=t}"
    assert target_key(SelectorDef(type="t", tags={"b": "2", "a": "1"})) == "{type=t, tags=a=1,b=2}"


def _derived(address: str, type_: str, parent: str, tags: object = None) -> Resource:
    return res(address, type_, tags).model_copy(update={"derived_from": parent})


DERIVED = {
    **RESOURCES,
    "aws_db_instance.main#standby": _derived(
        "aws_db_instance.main#standby", "aws_db_instance", "aws_db_instance.main"
    ),
    "aws_lb.edge": res("aws_lb.edge", "aws_lb"),
    'aws_lb.edge#node["a"]': _derived('aws_lb.edge#node["a"]', "aws_lb", "aws_lb.edge"),
    'aws_lb.edge#node["b"]': _derived('aws_lb.edge#node["b"]', "aws_lb", "aws_lb.edge"),
}


def test_selector_leaves_out_derived_nodes() -> None:
    assert resolve_target(SelectorDef(type="aws_db_instance"), DERIVED) == ["aws_db_instance.main"]
    assert resolve_target(SelectorDef(type="aws_lb"), DERIVED) == ["aws_lb.edge"]


def test_selector_derived_names_the_derived_nodes() -> None:
    standby = SelectorDef(type="aws_db_instance", derived="standby")
    assert resolve_target(standby, DERIVED) == ["aws_db_instance.main#standby"]
    nodes = SelectorDef(type="aws_lb", derived="node")
    assert resolve_target(nodes, DERIVED) == ['aws_lb.edge#node["a"]', 'aws_lb.edge#node["b"]']
    assert target_key(nodes) == "{type=aws_lb, derived=node}"


def test_a_tag_known_only_once_deployed_leaves_the_others_readable() -> None:
    tags = AttrValue(
        value={"role": "api", "Name": "${aws.stack_name}-api"},
        source=Source.UNKNOWN,
        reason="known after apply: the stack name",
    )
    api = res("cloudformation.aws_instance.Api", "aws_instance")
    api = api.model_copy(update={"attributes": {"tags": tags}})
    resources = {api.address: api}
    wanted = SelectorDef(type="aws_instance", tags={"role": "api"})
    assert resolve_target(wanted, resources) == [api.address]
    assert resolve_target(SelectorDef(type="aws_instance", tags={"role": "db"}), resources) == []
