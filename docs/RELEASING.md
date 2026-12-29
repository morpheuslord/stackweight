# Releasing Stackweight

Releases are cut by the maintainer by pushing a tag. The release workflow
(`.github/workflows/release.yml`) does everything else. No API tokens are stored anywhere:
PyPI uploads use Trusted Publishing.

## One-time setup (maintainer only)

1. On pypi.org, add a pending trusted publisher for the project `stackweight`:
   - owner `morpheuslord`, repository `stackweight`
   - workflow `release.yml`
   - environment `pypi`
2. In the GitHub repository settings, create the environment `pypi` and add yourself as a
   required reviewer, so every PyPI upload waits for your approval.
3. Cut the first release (below) with version `1.0.0.dev1`. The first upload is what claims the
   name on PyPI; the pending publisher alone does not.
4. After that first release, open the `stackweight-server` and `stackweight-web` packages
   under the account's Packages tab on GitHub and set their visibility to public. GHCR
   creates new packages as private. `stackweight-scanner` is new with 1.1.0 and needs the same after the first release
   that has it, its test release included: until then nobody can start the profile `security-scan`.

### The Homebrew tap

`brew install morpheuslord/stackweight-tap/stackweight` reads the public repository
`morpheuslord/homebrew-stackweight-tap`. Homebrew leaves the `homebrew-` out of the name. Everything in the repository is in
`packaging/homebrew/tap`, apart from the formula, which the tap takes from each release by itself. Make it once, from the
folder that holds your clone of this repository:

```sh
gh repo create morpheuslord/homebrew-stackweight-tap --public --clone \
  --description "Homebrew tap of Stackweight"
cp -R stackweight/packaging/homebrew/tap/. homebrew-stackweight-tap/
cd homebrew-stackweight-tap
git add --all
git commit -S -m "feat: add the tap"
git push -u origin HEAD
gh workflow run update.yml
```

The tap needs no secret. Its workflow **Update the formula** looks for a release every six hours, checks the
build provenance of the release's `stackweight.rb`, installs it on an Apple silicon and an Intel Mac, and commits
it. GitHub stops scheduled workflows in a public repository after 60 days without a commit. Starting it by hand after a
release (below) works then too, and **Enable workflow** on its page turns the schedule on again.

A branch rule on the tap may block force pushes and deletions. It must not ask for pull requests or status checks,
because the workflow commits the formula to `main`. Change the tap's files in `packaging/homebrew/tap` and copy them over.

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
   vulnerabilities with their advisory or CVE id under `### Security`) and add a fresh
   `## [Unreleased]` heading above it. Four more places hold the version:

   - the image tag in `deploy/komodo/compose.yaml` (three times) and `deploy/komodo/.env.example`;
   - the OpenAPI document. Write it again, or the `contracts` job stops the release:
     `uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json`;
   - the commands in `docs/verifying-releases.md` and `docs/index.md`;
   - the line in `ci/gitlab.yml` that installs it. A test compares it.

   For a pre-release, leave the Komodo files and the commands in the docs on the last full release, so that nobody
   gets a test build by copying them.

   Commit everything to `main`.
2. Wait for CI on that commit to pass. Start the workflow **Test matrices** on it too, and wait
   for it: it runs every named combination, most of which also run with each build.
3. Create and push a signed tag that matches the version. The tag and the version are
   compared as PEP 440 versions, so `v1.0.0-dev-1` and `v1.0.0.dev1` both match
   `1.0.0.dev1`; using the version exactly as written in `version.py` keeps every name the
   same. Releases with `a`, `b`, `rc` or `dev` in the version are published as pre-releases
   and do not move the `latest` image tag.

   ```sh
   git tag -s vX.Y.Z -m "vX.Y.Z"
   git push origin vX.Y.Z
   ```

   Creating the release in the GitHub UI works too, but the tag it makes has no signature of its own.
   The commit under it is signed either way, and that is what users check.

4. Approve the `pypi` environment deployment when the workflow asks.
5. Check the result: `pip install stackweight==X.Y.Z && stackweight --version`. The images are there when
   `docker buildx imagetools inspect ghcr.io/morpheuslord/stackweight-server:X.Y.Z` lists `linux/amd64`
   and `linux/arm64`; do the same for `stackweight-web` and
   `stackweight-scanner`.
6. Bring the release to Homebrew now, or leave it to the tap, which looks every six hours:
   `gh workflow run update.yml --repo morpheuslord/homebrew-stackweight-tap`. It takes no pre-releases.

