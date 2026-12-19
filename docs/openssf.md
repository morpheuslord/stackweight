# OpenSSF Best Practices

This page maps the OpenSSF Best Practices badge criteria at the **passing** level to where
this repository meets them. It is kept up to date with the project.

## Basics

| Criterion | Where it is met |
|---|---|
| Description of what the software does | `README.md`, documentation home page |
| How to obtain, give feedback and contribute | `README.md`, `CONTRIBUTING.md`, issue templates in `.github/ISSUE_TEMPLATE/` |
| Contribution requirements | `CONTRIBUTING.md` (coding rules, tests, commit format), pull request template |
| FLOSS licence, in a standard location | Apache-2.0 in `LICENSE`; `THIRD_PARTY_NOTICES.md` |
| Basic documentation and interface documentation | Documentation site (`docs/`, built by `.github/workflows/pages.yml`); docstrings on public APIs; `ParsedStack` JSON Schema |
| Project sites use HTTPS | github.com and github.io |
| Discussion mechanism | GitHub issues and pull requests (searchable, URL-addressable) |
| Documentation in English | All documentation |
| Maintained | Active commits on `main`; `GOVERNANCE.md` |

## Change control

| Criterion | Where it is met |
|---|---|
| Public version-controlled repository with history | github.com/morpheuslord/stackweight (git) |
| Interim versions, not only releases | Every change is committed to `main` |
| Unique version numbers, semantic versioning | `packages/core/src/stackweight/version.py`; SemVer per `docs/RELEASING.md` |
| Releases tagged | Signed `vX.Y.Z` tags per `docs/RELEASING.md` |
| Release notes, including fixed vulnerabilities | `CHANGELOG.md` (Keep a Changelog); release workflow; `SECURITY.md` disclosure section |

## Reporting

| Criterion | Where it is met |
|---|---|
| Bug report process and tracker | GitHub issues with the bug report template |
| Responses to bug reports and enhancement requests | Maintainer triage; `GOVERNANCE.md` |
| Publicly archived reports | GitHub issues |
| Vulnerability report process, private reporting | `SECURITY.md` (GitHub private vulnerability reporting, email fallback); issue template config links it |
| Initial response to vulnerability reports within 14 days | `SECURITY.md` commits to 7 days |

## Quality

| Criterion | Where it is met |
|---|---|
| Working build system using common FLOSS tools | uv and hatchling for Python, pnpm and Next.js for the web app |
| Automated test suite, documented how to run | pytest, Vitest; `CONTRIBUTING.md` "Development setup" |
| Tests cover most of the code | Coverage floor 90 percent for `packages/core`, enforced in CI |
| Continuous integration | `.github/workflows/ci.yml` on every push and pull request |
| Policy that new functionality gets tests | `CONTRIBUTING.md` "Tests"; pull request template checklist |
| Evidence tests are added | Test-first commit history; tests next to every module |
| Compiler and linter warnings enabled and fixed | ruff (strict rule set), mypy `--strict`, ESLint strict type-checked, TypeScript `strict`; CI fails on warnings |

## Security

| Criterion | Where it is met |
|---|---|
| Secure design knowledge | `docs/security-model.md` |
| Common errors avoided | Safe extraction, safe YAML, sandboxed expressions, input limits (`docs/security-model.md`) |
| Cryptography | Only published algorithms from maintained libraries (planned server: Argon2id, Fernet through `cryptography`, `secrets` for tokens); no home-made cryptography |
| Delivery protected against MITM | GitHub over HTTPS; PyPI Trusted Publishing; signed commits and tags |
| Vulnerabilities fixed within 60 days | `SECURITY.md` "What to expect" |
| No leaked credentials | Gitleaks in pre-commit and CI; `.gitignore` excludes env files and keys |

## Analysis

| Criterion | Where it is met |
|---|---|
| Static analysis before release, looking for vulnerabilities | CodeQL (`codeql.yml`), Semgrep with `p/python` and `p/owasp-top-ten`, ruff security rules (`S`), mypy |
| Static analysis findings fixed | CI fails on findings; alerts are fixed on `main` |
| Dynamic analysis | Hypothesis property-based and fuzz tests on the archive extractor, YAML loader, expression engine and units |
| Dependency vulnerability scanning | pip-audit and `pnpm audit` in CI; Dependabot with a 7-day cooldown |
| Supply chain posture | OpenSSF Scorecard (`scorecard.yml`); actions pinned by commit SHA |
