# ADR-0002: Expression language implementation

- Status: accepted
- Date: 2026-12-19

## Context

Cost models, hidden-cost rules, expansion rules and load definitions hold expressions written
in CEL (Common Expression Language). CEL has no loops, no I/O and bounded cost, so a shared
definition cannot run code on the server. Stackweight needs a Python implementation of CEL that:

1. passes a fixed acceptance set (`packages/core/tests/expr/acceptance_cases.yaml`: int and
   double arithmetic, ternary, `has()`, `size()`, `startsWith`/`contains`/`matches`, list and
   map indexing, the `map`/`filter`/`all`/`exists` macros, int and double conversion, a missing
   field, an over-long source, nesting bombs, and a comprehension over a 100,000-item list that
   must exceed the cost limit);
2. can report the field paths an expression reads (`attrs.instance_type`, `usage.hours`), from
   its syntax tree, so the wrapper can resolve `Unknown` inputs before evaluating;
3. evaluates `attrs.size_gb * 0.08` 10,000 times in under 200 ms.

Whatever is chosen sits behind `stackweight.expr.Expression`, so it can be replaced.

## Candidates

Checked against PyPI on 2026-12-19, each installed in its own virtual environment:

| Package | Version (first release in series) | Implementation | Licence | Runtime dependencies | Wheels |
|---|---|---|---|---|---|
| `cel-python` (import `celpy`) | 0.5.0, 2026-01-31 (0.2.0 in 2025-02) | Pure Python, Lark parser | Apache-2.0 | lark, google-re2, pendulum, jmespath, pyyaml | Pure Python |
| `common-expression-language` (import `cel`) | 0.10.0, 2026-09-15 (six releases in 2026) | Rust `cel` crate through PyO3 | Apache-2.0 | typer, rich, prompt-toolkit, pygments (for its command line tool) | CPython 3.11 to 3.14; Linux glibc on x86_64, aarch64, armv7, ppc64le, s390x, i686; macOS; Windows |
| `cel-expr-python` (import `cel_expr_python.cel`) | 0.1.4, 2026-11-06 (0.1.1 in 2026-02) | The CEL C++ runtime, published by the CEL project (github.com/cel-expr/cel-python) | Apache-2.0 | none | CPython 3.10 to 3.14; Linux glibc 2.27+ on x86_64 and aarch64; macOS; Windows |
| `python-cel` | 0.1.1, 2025-03-27 | Rust `cel` crate | MIT | none | One Linux x86_64 wheel |

`python-cel` was dropped after the acceptance run: it maps positive Python integers to CEL
`uint` (so `attrs.count * 2` fails), returns `()` for an out-of-range list index instead of an
error, and has had no release since March 2025.

## Results

Measured on 2026-12-19 on a 4 vCPU Intel Xeon at 2.10 GHz, Linux, CPython 3.13.18. The
library columns call each library directly, without the wrapper.

### Acceptance set

49 cases exercise the language; the other 7 (source length, three nesting bombs, two cost
cases, list size) test the wrapper's limits and are not meaningful against a bare library.

| | celpy | common-expression-language | cel-expr-python | python-cel |
|---|---|---|---|---|
| Language cases passed | 46 / 49 | 46 / 49 | 46 / 49 | 45 / 49 |
| Failures | int times double (2), int less than double | int times double (2), double plus int | int times double (2), double plus int | arithmetic on positive ints (3), out-of-range index |
| Wrapper, all 56 cases | | | 56 / 56 (chosen) | |

All three maintained libraries follow the CEL specification, which has no implicit conversion
between `int` and `double`. The wrapper handles this (see "Numbers" below).

### Field paths from the syntax tree

| | celpy | common-expression-language | cel-expr-python |
|---|---|---|---|
| Syntax tree available in Python | Yes, the Lark parse tree | No; `Program.variables()` lists top-level names only (`attrs`, not `attrs.size_gb`) | No; `Expression.serialize()` returns a `CheckedExpr` protocol buffer, which needs `protobuf` and the CEL descriptors to read |

None of the native libraries can report field paths. The wrapper parses the source itself
(below), which works the same for any backend.

### 10,000 evaluations of `attrs.size_gb * 0.08`

| Activation | celpy | common-expression-language | cel-expr-python |
|---|---|---|---|
| `{"attrs": {"size_gb": 100.0}}` | 890 ms | 29 ms | 33 ms |
| `attrs` with 43 keys | 2,915 ms | 836 ms | 125 ms |
| Through the wrapper (int `size_gb`, 4-key `attrs`) | | | 57 to 65 ms |

`celpy` misses the 200 ms budget by more than four times. The wrapper copies only the
referenced paths into the activation, so the width of `attrs` no longer matters.

### Deep nesting (input 100, 1,000 and 2,000 levels deep)

| | celpy | common-expression-language | cel-expr-python |
|---|---|---|---|
| Parentheses, lists | `RecursionError` | parse error | error, recursion limit 32 |
| `!!!!...true`, `1+1+...` | `RecursionError` from 1,000 | evaluates | `!` evaluates, `+` chain errors at depth 32 |

No library crashed the process. The wrapper rejects deep input before any library sees it.

### Macro cost

Median of five evaluations over a list of n doubles, including the library's conversion of
the input list:

| n | `map` C++ | `map` Rust | `map` celpy | `all` C++ | `all` Rust | `all` celpy |
|---|---|---|---|---|---|---|
| 400 | 2.1 ms | 5.4 ms | 20 ms | 0.04 ms | 0.48 ms | 18 ms |
| 1,600 | 36 ms | 72 ms | 90 ms | 0.17 ms | 1.8 ms | 93 ms |
| 3,200 | 134 ms | 302 ms | 126 ms | 0.37 ms | 3.5 ms | 184 ms |

