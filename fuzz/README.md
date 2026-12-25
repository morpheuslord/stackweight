# Fuzz targets

Coverage-guided fuzz targets built with [Atheris](https://github.com/google/atheris) for the
code that reads untrusted input:

| Target | What it checks |
|---|---|
| `fuzz_archive.py` | The zip extractor refuses or extracts, never crashes, and never writes outside its root |
| `fuzz_yaml.py` | The safe YAML loader raises only its own errors |
| `fuzz_expression.py` | CEL expressions compile and evaluate within limits or fail with `ExpressionError` |
| `fuzz_terraform.py` | The Terraform parser never raises on hostile configuration text |
| `fuzz_ansible.py` | The Ansible parser never raises on hostile playbook and variable text |
| `fuzz_cloudformation.py` | The CloudFormation, SAM and CDK parsers never raise on hostile templates, and what they return can be written as JSON |
| `fuzz_azure.py` | The ARM and Bicep parsers never raise on hostile templates and parameter files |
| `fuzz_kubernetes.py` | Manifests, Kustomize overlays, Helm charts and machines that install a cluster are read and joined without raising |

`.github/workflows/fuzz.yml` runs every target for one minute on pull requests that touch the
core package and for ten minutes each week. Crashes are uploaded as workflow artifacts.

Run one locally:

```sh
uv sync
uv pip install --require-hashes -r tools/ci/atheris.txt
uv run python fuzz/fuzz_yaml.py -max_total_time=60
```
