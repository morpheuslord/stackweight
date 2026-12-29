"""Work out ``data.aws_iam_policy_document`` from its own code.

The data source asks AWS for nothing: it only writes the JSON of the statements in the code
(https://registry.terraform.io/providers/hashicorp/aws/latest/docs/data-sources/iam_policy_document).
So its ``json`` is known, and where a statement names something that is not, such as the id of
the account, only that part is unknown.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.characters import load_json
from stackweight.models.values import Unknown
from stackweight.parsers.terraform.fn_encoding import json_encode
from stackweight.parsers.terraform.hclvalues import Assumed, HclValue, find_unknown

__all__ = ["POLICY_DOCUMENT", "policy_json"]

POLICY_DOCUMENT: Final = "aws_iam_policy_document"

_LISTS: Final = {
    "actions": "Action",
    "not_actions": "NotAction",
    "resources": "Resource",
    "not_resources": "NotResource",
}
_PRINCIPALS: Final = {"principals": "Principal", "not_principals": "NotPrincipal"}


def _plain(value: HclValue) -> HclValue:
    return value.value if isinstance(value, Assumed) else value


def _items(value: HclValue) -> list[HclValue]:
    value = _plain(value)
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _blocks(value: HclValue) -> list[Mapping[str, HclValue]]:
    return [b for b in map(_plain, _items(value)) if isinstance(b, dict)]


def _text(value: HclValue) -> HclValue:
    """Return a text with AWS's own variables, which Terraform has written as ``&{name}``."""
    return value.replace("&{", "${") if isinstance(value, str) else value


def _one_or_all(value: HclValue) -> HclValue:
    items = [_text(v) for v in _items(value)]
    return items[0] if len(items) == 1 else list(items)


def _principals(found: HclValue) -> HclValue:
    out: dict[str, HclValue] = {}
    for block in _blocks(found):
        kind = _plain(block.get("type"))
        name = kind if isinstance(kind, str) else "AWS"
        who = _items(block.get("identifiers"))
        if name == "*":
            return "*"
        out[name] = _one_or_all([*_items(out.get(name)), *who])
    return out


def _conditions(found: HclValue) -> dict[str, HclValue]:
    out: dict[str, HclValue] = {}
    for block in _blocks(found):
        test, variable = _plain(block.get("test")), _plain(block.get("variable"))
        if isinstance(test, str) and isinstance(variable, str):
            tests = out.setdefault(test, {})
            if isinstance(tests, dict):
                tests[variable] = _one_or_all(block.get("values"))
    return out


def _statement(block: Mapping[str, HclValue]) -> dict[str, HclValue]:
    out: dict[str, HclValue] = {"Effect": _plain(block.get("effect")) or "Allow"}
    if block.get("sid"):
        out["Sid"] = _plain(block["sid"])
    for name, written in _LISTS.items():
        if _items(block.get(name)):
            out[written] = _one_or_all(block.get(name))
    for name, written in _PRINCIPALS.items():
        if _blocks(block.get(name)):
            out[written] = _principals(block.get(name))
    conditions = _conditions(block.get("condition"))
    if conditions:
        out["Condition"] = dict(conditions)
    return out


def _others(value: HclValue) -> list[HclValue] | Unknown:
    """Return the statements of the documents a document is built from."""
    out: list[HclValue] = []
    for document in map(_plain, _items(value)):
        text = document.text if isinstance(document, Unknown) else document
        try:
            found = load_json(text) if isinstance(text, str) else None
        except ValueError:
            found = None
        if not isinstance(found, dict):
            return document if isinstance(document, Unknown) else Unknown.of("not a policy")
        statements = found.get("Statement") or []
        out += statements if isinstance(statements, list) else [statements]
        if isinstance(document, Unknown):
            out.append(document)
    return out


def _by_sid(statements: list[HclValue]) -> list[HclValue]:
    """Keep the last of the statements with the same ``Sid``, in the first one's place."""
    out: dict[object, HclValue] = {}
    for n, statement in enumerate(statements):
        sid = statement.get("Sid") if isinstance(statement, dict) else None
        out[sid if isinstance(sid, str) and sid else n] = statement
    return list(out.values())


def policy_json(values: Mapping[str, HclValue]) -> HclValue:
    """Return the ``json`` of a policy document, from its evaluated arguments.

    Args:
        values: The arguments of the data source.

    Returns:
        The JSON text; an unknown that keeps the text when a part of it is not known.
    """
    given = values.get("statement")
    if isinstance(given, Unknown):
        return given
    statements: list[HclValue] = []
    reasons: Unknown | None = find_unknown(given)
    for name in ("source_policy_documents", "", "override_policy_documents"):
        if not name:
            statements += [_statement(b) for b in _blocks(given)]
            continue
        others = _others(values.get(name))
        if isinstance(others, Unknown):
            return others
        for item in others:
            if isinstance(item, Unknown):
                reasons = item if reasons is None else reasons.merge(item)
            else:
                statements.append(item)
    document: dict[str, HclValue] = {
        "Version": _plain(values.get("version")) or "2012-10-17",
        "Statement": _by_sid(statements),
    }
    if values.get("policy_id"):
        document["Id"] = _plain(values["policy_id"])
    text = json_encode(document)
    return text if reasons is None else Unknown(reasons.reasons, text, reasons.params)
