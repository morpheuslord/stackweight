# Verifying releases

Every release is built by the release workflow in GitHub Actions from a tag on a signed commit. Nothing
is built on a developer machine. Each artifact can be verified before you use it.

The commands use version 1.0.2. For another release, put its number in every place.

## What a release publishes

| Artifact | Where | How to verify |
| --- | --- | --- |
| Wheel and sdist | PyPI (`stackweight`) | PEP 740 attestations from Trusted Publishing |
| Wheel, sdist, agent executables and `SHA256SUMS` | GitHub release assets | Sigstore signature bundles (`*.sigstore.json`) and build provenance attestations, then checksums |
| CycloneDX SBOMs for the core package, the server and the web app (`*.cdx.json`) | GitHub release assets | The same: Sigstore bundles, provenance attestations and `SHA256SUMS` |
| OpenAPI document and `ParsedStack` JSON Schema | GitHub release assets | The same |
| Homebrew formula (`stackweight.rb`, from 1.1.0 on) | GitHub release assets, and the tap `morpheuslord/homebrew-stackweight-tap` | The same. It holds the checksums of the macOS executables |
| Price snapshots (`stackweight-prices-<provider>-X.Y.Z.jsonl.gz`) | GitHub release assets | The same, then `stackweight prices verify`, which checks the rows against the hash in the file's header |
| Server, web and scanner images | GHCR (`ghcr.io/morpheuslord/stackweight-server`, `stackweight-web`, `stackweight-scanner`) | cosign keyless signature, SBOM and provenance attestations |
| Source | The signed commit under the git tag `vX.Y.Z` | `git verify-commit` |

Checksums alone are never treated as proof: `SHA256SUMS` is only trusted after the files it
lists have been verified against their signed provenance.

## Verify a GitHub release download

