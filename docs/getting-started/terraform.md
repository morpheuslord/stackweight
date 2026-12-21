# Parse a Terraform stack

The Terraform parser reads `.tf`, `.tf.json` and override files and evaluates the
configuration itself. It never runs `terraform`.

```python
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

options = ParseOptions(var_overrides={"environment": "prod"})
stack = TerraformParser().parse(Path("./infra"), options)

for resource in stack.resources:
    print(resource.address, resource.type, resource.placement.region.value)

for unknown in stack.unknowns:
    print(unknown.address, unknown.attribute, unknown.reason)
```

## What the parser supports

- Variables with Terraform's precedence: declared defaults, `terraform.tfvars`,
  `*.auto.tfvars` in lexical order, extra var files, then overrides.
- Locals, string templates, arithmetic, conditionals, `for` expressions, splats and a subset
  of the built-in functions.
- `count`, `for_each` and `dynamic` blocks, with Terraform's instance addresses.
- Local modules, and registry or git modules vendored under `.terraform/modules`.
- Provider regions, including aliases.

## Unknowns

When a value depends on something the code does not contain (a variable with no value, a
data source that needs a live lookup, a module whose source was not included), the
attribute is recorded as unknown with the reason. A `count` that cannot be evaluated gives a
single placeholder instance such as `aws_instance.api[*]` instead of zero resources.

A few data sources have values the catalog can state without a lookup, such as
`aws_region` (the provider's region) and the zone names of some regions. Those values, and
everything computed from them, are marked `assumed` with the reason. See
[data source assumptions](../reference/catalog.md#free-types-edges-and-data-source-assumptions).

## Output

`stack.to_canonical_json()` returns the `ParsedStack` as compact, sorted JSON. Its schema
is published with `stackweight schema export`.
