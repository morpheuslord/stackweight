"""Write the examples that scale for the web app's mock mode, from the engine's own results.

``scaling.json`` is the shop of the core tests in which every kind of thing scales, played
through its day. ``kinds.json`` is one with the less usual kinds: machines under tasks, prepared
functions, Jobs, app plans, units and database nodes. ``fleet.json`` is a platform of 200 parts, of
which 20 groups scale. Prices are the official ones the tests keep. Run it
after a change to the engine's results, with the names of the files when not all have to be new:

``python tools/web/mock_scaling.py kinds.json``
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Final

ROOT = Path(__file__).resolve().parents[2]
CORE_TESTS = ROOT / "packages" / "core" / "tests"
MOCKS = ROOT / "apps" / "web" / "lib" / "mocks"

sys.path.insert(0, str(CORE_TESTS))
sys.path.insert(0, str(ROOT))

from support.platform_stack import platform  # noqa: E402
from support.realism import catalog, official_prices  # noqa: E402

from stackweight.access import access_map  # noqa: E402
from stackweight.benchmarks.source import LibraryBenchmarks  # noqa: E402
from stackweight.load.definitions import compile_definitions  # noqa: E402
from stackweight.parsers.base import ParseOptions  # noqa: E402
from stackweight.parsers.registry import parse_stack  # noqa: E402
from stackweight.scenario.evaluator import Evaluator  # noqa: E402
from stackweight.scenario.model import Scenario  # noqa: E402
from stackweight_server.evaluation.explain import PriceStatus, explain  # noqa: E402
from stackweight_server.services.evaluation import drawn_graph, graph_view  # noqa: E402
from tools.web.mock_shop import SNAPSHOT_ID  # noqa: E402

SHOP: Final = CORE_TESTS / "fixtures" / "systems" / "scaling_shop"
KINDS: Final = SHOP.with_name("scaling_kinds")
_LONG: Final = 50
"""Figures that make a list a series over the time."""
_EXACT: Final = 1000.0
"""Moments in seconds stay as they are."""


def build(folder: Path, definitions: str) -> dict[str, object]:
    """Evaluate a stack and return what the server would answer."""
    stack = parse_stack(folder, ParseOptions())
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())
    result = evaluator.evaluate(
        stack, Scenario(name="baseline", is_baseline=True), compile_definitions(definitions),
        with_sweep=False,
    )  # fmt: skip
    states = dict(result.estimate.resource_states)
    providers = frozenset(r.provider for r in stack.resources)
    shown = {"estimate", "load", "timeline", "access", "scaling"}
    return {
        "definitions": definitions,
        "graph": graph_view(stack, states, definitions).model_dump(mode="json", by_alias=True),
        "access": access_map(drawn_graph(stack, definitions))[0].model_dump(mode="json"),
        "evaluation": {
            **result.model_dump(mode="json", by_alias=True, include=shown),
            "sweep": None,
            "notes": [],
            "unpriced": [
                n.model_dump(mode="json")
                for n in explain(result.estimate, PriceStatus(active=providers))
            ],
        },
    }


def _short(value: object) -> object:
    """Return the long series of a result with four digits, which is all a chart can show."""
    if isinstance(value, dict):
        return {k: _short(v) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) >= _LONG and all(isinstance(v, float) for v in value):
            return [float(f"{v:.4g}") if v < _EXACT else v for v in value]
        return [_short(v) for v in value]
    return value


def _write(name: str, built: dict[str, object]) -> None:
    text = json.dumps(_short(built), separators=(",", ":"))
    (MOCKS / name).write_text(SNAPSHOT_ID.sub(r"\1-example", text) + "\n", encoding="utf-8")


def main() -> int:
    """Write the files that are asked for, or all three."""
    asked = sys.argv[1:] or ["scaling.json", "kinds.json", "fleet.json"]
    for name, folder in (("scaling.json", SHOP), ("kinds.json", KINDS)):
        if name in asked:
            _write(name, build(folder, (folder / "load.yaml").read_text(encoding="utf-8")))
    if "fleet.json" not in asked:
        return 0
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        load = platform(folder)
        _write("fleet.json", build(folder, load))
    return 0


if __name__ == "__main__":
    sys.exit(main())
