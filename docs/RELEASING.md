# Releasing Stackweight

Releases are cut by the maintainer by pushing a signed tag. The release workflow
(`.github/workflows/release.yml`) does everything else. No API tokens are stored anywhere:
PyPI uploads use Trusted Publishing.

## One-time setup (maintainer only)

1. On pypi.org, add a pending trusted publisher for the project `stackweight`:
   - owner `morpheuslord`, repository `stackweight`
   - workflow `release.yml`
   - environment `pypi`
2. In the GitHub repository settings, create the environment `pypi` and add yourself as a
   required reviewer, so every PyPI upload waits for your approval.
3. Cut the first release (below) with version `0.0.1a1`. The first upload is what claims the
   name on PyPI; the pending publisher alone does not.
4. After that first release, open the `stackweight-server` and `stackweight-web` packages
   under the account's Packages tab on GitHub and set their visibility to public. GHCR
   creates new packages as private.

## Dependency licences

Every runtime dependency must allow distribution with an Apache-2.0 project. CI checks this on
each push, and the same checks can be run by hand before a release:

```sh
# Python (core and server), from the repository root
uv export --all-packages --no-dev --no-emit-workspace --no-hashes \
  --format requirements-txt > requirements-runtime.txt
uv run --no-sync python -I tools/ci/check_licenses.py requirements-runtime.txt

# Web app production dependencies
cd apps/web
pnpm licenses list --prod --json | node ../../tools/ci/check-web-licenses.mjs
```

Both scripts allow permissive licences and a short list of reviewed weak copyleft packages
(LGPL, MPL, EPL), which `THIRD_PARTY_NOTICES.md` lists with how each one is used. When a check
fails, read the new package's licence, and either replace the package or add it to the
script's list and to the notices.

## Cutting a release

1. Set the version in `packages/core/src/stackweight/version.py`, rename the
   `## [Unreleased]` heading in `CHANGELOG.md` to `## [X.Y.Z] - YYYY-MM-DD` (list any fixed
   vulnerabilities with their advisory or CVE id under `### Security`), add a fresh
   `## [Unreleased]` heading above it, and commit both to `main`.
2. Wait for CI on that commit to pass.
3. Create and push a signed tag that matches the version:

   ```sh
   git tag -s v0.0.1a1 -m "v0.0.1a1"
   git push origin v0.0.1a1
   ```

4. Approve the `pypi` environment deployment when the workflow asks.
5. Check the result: `pip install stackweight==0.0.1a1 && stackweight --version`.

The workflow verifies the tag and the changelog section, runs the tests, builds the wheel and
sdist, writes `SHA256SUMS`, creates a Sigstore build provenance attestation, builds the
server and web images for amd64 and arm64 with SBOM and provenance attestations, pushes them
to `ghcr.io/morpheuslord/stackweight-server` and `ghcr.io/morpheuslord/stackweight-web`
(tagged with the version, plus `latest` for releases that are not pre-releases) and signs
them with cosign keyless, publishes a
GitHub release with the changelog section as its notes, and then publishes to PyPI with
PEP 740 attestations. How users verify each artifact is in `docs/verifying-releases.md`.

The workflow stops at the first failing job. A tag that does not match the package version
fails the `verify` job before anything is built.