The workflow runs these jobs, and each one waits for the jobs it depends on:

| Job | What it does |
| --- | --- |
| `verify` | Checks the tag against the package version and the changelog section, then checks that the CI workflow already passed on the tagged commit from a push to `main` (it waits up to 45 minutes if that run is still going). The tests are not run a second time, so tag a commit on `main` that CI has checked |
| `build-python` | Builds the wheel and sdist and checks them with `twine check --strict` |
| `build-agents` | Builds the agent executables with PyInstaller on Linux (x86_64 and arm64), Windows and macOS (Apple silicon and Intel) runners. On macOS it also checks that every part runs on macOS 11 and installs the file with the Homebrew formula |
| `sbom` | Writes CycloneDX SBOMs: `cyclonedx-py` for the core package and the server, `@cyclonedx/cyclonedx-npm` for the web app's production dependencies |
| `contracts` | Generates the OpenAPI document and the `ParsedStack` JSON Schema from the tag and checks that both match the committed copies |
| `prices` | Fetches every service the catalog prices from the public AWS and Azure price lists into verified snapshot files, and from GCP when the `GCP_PRICING_API_KEY` secret is set |
| `sign` | Writes the Homebrew formula with the checksums of the macOS executables, and `SHA256SUMS` over every asset, signs each asset and the checksums with Sigstore (keyless), and creates a build provenance attestation |
| `build-images` | Builds the server, web and scanner images for amd64 on an x86_64 runner and for arm64 on a native arm64 runner (no QEMU emulation), scans each build with Trivy (it fails on HIGH or CRITICAL findings that have a fix, and uploads the findings to code scanning; the scanner image is cloudg's with three more scanners in it, so its findings are only printed), then pushes each build by digest with SBOM and provenance attestations |
| `publish-images` | Joins the amd64 and arm64 builds into one image, tags it in `ghcr.io/morpheuslord/stackweight-server`, `ghcr.io/morpheuslord/stackweight-web` and `ghcr.io/morpheuslord/stackweight-scanner` (with the version, plus `latest` for releases that are not pre-releases) and signs it with cosign keyless |
| `github-release` | Publishes a GitHub release with the changelog section as its notes and every signed asset attached. If you already made the release in the GitHub UI (which also creates the tag), it keeps your title and notes and adds the assets |
| `pypi` | Publishes the wheel and sdist to PyPI with PEP 740 attestations, after you approve the `pypi` environment |

Release assets, where `X.Y.Z` is the version:

- `stackweight-X.Y.Z-py3-none-any.whl`, `stackweight-X.Y.Z.tar.gz`
- `stackweight-agent-linux-x86_64`, `stackweight-agent-linux-aarch64`,
  `stackweight-agent-windows-x86_64.exe`, `stackweight-agent-macos-arm64`,
  `stackweight-agent-macos-x86_64`
- `stackweight.rb`, the Homebrew formula
- `stackweight-X.Y.Z.cdx.json`, `stackweight-server-X.Y.Z.cdx.json`,
  `stackweight-web-X.Y.Z.cdx.json` (CycloneDX 1.6 JSON)
- `stackweight-openapi-X.Y.Z.json`, `stackweight-parsed-stack-X.Y.Z.schema.json`
- `stackweight-prices-aws-X.Y.Z.jsonl.gz`, `stackweight-prices-azure-X.Y.Z.jsonl.gz`, and
  `stackweight-prices-gcp-X.Y.Z.jsonl.gz` when the GCP key is set
- `SHA256SUMS`, and a `.sigstore.json` bundle for every file above

To include GCP prices, add a repository secret `GCP_PRICING_API_KEY` holding an API key that
can read the Cloud Billing Catalog API. Without it the `prices` job writes a warning and the
release has no GCP snapshot. The AWS snapshot is built from the full offer files for every
region, so the `prices` job can take a few hours; it has a five-hour limit. How users verify
each asset is in [Verifying releases](verifying-releases.md).

The workflow stops at the first failing job. A tag that does not match the package version
fails the `verify` job before anything is built.

GitHub's Macs are sometimes all taken. It then cancels a macOS build after about 15 minutes with "The job was not
acquired by Runner". Choose **Re-run failed jobs** on the run, or `gh run rerun <run id> --failed`: only that build and what
waits for it run again, and the price files stay.
