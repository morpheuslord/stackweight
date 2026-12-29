"""Cross-file checks over loaded catalog content."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterator
from pathlib import PurePosixPath
from typing import Final

from stackweight.catalog.content import CatalogContent, CatalogIssue, Located
from stackweight.catalog.filters import cached_expression, filter_problem, template_sources
from stackweight.catalog.schema import PROVIDER_PREFIXES, CostComponent, UsageAssumption
from stackweight.expr import ExpressionError
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.replicas import SCALING_KEYS
from stackweight.pricing.selector import PriceSelector

BURSTABLE_TYPES: Final = frozenset(
    {"aws_instance", "aws_autoscaling_group", "aws_db_instance", "aws_rds_cluster_instance"}
)
"""Machines whose CPU credits are worked out from the CPU time they need (``estimate/derived``)."""

COMPONENT_ROOTS: Final = frozenset(
    {
        *("attrs", "usage", "tables", "unit_bytes", "month_hours", "priced_on"),
        *("region", "zone", "spec", "subnet_count"),
    }
)
"""Names a cost model component's CEL may read."""
GAP_ROOTS: Final = frozenset({"attrs", "region", "tables", "priced_on"})
"""Names a gap's ``when`` may read."""
HIDDEN_RESOURCE_ROOTS: Final = frozenset(
    {"resource", "usage", "tables", "unit_bytes", "month_hours", "priced_on", "spec"}
)
"""Names a resource-scope hidden rule's CEL may read."""
HIDDEN_FLOW_ROOTS: Final = frozenset({"flow", "unit_bytes"})
"""Names a flow-scope hidden rule's CEL may read."""
DEFAULT_ROOTS: Final = frozenset({"attrs", "region"})
"""Names a default rule's ``when`` may read."""
SWAP_ROOTS: Final = frozenset({"attrs", "tables", "priced_on"})
"""Names a swap's ``when`` may read."""
LINK_ROOTS: Final = frozenset({"attrs"})
"""Names a link rule's ``value`` may read."""
USAGE_ASSUMPTION_ROOTS: Final = frozenset({"attrs", "region", "usage", "month_hours", "stack"})
"""Names a rule that works out a usage figure may read."""
STACK_FACTS: Final = frozenset(
    {
        *("resources", "types", "vcpus", "machines", "node_vcpus"),
        *("requests_per_month", "bytes_out_per_month"),
    }
)
"""What such a rule may read of ``stack``."""
LINKED_KEYS: Final = frozenset(
    {
        "delivered_log_bytes_per_month",
        "delivered_log_objects_per_month",
        "sent_log_bytes_per_month",
    }
)
"""What a resource writes to a bucket or a log group, which no charge of its own reads.

The estimate adds it up at the other end (``estimate/usage_links``).
"""
EXPANSION_ROOTS: Final = frozenset({"attrs", "region", "zone"})
"""Names an expansion rule's ``when`` may read."""


def validate_content(content: CatalogContent) -> list[CatalogIssue]:
    """Return every cross-file problem in ``content``; schema problems are found at load."""
    issues: list[CatalogIssue] = []
    issues += _check_cost_models(content)
    issues += _check_hidden(content)
    issues += _check_rules(content)
    issues += _check_usage_keys(content)
    issues += _check_allowances(content)
    issues += _check_automatic(content)
    issues += _check_account_charges(content)
    issues += _check_page_prices(content)
    return issues


