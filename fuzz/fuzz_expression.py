"""Atheris fuzz target: CEL expressions compile and evaluate within limits or fail cleanly."""

import contextlib
import sys

import atheris

with atheris.instrument_imports():
    from stackweight.expr import ExpressionError, compile_expression

ACTIVATION = {
    "attrs": {"size_gb": 100, "instance_type": "t3.micro", "tags": ["a", "b"]},
    "usage": {"hours": 730.0},
    "drivers": {"users": 1000},
}


def TestOneInput(data: bytes) -> None:
    """Compile and evaluate an arbitrary expression against a fixed activation."""
    source = atheris.FuzzedDataProvider(data).ConsumeUnicodeNoSurrogates(512)
    with contextlib.suppress(ExpressionError):
        compile_expression(source).evaluate(ACTIVATION)


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