You need the [GitHub CLI](https://cli.github.com/).

```sh
gh release download v1.0.2 --repo morpheuslord/stackweight
gh attestation verify stackweight-1.0.2-py3-none-any.whl --repo morpheuslord/stackweight
gh attestation verify stackweight-1.0.2.tar.gz --repo morpheuslord/stackweight
sha256sum --check SHA256SUMS
```

`gh attestation verify` checks the Sigstore signature and that the file was built by this
repository's release workflow.

Each asset also has a `.sigstore.json` bundle next to it. To verify one without the GitHub CLI:

```sh
python -m pip install sigstore
python -m sigstore verify github stackweight-1.0.2-py3-none-any.whl \
  --cert-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v1.0.2" \
  --repository morpheuslord/stackweight
```

## Verify an agent executable

The standalone agents (`stackweight-agent-linux-x86_64`, `stackweight-agent-linux-aarch64`,
`stackweight-agent-windows-x86_64.exe`, and from 1.1.0 on `stackweight-agent-macos-arm64` and
`stackweight-agent-macos-x86_64`) are built by PyInstaller on GitHub-hosted runners in the release workflow. Each one is listed in `SHA256SUMS`, has a `.sigstore.json` bundle, and
is covered by the build provenance attestation.

```sh
gh release download v1.0.2 --repo morpheuslord/stackweight \
  --pattern 'stackweight-agent-linux-x86_64*' --pattern SHA256SUMS
gh attestation verify stackweight-agent-linux-x86_64 --repo morpheuslord/stackweight
sha256sum --check --ignore-missing SHA256SUMS
chmod +x stackweight-agent-linux-x86_64
./stackweight-agent-linux-x86_64 --version
```

Without the GitHub CLI, check the Sigstore bundle:

```sh
python -m pip install sigstore
python -m sigstore verify github stackweight-agent-linux-x86_64 \
  --cert-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v1.0.2" \
  --repository morpheuslord/stackweight
```

On Windows, compare the checksum in PowerShell:

```powershell
(Get-FileHash .\stackweight-agent-windows-x86_64.exe -Algorithm SHA256).Hash.ToLower()
Select-String stackweight-agent-windows-x86_64.exe SHA256SUMS
```

The executables are not signed with an Authenticode certificate, so Windows SmartScreen may
warn before the first run. The Sigstore signature and the provenance attestation are what
show that a file came from this repository's release workflow.

### On a Mac

The macOS files are signed the same way, and not with an Apple developer certificate. `gh release download`,
`curl` and Homebrew give you a file that runs as it is. A browser marks what it downloads, and macOS then
refuses to open it. Verify the file first, then take the mark away:

```sh
gh attestation verify stackweight-agent-macos-arm64 --repo morpheuslord/stackweight
xattr -d com.apple.quarantine stackweight-agent-macos-arm64
chmod +x stackweight-agent-macos-arm64
./stackweight-agent-macos-arm64 --version
```

On an Intel Mac, the file is `stackweight-agent-macos-x86_64`.

With Homebrew there is nothing to do: the formula holds the checksum of the file, and Homebrew compares it.
The release workflow writes the formula and publishes it as `stackweight.rb` with the other assets, signed like them.
The [tap](https://docs.brew.sh/Taps) takes a new formula only after it has checked where it was built. To check the
one you have:

```sh
gh attestation verify "$(brew --repository morpheuslord/stackweight-tap)/Formula/stackweight.rb" --repo morpheuslord/stackweight
```

## Verify the SBOMs and other assets

Each release has three CycloneDX 1.6 SBOMs in JSON:

- `stackweight-X.Y.Z.cdx.json`: the `stackweight` package (core engine and agent) and the
  Python packages it installs, written by `cyclonedx-py` from an environment with only its
  locked runtime dependencies.
- `stackweight-server-X.Y.Z.cdx.json`: the server and its Python runtime dependencies, which
  is what the server image installs.
- `stackweight-web-X.Y.Z.cdx.json`: the web app's production npm dependencies, written by
  `@cyclonedx/cyclonedx-npm` after `pnpm install --prod --frozen-lockfile`.

The release also has the OpenAPI document of the server (`stackweight-openapi-X.Y.Z.json`),
the `ParsedStack` JSON Schema (`stackweight-parsed-stack-X.Y.Z.schema.json`) and the price
snapshots. All of them are verified the same way as the other assets:

```sh
gh release download v1.0.2 --repo morpheuslord/stackweight \
  --pattern '*.cdx.json' --pattern 'stackweight-openapi-*' \
  --pattern 'stackweight-parsed-stack-*' --pattern SHA256SUMS
gh attestation verify stackweight-server-1.0.2.cdx.json --repo morpheuslord/stackweight
sha256sum --check --ignore-missing SHA256SUMS
```

Without the GitHub CLI, check a Sigstore bundle:

```sh
python -m sigstore verify github stackweight-web-1.0.2.cdx.json \
  --cert-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v1.0.2" \
  --repository morpheuslord/stackweight
```

An SBOM can then go to any tool that reads CycloneDX. For example, to list the components and
check them for known vulnerabilities:

```sh
jq -r '.components[] | "\(.name) \(.version)"' stackweight-server-1.0.2.cdx.json
trivy sbom stackweight-server-1.0.2.cdx.json
```

A price snapshot is checked twice: the signature and checksum show where the file came from,
and `stackweight prices verify` checks every row against the row count and SHA-256 in the
file's header before you import it:

```sh
gh release download v1.0.2 --repo morpheuslord/stackweight \
  --pattern 'stackweight-prices-*' --pattern SHA256SUMS
gh attestation verify stackweight-prices-aws-1.0.2.jsonl.gz --repo morpheuslord/stackweight
sha256sum --check --ignore-missing SHA256SUMS
stackweight prices verify stackweight-prices-aws-1.0.2.jsonl.gz
stackweight-server pricing import stackweight-prices-aws-1.0.2.jsonl.gz
```

The last command runs where the server's settings are;
[Without internet access](deploy/homelab.md#without-internet-access) shows it for Docker Compose. The
release has a GCP snapshot only when the release workflow had a GCP pricing API key, and none of the
smaller platforms, such as Cloudflare or Vercel.

## Verify the PyPI package

```sh
python -m pip download --no-deps stackweight==1.0.2 -d dl
python -m pip install pypi-attestations
python -m pypi_attestations verify pypi --repository https://github.com/morpheuslord/stackweight \
  pypi:stackweight-1.0.2-py3-none-any.whl
```

`pip` downloads from PyPI over HTTPS and checks the file hash PyPI publishes. The attestation
check adds proof that the file came from this repository's release workflow.

## Verify a container image

You need [cosign](https://docs.sigstore.dev/cosign/system_config/installation/).

```sh
cosign verify ghcr.io/morpheuslord/stackweight-server:1.0.2 \
  --certificate-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v1.0.2" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The same command with `stackweight-web` checks the web image, and from 1.1.0 on with `stackweight-scanner` the cloud
scanner. Before an image is pushed, the release workflow scans it with Trivy. For the server and the web app it stops on any
HIGH or CRITICAL finding that has a fix. For the scanner it lists the findings only, because most of that image is cloudg,
Prowler, Checkov and Trivy. The SBOM and the build
provenance are attached to each image; `docker buildx imagetools inspect` with
`--format '{{ json .SBOM }}'` or `'{{ json .Provenance }}'` prints them.

## Verify the source

The commit of each release is signed with the maintainer's SSH signing key, which is listed on the
morpheuslord GitHub account. Get the key from there, then check the commit under the tag in your clone:

```sh
curl -fsSL https://api.github.com/users/morpheuslord/ssh_signing_keys \
  | jq -r '.[] | "* " + .key' > allowed_signers
git fetch --tags
git -c gpg.ssh.allowedSignersFile=allowed_signers verify-commit v1.0.2
```

```text
Good "git" signature for * with ED25519 key SHA256:UO70dc5JBveaVemAYmHo1cS1i9KJAgDGbiNmlJu8mgs
```

GitHub shows the same as **Verified** beside the commit.
