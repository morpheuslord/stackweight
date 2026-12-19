import io
import os
import zipfile
from pathlib import Path

import pytest

from stackweight.ingest.archive import extract_archive
from stackweight.ingest.inventory import StackInventory, detect_stack

PLAYBOOK = "- hosts: web\n  tasks:\n    - name: ping\n      ansible.builtin.ping:\n"


def tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def paths(*items: str) -> list[Path]:
    return [Path(p) for p in items]


def test_detects_terraform_root(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {"main.tf": 'resource "aws_instance" "a" {}\n'}))
    assert inv == StackInventory(
        kind="terraform", terraform_roots=paths("."), ansible_roots=[], files_total=1
    )


def test_tf_json_root(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {"infra/main.tf.json": "{}"}))
    assert inv.terraform_roots == paths("infra")


def test_excludes_local_module_dirs_from_roots(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "envs/prod/main.tf": 'module "net" {\n  source = "../../modules/net"\n}\n',
            "envs/dev/main.tf": 'module "net" {\n  source   =   "../../modules/net/"\n}\n',
            "modules/net/main.tf": 'module "sub" { source = "./subnets" }\n',
            "modules/net/subnets/main.tf": 'resource "aws_subnet" "s" {}\n',
            "modules/unused/main.tf": "",
        },
    )
    inv = detect_stack(tmp_path)
    assert inv.terraform_roots == paths("envs/dev", "envs/prod", "modules/unused")
    assert inv.kind == "terraform"


def test_module_source_in_tf_json(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "main.tf.json": '{"module": {"db": {"source": "./db"}}}',
            "db/main.tf": "",
        },
    )
    assert detect_stack(tmp_path).terraform_roots == paths(".")


def test_backslash_module_source(tmp_path: Path) -> None:
    tree(tmp_path, {"main.tf": 'module "db" { source = ".\\\\db" }\n', "db/main.tf": ""})
    assert detect_stack(tmp_path).terraform_roots == paths(".")


def test_remote_and_escaping_sources_are_ignored(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "app/main.tf": (
                'module "a" { source = "terraform-aws-modules/vpc/aws" }\n'
                'module "b" { source = "git::https://example.com/x.git" }\n'
                'module "c" { source = "../../outside" }\n'
                'module "d" { source = "./missing" }\n'
                'module "e" { source = "." }\n'
            ),
            "other/main.tf": "",
        },
    )
    assert detect_stack(tmp_path).terraform_roots == paths("app", "other")


def test_source_like_attributes_are_not_module_calls(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "main.tf": 'data "archive_file" "z" { source_dir = "./lambda" }\n',
            "lambda/main.tf": "",
        },
    )
    assert detect_stack(tmp_path).terraform_roots == paths(".", "lambda")


def test_module_cycle_keeps_both_dirs(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "a/main.tf": 'module "b" { source = "../b" }\n',
            "b/main.tf": 'module "a" { source = "../a" }\n',
        },
    )
    assert detect_stack(tmp_path).terraform_roots == paths("a", "b")


def test_downloaded_modules_are_not_roots(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "main.tf": 'module "vpc" { source = "terraform-aws-modules/vpc/aws" }\n',
            ".terraform/modules/modules.json": "{}",
            ".terraform/modules/vpc/main.tf": "",
        },
    )
    inv = detect_stack(tmp_path)
    assert inv.terraform_roots == paths(".")
    assert inv.files_total == 3


def test_tfvars_alone_is_not_a_root(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {"prod.tfvars": 'a = "b"\n'}))
    assert inv.kind == "empty"
    assert inv.files_total == 1


def test_detects_ansible_playbook(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "deploy/site.yml": PLAYBOOK,
            "deploy/roles/web/tasks/main.yml": "- name: x\n  ansible.builtin.ping:\n",
            "deploy/group_vars/all.yml": "size: t3.micro\n",
        },
    )
    inv = detect_stack(tmp_path)
    assert inv == StackInventory(
        kind="ansible", terraform_roots=[], ansible_roots=paths("deploy"), files_total=3
    )


def test_ansible_cfg_marks_root(tmp_path: Path) -> None:
    tree(tmp_path, {"ops/ansible.cfg": "[defaults]\n", "ops/playbooks/site.yaml": PLAYBOOK})
    assert detect_stack(tmp_path).ansible_roots == paths("ops")


def test_import_only_playbook(tmp_path: Path) -> None:
    doc = "- import_playbook: web.yml\n- ansible.builtin.import_playbook: db.yml\n"
    assert detect_stack(tree(tmp_path, {"site.yml": doc})).ansible_roots == paths(".")


