# Contributing to Stackweight

Thanks for taking the time to help. This guide covers how to set up a development
environment, the rules every change follows, and how changes get merged.

## Ways to contribute

- Report bugs and request features through GitHub issues. Include the Stackweight version,
  what you ran, what you expected and what happened.
- Add catalog content: cost models, provider defaults, hidden-cost rules and benchmark entries.
  See `docs/catalog/CONTRIBUTING-CATALOG.md`. Every entry needs a source URL.
- Fix bugs or build features. For anything larger than a small fix, open an issue first so
  we can agree on the approach.
- Report security problems privately, as described in `SECURITY.md`. Never in a public issue.

## Development setup

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Node.js 22 with pnpm
(for the web app), and Docker (for server integration tests and the compose stack).

```sh
git clone https://github.com/morpheuslord/stackweight
cd stackweight
uv sync
git config core.hooksPath .githooks      # enables the commit message check
uv run pre-commit install                # ruff, mypy, gitleaks and file checks
```

Run the checks:

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy packages/core/src apps/server/src
```

Web app (from `apps/web`): `pnpm install`, `pnpm lint`, `pnpm typecheck`, `pnpm test`, and
`pnpm e2e` for the Playwright and accessibility checks in mock mode.

After a change to the server's API, regenerate the OpenAPI document and the web app's types;
`pnpm check:api` fails when they are out of date:

```sh
uv run stackweight-server openapi export --out apps/web/lib/api/openapi.json
cd apps/web && pnpm gen:api
```

Documentation: `NO_MKDOCS_2_WARNING=1 uv run --group docs mkdocs build --strict`.

## Rules for every change

### Honesty

- Never claim something works without running the command that proves it.
- No placeholder logic that looks real. No hard-coded prices, capacities or benchmark numbers
  in production code paths. Test fixtures live under `tests/` and are named as fixtures.
- When the code cannot know a value, it returns `Unknown` with a reason. It does not guess,
  default silently or drop the item.
- A skipped test, a disabled check or a `# type: ignore` needs a reason in a comment.

### Design

- Small interfaces (`typing.Protocol` or abstract base classes); callers depend on the
  interface. Composition over inheritance. Constructor injection, no module-level state.
- Configuration comes in through one `Settings` object, never from `os.environ` deep in the code.
- Pure functions for calculation; I/O at the edges.
- Typed errors derived from `StackweightError`. No bare `except:`.

### Python

- `ruff format` and `ruff check` clean, `mypy --strict` clean, Pydantic v2 models at every
  external boundary.
- `structlog` JSON logging. Never log secrets, tokens, passwords, file contents or full payloads.
- Docstrings on public classes and functions that say what they do, not what they are called.

### TypeScript

- `strict` and `noUncheckedIndexedAccess` on. ESLint and Prettier clean.
- Data fetching through TanStack Query and the generated API client; no hand-written fetches.

### Tests

- Write the test first and watch it fail.
- Coverage floors: 90 percent lines for `packages/core`, 85 percent for `apps/server`.
- Every API endpoint is tested with an unauthenticated caller, a caller from another
  organisation and a caller with the minimum permission.
- No test reaches the internet. Pricing fetchers run against recorded responses.

### Security

- Treat every uploaded file and every agent payload as hostile. Validate input at the boundary.
- Parameterised SQL only.
- New dependencies need a reason in the commit message, an active maintenance history and a
  licence compatible with Apache 2.0. Run `pip-audit` (Python) or `pnpm audit` (web) first.
- Never commit secrets, real keys or real customer stacks. Gitleaks runs in pre-commit and CI.

### Writing

- Plain, direct sentences. Sentence-case headings. UI buttons start with a verb.
- Docs describe what the software does today. Planned features are labelled as planned.

## Commits

- Conventional commit messages: `feat:`, `fix:`, `test:`, `refactor:`, `docs:`, `build:`,
  `ci:`, `chore:`, `perf:`, `revert:`, with an optional scope such as `feat(core): ...`.
- One logical change per commit.
- No co-author trailers or tool attribution lines. The `commit-msg` hook in `.githooks/`
  rejects them, and rejects messages that are not conventional.
- Sign your commits (`git config commit.gpgsign true` with a GPG or SSH signing key).

## Pull requests

- Keep pull requests focused and describe what changed and how you tested it.
- CI must pass: lint, type checks, tests with coverage floors, and the security scans.
- A maintainer reviews every pull request before it is merged.

## Code of conduct

Everyone taking part follows the [code of conduct](https://github.com/morpheuslord/stackweight/blob/main/CODE_OF_CONDUCT.md).
