# Security model

Stackweight reads infrastructure code that may come from anyone who can upload to it, so it
treats every input as hostile. This page describes the controls that exist today and the
ones planned for the server.

## In place today

- **No execution.** The Terraform parser evaluates HCL itself and never runs `terraform`.
  The Ansible parser reads playbooks and never runs `ansible` or any module. User regular
  expressions in stacks run with a time limit. Instance counts, loop lengths, string widths
  and set products are capped.
- **Sandboxed Ansible templates.** Jinja templates render in Jinja's immutable sandbox.
  Lookups (`lookup`, `query`) are never evaluated, so templates cannot read files, the
  environment or the network. Includes, imports, macros and nested loops are refused;
  repetition, concatenation, string methods and filters are size-checked; each render has a
  time budget. A refused template becomes an unknown starting `template blocked`. Files
  outside the stack, including imports and includes that point there, are not read.
- **Safe archive extraction.** Absolute paths, `..` segments, drive letters and paths that
  resolve outside the extraction root are refused. Symlinks and special files are skipped.
  Entry count, streamed size (counted from real bytes, not headers) and per-entry
  compression ratio are limited. Encrypted entries and corrupt archives are refused. Nested
  archives are recorded, not extracted. A refused archive leaves nothing behind.
- **Safe YAML.** Aliases, alias expansion, nesting and document size are limited, and
  Python object tags are refused. Ansible Vault values become unknowns and their ciphertext
  is not kept.
- **Sandboxed expressions.** CEL expressions have limits on source length, nesting and
  evaluation cost, and only an allow-listed set of functions with no I/O.
- **Fuzzing.** Atheris fuzz targets exercise the extractor, YAML loader, expression engine,
  Terraform parser and Ansible parser on every core change and weekly.
- **Supply chain.** CI pins every action by commit SHA and runs Gitleaks, Semgrep,
  pip-audit, CodeQL and OpenSSF Scorecard. New dependency versions wait 7 days before they
  are used. Commits are signed.

## Planned for the server

- Argon2id password hashing, sessions in Redis with only token hashes stored, CSRF
  protection, TOTP and OpenID Connect.
- Role-based access control checked in the service layer, returning 404 for objects the
  caller cannot read.
- Parse workers with no internet access, a read-only root filesystem, memory and time
  limits.
- Strict validation and size limits on agent payloads, and an audit log of privileged
  actions.

To report a vulnerability, see the [security policy](project/security.md).
