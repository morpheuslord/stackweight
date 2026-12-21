# Verifying releases

Every release is built by the release workflow in GitHub Actions from a signed tag. Nothing
is built on a developer machine. Each artifact can be verified before you use it.

## What a release publishes

| Artifact | Where | How to verify |
|---|---|---|
| Wheel and sdist | PyPI (`stackweight`) | PEP 740 attestations from Trusted Publishing |
| Wheel, sdist, agent executables and `SHA256SUMS` | GitHub release assets | Sigstore signature bundles (`*.sigstore.json`) and build provenance attestations, then checksums |
| Server and web images | GHCR (`ghcr.io/morpheuslord/stackweight-server`, `stackweight-web`) | cosign keyless signature, SBOM and provenance attestations |
| Source | Signed git tag `vX.Y.Z` | `git tag -v` |

Checksums alone are never treated as proof: `SHA256SUMS` is only trusted after the files it
lists have been verified against their signed provenance.

## Verify a GitHub release download

You need the [GitHub CLI](https://cli.github.com/).

```sh
gh release download v0.0.1a1 --repo morpheuslord/stackweight
gh attestation verify stackweight-0.0.1a1-py3-none-any.whl --repo morpheuslord/stackweight
gh attestation verify stackweight-0.0.1a1.tar.gz --repo morpheuslord/stackweight
sha256sum --check SHA256SUMS
```

`gh attestation verify` checks the Sigstore signature and that the file was built by this
repository's release workflow.

Each asset also has a `.sigstore.json` bundle next to it. To verify one without the GitHub CLI:

```sh
python -m pip install sigstore
python -m sigstore verify github stackweight-0.0.1a1-py3-none-any.whl \
  --cert-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v0.0.1a1" \
  --repository morpheuslord/stackweight
```

## Verify an agent executable

The standalone agents (`stackweight-agent-linux-x86_64`, `stackweight-agent-linux-aarch64`,
`stackweight-agent-windows-x86_64.exe`, `stackweight-agent-macos-aarch64`) are built by
PyInstaller on GitHub-hosted runners in the release workflow. Each one is listed in
`SHA256SUMS`, has a `.sigstore.json` bundle, and is covered by the build provenance
attestation.

```sh
gh release download v0.0.1a1 --repo morpheuslord/stackweight \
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
  --cert-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v0.0.1a1" \
  --repository morpheuslord/stackweight
```

On Windows, compare the checksum in PowerShell:

```powershell
(Get-FileHash .\stackweight-agent-windows-x86_64.exe -Algorithm SHA256).Hash.ToLower()
Select-String stackweight-agent-windows-x86_64.exe SHA256SUMS
```

The executables are not signed with an Authenticode or Apple Developer certificate, so
Windows SmartScreen and macOS Gatekeeper may warn before the first run. The Sigstore
signature and the provenance attestation are what show that a file came from this
repository's release workflow.

## Verify the PyPI package

```sh
python -m pip download --no-deps stackweight==0.0.1a1 -d dl
python -m pip install pypi-attestations
python -m pypi_attestations verify pypi --repository https://github.com/morpheuslord/stackweight \
  pypi:stackweight-0.0.1a1-py3-none-any.whl
```

`pip` downloads from PyPI over HTTPS and checks the file hash PyPI publishes. The attestation
check adds proof that the file came from this repository's release workflow.

## Verify a container image

You need [cosign](https://docs.sigstore.dev/cosign/system_config/installation/).

```sh
cosign verify ghcr.io/morpheuslord/stackweight-server:0.0.1a1 \
  --certificate-identity "https://github.com/morpheuslord/stackweight/.github/workflows/release.yml@refs/tags/v0.0.1a1" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The same command with `stackweight-web` checks the web image. The SBOM and the build
provenance are attached to each image; `docker buildx imagetools inspect` with
`--format '{{ json .SBOM }}'` or `'{{ json .Provenance }}'` prints them.

## Verify the tag

```sh
git fetch --tags
git tag -v v0.0.1a1
```

The tag is signed with the maintainer's SSH signing key, which is listed as a signing key on
the morpheuslord GitHub account.

!!! note
    No release has been published yet. The commands above apply from the first release on.
