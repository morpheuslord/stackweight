# Security policy

## Supported versions

Stackweight is in alpha and has not had a release yet. Once releases start, security fixes
go into the latest release only.

| Version | Supported |
| --- | --- |
| `main` branch | Yes |
| Latest `0.x` release (once published) | Yes |
| Older releases | No |

## Reporting a vulnerability

Please do not report security problems in public issues, discussions or pull requests.

Report privately through GitHub private vulnerability reporting:
<https://github.com/morpheuslord/stackweight/security/advisories/new>
(or open the repository's **Security** tab and choose **Report a vulnerability**).
If you cannot use GitHub, email <morpheuslord@protonmail.com> with "Stackweight security" in
the subject.

Include:

- what you found and its impact
- the affected version or commit
- steps or a proof of concept to reproduce it
- whether you want to be credited, and under which name

## What to expect

- **Acknowledgement** within 7 days of your report.
- **Assessment** within 14 days: whether it is accepted as a vulnerability, its severity
  (CVSS), and a planned fix date.
- **Fix** for accepted vulnerabilities within 60 days, sooner for critical ones. If a fix
  takes longer, I tell you why and agree a new date with you.
- **Disclosure**: a GitHub security advisory is published with the release that fixes the
  issue, with a CVE where one applies, and credit to the reporter unless you ask to stay
  anonymous. The release notes in `CHANGELOG.md` reference the advisory.

If a report is declined, I explain why.

## Scope

In scope: the `stackweight` Python package and agent, the server, the web app, the
container images and the compose deployment in this repository.

These count as security bugs:

- code execution from an uploaded stack, a definition set or an agent payload
- archive extraction escaping its directory or bypassing the size limits
- authentication or session bypass, and access control checks that let a caller read or
  change objects outside their grants
- secrets or tokens written to logs or returned by the API
- denial of service from a small input (zip bombs, YAML alias bombs, regex backtracking)

Out of scope: findings that need a compromised host or administrator account, and reports
from automated scanners without a demonstrated impact.

## How the project keeps itself secure

The security design is in `docs/security-model.md`. CI runs Gitleaks, Semgrep, pip-audit,
`pnpm audit` and CodeQL on every push to `main` and on pull requests, fuzzes the parsers
and the archive extractor on every change to the core package, and runs OpenSSF Scorecard
on every push to `main` and weekly. Dependabot proposes dependency updates after a 7-day
cooldown.
