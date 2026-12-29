# Homebrew tap of Stackweight

This repository tells [Homebrew](https://brew.sh) how to install
[Stackweight](https://github.com/morpheuslord/stackweight) on a Mac. Stackweight reads your infrastructure code and says
how many users it holds, what is full first and what it costs. The app itself is not kept here.

> [!NOTE]
> The first formula comes with Stackweight 1.0.3. Until it is in the [Formula](Formula) folder, the command below finds
> nothing, and `pip install stackweight` is the way on a Mac.

```sh
brew install morpheuslord/stackweight-tap/stackweight
stackweight --version
```

## Where it installs from

1. Homebrew puts `homebrew-` in front of the name of a tap by itself, so `morpheuslord/stackweight-tap` is this repository,
   `github.com/morpheuslord/homebrew-stackweight-tap`.
2. The last part, `stackweight`, is the file `Formula/stackweight.rb` in it. It holds the address and the checksum of the
   app.
3. Homebrew downloads the app from there: the
   [releases of github.com/morpheuslord/stackweight](https://github.com/morpheuslord/stackweight/releases).

Upgrade with `brew upgrade stackweight` and remove it with `brew uninstall stackweight`. It works on Apple silicon and on
Intel, and needs no Python. On Linux and Windows, see
[the other ways to install it](https://morpheuslord.github.io/stackweight/getting-started/install/).

## How the formula gets here

Stackweight's release workflow writes `stackweight.rb`, with the checksums of that release's macOS files.
[Update the formula](.github/workflows/update.yml) looks for a new release every six hours, checks the formula's build
provenance, installs it on both kinds of Mac and commits it. Report problems in the
[Stackweight repository](https://github.com/morpheuslord/stackweight/issues).

[Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Apache-2.0](LICENSE)
