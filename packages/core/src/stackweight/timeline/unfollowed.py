"""What of a group's scaling the simulation could not follow, said in the result.

A rule that is left out without a word reads as if it did not exist. Every metric that has no
figure and every plan that can't be placed is named, with the resource it comes from and what
would help. What the code has and no reader understands is named where the group is read.
"""

from __future__ import annotations

from stackweight.timeline.calendar import Clock, agenda_of
from stackweight.timeline.model import LoadModel
from stackweight.timeline.scaling import NEVER, Plan, Scaling
from stackweight.timeline.signals import unseen

__all__ = ["note_unfollowed"]

_SCALING = "scaling"


def _rules(rule: Scaling) -> list[Scaling]:
    """Return the rules of a group, those of its profiles included."""
    own = list(rule.rules if rule.combine == "most" else (rule,))
    for plan in rule.plans:
        if plan.rules is not None:
            own += plan.rules.rules
    return own


def _is_abroad(plan: Plan) -> bool:
    return plan.timezone.upper() not in ("", "UTC", "ETC/UTC", "GMT", "Z")


def note_unfollowed(model: LoadModel, clock: Clock, lasts: float) -> None:
    """Add what could not be followed to the gaps of ``model``, and the clock to its assumptions.

    Args:
        model: The model that is played.
        clock: The clock of the profile.
        lasts: Seconds it lasts.
    """
    for p, pool in enumerate(model.pools):
        found = [(pool.address, reason) for reason in pool.group.left_out]
        elastic = pool.group.elastic
        kept = elastic.kept.scaling if elastic is not None and elastic.kept is not None else None
        rule = pool.group.scaling or kept or Scaling("", 0.0, 0.0)
        for own in _rules(rule):
            # A rule that never adds or removes, such as one that only carries plans.
            acts = own.target is not None or own.steps or own.in_steps or own.under > 0
            reason = unseen(model, p, own) if acts else None
            if rule is kept and acts and own.metric != "places":
                reason = "provisioned concurrency is only followed by its own utilisation"
            if reason is not None:
                name = own.measures or own.metric.replace("_", " ")
                stays = own.in_select != "off" and own.points_in < NEVER and not own.alone
                then = ", so nothing is removed either" if stays else ""
                said = f"the rule on {name} can't be followed{then}: {reason}"
                found.append((own.source or pool.address, said))
        if rule.plans:
            for u in agenda_of(rule.plans, clock, 0.0, lasts).unread:
                found.append((u.source or pool.address, f"{u.what} is left out: {u.why}"))
            if not clock.zoned and any(_is_abroad(plan) for plan in rule.plans):
                model.facts.add("profile.timezone")
        for address, reason in found:
            gap = (address, _SCALING, reason)
            if gap not in model.gaps:
                model.gaps.append(gap)
