"""Account-wide price tiers and the providers' always-free allowances.

Providers apply volume tiers and free allowances to an account's total use of a price, not
to each resource on its own. After every component is priced, this step:

1. **Pools** priced line items by provider, region, price SKU and unit. A SKU is one price in
   one region (AWS writes the region into the usage type, CloudFront the edge geography), so
   a pool is what the provider tiers together: internet egress from every instance in a
   region, data out of every distribution served from one geography.
2. **Takes the price list's own free tier out** when a free allowance matches a pool whose
   tiers start with a $0 tier (Azure's first 100 GB of egress, SNS's first million
   requests): that tier is dropped and the paid tiers moved down to start at zero, so the
   line items show the price before the allowance and the allowance is counted once, with
   the scope the provider states, instead of once per line.
3. **Runs the tiers once** on the pool's summed quantity. When the sum crosses the first
   tier's end and the pool has more than one line item, the pool's cost is shared out to
   them in proportion to their quantity and each is marked with
   :class:`~stackweight.estimate.model.TierPool`. Otherwise every line item keeps its own
   cost, which is then the same.
4. **Applies free allowances** (when the setting is on), each once per scope: ``account``
   once for the stack, ``region`` once per region, ``resource`` once per resource. An
   allowance covers up to its amount of the matching pools' summed quantity, shared across
   pools in proportion to their quantity. The free units are the first of the month: a
   pool's paid tiers count from where they end, as the Azure and Google Cloud price lists
   write it. Each allowance's saving is one negative line item on ``adjustment.<provider>``
   with component ``adjustment:free_allowance``, rule id ``<provider>.free.<id>`` and a
   plain label; it is left out when it saves nothing. A line item whose component says that no
   allowance covers it (``without_allowance`` in the catalog) counts for none. A saving has the
   category of the charges it takes off, and is one line item per category when it covers
   charges of several.

5. **Rounds up** a pool whose price says the provider bills whole steps (the price attribute
   ``billing_step``: Cloudflare R2 charges by the million requests), after the allowance.
6. **Applies account credits** (:class:`~stackweight.catalog.schema.AccountCharge` of kind
   ``credit``): a plan's monthly credit pays for the charges it covers, up to its amount,
   as a negative line item with component ``adjustment:account_credit``, one per category
   of the charges it pays for.

The cost range (:func:`~stackweight.estimate.settle.cost_range`) builds the same pools from
the settled line items and settles them again at its scaled quantities, so the range moves
across tier boundaries and allowances the same way the expected total does.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from stackweight.catalog.schema import AccountCharge, FreeAllowance
from stackweight.estimate.components import PoolKey, PricedComponent
from stackweight.estimate.model import LineItem, TierPool
from stackweight.models.resource import Resource
from stackweight.models.values import Source
from stackweight.pricing.errors import TierError
from stackweight.pricing.matcher import filters_match, tiered_cost
from stackweight.pricing.source import PricePoint, PriceSelection
from stackweight.providers import provider_label

__all__ = [
    "ACCOUNT_CREDIT_ID",
    "FREE_ALLOWANCE_ID",
    "AccountCredit",
    "AccountPricing",
    "Allowances",
    "allowance_label",
    "allowances_for",
]

FREE_ALLOWANCE_ID = "adjustment:free_allowance"
ACCOUNT_CREDIT_ID = "adjustment:account_credit"
_ZERO = Decimal(0)

type Category = Literal["fixed", "usage", "hidden"]
type Allowances = Sequence[tuple[str, FreeAllowance]]


@dataclass(frozen=True, slots=True)
class AccountCredit:
    """A plan's monthly credit with the price that gives its amount."""

    provider: str
    charge: AccountCharge
    price: PriceSelection

    @property
    def amount(self) -> Decimal:
        """The most the credit pays each month."""
        return self.price.tiers[0].usd_per_unit


def allowance_label(provider: str, allowance: FreeAllowance) -> str:
    """Return the line item label for ``allowance``: ``AWS free allowance: <label>``."""
    return f"{provider_label(provider)} free allowance: {allowance.label}"


