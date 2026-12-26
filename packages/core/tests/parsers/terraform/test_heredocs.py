"""Heredocs and template files: indents, quotes inside ``${...}`` and what ``~`` strips."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

SCRIPT = r"""
provider "aws" { region = "eu-west-1" }
variable "m" { default = { a = "x" } }
locals {
  flushed = <<-EOF
      one "${var.m["a"]}" \d ${join(",", ["p", "q"])}
        two

      %{ if true ~}
      three
      %{ endif ~}
      $${kept}
    EOF
  plain = [<<A
 x
A
  , "s"]
  empty  = "${<<-A
  A
  }."
  inline = "%{ if true ~}\n  a%{ endif }"
  lines  = <<-EOF
    ${join("", [
      "a",
"b",
    ])}
      c
  EOF
  list = yamldecode(templatefile("${path.module}/list.tftpl", { xs = ["p", "q"] }))
}
resource "aws_ebs_volume" "v" {
  for_each = { for i in local.list.items : i.name => i }
  size     = each.value.size
}
resource "aws_sqs_queue" "q" {
  flushed = local.flushed
  plain   = local.plain
  empty   = local.empty
  inline  = local.inline
  lines   = local.lines
}
"""
TEMPLATE = """\
items:
%{ for x in xs ~}
  - name: ${x}
    size: 5
%{ endfor ~}
end: 1
"""


def test_heredocs(tmp_path):
    (tmp_path / "main.tf").write_text(SCRIPT)
    (tmp_path / "list.tftpl").write_text(TEMPLATE)
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    found = {r.address: {k: v.value for k, v in r.attributes.items()} for r in stack.resources}
    assert found == {
        'aws_ebs_volume.v["p"]': {"size": 5},
        'aws_ebs_volume.v["q"]': {"size": 5},
        "aws_sqs_queue.q": {
            "flushed": 'one "x" \\d p,q\n  two\n\nthree\n${kept}\n',
            "plain": [" x\n", "s"],
            "empty": ".",
            "inline": "a",
            "lines": "ab\n  c\n",
        },
    }
