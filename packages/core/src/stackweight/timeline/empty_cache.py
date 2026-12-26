"""What the load is while caches are empty: every read misses."""

from __future__ import annotations

import json

from stackweight.load.definitions import CompiledDefinitions, compile_definitions

__all__ = ["with_empty_cache"]


def with_empty_cache(defs: CompiledDefinitions) -> CompiledDefinitions | None:
    """Return the definitions with every ``miss_ratio`` and ``on_miss`` step at 100%.

    None when nothing in them depends on a cache.
    """
    data = defs.original.model_dump(mode="json", exclude_unset=True, by_alias=True)
    changed = False
    for relation in data.get("relations") or []:
        if relation.get("miss_ratio") is not None:
            relation["miss_ratio"] = 1.0
            changed = True
    for action in (data.get("actions") or {}).values():
        for step in ((action.get("request") or {}).get("steps")) or []:
            if step.get("on_miss"):
                step["share"] = 1.0
                changed = True
    return compile_definitions(json.dumps(data), fit=defs.fit) if changed else None
