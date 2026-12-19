import json
from datetime import UTC, datetime
from pathlib import Path

from stackweight.models.values import Origin, Unknown
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.expand import expand_resource
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.loader import BlockKind, load_module
from stackweight.parsers.terraform.modules import ModuleResolver, module_key
from stackweight.parsers.terraform.scope import Scope

EV = TerraformEvaluator(default_registry(Path("/x"), datetime(2026, 1, 1, tzinfo=UTC)))


def _manifest(root: Path, modules: list[dict[str, str]]) -> None:
    target = root / ".terraform" / "modules"
    target.mkdir(parents=True, exist_ok=True)
    (target / "modules.json").write_text(json.dumps({"Modules": modules}))


def test_local_module_resolved(tmp_path):
    (tmp_path / "modules" / "net").mkdir(parents=True)
    resolver = ModuleResolver(tmp_path)
    assert (
        resolver.resolve("./modules/net", tmp_path, "net") == (tmp_path / "modules/net").resolve()
    )
    inner = tmp_path / "modules" / "net"
    (tmp_path / "modules" / "common").mkdir()
    assert (
        resolver.resolve("../common", inner, "net.common")
        == (tmp_path / "modules/common").resolve()
    )


def test_local_module_escaping_root_rejected(tmp_path):
    root = tmp_path / "stack"
    root.mkdir()
    (tmp_path / "outside").mkdir()
    out = ModuleResolver(root).resolve("../outside", root, "x")
    assert out == Unknown.of("module source outside stack: ../outside")


def test_local_module_missing_is_unknown(tmp_path):
    out = ModuleResolver(tmp_path).resolve("./nope", tmp_path, "x")
    assert out == Unknown.of("module source not included: ./nope")


def test_registry_module_from_modules_json(tmp_path):
    (tmp_path / ".terraform/modules/vpc").mkdir(parents=True)
    _manifest(
        tmp_path,
        [
            {"Key": "", "Source": "", "Dir": "."},
            {
                "Key": "vpc",
                "Source": "registry.terraform.io/terraform-aws-modules/vpc/aws",
                "Version": "5.0.0",
                "Dir": ".terraform/modules/vpc",
            },
        ],
    )
    resolver = ModuleResolver(tmp_path)
    out = resolver.resolve("terraform-aws-modules/vpc/aws", tmp_path, "vpc")
    assert out == (tmp_path / ".terraform/modules/vpc").resolve()


def test_registry_module_missing_is_unknown(tmp_path):
    out = ModuleResolver(tmp_path).resolve("git::https://example.com/m.git", tmp_path, "m")
    assert out == Unknown.of("module source not included: git::https://example.com/m.git")


def test_manifest_dir_outside_root_rejected(tmp_path):
    root = tmp_path / "stack"
    root.mkdir()
    (tmp_path / "evil").mkdir()
    _manifest(root, [{"Key": "m", "Source": "x/y/z", "Dir": "../evil"}])
    assert ModuleResolver(root).resolve("x/y/z", root, "m") == Unknown.of(
        "module source outside stack: x/y/z"
    )


def test_bad_manifest_ignored(tmp_path):
    (tmp_path / ".terraform/modules").mkdir(parents=True)
    (tmp_path / ".terraform/modules/modules.json").write_text("{nope")
    assert isinstance(ModuleResolver(tmp_path).resolve("a/b/c", tmp_path, "a"), Unknown)
    (tmp_path / ".terraform/modules/modules.json").write_text('{"Modules": [1, {"Key": 2}]}')
    assert isinstance(ModuleResolver(tmp_path).resolve("a/b/c", tmp_path, "a"), Unknown)


def test_module_cycle_warns(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    resolver = ModuleResolver(tmp_path)
    origin = Origin(file="b/main.tf", line=1)
    warning = resolver.check_cycle(a, [tmp_path, a, b], origin)
    assert warning is not None and warning.code == "module_cycle"
    assert "a" in warning.message and warning.origin == origin
    assert resolver.check_cycle(b, [tmp_path, a], origin) is None


def test_module_key():
    assert module_key([]) == ""
    assert module_key(["app", "db"]) == "app.db"


def test_module_count_and_for_each_prefix_addresses(tmp_path):
    (tmp_path / "main.tf").write_text(
        'module "app" {\n  source = "./app"\n  count = 2\n}\n'
        'module "env" {\n  source = "./app"\n  for_each = toset(["dev"])\n}\n'
    )
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.tf").write_text('resource "aws_instance" "x" {\n  count = 1\n}\n')
    root = load_module(tmp_path, tmp_path)
    child = load_module(tmp_path / "app", tmp_path)
    resource = next(b for b in child.blocks if b.kind is BlockKind.RESOURCE)
    addresses = []
    for call in root.blocks:
        for module_instance in expand_resource(call, Scope(), EV, ""):
            for inst in expand_resource(resource, Scope(), EV, module_instance.address):
                addresses.append(inst.address)
    assert addresses == [
        "module.app[0].aws_instance.x[0]",
        "module.app[1].aws_instance.x[0]",
        'module.env["dev"].aws_instance.x[0]',
    ]
