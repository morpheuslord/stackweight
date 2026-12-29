# Security policy

This repository holds one file that matters, `Formula/stackweight.rb`. It installs the newest release of
[Stackweight](https://github.com/morpheuslord/stackweight), so only that release gets security fixes.

## Reporting a vulnerability

Please do not report security problems in public issues or pull requests, here or there.

Report them privately to Stackweight, also when the problem is in this tap or its workflow:
<https://github.com/morpheuslord/stackweight/security/advisories/new>. Stackweight's
[security policy](https://github.com/morpheuslord/stackweight/blob/main/SECURITY.md) says what to include, how
soon you get an answer and where to write if you cannot use GitHub.

## What to check before you trust the formula

The formula is written by Stackweight's release workflow and carries a build provenance attestation. This checks
the one that Homebrew has on your Mac:

```sh
gh attestation verify "$(brew --repository morpheuslord/stackweight-tap)/Formula/stackweight.rb" \
  --repo morpheuslord/stackweight
```
