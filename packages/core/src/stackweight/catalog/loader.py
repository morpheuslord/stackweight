"""Load catalog files from a directory and answer lookups by resource type.

Layout of a catalog directory::

    manual_usage_keys.yaml          usage keys entered by hand (list of ManualUsageKey)
    <provider>/                     a name from stackweight.providers; others are ignored
        costmodels/<type>.yaml      one CostModel per file, named after its type
        defaults/*.yaml             lists of DefaultRule
        expansions/*.yaml           lists of ExpansionRule
        hidden/*.yaml               lists of HiddenRule
        free.yaml                   FreeTypes
        edges.yaml                  list of EdgeRule
        links.yaml                  list of LinkRule
        tables.yaml                 SharedTables
        usage_map.yaml              list of UsageMapping
        assumptions.yaml            list of DataSourceAssumption
        usage_assumptions.yaml      list of UsageAssumption
        free_allowances.yaml        list of FreeAllowance
        plans.yaml                  list of FlatRatePlan
        swaps.yaml                  list of SwapRule
        accounts.yaml               list of AccountCharge: plan fees and credits
        automatic_discounts.yaml    list of AutomaticDiscount
        commitments.yaml            list of CommitmentName
        prices.yaml                 list of PricePage, for providers without a price list

Loading never raises for a bad file: the problem is kept and reported by
:meth:`Catalog.validate`, so one command lists every problem at once.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import BaseModel, ValidationError

from stackweight.catalog.content import CatalogContent, CatalogIssue, Located
from stackweight.catalog.schema import (
    AccountCharge,
    AutomaticDiscount,
    CommitmentName,
    CostModel,
    DataSourceAssumption,
    DefaultRule,
    EdgeRule,
    ExpansionRule,
    FlatRatePlan,
    FreeAllowance,
    FreeTypes,
    HiddenRule,
    LinkRule,
    ManualUsageKey,
    SharedTables,
    SwapRule,
    UsageAssumption,
    UsageMapping,
)
from stackweight.catalog.validate import validate_content
from stackweight.errors import StackweightError
from stackweight.pricing.pages import PricePage
from stackweight.providers import PROVIDERS
from stackweight.yamlsafe import load_yaml

BUILTIN_DIR: Final = Path(__file__).with_name("data")
_LIST_DIRS: Final[dict[str, type[BaseModel]]] = {
    "defaults": DefaultRule,
    "expansions": ExpansionRule,
    "hidden": HiddenRule,
}
_LIST_FILES: Final[dict[str, type[BaseModel]]] = {
    "edges.yaml": EdgeRule,
    "links.yaml": LinkRule,
    "usage_map.yaml": UsageMapping,
    "assumptions.yaml": DataSourceAssumption,
    "usage_assumptions.yaml": UsageAssumption,
    "free_allowances.yaml": FreeAllowance,
    "plans.yaml": FlatRatePlan,
    "swaps.yaml": SwapRule,
    "accounts.yaml": AccountCharge,
    "automatic_discounts.yaml": AutomaticDiscount,
    "commitments.yaml": CommitmentName,
    "prices.yaml": PricePage,
}
_LIST_FILE_ATTRS: Final[dict[str, str]] = {
    "edges.yaml": "edges",
    "links.yaml": "links",
    "usage_map.yaml": "usage_maps",
    "assumptions.yaml": "assumptions",
    "usage_assumptions.yaml": "usage_assumptions",
    "free_allowances.yaml": "allowances",
    "plans.yaml": "plans",
    "swaps.yaml": "swaps",
    "accounts.yaml": "account_charges",
    "automatic_discounts.yaml": "automatic",
    "commitments.yaml": "commitment_names",
    "prices.yaml": "price_pages",
}


class Catalog:  # pylint: disable=too-many-public-methods  # one lookup per kind of rule
    """Cost models and rules keyed by canonical resource type.

    Build with :meth:`load_builtin` or :meth:`load_dir`.
    """

    def __init__(self, content: CatalogContent) -> None:
        """Index loaded content; use :meth:`load_builtin` or :meth:`load_dir` instead."""
        self._content = content
        shared = {t.provider: t.item.tables for t in content.tables}
        self._cost_models = {
            c.item.type: _with_tables(c.item, shared.get(c.provider)) for c in content.cost_models
        }
        self._defaults = _by_type(content.defaults)
        self._expansions = _by_type(content.expansions)
        self._edges = _by_type(content.edges)
        self._links = _by_type(content.links)
        self._usage_maps = _by_type(content.usage_maps)
        self._plans = _by_type(content.plans)
        self._swaps: dict[str, list[SwapRule]] = {}
        for swap in content.swaps:
            for name in dict.fromkeys(swap.item.applies_to):
                self._swaps.setdefault(name, []).append(swap.item)
        self._usage_assumptions: dict[str, list[UsageAssumption]] = {}
        for assumed in content.usage_assumptions:
            for name in dict.fromkeys(assumed.item.types):
                self._usage_assumptions.setdefault(name, []).append(assumed.item)
        self._assumptions = {a.item.type: a.item for a in content.assumptions}
        self._free = frozenset(t for f in content.free for t in f.item.types)
        self._hidden = sorted(
            (_with_tables(h.item, shared.get(h.provider)) for h in content.hidden),
            key=lambda r: r.id,
        )
        self._applying: dict[tuple[str, str, str | None], list[HiddenRule]] = {}
        self._hidden_by_provider: dict[str, list[HiddenRule]] = {}
        for rule in self._hidden:
            self._hidden_by_provider.setdefault(rule.provider, []).append(rule)

    @classmethod
    def load_builtin(cls) -> Catalog:
        """Return the catalog shipped with the package.

        Its files do not change while the program runs, so they are read once; do not change
        the content of the catalog returned.
        """
        return _builtin()

    @classmethod
    def load_dir(cls, path: Path) -> Catalog:
        """Load a catalog directory; see the module docstring for its layout.

        Raises:
            StackweightError: When ``path`` is not a directory.
        """
        if not path.is_dir():
            msg = f"catalog directory not found: {path}"
            raise StackweightError(msg)
        content = CatalogContent()
        manual = path / "manual_usage_keys.yaml"
        if manual.is_file():
            content.manual_keys.extend(_read_list(path, manual, "", ManualUsageKey, content))
        for provider in PROVIDERS:
            if (path / provider).is_dir():
                _load_provider(path, provider, content)
        return cls(content)

    @property
    def content(self) -> CatalogContent:
        """Everything loaded, with file paths; used by validation and reports."""
        return self._content

    def cost_model(self, type: str) -> CostModel | None:
        """Return the cost model for ``type``, or ``None``."""
        return self._cost_models.get(type)

    def cost_models(self) -> list[CostModel]:
        """Return every cost model, sorted by type."""
        return [self._cost_models[t] for t in sorted(self._cost_models)]

    def defaults(self, type: str) -> list[DefaultRule]:
        """Return the provider defaults for ``type``, in file order."""
        return list(self._defaults.get(type, ()))

    def expansions(self, type: str) -> list[ExpansionRule]:
        """Return the expansion rules for parent ``type``."""
        return list(self._expansions.get(type, ()))

    def hidden_rules(self, provider: str | None = None) -> list[HiddenRule]:
        """Return hidden-cost rules sorted by id, optionally for one provider."""
        if provider is None:
            return list(self._hidden)
        return list(self._hidden_by_provider.get(provider, ()))

    def hidden_rules_for(
        self, provider: str, scope: Literal["resource", "flow"], type: str | None
    ) -> list[HiddenRule]:
        """Return the provider's rules of one scope that apply to ``type``, sorted by id.

        ``type`` is the resource's type, or a flow's source type (``None`` from outside the
        stack, which only rules for ``"*"`` cover).
        """
        key = (provider, scope, type)
        found = self._applying.get(key)
        if found is None:
            found = [
                rule
                for rule in self._hidden_by_provider.get(provider, ())
                if rule.scope == scope and ("*" in rule.applies_to or type in rule.applies_to)
            ]
            self._applying[key] = found
        return found

    def edge_rules(self, type: str) -> list[EdgeRule]:
        """Return the edge rules declared for ``type``."""
        return list(self._edges.get(type, ()))

    def links(self, type: str) -> list[LinkRule]:
        """Return the link rules that fill in attributes of ``type``, in file order."""
        return list(self._links.get(type, ()))

    def usage_mappings(self, type: str) -> list[UsageMapping]:
        """Return the usage mappings declared for ``type``."""
        return list(self._usage_maps.get(type, ()))

    def usage_assumptions(self, type: str) -> list[UsageAssumption]:
        """Return the rules that work out usage figures of ``type``, in file order."""
        return list(self._usage_assumptions.get(type, ()))

    def swaps(self, type: str) -> list[SwapRule]:
        """Return the cheaper settings to offer for ``type``, in file order."""
        return list(self._swaps.get(type, ()))

    def tables(self, provider: str) -> dict[str, dict[str, str | float]]:
        """Return the provider's shared lookup tables."""
        return {
            name: table
            for located in self._content.tables
            if located.provider == provider
            for name, table in located.item.tables.items()
        }

    def plans(self, type: str) -> list[FlatRatePlan]:
        """Return the flat-rate plans for ``type``, in file order."""
        return list(self._plans.get(type, ()))

    def is_free(self, type: str) -> bool:
        """Whether ``type`` is listed as costing nothing by itself."""
        return type in self._free

    def free_types(self) -> frozenset[str]:
        """Return every free type."""
        return self._free

    def data_source_assumptions(self) -> dict[str, DataSourceAssumption]:
        """Return every data source assumption, keyed by data source type."""
        return dict(self._assumptions)

    def free_allowances(self) -> list[tuple[str, FreeAllowance]]:
        """Return every free allowance with its provider, by provider then file order."""
        return [(a.provider, a.item) for a in sorted(self._content.allowances, key=_provider)]

    def account_charges(self) -> list[tuple[str, AccountCharge]]:
        """Return every plan fee and credit with its provider, in file order."""
        return [(c.provider, c.item) for c in self._content.account_charges]

    def automatic_discounts(self) -> list[tuple[str, AutomaticDiscount]]:
        """Return each provider's automatic discounts with the provider."""
        return [(d.provider, d.item) for d in self._content.automatic]

    def commitment_names(self) -> list[tuple[str, CommitmentName]]:
        """Return where price lists file committed rates under another name, by provider."""
        return [(c.provider, c.item) for c in self._content.commitment_names]

    def price_pages(self, provider: str) -> list[PricePage]:
        """Return the published pages ``provider``'s prices are read from, in file order."""
        return [p.item for p in self._content.price_pages if p.provider == provider]

    def manual_usage_keys(self) -> list[ManualUsageKey]:
        """Return the usage keys documented as manual input, in file order."""
        return [m.item for m in self._content.manual_keys]

    def known_types(self) -> frozenset[str]:
        """Return every type with a cost model or listed as free."""
        return frozenset(self._cost_models) | self._free

    def validate(self) -> list[CatalogIssue]:
        """Check the whole catalog and return every problem, sorted by file.

        Checks: files load and match the schema, every CEL string compiles and reads only
        the names its context provides, ids are unique, types match their provider, and
        every usage key has a usage mapping, a rule that works it out or an entry as manual input.
        """
        issues = list(self._content.issues) + validate_content(self._content)
        return sorted(set(issues), key=lambda i: (i.path, i.message))