`map` and `filter` take time proportional to the square of the list length in both native
libraries, consistent with the result list being copied at each step. `cel-expr-python` also stops any single
evaluation after 9,999 macro iterations in total, and at a syntax depth of 32. Neither limit can
be changed from Python. `common-expression-language` exposes no limits.

## Decision

Use `cel-expr-python` 0.1.4 (`>=0.1.4,<0.2`), the CEL project's own C++ runtime, behind a
wrapper in `stackweight.expr`.

- It passes the language cases as well as the others, and is the reference implementation of
  the specification, with a type checker that rejects some errors at compile time.
- It meets the speed budget with the most room once activations are wider than a few keys.
- It has no runtime dependencies. `common-expression-language` pulls in a command line tool's
  dependencies.
- Its fixed recursion and iteration limits sit under the wrapper's limits as a second guard.

`common-expression-language` is the fallback. Only `stackweight/expr/backend.py` imports the
library, so switching means rewriting that one module.

## How the wrapper works

`compile_expression(source, limits)` returns an `Expression` with `source`, `references` and
`evaluate(activation)`.

- **Parsing.** `expr/syntax.py` is a recursive-descent parser for CEL without message
  construction, optional-field syntax and bytes literals. It counts nesting as it descends
  (parentheses, brackets, unary operators) and computes the depth of every node it builds, so
  a nesting bomb is rejected before recursion gets deep. `max_nesting` is capped at 64 to keep
  the parser inside Python's default recursion limit.
- **References.** A walk of the tree collects every chain of identifiers and field selections
  that starts at a free variable. Variables bound by a macro are not references. Paths stop at
  an index: `attrs.tags["env"]` reads `attrs.tags`. `has(attrs.iops)` reads `attrs.iops`.
- **Functions.** Only these may be called: `size`, `int`, `uint`, `double`, `string`, `bool`,
  `dyn`, `matches`, and the methods `size`, `contains`, `startsWith`, `endsWith`, `matches`,
  plus the macros `has`, `all`, `exists`, `exists_one`, `map`, `filter`. CEL has no I/O
  functions; this list also leaves out time, bytes, type values and extension libraries, whose
  results are not JSON. Unknown names are rejected at compile time. `matches` uses RE2, which
  runs in linear time.
- **Unknown inputs.** Before evaluating, each referenced path is read from the activation. If
  a value on the path, or anywhere inside the value read, is `Unknown`, the merge of those
  unknowns is returned and the library is not called.
- **Activation.** Only the referenced paths are copied into the activation the library
  receives. Values must be JSON: `None`, `bool`, `int`, `float`, `str`, lists (tuples become
  lists) and maps with string keys, at most 64 levels deep. Anything else, and non-finite
  numbers, raise `ExpressionError`.
- **Numbers.** Activation numbers reach CEL as doubles, as CEL does for JSON values, so
  `attrs.size_gb * 0.08` and `usage.bytes / unit_bytes` work whether the input is `100` or
  `100.0`. The wrapper infers a static type for each node; where an integer literal or integer
  function (`size`, `int`) meets a double or an activation value in arithmetic, a comparison,
  `in`, a ternary or a list literal, the source is rewritten to wrap it in `double()`.
  `attrs.count * 2 + 1` returns `7.0`; `7 / 2` stays `3`. Two consequences: `%` on an
  activation number needs `int()` first (`int(attrs.n) % 2`), and so does a list index read
  from the activation. Integers above 2^53 lose precision.
- **Cost.** One unit is one evaluator step: a literal, a field read, an operator or a call.
  A macro costs its range, plus the size of the range times (its body plus one); `map` and
  `filter` add n(n+1)/2 for building their result, matching the quadratic time measured above.
  Range sizes come from the actual inputs: the length at a referenced path, the length of a
  literal, the sum for `+`, the larger branch of a ternary, the range size for a `map` or
  `filter` result. Any other range (a macro variable, an indexed element) is assumed to be as
  long as the largest list or map in the inputs. The estimate is checked before evaluating.
  Expressions without macros have a fixed cost far below the limit and skip the check.
- **Calibration.** At the default limit of 100,000 units, the slowest measured shapes took
  3.3 to 3.8 ms (`map` or `filter` over 440 items, `map` then `filter` over 310 items). An
  `all` over 9,000 items costs 36,002 units and took 5.8 ms, nearly all of it converting the
  input list in Python.
- **List size.** Every input list and map, and every list or map in the result, may hold at
  most `max_list_size` items. The cost check runs first, so the 100,000-item case reports cost.
- **Results.** Results are converted to plain `bool`, `int`, `float`, `str`, `list`, `dict`
  and `None`. Bytes, timestamps, durations, type values, maps with non-string keys and
  non-finite numbers raise `ExpressionError`.
- **Errors.** Library errors become `ExpressionError` with the first line of the library
  message, without status codes. The C++ iteration limit is reported as "evaluation stopped
  after the evaluator's limit of 9,999 loop iterations".

## Consequences

- `cel-expr-python` is at 0.1.x, so its API may change; the version range stops at 0.2.
- It has no wheels for musl (Alpine), 32-bit or ppc64le/s390x Linux. Container images and the
  agent build must use glibc Linux, macOS or Windows.
- With this backend, raising `max_nesting` above 32 has no effect, and no evaluation runs more
  than 9,999 macro iterations whatever `max_cost` says.
- The numeric promotion means Stackweight's CEL differs from plain CEL in one way: mixing an
  integer with a double works. Expressions that are valid plain CEL give the same results,
  except that activation numbers are doubles.
- Thread safety of the C++ binding under concurrent evaluation was not tested in this spike.
