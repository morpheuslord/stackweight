"""Questions about deployments that look like a test or staging copy."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.define.model import Choice, Question
from stackweight.define.phrases import slug
from stackweight.history.system import SystemSettings, suggest_copies
from stackweight.models.parsed_stack import ParsedStack

__all__ = ["CopyPlan"]

_CHOICES: Final = (
    Choice("copy", "Yes, a copy for testing"),
    Choice("live", "No, it is part of the live system"),
)


class CopyPlan:
    """Asks whether a deployment is a copy, where its name says so and nobody has decided.

    It comes before the questions about the load, because a copy takes none of it.

    Args:
        stack: The whole system.
        settings: What was decided so far.
    """

    def __init__(self, stack: ParsedStack, settings: SystemSettings) -> None:
        """Find the deployments that look like copies."""
        self.settings = settings
        found = [s for s in suggest_copies(stack, settings) if s.name not in settings.roles]
        self.suggested = {f"{slug(s.name)}.role": s for s in found}

    def questions(self, _answers: Mapping[str, str]) -> list[Question]:
        """Return a question for each of them."""
        return [
            Question(
                key,
                f"Is {found.name} a test copy?",
                f"{found.reason}. A copy gets a total and a load of its own, and is never added "
                "to the live one.",
                "choice",
                "copy",
                _CHOICES,
                f"whether {found.name} is a copy",
            )
            for key, found in self.suggested.items()
        ]

    def decide(self, answers: Mapping[str, str]) -> SystemSettings:
        """Return the settings with the answers in them."""
        roles = dict(self.settings.roles)
        copy_of = dict(self.settings.copy_of)
        for key, found in self.suggested.items():
            if key not in answers:
                continue
            roles[found.name] = "copy" if answers[key] == "copy" else "live"
            if answers[key] == "copy" and found.copy_of is not None:
                copy_of[found.name] = found.copy_of
        return self.settings.model_copy(update={"roles": roles, "copy_of": copy_of})