@lru_cache(maxsize=1)
def _builtin() -> Catalog:
    return Catalog.load_dir(BUILTIN_DIR)


def _provider(located: Located[FreeAllowance]) -> str:
    return located.provider


def _with_tables[M: (CostModel, HiddenRule)](
    item: M, shared: dict[str, dict[str, str | float]] | None
) -> M:
    """Return ``item`` with the provider's tables behind its own."""
    if not shared:
        return item
    return item.model_copy(update={"tables": {**shared, **item.tables}})


def _by_type[T: (DefaultRule, ExpansionRule, EdgeRule, LinkRule, UsageMapping, FlatRatePlan)](
    items: Iterable[Located[T]],
) -> dict[str, list[T]]:
    out: dict[str, list[T]] = defaultdict(list)
    for located in items:
        out[located.item.type].append(located.item)
    return dict(out)


def _load_provider(root: Path, provider: str, content: CatalogContent) -> None:
    base = root / provider
    expected = {"costmodels", "free.yaml", "tables.yaml", *_LIST_DIRS, *_LIST_FILES}
    for entry in sorted(base.iterdir()):
        if entry.name not in expected:
            content.issues.append(CatalogIssue(_rel(root, entry), "unexpected file or folder"))
    for path in _yaml_files(base / "costmodels", root, content):
        model = _read_one(root, path, CostModel, content)
        if model is not None:
            content.cost_models.append(Located(_rel(root, path), provider, model))
    for name, model_type in _LIST_DIRS.items():
        for path in _yaml_files(base / name, root, content):
            items = _read_list(root, path, provider, model_type, content)
            getattr(content, "hidden" if name == "hidden" else name).extend(items)
    for name, model_type in _LIST_FILES.items():
        if (base / name).is_file():
            items = _read_list(root, base / name, provider, model_type, content)
            getattr(content, _LIST_FILE_ATTRS[name]).extend(items)
    if (base / "tables.yaml").is_file():
        shared = _read_one(root, base / "tables.yaml", SharedTables, content)
        if shared is not None:
            content.tables.append(Located(_rel(root, base / "tables.yaml"), provider, shared))
    if (base / "free.yaml").is_file():
        free = _read_one(root, base / "free.yaml", FreeTypes, content)
        if free is not None:
            content.free.append(Located(_rel(root, base / "free.yaml"), provider, free))


