"""Limits that keep a hostile template from using unbounded time or memory."""

from __future__ import annotations

from typing import Final

MAX_STEPS: Final = 1_000_000
"""Expressions evaluated for one stack root. The 5,000 resource test templates need 60,000."""

MAX_TEXT: Final = 1_048_576
"""Longest string an expression may build, the size limit of a whole ARM parameter file."""

MAX_ITEMS: Final = 100_000
"""Most items a list or object built by an expression may hold."""

MAX_NODES: Final = 500_000
"""Most values one result may hold, counting shared parts each time they appear."""

MAX_RANGE: Final = 10_000
"""Longest ``range()``, the limit Azure documents."""

MAX_COPIES: Final = 10_000
"""Most instances of one resource loop. Azure stops at 800; more becomes one placeholder."""

MAX_RESOURCES: Final = 50_000
"""Most resource instances read from one root."""

MAX_DEPLOYMENTS: Final = 5_000
"""Most nested deployments and modules read from one root."""

MAX_MODULE_DEPTH: Final = 24
"""Deepest nesting of modules inside modules."""

MAX_EXPRESSION_DEPTH: Final = 60
"""Deepest nesting inside one expression."""

MAX_VALUE_DEPTH: Final = 60
"""Deepest nesting of objects and arrays."""

MAX_FILE_BYTES: Final = 5 * 1024 * 1024
"""Largest template, module or loaded file that is read."""

MAX_LOADED_BYTES: Final = 64 * 1024 * 1024
"""Most bytes read from all files of one root together."""
