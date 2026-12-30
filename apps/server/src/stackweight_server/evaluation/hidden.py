"""What the rules for costs that the code does not name are called."""

from __future__ import annotations

import functools
from collections.abc import Iterable, Mapping

from stackweight_server.jobs.runtime import builtin_catalog

__all__ = ["rule_title", "rule_titles"]


@functools.cache
def _titles() -> Mapping[str, str]:
    return {r.id: r.title for r in builtin_catalog().hidden_rules() if r.title}


def rule_title(rule_id: str) -> str:
    """Return the name of a rule: the catalog's, or its id in words when it has none."""
    found = _titles().get(rule_id)
    if found:
        return found
    words = rule_id.split(".", 1)[-1].replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else rule_id


def rule_titles(rule_ids: Iterable[str | None]) -> dict[str, str]:
    """Return the name of each rule named, once."""
    return {rule: rule_title(rule) for rule in dict.fromkeys(rule_ids) if rule}