def allowances_for(
    allowances: Allowances, resources: Iterable[Resource], month_hours: int
) -> list[tuple[str, FreeAllowance]]:
    """Return the allowances this stack gets, with hourly amounts added up over the month.

    Args:
        allowances: The catalog's allowances with their provider.
        resources: The stack's resources that count, without the excluded ones.
        month_hours: Hours in the month.
    """
    switches = {a.enabled_by.type for _, a in allowances if a.enabled_by is not None}
    on = {
        (resource.type, name)
        for resource in resources
        if resource.type in switches
        for name, value in resource.attributes.items()
        if value.value is True
    }
    out: list[tuple[str, FreeAllowance]] = []
    for provider, allowance in allowances:
        switch = allowance.enabled_by
        if switch is not None and not any((switch.type, n) in on for n in switch.attributes):
            continue
        if allowance.per_hour:
            allowance = allowance.model_copy(update={"amount": allowance.amount * month_hours})
        out.append((provider, allowance))
    return out


@dataclass(slots=True)
class _Pool:
    key: PoolKey
    members: list[int]
    tiers: list[PricePoint]
    stripped: bool
    step: Decimal | None = None
    allowances: list[int] = field(default_factory=list)

    @property
    def first_end(self) -> Decimal | None:
        return self.tiers[0].tier_end if len(self.tiers) > 1 else None

    def cost(self, quantity: Decimal) -> Decimal:
        """Return the cost of ``quantity``, rounded up to the provider's billing step."""
        if self.step is not None:
            steps = (quantity / self.step).to_integral_value(rounding=ROUND_CEILING)
            quantity = steps * self.step
        return tiered_cost(quantity, self.tiers)

    def crosses(self, quantity: Decimal) -> bool:
        end = self.first_end
        return end is not None and quantity > end


@dataclass(frozen=True, slots=True)
class _Saving:
    allowance: int
    covered: Decimal
    saving: Decimal
    skus: frozenset[str]
    snapshot_id: str | None
    by_category: dict[Category, tuple[Decimal, Decimal]]
    """What was covered and saved of each category's charges."""


@dataclass(frozen=True, slots=True)
class _Spent:
    credit: AccountCredit
    amount: Decimal
    by_category: dict[Category, Decimal]


@dataclass(frozen=True, slots=True)
class _Settlement:
    costs: dict[int, Decimal]
    pool_totals: dict[int, Decimal]
    savings: list[_Saving]
    credits: list[_Spent]


