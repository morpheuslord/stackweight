# CI tool requirements

Tools that CI installs outside the project lock (Semgrep, pip-audit, twine, PyInstaller,
jsonschema) are pinned here with SHA-256 hashes and installed with `--require-hashes`, so a
download that does not match the recorded hash fails the job.

Regenerate a file after changing its `.in` file:

```sh
cd tools/ci
uv pip compile semgrep.in --generate-hashes --python-version 3.13 \
  --python-platform x86_64-unknown-linux-gnu --no-header -o semgrep.txt
```

`pyinstaller.txt` and `jsonschema.txt` are used on Linux, macOS and Windows runners, so they
are compiled for every platform:

```sh
uv pip compile pyinstaller.in --generate-hashes --python-version 3.13 --universal \
  --no-header -o pyinstaller.txt
```

Dependabot proposes updates to these files after the 7-day cooldown.
