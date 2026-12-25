"""Atheris fuzz target: manifests, overlays, charts and kubeadm scripts never raise."""

import contextlib
import sys
import tempfile
from pathlib import Path

import atheris

with atheris.instrument_imports():
    from stackweight.catalog import Catalog
    from stackweight.graph.build import build_graph
    from stackweight.parsers.base import ParseOptions
    from stackweight.parsers.registry import StackNotFound, parse_stack

CATALOG = Catalog.load_builtin()
MANIFEST = "apiVersion: v1\nkind: Service\nmetadata: {name: web}\nspec: {type: LoadBalancer}\n"
CHART = "apiVersion: v2\nname: chart\nversion: 1.0.0\n"


def _script(text: str) -> str:
    """Return a machine that starts with ``text``, which may install a cluster."""
    kept = text.replace("\\", "").replace('"', "").replace("$", "").replace("%", "")
    line = " ".join(kept.split())
    return f'resource "aws_instance" "node" {{\n  user_data = "kubeadm {line}"\n}}\n'


def TestOneInput(data: bytes) -> None:
    """Read arbitrary text as one of the kinds of file a cluster's stack holds."""
    provider = atheris.FuzzedDataProvider(data)
    kind = provider.ConsumeIntInRange(0, 4)
    text = provider.ConsumeUnicodeNoSurrogates(4096)
    files = [
        {"web.yaml": text},
        {"kustomization.yaml": text, "web.yaml": MANIFEST},
        {"Chart.yaml": CHART, "templates/web.yaml": text, "values.yaml": "name: web\n"},
        {"Chart.yaml": CHART, "templates/web.yaml": MANIFEST, "values.yaml": text},
        {"main.tf": _script(text), "web.yaml": MANIFEST},
    ][kind]
    with tempfile.TemporaryDirectory() as tmp:
        for name, content in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(content, encoding="utf-8")
        with contextlib.suppress(StackNotFound):
            stack = parse_stack(Path(tmp), ParseOptions())
            stack.model_dump_json()
            build_graph(stack, CATALOG)


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