def _yaml_files(folder: Path, root: Path, content: CatalogContent) -> list[Path]:
    if not folder.is_dir():
        return []
    files = []
    for path in sorted(folder.iterdir()):
        if path.suffix == ".yaml" and path.is_file():
            files.append(path)
        else:
            content.issues.append(CatalogIssue(_rel(root, path), "expected a .yaml file"))
    return files


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _parse_file(root: Path, path: Path, content: CatalogContent) -> Any:  # noqa: ANN401
    try:
        return load_yaml(path.read_text(encoding="utf-8"))
    except (StackweightError, UnicodeDecodeError) as e:
        content.issues.append(CatalogIssue(_rel(root, path), f"cannot load: {e}"))
        return None


def _read_one[M: BaseModel](
    root: Path, path: Path, model: type[M], content: CatalogContent
) -> M | None:
    data = _parse_file(root, path, content)
    if data is None:
        return None
    try:
        return model.model_validate(data)
    except ValidationError as e:
        content.issues.extend(_schema_issues(_rel(root, path), e))
        return None


def _read_list[M: BaseModel](
    root: Path, path: Path, provider: str, model: type[M], content: CatalogContent
) -> list[Located[M]]:
    data = _parse_file(root, path, content)
    rel = _rel(root, path)
    if data is None:
        return []
    if not isinstance(data, list):
        content.issues.append(CatalogIssue(rel, "expected a list of entries"))
        return []
    out: list[Located[M]] = []
    for index, entry in enumerate(data):
        try:
            out.append(Located(rel, provider, model.model_validate(entry)))
        except ValidationError as e:
            content.issues.extend(_schema_issues(rel, e, prefix=f"entry {index + 1}: "))
    return out


def _schema_issues(rel: str, error: ValidationError, prefix: str = "") -> list[CatalogIssue]:
    issues = []
    for item in error.errors(include_url=False, include_input=False):
        where = ".".join(str(p) for p in item["loc"]) or "file"
        issues.append(CatalogIssue(rel, f"{prefix}{where}: {item['msg']}"))
    return issues