def test_separate_ansible_projects_stay_separate(tmp_path: Path) -> None:
    tree(tmp_path, {"one/site.yml": PLAYBOOK, "two/site.yml": PLAYBOOK})
    assert detect_stack(tmp_path).ansible_roots == paths("one", "two")


@pytest.mark.parametrize(
    "text",
    [
        "hosts: all\n",  # a mapping, not a list
        "[]\n",
        "- hosts: all\n- just a string\n",
        "- name: task\n  ansible.builtin.ping:\n",
        "- hosts: all\n- name: missing hosts\n",
        "key: [unclosed\n",
        "a: !Ref Bucket\n",
        "$ANSIBLE_VAULT;1.1;AES256\n616263\n",
        "a: &a [1, *a]\n",
        "\xff\xfe",
    ],
)
def test_files_that_are_not_playbooks(tmp_path: Path, text: str) -> None:
    inv = detect_stack(tree(tmp_path, {"vars.yml": text}))
    assert inv.ansible_roots == []
    assert inv.kind == "empty"


def test_non_utf8_yaml_is_not_a_playbook(tmp_path: Path) -> None:
    (tmp_path / "x.yml").write_bytes(b"- hosts: \xff\n")
    assert detect_stack(tmp_path).kind == "empty"


def test_oversized_yaml_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("stackweight.ingest.inventory.MAX_YAML_BYTES", 10)
    assert detect_stack(tree(tmp_path, {"site.yml": PLAYBOOK})).kind == "empty"


def test_detects_mixed(tmp_path: Path) -> None:
    tree(tmp_path, {"terraform/main.tf": "", "ansible/site.yml": PLAYBOOK, "README.md": "x"})
    assert detect_stack(tmp_path) == StackInventory(
        kind="mixed",
        terraform_roots=paths("terraform"),
        ansible_roots=paths("ansible"),
        files_total=3,
    )


def test_same_directory_can_be_both(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {"main.tf": "", "site.yml": PLAYBOOK}))
    assert (inv.kind, inv.terraform_roots, inv.ansible_roots) == ("mixed", paths("."), paths("."))


def test_empty_archive_is_empty_kind(tmp_path: Path) -> None:
    assert detect_stack(tmp_path) == StackInventory(
        kind="empty", terraform_roots=[], ansible_roots=[], files_total=0
    )


def test_unrelated_files_are_counted_only(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {"README.md": "x", "docs/a.json": "{}", "ci.yaml": "a: 1"}))
    assert (inv.kind, inv.files_total) == ("empty", 3)


def test_vcs_directories_are_skipped(tmp_path: Path) -> None:
    inv = detect_stack(tree(tmp_path, {".git/config": "", ".git/x/main.tf": "", "main.tf": ""}))
    assert (inv.terraform_roots, inv.files_total) == (paths("."), 1)


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlink support")
def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    outside = tree(tmp_path / "outside", {"main.tf": "", "site.yml": PLAYBOOK})
    root = tree(tmp_path / "root", {"real/main.tf": ""})
    (root / "linked-dir").symlink_to(outside, target_is_directory=True)
    (root / "real/linked.tf").symlink_to(outside / "main.tf")
    (root / "site.yml").symlink_to(outside / "site.yml")
    inv = detect_stack(root)
    assert inv == StackInventory(
        kind="terraform", terraform_roots=paths("real"), ansible_roots=[], files_total=1
    )


def test_root_must_be_a_directory(tmp_path: Path) -> None:
    (tmp_path / "f").write_text("x")
    with pytest.raises(NotADirectoryError):
        detect_stack(tmp_path / "f")


def test_detects_stack_in_extracted_upload(tmp_path: Path) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("repo/infra/main.tf", 'module "n" { source = "./modules/net" }\n')
        zf.writestr("repo/infra/modules/net/main.tf", "")
        zf.writestr("repo/ops/site.yml", PLAYBOOK)
        zf.writestr("repo/ops/inventory/hosts", "[web]\nweb1\n")
        zf.writestr("repo/build.sh", "echo hi\n")
    archive = tmp_path / "upload.zip"
    archive.write_bytes(buf.getvalue())
    result = extract_archive(archive, tmp_path / "out")
    inv = detect_stack(result.root)
    assert inv == StackInventory(
        kind="mixed",
        terraform_roots=paths("repo/infra"),
        ansible_roots=paths("repo/ops"),
        files_total=4,
    )
    assert result.files_total == 5
