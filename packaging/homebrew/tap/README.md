# Homebrew tap of Stackweight

[Stackweight](https://github.com/morpheuslord/stackweight) reads your infrastructure code and says how many
users it holds, what is full first and what it costs. On a Mac:

```sh
brew install morpheuslord/stackweight-tap/stackweight
stackweight --version
```

Upgrade with `brew upgrade stackweight` and remove it with `brew uninstall stackweight`. It works on Apple
silicon and on Intel, and needs no Python. On Linux and Windows, see
[the other ways to install it](https://morpheuslord.github.io/stackweight/getting-started/install/).

## Where the formula comes from

`Formula/stackweight.rb` is written by Stackweight's release workflow, with the checksums of that release's
macOS files. [Update the formula](.github/workflows/update.yml) looks for a new release every six hours, checks
the formula's build provenance, installs it on both kinds of Mac and commits it. Report problems in the
[Stackweight repository](https://github.com/morpheuslord/stackweight/issues).

[Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Apache-2.0](LICENSE)