class AccountPricing:
    """The pools and allowances of one set of priced components.

    Args:
        components: Priced components; only those with a ``pool`` are pooled.
        allowances: Free allowances with their provider, as
            :meth:`~stackweight.catalog.Catalog.free_allowances` returns them.
        account_credits: Monthly credits of the plans the stack uses.
    """

    def __init__(
        self,
        components: Sequence[PricedComponent],
        allowances: Allowances,
        account_credits: Sequence[AccountCredit] = (),
    ) -> None:
        """Group the components into pools and match the allowances to them."""
        self._credits = list(account_credits)
        self._components = list(components)
        self._allowances = list(allowances)
        groups: dict[PoolKey, list[int]] = {}
        for index, pc in enumerate(self._components):
            if pc.pool is not None:
                groups.setdefault(pc.pool, []).append(index)
        self._pools: list[_Pool] = []
        for key in sorted(groups):
            members = groups[key]
            first = self._components[members[0]]
            matched = [
                i
                for i, (provider, allowance) in enumerate(self._allowances)
                if _matches(first, provider, allowance)
            ]
            tiers, stripped = _without_free_tier(first.tiers) if matched else (first.tiers, False)
            step = tiers[0].attributes.get("billing_step")
            pool = _Pool(key, members, tiers, stripped, Decimal(step) if step else None, matched)
            self._pools.append(pool)

    def settled(self, apply_allowances: bool) -> list[PricedComponent]:
        """Return the components with pooled costs and the allowance line items added.

        A pool whose summed quantity runs past its last tier keeps its line items' own
        costs and gets no allowance.
        """
        quantities = self._quantities(Decimal(1))
        settlement = self._settle(quantities, apply_allowances, strict=False)
        if settlement is None:  # never when not strict
            return list(self._components)
        out = list(self._components)
        for pool_index, pool in enumerate(self._pools):
            if pool_index not in settlement.pool_totals:
                continue
            total_q = _sum(quantities, pool)
            pooled = len(pool.members) > 1 and (pool.crosses(total_q) or pool.step is not None)
            marker = TierPool(quantity=total_q, lines=len(pool.members)) if pooled else None
            for index in pool.members:
                cost = settlement.costs.get(index)
                if cost is None:
                    continue
                out[index] = _recosted(out[index], cost, pool, marker)
        out.extend(self._allowance_lines(settlement.savings))
        for spent in settlement.credits:
            out.extend(_credit_lines(spent))
        return out

    def provider_totals(self, factor: Decimal, apply_allowances: bool) -> dict[str, Decimal] | None:
        """Return the monthly total per provider with usage-driven quantities times ``factor``.

        Pooled items are settled again at the scaled quantities; every other priced item
        keeps its cost.

        Returns:
            The totals, or ``None`` when a scaled pool runs past its last price tier.
        """
        quantities = self._quantities(factor)
        settlement = self._settle(quantities, apply_allowances, strict=True)
        if settlement is None:
            return None
        members = {i for pool in self._pools for i in pool.members}
        out: dict[str, Decimal] = {}

        def add(provider: str, amount: Decimal) -> None:
            out[provider] = out.get(provider, _ZERO) + amount

        for index, pc in enumerate(self._components):
            if index in members or pc.item.monthly_usd is None:
                continue
            add(pc.provider, pc.item.monthly_usd)
        for pool_index, total in settlement.pool_totals.items():
            add(self._pools[pool_index].key[0], total)
        for saving in settlement.savings:
            add(self._allowances[saving.allowance][0], -saving.saving)
        for spent in settlement.credits:
            add(spent.credit.provider, -spent.amount)
        return out

    def _quantities(self, factor: Decimal) -> dict[int, Decimal]:
        out: dict[int, Decimal] = {}
        for pool in self._pools:
            for index in pool.members:
                pc = self._components[index]
                quantity = pc.item.quantity or _ZERO
                out[index] = quantity * factor if pc.scalable and factor != 1 else quantity
        return out

    def _settle(
        self, quantities: Mapping[int, Decimal], apply_allowances: bool, *, strict: bool
    ) -> _Settlement | None:
        costs: dict[int, Decimal] = {}
        totals: dict[int, Decimal] = {}
        for pool_index, pool in enumerate(self._pools):
            try:
                totals[pool_index] = self._pool_costs(pool, quantities, costs)
            except TierError:
                if strict:
                    return None
        savings: list[_Saving] = []
        saved = dict.fromkeys(totals, _ZERO)
        if apply_allowances:
            used = dict.fromkeys(totals, _ZERO)
            for allowance in range(len(self._allowances)):
                saving = self._apply(allowance, quantities, totals, used, saved)
                if saving is not None:
                    savings.append(saving)
        return _Settlement(costs, totals, savings, self._spend_credits(totals, saved, quantities))

    def _spend_credits(
        self,
        totals: Mapping[int, Decimal],
        saved: Mapping[int, Decimal],
        quantities: Mapping[int, Decimal],
    ) -> list[_Spent]:
        """Return what each credit pays: up to its amount of the charges it covers."""
        out: list[_Spent] = []
        for credit in self._credits:
            covered = _ZERO
            weights: dict[Category, Decimal] = {}
            for index, total in totals.items():
                first = self._components[self._pools[index].members[0]]
                if first.provider == credit.provider and any(
                    c.service == first.service
                    and filters_match(first.tiers[0].attributes, c.filters)
                    for c in credit.charge.covers
                ):
                    charge = total - saved[index]
                    covered += charge
                    by_quantity = self._weights(self._pools[index].members, quantities)
                    for category, part in _split(charge, by_quantity).items():
                        weights[category] = weights.get(category, _ZERO) + part
            amount = min(credit.amount, covered)
            if amount > 0:
                out.append(_Spent(credit, amount, _split(amount, weights)))
        return out

    def _pool_costs(
        self, pool: _Pool, quantities: Mapping[int, Decimal], costs: dict[int, Decimal]
    ) -> Decimal:
        """Return the pool's cost; put each line item's cost in ``costs`` when it changes."""
        total_q = _sum(quantities, pool)
        last_end = pool.tiers[-1].tier_end
        if last_end is not None and total_q > last_end:
            msg = f"quantity {total_q} is past the last price tier, which ends at {last_end}"
            raise TierError(msg)
        if pool.step is None and (len(pool.members) == 1 or not pool.crosses(total_q)):
            total = _ZERO
            for index in pool.members:
                pc = self._components[index]
                quantity = quantities[index]
                if not pool.stripped and quantity == pc.item.quantity:
                    cost = pc.item.monthly_usd or _ZERO
                else:
                    cost = tiered_cost(quantity, pool.tiers)
                    costs[index] = cost
                total += cost
            return total
        total = pool.cost(total_q)
        shared = _ZERO
        for position, index in enumerate(pool.members):
            if position == len(pool.members) - 1:
                cost = total - shared
            else:
                cost = total * quantities[index] / total_q if total_q else _ZERO
                shared += cost
            costs[index] = cost
        return total

    def _apply(
        self,
        allowance_index: int,
        quantities: Mapping[int, Decimal],
        totals: Mapping[int, Decimal],
        used: dict[int, Decimal],
        saved: dict[int, Decimal],
    ) -> _Saving | None:
        allowance = self._allowances[allowance_index][1]
        buckets: dict[tuple[str, ...], list[tuple[int, Decimal]]] = {}
        for pool_index, pool in enumerate(self._pools):
            if allowance_index not in pool.allowances or pool_index not in totals:
                continue
            for bucket, quantity in self._bucket_quantities(pool, allowance, quantities):
                buckets.setdefault(bucket, []).append((pool_index, quantity))
        covered_all = saving_all = _ZERO
        skus: set[str] = set()
        snapshots: list[str] = []
        parts: dict[Category, tuple[Decimal, Decimal]] = {}
        for bucket in sorted(buckets):
            shares = _share(allowance.amount, buckets[bucket], used, quantities, self._pools)
            for pool_index, covered in shares:
                pool = self._pools[pool_index]
                left = _sum(quantities, pool) - used[pool_index]
                saving = pool.cost(left) - pool.cost(left - covered)
                saved[pool_index] += saving
                used[pool_index] += covered
                covered_all += covered
                saving_all += saving
                skus.add(pool.key[2])
                snapshots.append(pool.tiers[0].snapshot_id)
                members = [i for i in pool.members if not self._components[i].no_allowance]
                if allowance.scope == "resource":
                    members = [i for i in members if self._components[i].item.address == bucket[0]]
                weights = self._weights(members, quantities)
                savings = _split(saving, weights)
                for category, part in _split(covered, weights).items():
                    before = parts.get(category, (_ZERO, _ZERO))
                    parts[category] = (before[0] + part, before[1] + savings[category])
        if covered_all <= 0 or saving_all <= 0:
            return None
        snapshot = min(snapshots) if snapshots else None
        return _Saving(allowance_index, covered_all, saving_all, frozenset(skus), snapshot, parts)

    def _weights(
        self, members: Iterable[int], quantities: Mapping[int, Decimal]
    ) -> dict[Category, Decimal]:
        """Return the quantity of each category among ``members``."""
        out: dict[Category, Decimal] = {}
        for index in members:
            category = self._components[index].item.category
            out[category] = out.get(category, _ZERO) + quantities[index]
        return out

    def _bucket_quantities(
        self, pool: _Pool, allowance: FreeAllowance, quantities: Mapping[int, Decimal]
    ) -> Iterable[tuple[tuple[str, ...], Decimal]]:
        members = [i for i in pool.members if not self._components[i].no_allowance]
        whole = sum((quantities[i] for i in members), _ZERO)
        if allowance.scope == "account":
            yield (), whole
        elif allowance.scope == "region":
            yield (pool.key[1],), whole
        else:
            per_address: dict[str, Decimal] = {}
            for index in members:
                address = self._components[index].item.address
                per_address[address] = per_address.get(address, _ZERO) + quantities[index]
            for address in sorted(per_address):
                yield (address,), per_address[address]

    def _allowance_lines(self, savings: Iterable[_Saving]) -> list[PricedComponent]:
        out: list[PricedComponent] = []
        for saving in savings:
            provider, allowance = self._allowances[saving.allowance]
            for category, (covered, saved) in sorted(saving.by_category.items()):
                if covered <= 0 or saved <= 0:
                    continue
                item = LineItem(
                    address=f"adjustment.{provider}",
                    component_id=FREE_ALLOWANCE_ID,
                    category=category,
                    quantity=covered,
                    unit=allowance.unit,
                    unit_price_usd=-saved / covered,
                    monthly_usd=-saved,
                    priced=True,
                    price_skus=sorted(saving.skus),
                    snapshot_id=saving.snapshot_id,
                    rule_id=f"{provider}.free.{allowance.id}",
                    label=allowance_label(provider, allowance),
                )
                out.append(PricedComponent(item, provider, allowance.service))
        return out


