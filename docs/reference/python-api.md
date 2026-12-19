# Python API reference

The stable entry points in the current version. Everything else under `stackweight` may
change between alpha releases.

## Parsing a Terraform stack

```python
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
```

### `ParseOptions`

| Field | Type | Default | Meaning |
|---|---|---|---|
| `var_files` | `list[Path]` | `[]` | Extra `.tfvars` or `.tfvars.json` files, applied in order after the auto files |
| `var_overrides` | `dict[str, JSONValue]` | `{}` | Variable values that win over every file |
| `workspace` | `str` | `"default"` | Value of `terraform.workspace` |
| `extra_vars` | `dict[str, JSONValue]` | `{}` | Ansible extra vars (used once the Ansible parser lands) |

Unknown fields are rejected.

### `TerraformParser().parse(root, options) -> ParsedStack`

- **Input:** `root` is the root module directory. Nothing outside it is read; `file()`,
  `templatefile()` and local module paths that leave it become unknowns.
- **Output:** a [`ParsedStack`](parsed-stack.md).
- **Errors:** the parser does not raise for problems inside the stack. Syntax errors,
  unreadable files, module cycles and reference cycles become `warnings`; values it cannot
  evaluate become `unknowns`.

## Safe ingestion

```python
from stackweight.ingest.archive import ArchiveLimits, ArchiveRejected, extract_archive
from stackweight.ingest.inventory import detect_stack
```

- `extract_archive(archive, dest, limits=ArchiveLimits())` extracts a zip into an empty
  `dest` and returns an `ExtractionResult` (`root`, `written`, `skipped`, `files_total`).
  It raises `ArchiveRejected` with `.reason` in `path_traversal`, `too_many_entries`,
  `too_large`, `ratio`, `encrypted` or `not_a_zip`, and leaves nothing behind.
- `ArchiveLimits` defaults: 20,000 entries, 1 GiB extracted, compression ratio 200.
- `detect_stack(root)` returns a `StackInventory` with `kind` (`terraform`, `ansible`,
  `mixed` or `empty`), `terraform_roots`, `ansible_roots` and `files_total`.

## YAML

```python
from stackweight.yamlsafe import load_yaml, load_yaml_all, YamlLoadError, YamlLimitExceeded
```

`load_yaml(text)` parses one document with alias, alias-expansion, depth and size limits.
Ansible Vault values load as `VaultValue` (an `Unknown`). Errors derive from `YamlLoadError`.

## Expressions

```python
from stackweight.expr import compile_expression, ExpressionError, ExprLimits
```

`compile_expression(source)` returns an `Expression` with `.references` (the dotted paths it
reads) and `.evaluate(activation)`, which returns a JSON value or an `Unknown` when any
referenced input is unknown. Errors raise `ExpressionError` with `.source` and `.message`.

## Units

```python
from stackweight.units import HOURS_PER_MONTH, parse_size, parse_ms, per_second, format_bytes
```

`HOURS_PER_MONTH` is 730. `parse_size("2KiB") == 2048`, `parse_size("2KB") == 2000`.
