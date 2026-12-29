#!/usr/bin/env bash
# Installs a formula from a tap of its own on this Mac, checks it the way Homebrew does and
# removes it again.
#
#     tools/ci/homebrew-try.sh stackweight.rb
#
# The tap (packaging/homebrew/tap) runs the same commands before it takes a new formula.
set -euo pipefail

formula="$1"
tap=stackweight/try
export HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 HOMEBREW_NO_ENV_HINTS=1

brew tap-new --no-git "$tap" > /dev/null
trap 'brew uninstall --force "$tap/stackweight" > /dev/null 2>&1; brew untap --force "$tap"' EXIT
cp "$formula" "$(brew --repository "$tap")/Formula/stackweight.rb"
brew trust "$tap"

brew style "$tap/stackweight"
brew audit --strict --formula "$tap/stackweight"
brew install --formula "$tap/stackweight"
brew test "$tap/stackweight"
"$(brew --prefix)/bin/stackweight" --version
for file in etc/bash_completion.d/stackweight share/zsh/site-functions/_stackweight \
  share/fish/vendor_completions.d/stackweight.fish; do
  test -s "$(brew --prefix)/${file}" || { echo "no completion at ${file}" >&2; exit 1; }
done