def _check_account_charges(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    ids = Counter((c.provider, c.item.id) for c in content.account_charges)
    for located in content.account_charges:
        charge = located.item
        where = f"account charge {charge.id}"
        if ids[(located.provider, charge.id)] > 1:
            issues.append(CatalogIssue(located.path, f"{where} is declared more than once"))
        for type_name in charge.applies_to:
            issues += _type_issue(located, type_name)
        for key, value in sorted(charge.price.filters.items()):
            problem = filter_problem(value)
            if problem is None and template_sources(value):
                problem = "templates are not allowed in an account charge"
            if problem is not None:
                issues.append(CatalogIssue(located.path, f"{where}: filter {key}: {problem}"))
    return issues


NOT_PUBLISHED: Final = "not_published"
"""The ``price`` a component names when the provider's page does not give its rate."""


def _check_page_prices(content: CatalogContent) -> list[CatalogIssue]:
    """Every price a page-priced provider's rule names must have a recipe on that provider."""
    issues: list[CatalogIssue] = []
    recipes: dict[str, set[tuple[str, str]]] = {}
    for page in content.price_pages:
        known = recipes.setdefault(page.provider, set())
        for price in page.item.prices:
            key = (page.item.service, price.sku)
            if key in known:
                message = f"price {price.sku} of {page.item.service} is declared more than once"
                issues.append(CatalogIssue(page.path, message))
            known.add(key)
    named: list[tuple[str, str, PriceSelector]] = [
        (m.path, m.provider, c.price) for m in content.cost_models for c in m.item.components
    ]
    named += [(h.path, h.provider, c.price) for h in content.hidden for c in h.item.components]
    named += [(a.path, a.provider, a.item.price) for a in content.account_charges]
    named += [(p.path, p.provider, p.item.price) for p in content.plans if p.item.price]
    for path, provider, selector in named:
        if provider not in recipes:
            continue
        sku = selector.filters.get("price")
        if sku is None:
            issues.append(CatalogIssue(path, f"{selector.service} price needs a price filter"))
        elif sku != NOT_PUBLISHED and (selector.service, sku) not in recipes[provider]:
            message = f"no recipe for price {sku} of {selector.service} in prices.yaml"
            issues.append(CatalogIssue(path, message))
    return issues


def _check_automatic(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    ids = Counter((d.provider, d.item.id) for d in content.automatic)
    sources = [
        (d.path, f"automatic discount {d.item.id}", [p.filters for p in d.item.prices])
        for d in content.automatic
    ] + [
        (c.path, f"commitment name of {c.item.price}", [c.item.price, c.item.commitment])
        for c in content.commitment_names
    ]
    for located in content.automatic:
        if ids[(located.provider, located.item.id)] > 1:
            where = f"automatic discount {located.item.id}"
            issues.append(CatalogIssue(located.path, f"{where} is declared more than once"))
    for path, where, groups in sources:
        for key, value in ((k, v) for filters in groups for k, v in sorted(filters.items())):
            problem = filter_problem(value)
            if problem is None and template_sources(value):
                problem = "templates are not allowed here"
            if problem is not None:
                issues.append(CatalogIssue(path, f"{where}: filter {key}: {problem}"))
    return issues


def _check_allowances(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    ids = Counter((a.provider, a.item.id) for a in content.allowances)
    for located in content.allowances:
        allowance = located.item
        where = f"free allowance {allowance.id}"
        if ids[(located.provider, allowance.id)] > 1:
            issues.append(CatalogIssue(located.path, f"{where} is declared more than once"))
        for key, value in sorted(allowance.filters.items()):
            problem = filter_problem(value)
            if problem is None and template_sources(value):
                problem = "templates are not allowed in an allowance filter"
            if problem is not None:
                issues.append(CatalogIssue(located.path, f"{where}: filter {key}: {problem}"))
    return issues


def _prefix_ok(provider: str, type_name: str) -> bool:
    return type_name.startswith(PROVIDER_PREFIXES.get(provider, ()))


def _type_issue(located: Located[object], type_name: str) -> list[CatalogIssue]:
    if _prefix_ok(located.provider, type_name):
        return []
    return [CatalogIssue(located.path, f"type {type_name} does not belong to {located.provider}")]


def _cel(path: str, where: str, source: str, roots: frozenset[str]) -> Iterator[CatalogIssue]:
    try:
        expression = cached_expression(source)
    except ExpressionError as e:
        yield CatalogIssue(path, f"{where}: {e.message}")
        return
    for ref in sorted(expression.references):
        root = ref.split(".", 1)[0]
        if root not in roots:
            allowed = ", ".join(sorted(roots))
            yield CatalogIssue(path, f"{where}: reads {root!r}; it may read only {allowed}")


def _component(
    path: str, owner: str, component: CostComponent, roots: frozenset[str]
) -> Iterator[CatalogIssue]:
    where = f"{owner} component {component.id}"
    sources = [("quantity", component.quantity), *component.conditions.items()]
    beyond = component.bundle.beyond if component.bundle is not None else {}
    for key, value in [*sorted(component.price.filters.items()), *sorted(beyond.items())]:
        problem = filter_problem(value)
        if problem is not None:
            yield CatalogIssue(path, f"{where}: filter {key}: {problem}")
            continue
        sources.extend((f"filter {key}", s) for s in template_sources(value))
    sources.extend(("price region", s) for s in template_sources(component.price.region or ""))
    for label, source in sources:
        yield from _cel(path, f"{where} {label}", source, roots)
        yield from _usage_refs(path, f"{where} {label}", source, component)


def _shared_tables(content: CatalogContent) -> defaultdict[str, set[str]]:
    """Return the names of each provider's shared tables."""
    names: defaultdict[str, set[str]] = defaultdict(set)
    for located in content.tables:
        names[located.provider].update(located.item.tables)
    return names


def _table_refs(
    path: str, tables: Collection[str], component: CostComponent
) -> Iterator[CatalogIssue]:
    """Every table a component names must be in ``tables``."""
    sources = [component.quantity, *component.conditions.values()]
    for value in (*component.price.filters.values(), component.price.region or ""):
        sources.extend(template_sources(value))
    for source in sources:
        try:
            refs = cached_expression(source).references
        except ExpressionError:
            continue
        for ref in sorted(refs):
            root, _, rest = ref.partition(".")
            name = rest.partition(".")[0]
            if root == "tables" and name not in tables:
                yield CatalogIssue(path, f"component {component.id}: no table {name!r}")


def _usage_refs(
    path: str, where: str, source: str, component: CostComponent
) -> Iterator[CatalogIssue]:
    try:
        refs = cached_expression(source).references
    except ExpressionError:
        return
    for ref in sorted(refs):
        parts = ref.split(".")
        readable = (*component.usage_keys, *component.optional_usage_keys)
        if parts[0] == "usage" and len(parts) > 1 and parts[1] not in readable:
            yield CatalogIssue(path, f"{where}: reads usage.{parts[1]}, not in usage_keys")


def _check_cost_models(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    counts = Counter(c.item.type for c in content.cost_models)
    free = {t for f in content.free for t in f.item.types}
    shared = _shared_tables(content)
    for located in content.cost_models:
        model = located.item
        if PurePosixPath(located.path).stem != model.type:
            issues.append(CatalogIssue(located.path, f"file name must be {model.type}.yaml"))
        if model.provider != located.provider:
            msg = f"provider {model.provider} is in the {located.provider} folder"
            issues.append(CatalogIssue(located.path, msg))
        issues += _type_issue(located, model.type)
        if counts[model.type] > 1:
            issues.append(CatalogIssue(located.path, f"more than one cost model for {model.type}"))
        if model.type in free:
            msg = f"{model.type} has a cost model and is also listed as free"
            issues.append(CatalogIssue(located.path, msg))
        for component in model.components:
            issues += _component(located.path, model.type, component, COMPONENT_ROOTS)
            issues += _table_refs(
                located.path, shared[located.provider] | set(model.tables), component
            )
        for gap in model.gaps:
            where = f"{model.type} gap {gap.id} when"
            issues += _cel(located.path, where, gap.when, GAP_ROOTS)
    return issues


def _check_hidden(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    counts = Counter(h.item.id for h in content.hidden)
    shared = _shared_tables(content)
    for located in content.hidden:
        rule = located.item
        if counts[rule.id] > 1:
            issues.append(CatalogIssue(located.path, f"rule id {rule.id} is used more than once"))
        if rule.provider != located.provider:
            msg = f"rule {rule.id} is for {rule.provider} but sits in {located.provider}"
            issues.append(CatalogIssue(located.path, msg))
        for type_name in rule.applies_to:
            if not (rule.scope == "flow" and type_name == "*"):
                issues += _type_issue(located, type_name)
        roots = HIDDEN_FLOW_ROOTS if rule.scope == "flow" else HIDDEN_RESOURCE_ROOTS
        issues += _cel(located.path, f"rule {rule.id} when", rule.when, roots)
        if rule.unless is not None:
            issues += _cel(located.path, f"rule {rule.id} unless", rule.unless, roots)
        for component in rule.components:
            issues += _component(located.path, f"rule {rule.id}", component, roots)
            known = shared[located.provider] | set(rule.tables)
            issues += _table_refs(located.path, known, component)
    return issues


def _check_rules(content: CatalogContent) -> list[CatalogIssue]:
    issues: list[CatalogIssue] = []
    seen: set[tuple[object, ...]] = set()

    def once(path: str, key: tuple[object, ...], label: str) -> None:
        if key in seen:
            issues.append(CatalogIssue(path, f"{label} is declared more than once"))
        seen.add(key)

    expansion_ids = Counter(e.item.id for e in content.expansions)
    for exp in content.expansions:
        rule = exp.item
        if expansion_ids[rule.id] > 1:
            issues.append(CatalogIssue(exp.path, f"rule id {rule.id} is used more than once"))
        issues += _type_issue(exp, rule.type) + _type_issue(exp, rule.derived_type)
        issues += _cel(exp.path, f"expansion {rule.id} when", rule.when, EXPANSION_ROOTS)
        once(
            exp.path, ("expansion", rule.type, rule.name_suffix), f"{rule.type}#{rule.name_suffix}"
        )
    for default in content.defaults:
        d = default.item
        issues += _type_issue(default, d.type)
        if d.when is not None:
            where = f"default {d.type}.{d.attribute} when"
            issues += _cel(default.path, where, d.when, DEFAULT_ROOTS)
        once(
            default.path,
            ("default", d.type, d.attribute, d.when),
            f"default {d.type}.{d.attribute}",
        )
    for edge in content.edges:
        e = edge.item
        issues += _type_issue(edge, e.type)
        once(edge.path, ("edge", e.type, e.attribute), f"edge rule {e.type}.{e.attribute}")
    for link in content.links:
        k = link.item
        where = f"link {k.type}.{k.attribute} from {k.target}"
        issues += _type_issue(link, k.type) + _type_issue(link, k.target)
        issues += _cel(link.path, where, k.value, LINK_ROOTS)
        once(link.path, ("link", k.type, k.attribute, k.target), where)
    for mapping in content.usage_maps:
        m = mapping.item
        issues += _type_issue(mapping, m.type)
        key = ("usage", m.type, m.dimension, m.usage_key)
        once(mapping.path, key, f"usage mapping {m.type} {m.dimension} to {m.usage_key}")
    for plan in content.plans:
        issues += _type_issue(plan, plan.item.type)
        once(plan.path, ("plan", plan.item.id), f"plan {plan.item.id}")
    for swap in content.swaps:
        for type_name in swap.item.applies_to:
            issues += _type_issue(swap, type_name)
        issues += _cel(swap.path, f"swap {swap.item.id}", swap.item.when, SWAP_ROOTS)
        once(swap.path, ("swap", swap.item.id), f"swap {swap.item.id}")
    for assumption in content.assumptions:
        a = assumption.item
        issues += _type_issue(assumption, a.type)
        once(assumption.path, ("assumption", a.type), f"assumption for {a.type}")
    for worked in content.usage_assumptions:
        issues += _check_usage_assumption(worked)
        for type_name in worked.item.types:
            label = f"usage assumption {type_name} {worked.item.usage_key}"
            once(worked.path, ("worked", type_name, worked.item.usage_key, worked.item.when), label)
    for free in content.free:
        for type_name in free.item.types:
            issues += _type_issue(free, type_name)
            once(free.path, ("free", type_name), f"free type {type_name}")
    for manual in content.manual_keys:
        once(manual.path, ("manual", manual.item.key), f"manual usage key {manual.item.key}")
    return issues


def _check_usage_assumption(located: Located[UsageAssumption]) -> list[CatalogIssue]:
    rule = located.item
    where = f"usage assumption {rule.types[0]} {rule.usage_key}"
    issues = [i for type_name in rule.types for i in _type_issue(located, type_name)]
    for part, source in (("value", rule.value), ("when", rule.when)):
        if source is None:
            continue
        found = list(_cel(located.path, f"{where} {part}", source, USAGE_ASSUMPTION_ROOTS))
        issues += found
        if found:
            continue
        for path in sorted(cached_expression(source).references):
            root, _, name = path.partition(".")
            if root == "stack" and name.split(".")[0] not in STACK_FACTS:
                message = f"{where} {part} reads {path}, which no stack has"
                issues.append(CatalogIssue(located.path, message))
    return issues


def _figures_read(rule: UsageAssumption) -> Iterator[str]:
    """Yield the usage figures a rule works its own out from."""
    for source in (rule.value, rule.when or "true"):
        try:
            paths = cached_expression(source).references
        except ExpressionError:
            continue  # reported with the rule
        for path in paths:
            root, _, name = path.partition(".")
            if root == "usage" and name:
                yield name.split(".")[0]


def _check_usage_keys(content: CatalogContent) -> list[CatalogIssue]:
    """Every usage key a type reads needs a mapping or rule for that type or a manual entry."""
    issues: list[CatalogIssue] = []
    manual = {m.item.key for m in content.manual_keys}
    mapped = {(m.item.type, m.item.usage_key) for m in content.usage_maps}
    mapped |= {(t, a.item.usage_key) for a in content.usage_assumptions for t in a.item.types}
    read: set[tuple[str, str]] = set()
    for located in content.cost_models:
        for component in located.item.components:
            for key in (*component.usage_keys, *component.optional_usage_keys):
                read.add((located.item.type, key))
                if key not in manual and (located.item.type, key) not in mapped:
                    msg = (
                        f"usage key {key} has no usage mapping for {located.item.type} "
                        "and is not in manual_usage_keys.yaml"
                    )
                    issues.append(CatalogIssue(located.path, msg))
    for hidden in content.hidden:
        rule = hidden.item
        for component in rule.components:
            for key in (*component.usage_keys, *component.optional_usage_keys):
                types = [t for t in rule.applies_to if t != "*"]
                read.update((t, key) for t in types)
                missing = [t for t in types if (t, key) not in mapped]
                if key not in manual and (missing or not types):
                    msg = f"rule {rule.id}: usage key {key} has no usage mapping or manual entry"
                    issues.append(CatalogIssue(hidden.path, msg))
    read |= {(t, key) for t in WORKLOAD_TYPES for key in SCALING_KEYS}
    read |= {(t, "cpu_ms_per_s") for t in BURSTABLE_TYPES}
    for worked in content.usage_assumptions:
        read |= {(t, key) for t in worked.item.types for key in _figures_read(worked.item)}
    for worked in content.usage_assumptions:
        for type_name in worked.item.types:
            key = worked.item.usage_key
            if key not in LINKED_KEYS and (type_name, key) not in read:
                msg = (
                    f"usage assumption for {type_name} fills {worked.item.usage_key}, "
                    "which nothing reads"
                )
                issues.append(CatalogIssue(worked.path, msg))
    for mapping in content.usage_maps:
        m = mapping.item
        if (m.type, m.usage_key) not in read:
            msg = f"usage mapping for {m.type} fills {m.usage_key}, which nothing reads"
            issues.append(CatalogIssue(mapping.path, msg))
    return issues
