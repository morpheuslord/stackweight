# Security policy

## Supported versions

Stackweight is in alpha. Security fixes go into the latest release only.

| Version | Supported |
|---|---|
| Latest `0.x` release | Yes |
| Older releases | No |

## Reporting a vulnerability

Report vulnerabilities through GitHub private vulnerability reporting:
https://github.com/morpheuslord/stackweight/security/advisories/new
(or open the repository's **Security** tab and choose **Report a vulnerability**).
If you cannot use GitHub, email morpheuslord@protonmail.com.
Do not open a public issue for a security problem.

Include what you found, the affected version or commit, and steps to reproduce.
I acknowledge reports within 7 days and aim to ship a fix or a mitigation within 90 days.
When a fix is released, the advisory is published with credit to the reporter unless
you ask to stay anonymous.

## Scope

In scope: the `stackweight` Python package and agent, the server, the web app, the
container images and the compose deployment in this repository.

Treat these as security bugs:

- code execution from an uploaded stack, a definition set or an agent payload
- archive extraction escaping its directory or bypassing the size limits
- authentication or session bypass, and RBAC checks that let a caller read or change
  objects outside their grants
- secrets or tokens written to logs or returned by the API

The security design is described in `docs/security-model.md`.
