import pytest
from pydantic import ValidationError

from stackweight.models.values import AttrValue, Origin, Source, Unknown, first_unknown


def test_unknown_requires_reason() -> None:
    with pytest.raises(ValidationError):
        AttrValue(value=None, source=Source.UNKNOWN)


def test_assumed_requires_reason() -> None:
    with pytest.raises(ValidationError):
        AttrValue(value=8, source=Source.ASSUMED)


def test_code_value_needs_no_reason() -> None:
    v = AttrValue(value="t3.micro", source=Source.CODE, origin=Origin(file="main.tf", line=3))
    assert not v.is_unknown


def test_unknown_constructor() -> None:
    v = AttrValue.unknown("variable has no value: n")
    assert v.is_unknown and v.reason == "variable has no value: n" and v.value is None


def test_unknown_merge_unions_reasons() -> None:
    a, b = Unknown.of("x"), Unknown.of("y")
    assert a.merge(b).reasons == {"x", "y"}


def test_reason_text_sorted() -> None:
    assert Unknown.of("b").merge(Unknown.of("a")).reason_text() == "a; b"


def test_first_unknown_none_when_all_known() -> None:
    assert first_unknown(1, "a", [2]) is None


def test_first_unknown_merges() -> None:
    out = first_unknown(1, Unknown.of("a"), Unknown.of("b"))
    assert out is not None and out.reasons == {"a", "b"}


def test_source_values_lower_case() -> None:
    assert all(s.value == s.value.lower() for s in Source)
