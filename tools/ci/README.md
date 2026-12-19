# CI tool requirements

Tools that CI installs outside the project lock (Semgrep, pip-audit, twine) are pinned here
with SHA-256 hashes and installed with `--require-hashes`, so a download that does not match
the recorded hash fails the job.

Regenerate a file after changing its `.in` file:

```sh
cd tools/ci
uv pip compile semgrep.in --generate-hashes --python-version 3.13 \
  --python-platform x86_64-unknown-linux-gnu --no-header -o semgrep.txt
```

Dependabot proposes updates to these files after the 7-day cooldown.