def _credit_lines(spent: _Spent) -> Iterable[PricedComponent]:
    credit = spent.credit
    first = credit.price.tiers[0]
    for category, amount in sorted(spent.by_category.items()):
        if amount <= 0:
            continue
        item = LineItem(
            address=f"adjustment.{credit.provider}",
            component_id=ACCOUNT_CREDIT_ID,
            category=category,
            quantity=amount,
            unit="USD",
            unit_price_usd=Decimal(-1),
            monthly_usd=-amount,
            priced=True,
            price_skus=[first.sku],
            snapshot_id=first.snapshot_id,
            rule_id=f"{credit.provider}.account.{credit.charge.id}",
            label=f"{provider_label(credit.provider)}: {credit.charge.title}",
            input_sources={"plan": Source.ASSUMED},
        )
        yield PricedComponent(item, credit.provider, credit.charge.price.service)


def _split(amount: Decimal, weights: Mapping[Category, Decimal]) -> dict[Category, Decimal]:
    """Share ``amount`` out by weight; the parts add up to it exactly."""
    total = sum(weights.values(), _ZERO)
    out: dict[Category, Decimal] = {}
    left = amount
    last = max(weights, key=lambda c: (weights[c], c))
    for category, weight in weights.items():
        if category != last:
            out[category] = amount * weight / total if total else _ZERO
            left -= out[category]
    out[last] = left
    return out


