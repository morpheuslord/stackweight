from datetime import UTC, datetime
from pathlib import Path

from stackweight.models.values import Source, Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.expand import expand_resource, instance_key
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.loader import BlockKind, load_module
from stackweight.parsers.terraform.references import reference_keys
from stackweight.parsers.terraform.scope import Provenance, Scope

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))
SCOPE = Scope(
    var={
        "rules": [{"port": 80, "cidr": "0.0.0.0/0"}, {"port": 443, "cidr": "10.0.0.0/8"}],
        "names": ["b", "a", "b"],
        "volumes": {"data": 100, "logs": 20},
    },
    provenance={"var.rules": Provenance(sources=frozenset({Source.VARIABLE}))},
)


def _block(tmp_path: Path, body: str, kind: str = 'resource "aws_instance" "api"'):
    (tmp_path / "main.tf").write_text(f"{kind} {{\n{body}\n}}\n")
    mod = load_module(tmp_path, tmp_path)
    return next(b for b in mod.blocks if b.kind in (BlockKind.RESOURCE, BlockKind.DATA))


def expand(tmp_path: Path, body: str, prefix: str = "", scope: Scope = SCOPE):
    return expand_resource(_block(tmp_path, body), scope, EV, prefix)


def addrs(tmp_path: Path, body: str, prefix: str = "") -> list[str]:
    return [i.address for i in expand(tmp_path, body, prefix)]


def test_count_addresses(tmp_path):
    assert addrs(tmp_path, "count = 3") == [
        "aws_instance.api[0]",
        "aws_instance.api[1]",
        "aws_instance.api[2]",
    ]


def test_count_binds_index(tmp_path):
    out = expand(tmp_path, 'count = 2\n  name = "api-${count.index}"')
    assert [EV.evaluate(i.body["name"], i.scope) for i in out] == ["api-0", "api-1"]
    assert "count" not in out[0].body


def test_for_each_map_addresses(tmp_path):
    assert addrs(tmp_path, "for_each = {blue = 1, green = 2}") == [
        'aws_instance.api["blue"]',
        'aws_instance.api["green"]',
    ]


def test_for_each_binds_each(tmp_path):
    out = expand(tmp_path, "for_each = var.volumes\n  size = each.value\n  name = each.key")
    assert [
        (EV.evaluate(i.body["name"], i.scope), EV.evaluate(i.body["size"], i.scope)) for i in out
    ] == [
        ("data", 100),
        ("logs", 20),
    ]


def test_for_each_set_of_strings(tmp_path):
    out = expand(tmp_path, "for_each = toset(var.names)\n  name = each.value")
    assert [i.address for i in out] == ['aws_instance.api["a"]', 'aws_instance.api["b"]']
    assert EV.evaluate(out[0].body["name"], out[0].scope) == "a"


def test_count_zero_yields_none(tmp_path):
    assert addrs(tmp_path, "count = 0") == []


def test_no_meta_argument_single_instance(tmp_path):
    out = expand(tmp_path, 'ami = "x"')
    assert [i.address for i in out] == ["aws_instance.api"]
    assert out[0].count_unknown is None and out[0].key is None


def test_unknown_count_yields_placeholder_instance(tmp_path):
    out = expand(tmp_path, "count = var.missing")
    assert [i.address for i in out] == ["aws_instance.api[*]"]
    assert out[0].count_unknown == Unknown.of("variable has no value: missing")
    assert out[0].count_expression == "var.missing"
    assert isinstance(EV.evaluate("count.index", out[0].scope), Unknown)


def test_unknown_for_each_yields_placeholder_instance(tmp_path):
    out = expand(tmp_path, "for_each = var.missing\n  name = each.key")
    assert [i.address for i in out] == ["aws_instance.api[*]"]
    assert out[0].count_attribute == "for_each"
    assert isinstance(EV.evaluate(out[0].body["name"], out[0].scope), Unknown)


def test_invalid_count_is_placeholder(tmp_path):
    for body in ("count = -1", "count = 1.5", 'count = "x"', "for_each = 3", "for_each = [1]"):
        out = expand(tmp_path, body)
        assert [i.address for i in out] == ["aws_instance.api[*]"], body
        assert out[0].count_unknown is not None


def test_dynamic_block_expands(tmp_path):
    body = (
        '  dynamic "ingress" {\n    for_each = var.rules\n    content {\n'
        "      from_port = ingress.value.port\n      cidr_blocks = [ingress.value.cidr]\n"
        "      index = ingress.key\n    }\n  }\n"
        "  ingress {\n    from_port = 22\n  }"
    )
    out = expand(tmp_path, body)
    value = EV.evaluate(out[0].body["ingress"], out[0].scope)
    assert value == [
        {"from_port": 22},
        {"from_port": 80, "cidr_blocks": ["0.0.0.0/0"], "index": 0},
        {"from_port": 443, "cidr_blocks": ["10.0.0.0/8"], "index": 1},
    ]
    assert "dynamic" not in out[0].body
    detail = EV.evaluate_detailed(out[0].body["ingress"], out[0].scope)
    assert Source.VARIABLE in detail.sources
    assert reference_keys(out[0].body["ingress"]) == {"var.rules"}


def test_dynamic_iterator_and_nested(tmp_path):
    body = (
        '  dynamic "setting" {\n    for_each = var.volumes\n    iterator = vol\n    content {\n'
        "      name = vol.key\n"
        '      dynamic "inner" {\n        for_each = range(vol.value / 10)\n'
        "        content {\n          n = inner.value\n        }\n      }\n    }\n  }"
    )
    out = expand(tmp_path, body)
    value = EV.evaluate(out[0].body["setting"], out[0].scope)
    assert value[0]["name"] == "data" and len(value[0]["inner"]) == 10
    assert value[1]["inner"][1] == {"n": 1}


def test_dynamic_inside_static_block(tmp_path):
    body = (
        '  network {\n    name = "n"\n'
        '    dynamic "rule" {\n      for_each = var.names\n      content {\n'
        "        v = rule.value\n      }\n    }\n  }"
    )
    out = expand(tmp_path, body)
    assert EV.evaluate(out[0].body["network"], out[0].scope) == [
        {"name": "n", "rule": [{"v": "b"}, {"v": "a"}, {"v": "b"}]}
    ]


def test_dynamic_unknown_for_each(tmp_path):
    body = (
        '  dynamic "ingress" {\n    for_each = var.missing\n    content {\n      p = 1\n    }\n  }'
    )
    out = expand(tmp_path, body)
    assert isinstance(EV.evaluate(out[0].body["ingress"], out[0].scope), Unknown)
    body = '  dynamic "ingress" {\n    for_each = 5\n    content {\n      p = 1\n    }\n  }'
    assert isinstance(EV.evaluate(expand(tmp_path, body)[0].body["ingress"], SCOPE), Unknown)


def test_module_prefix_applied(tmp_path):
    assert addrs(tmp_path, "count = 1", prefix="module.app") == ["module.app.aws_instance.api[0]"]


def test_data_source_address(tmp_path):
    block = _block(tmp_path, "most_recent = true", kind='data "aws_ami" "ubuntu"')
    assert [i.address for i in expand_resource(block, SCOPE, EV, "module.m")] == [
        "module.m.data.aws_ami.ubuntu"
    ]


def test_instance_key_format():
    assert instance_key(None) == ""
    assert instance_key(2) == "[2]"
    assert instance_key('a"b') == '["a\\"b"]'
