"""Write the shop example the web app's mock mode shows, from the engine's own results.

The stack and definitions are the ``outside_app`` test fixtures: an app in AWS behind
Cloudflare, with a front end on Vercel, three hosted databases, a payment API and a data lake.
Prices are the rows the core tests use. Run it after a change to the engine's results:

``python tools/web/mock_shop.py``
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CORE_TESTS = ROOT / "packages" / "core" / "tests"
SNAPSHOT_ID = re.compile(r"\b([a-z]+)-\d{8}T\d{6}Z-[0-9a-f]{12}\b")
OUT = ROOT / "apps" / "web" / "lib" / "mocks" / "shop.json"

sys.path.insert(0, str(CORE_TESTS))

from support.platform_prices import catalog, price_source  # noqa: E402

from stackweight.access import access_map  # noqa: E402
from stackweight.benchmarks.source import LibraryBenchmarks  # noqa: E402
from stackweight.load.definitions import compile_definitions  # noqa: E402
from stackweight.parsers.base import ParseOptions  # noqa: E402
from stackweight.parsers.registry import parse_stack  # noqa: E402
from stackweight.pricing.fetchers import PriceRow  # noqa: E402
from stackweight.scenario.evaluator import Evaluator  # noqa: E402
from stackweight.scenario.model import Scenario  # noqa: E402
from stackweight_server.evaluation.explain import PriceStatus, explain  # noqa: E402
from stackweight_server.services.evaluation import drawn_graph, graph_view  # noqa: E402


def build() -> dict[str, object]:
    """Evaluate the example and return what the server would answer."""
    fixtures = CORE_TESTS / "fixtures"
    definitions = (fixtures / "definitions" / "outside_app.yaml").read_text(encoding="utf-8")
    rows_file = fixtures / "pricing" / "snapshots" / "aws_outside_app.rows.jsonl"
    rows = [
        PriceRow.model_validate(json.loads(line))
        for line in rows_file.read_text(encoding="utf-8").splitlines()
    ]
    stack = parse_stack(fixtures / "stacks" / "terraform" / "outside_app", ParseOptions())
    with tempfile.TemporaryDirectory() as folder:
        prices = price_source(Path(folder), rows)
        evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
        result = evaluator.evaluate(
            stack,
            Scenario(name="baseline", is_baseline=True),
            compile_definitions(definitions),
            with_sweep=True,
        )
    states = dict(result.estimate.resource_states)
    providers = frozenset(r.provider for r in stack.resources)
    return {
        "definitions": definitions,
        "graph": graph_view(stack, states, definitions).model_dump(mode="json", by_alias=True),
        "access": access_map(drawn_graph(stack, definitions))[0].model_dump(mode="json"),
        "evaluation": {
            **result.model_dump(
                mode="json", by_alias=True, include={"estimate", "load", "sweep", "access"}
            ),
            "notes": [],
            "unpriced": [
                n.model_dump(mode="json")
                for n in explain(result.estimate, PriceStatus(active=providers))
            ],
        },
    }


def main() -> int:
    """Write the file."""
    text = json.dumps(build(), separators=(",", ":"))
    # Snapshot ids hold the time they were made, so every run would change the file.
    OUT.write_text(SNAPSHOT_ID.sub(r"\1-example", text) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