def _sum(quantities: Mapping[int, Decimal], pool: _Pool) -> Decimal:
    return sum((quantities[i] for i in pool.members), _ZERO)


def _matches(pc: PricedComponent, provider: str, allowance: FreeAllowance) -> bool:
    return (
        pc.provider == provider
        and pc.service == allowance.service
        and pc.item.unit == allowance.unit
        and not (pc.region or "").startswith(tuple(allowance.not_in))
        and filters_match(pc.tiers[0].attributes, allowance.filters)
    )


def _without_free_tier(tiers: list[PricePoint]) -> tuple[list[PricePoint], bool]:
    """Drop a $0 first tier and move the paid tiers down to start at zero."""
    first = tiers[0]
    if len(tiers) < 2 or first.usd_per_unit != 0 or first.tier_end is None:
        return tiers, False
    width = first.tier_end
    moved = [
        t.model_copy(
            update={
                "tier_start": t.tier_start - width,
                "tier_end": None if t.tier_end is None else t.tier_end - width,
            }
        )
        for t in tiers[1:]
    ]
    return moved, True


def _share(
    amount: Decimal,
    entries: list[tuple[int, Decimal]],
    used: Mapping[int, Decimal],
    quantities: Mapping[int, Decimal],
    pools: Sequence[_Pool],
) -> list[tuple[int, Decimal]]:
    """Share ``amount`` across the entries' pools in proportion to what each has left."""
    left = [
        (pool_index, min(quantity, _sum(quantities, pools[pool_index]) - used[pool_index]))
        for pool_index, quantity in entries
    ]
    left = [(p, q) for p, q in left if q > 0]
    available = sum((q for _, q in left), _ZERO)
    if available <= 0:
        return []
    covered = min(amount, available)
    out: list[tuple[int, Decimal]] = []
    shared = _ZERO
    for position, (pool_index, quantity) in enumerate(left):
        if position == len(left) - 1:
            part = covered - shared
        else:
            part = covered * quantity / available
            shared += part
        out.append((pool_index, min(part, quantity)))
    return out


def _recosted(
    pc: PricedComponent, cost: Decimal, pool: _Pool, marker: TierPool | None
) -> PricedComponent:
    item = pc.item
    quantity = item.quantity or _ZERO
    unit_price = cost / quantity if quantity else pool.tiers[0].usd_per_unit
    updated = item.model_copy(
        update={"monthly_usd": cost, "unit_price_usd": unit_price, "tier_pool": marker}
    )
    return replace(pc, item=updated)
