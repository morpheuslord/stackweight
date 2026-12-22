# OpenSSF Best Practices

Stackweight holds the OpenSSF Best Practices **passing** badge:
[project 18398](https://www.bestpractices.dev/projects/18398).

This page records, criterion by criterion, how the repository meets each passing criterion.
It is updated when the evidence changes. "No release yet" notes apply until the first
tagged release. Last checked against the repository on 2026-12-21; the criteria that are
not fully met yet are listed under [Open items](#open-items).

## Basics

| Criterion | Status | Evidence |
|---|---|---|
| `description_good` | Met | `README.md`; documentation home page |
| `interact` | Met | `README.md` (install, issues, contributing); `CONTRIBUTING.md`; issue templates |
| `contribution` | Met | `CONTRIBUTING.md` (pull requests, review, CI) |
| `contribution_requirements` | Met | `CONTRIBUTING.md` "Rules for every change"; pull request template |
| `floss_license`, `floss_license_osi` | Met | Apache-2.0 |
| `license_location` | Met | `LICENSE` at the repository root |
| `documentation_basics` | Met | Documentation site: install, Terraform parsing, cost estimates, the scan agent, the web app, Docker Compose deployment, load definitions, access control, architecture and security model |
| `documentation_interface` | Met | Reference pages: command line, Python API, HTTP API (with the checked-in OpenAPI document), server configuration, catalog format, ParsedStack format with the JSON Schema |
| `sites_https` | Met | github.com, github.io and PyPI over HTTPS only |
| `discussion` | Met | GitHub issues and pull requests |
| `english` | Met | All documentation and issue templates are in English |
| `maintained` | Met | Active commits on `main`; `GOVERNANCE.md` |

## Change control

| Criterion | Status | Evidence |
|---|---|---|
| `repo_public`, `repo_track`, `repo_distributed` | Met | Public git repository on GitHub |
| `repo_interim` | Met | Every change lands on `main` between releases |
| `version_unique` | Met | Single version in `packages/core/src/stackweight/version.py`; the release workflow refuses a tag that does not match it |
| `version_semver` | Met | Semantic Versioning (`docs/RELEASING.md`) |
| `version_tags` | Not met yet (no release) | Releases will be signed `vX.Y.Z` tags (`docs/RELEASING.md`); the release workflow runs only on such tags. No tag exists yet |
| `release_notes` | Met | `CHANGELOG.md` (Keep a Changelog, human written); the release workflow refuses to release without a changelog section and uses it as the GitHub release notes |
| `release_notes_vulns` | N/A until a vulnerability is fixed | `docs/RELEASING.md` requires fixed vulnerabilities with their advisory or CVE id under "Security" |

## Reporting

| Criterion | Status | Evidence |
|---|---|---|
| `report_process` | Met | https://github.com/morpheuslord/stackweight/issues with the bug report form |
| `report_tracker` | Met | GitHub issues |
| `report_responses`, `enhancement_responses` | Met | No bug reports or enhancement requests have been filed yet; the maintainer triages new ones (`GOVERNANCE.md`) |
| `report_archive` | Met | https://github.com/morpheuslord/stackweight/issues?q=is%3Aissue |
| `vulnerability_report_process` | Met | `SECURITY.md` |
| `vulnerability_report_private` | Met | GitHub private vulnerability reporting, email fallback (`SECURITY.md`) |
| `vulnerability_report_response` | Met | `SECURITY.md` commits to acknowledgement within 7 days |

## Quality

| Criterion | Status | Evidence |
|---|---|---|
| `build`, `build_common_tools`, `build_floss_tools` | Met | `uv build` (hatchling) for Python, `pnpm build` (Next.js) for the web app; all FLOSS |
| `test`, `test_invocation` | Met | `uv run pytest` (core and server), `pnpm test` (Vitest); documented in `CONTRIBUTING.md` |
| `test_most` | Met | Line coverage floors enforced in CI: 90 percent for the core package, 85 percent for the server |
| `test_continuous_integration` | Met | `.github/workflows/ci.yml` on every push and pull request |
| `test_policy`, `tests_documented_added` | Met | `CONTRIBUTING.md` "Tests" (test first); pull request template checklist |
| `tests_are_added` | Met | Every feature commit adds tests beside the code (see the git history) |
| `warnings`, `warnings_fixed`, `warnings_strict` | Met | ruff with a wide rule set (including the `S` security rules), mypy `--strict`, TypeScript `strict`, ESLint strict type-checked with `--max-warnings 0`, and `mkdocs build --strict` for the docs; CI fails on any finding from these |

## Security

| Criterion | Status | Evidence |
|---|---|---|
| `know_secure_design`, `know_common_errors` | Met | The maintainer is a security engineer (CEH, CND); `docs/security-model.md` lists the threats and controls |
| `crypto_published`, `crypto_call`, `crypto_floss`, `crypto_keylength`, `crypto_working`, `crypto_weaknesses`, `crypto_pfs`, `crypto_password_storage`, `crypto_random` | Met | The core package uses no cryptography for security. The server on `main` calls only published algorithms in maintained FLOSS libraries and implements none itself: Argon2id (`argon2-cffi`, 64 MiB, 3 iterations, 4 lanes) for passwords, Fernet (`cryptography`, through `MultiFernet` so keys can be rotated) for TOTP secrets at rest, SHA-256 for stored token and agent key hashes with constant-time comparison, `secrets` for 256-bit tokens, PKCE S256 for single sign-on, and RS, PS or ES signatures (`joserfc`) for OpenID Connect ID tokens. No algorithm is hard-wired into stored data without a version: Argon2 hashes carry their parameters and are rehashed when they change. TLS, and so forward secrecy, comes from the reverse proxy in front of the server; the Docker Compose stack in `deploy/compose` ships Caddy for this (`tls` profile), and `docs/deploy/reverse-proxy.md` covers other proxies |
| `delivery_mitm` | Met | Source, docs and packages are delivered only over HTTPS; commits and tags are signed |
| `delivery_unsigned` | Met | No hash is fetched over HTTP anywhere. CI tools are installed from hash-pinned requirement files (`tools/ci/`) with `--require-hashes`; the Gitleaks image is pinned by digest; actions are pinned by commit SHA. Container base images and the third-party images in the Compose stack (PostgreSQL, Redis, Caddy) are pinned by digest. Releases ship `SHA256SUMS` only next to Sigstore signature bundles, build provenance and PyPI attestations, and images are signed with cosign (`docs/verifying-releases.md`) |
| `vulnerabilities_fixed_60_days`, `vulnerabilities_critical_fixed` | Met | No open vulnerabilities: on 2026-12-21 pip-audit (every Python package in `uv.lock`, all groups) and `pnpm audit --prod` reported no known vulnerabilities. `SECURITY.md` commits to fixes within 60 days; pip-audit, `pnpm audit` and Dependabot run continuously, and CI checks every runtime dependency's licence (`THIRD_PARTY_NOTICES.md`) |
| `no_leaked_credentials` | Met | Gitleaks in pre-commit and CI over the full history (findings in `.gitleaksignore` are reviewed test tokens); `.gitignore` excludes env files and keys |

## Analysis

| Criterion | Status | Evidence |
|---|---|---|
| `static_analysis`, `static_analysis_common_vulnerabilities` | Met | CodeQL (`codeql.yml`), Semgrep with `p/python` and `p/owasp-top-ten`, ruff security rules (`S`), mypy `--strict`, and Codacy (Bandit, Pylint, ESLint, Lizard, markdownlint) in `codacy.yml` |
| `static_analysis_fixed` | Met | Findings are fixed on `main` (for example the CodeQL regular expression alert) |
| `static_analysis_often` | Met | On every push to `main`, every pull request, and weekly |
| `dynamic_analysis` | Met | Coverage-guided Atheris fuzzing of the archive extractor, YAML loader, expression engine, Terraform parser and Ansible parser (`fuzz/`, `.github/workflows/fuzz.yml`: every change to the core and weekly), plus Hypothesis property-based tests |
| `dynamic_analysis_unsafe` | N/A | The project's code is Python and TypeScript |
| `dynamic_analysis_enable_assertions` | Met | Tests run with Python assertions enabled and Hypothesis health checks on |
| `dynamic_analysis_fixed` | Met | Fuzz findings are fixed before commit (for example the extractor's header-offset errors) |

## Open items

What is not fully met today, and what meets it:

| Criterion | What is missing | What meets it |
|---|---|---|
| `version_tags` | No release has been tagged | Push the first signed tag (`v1.0.0.dev1` or later) as described in `docs/RELEASING.md` |
| `release_notes` | Met in form (`CHANGELOG.md` is human written and the release workflow publishes its section), but no release has shipped with notes yet | The first tagged release |

Every other passing criterion is met by the repository as it is.
